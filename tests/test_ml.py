"""Offline synthetic tests for Phase 1 ML walk-forward (SPEC section 17, P1-P5, R1-R5, R13)."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
import yaml

from crypto_bt import cli, data, ml, trials, validation
from crypto_bt.strategies import STRATEGIES, expand_grid, ml_walkforward


@pytest.fixture(autouse=True)
def _isolate_ml_cache_and_memo(monkeypatch: pytest.MonkeyPatch):
    """Ensure tests never touch real runs/ml_cache or leak in-process memo state."""
    monkeypatch.setenv(ml.CACHE_ENV_VAR, "off")
    ml.clear_memo()
    yield
    ml.clear_memo()


def _make_hourly_ohlcv(
    start: str = "2022-01-01 00:00",
    end: str = "2022-05-31 23:00",
    seed: int = 17,
    with_filled: bool = True,
) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    idx = pd.date_range(start, end, freq="h", tz="UTC", name="open_time")
    n = len(idx)
    t = np.arange(n, dtype=np.float64)
    log_p = (
        np.log(100.0)
        + 0.00005 * t
        + 0.15 * np.sin(2.0 * np.pi * t / 168.0)
        + 0.05 * np.sin(2.0 * np.pi * t / 48.0)
        + np.cumsum(rng.normal(0.0, 0.005, size=n))
    )
    close = np.exp(log_p)
    open_ = np.concatenate(([close[0]], close[:-1]))
    high = np.maximum(open_, close) * (1.0 + rng.uniform(0.0005, 0.005, size=n))
    low = np.minimum(open_, close) * (1.0 - rng.uniform(0.0005, 0.005, size=n))
    volume = rng.uniform(50.0, 500.0, size=n)
    cols: dict[str, np.ndarray] = {
        "open": open_,
        "high": high,
        "low": low,
        "close": close,
        "volume": volume,
        "quote_volume": volume * close,
        "trades": rng.integers(50, 500, size=n, dtype=np.int64),
    }
    if with_filled:
        cols["filled"] = np.zeros(n, dtype=np.bool_)
    return pd.DataFrame(cols, index=idx)


def _mutate_after(df: pd.DataFrame, cut: int, seed: int = 999) -> pd.DataFrame:
    mutated = df.copy()
    if cut + 1 >= len(df):
        return mutated
    rng = np.random.default_rng(seed + cut)
    n_after = len(df) - (cut + 1)
    scale = rng.uniform(0.2, 5.0, size=n_after)
    for col in ("open", "high", "low", "close"):
        vals = mutated[col].to_numpy(dtype=np.float64, copy=True)
        vals[cut + 1 :] = vals[cut + 1 :] * scale
        mutated[col] = vals
    vol = mutated["volume"].to_numpy(dtype=np.float64, copy=True)
    vol[cut + 1 :] = vol[cut + 1 :] * rng.uniform(0.1, 10.0, size=n_after)
    mutated["volume"] = vol
    return mutated


def test_labels_alignment_by_hand_and_nan_guards() -> None:
    idx = pd.date_range("2022-01-01 00:00", periods=7, freq="h", tz="UTC", name="open_time")
    # H = 2:
    # t=0: open[3]/open[1] - 1 = 110/100 - 1 = +0.10 -> 1.0
    # t=1: open[4]/open[2] - 1 = 105/105 - 1 =  0.00 -> 0.0 (strict > 0)
    # t=2: open[5]/open[3] - 1 =  90/110 - 1 <  0.00 -> 0.0
    # t=3: open[6]/open[4] - 1 = 120/105 - 1 >  0.00 -> 1.0
    # t=4,5,6: t+1+2 >= 7 -> NaN
    df = pd.DataFrame({"open": [50.0, 100.0, 105.0, 110.0, 105.0, 90.0, 120.0]}, index=idx)
    y = ml.labels(df, H=2)
    assert y.index.equals(idx)
    assert y.dtype == np.float64
    assert y.iloc[:4].to_list() == [1.0, 0.0, 0.0, 1.0]
    assert np.isnan(y.iloc[4:]).all()

    # NaN in either open[t+1] or open[t+1+H] -> NaN label (R4)
    df_nan = df.copy()
    df_nan.iloc[3, 0] = np.nan
    y_nan = ml.labels(df_nan, H=2)
    assert np.isnan(y_nan.iloc[0])  # uses open[3] as exit
    assert y_nan.iloc[1] == 0.0
    assert np.isnan(y_nan.iloc[2])  # uses open[3] as entry
    assert y_nan.iloc[3] == 1.0

    with pytest.raises(ValueError):
        ml.labels(df, H=0)
    with pytest.raises(ValueError):
        ml.labels(df, H=-5)


def test_features_columns_filled_mask_zero_denom_and_no_lookahead() -> None:
    # 1. Check 14 columns, missing filled column guard, filled volume masking (80% min_periods), zero denom -> NaN
    df = _make_hourly_ohlcv("2022-01-01 00:00", "2022-03-01 23:00", seed=11, with_filled=False)
    feats_no_filled = ml.features(df)
    assert list(feats_no_filled.columns) == list(ml.FEATURE_COLUMNS)
    assert len(feats_no_filled.columns) == 14
    assert feats_no_filled.index.equals(df.index)
    assert not np.isinf(feats_no_filled.to_numpy(dtype=np.float64)).any()

    # Adding all-False filled column gives identical features
    df_f = df.copy()
    df_f["filled"] = False
    pd.testing.assert_frame_equal(feats_no_filled, ml.features(df_f))

    # Isolated filled bars (2 out of 24) should NOT produce NaN in vol_zscore_24_720 (80% min_periods)
    # and should mask the filled bar's volume rather than treating it as 0
    df_gap = df_f.copy()
    target_pos = 1250
    df_gap.iloc[target_pos - 2, df_gap.columns.get_loc("volume")] = 0.0
    df_gap.iloc[target_pos - 2, df_gap.columns.get_loc("filled")] = True
    df_gap.iloc[target_pos - 5, df_gap.columns.get_loc("volume")] = 0.0
    df_gap.iloc[target_pos - 5, df_gap.columns.get_loc("filled")] = True
    f_gap = ml.features(df_gap)
    assert np.isfinite(f_gap["vol_zscore_24_720"].iloc[target_pos])

    # Too many filled bars in last 24 (> 20%) -> NaN in vol_zscore_24_720
    df_many_gaps = df_f.copy()
    for offset in range(6):
        df_many_gaps.iloc[target_pos - offset, df_many_gaps.columns.get_loc("filled")] = True
        df_many_gaps.iloc[target_pos - offset, df_many_gaps.columns.get_loc("volume")] = 0.0
    assert np.isnan(ml.features(df_many_gaps)["vol_zscore_24_720"].iloc[target_pos])

    # Zero denominator (flat prices -> high == low, vol == 0) produces NaN, never +/-inf (R3)
    df_flat = df_f.iloc[:800].copy()
    for col in ("open", "high", "low", "close"):
        df_flat[col] = 100.0
    df_flat["volume"] = 10.0
    f_flat = ml.features(df_flat)
    assert not np.isinf(f_flat.to_numpy(dtype=np.float64)).any()
    assert np.isnan(f_flat["donchian_pos_168"].iloc[-1])
    assert np.isnan(f_flat["vol_ratio_24_168"].iloc[-1])
    assert np.isnan(f_flat["vol_zscore_24_720"].iloc[-1])

    # 2. Strict look-ahead test at EVERY bar on a 200-bar slice (cheap)
    df_short = _make_hourly_ohlcv("2022-01-01 00:00", periods_end := "2022-01-09 07:00", seed=21)
    assert len(df_short) == 200
    base_short = ml.features(df_short)
    for t in range(len(df_short)):
        trunc = ml.features(df_short.iloc[: t + 1])
        pd.testing.assert_frame_equal(base_short.iloc[: t + 1], trunc)
        if t + 1 < len(df_short):
            mut = ml.features(_mutate_after(df_short, t, seed=300))
            pd.testing.assert_frame_equal(base_short.iloc[: t + 1], mut.iloc[: t + 1])

    # 3. Also check look-ahead across the 720-bar and 1200-bar active regions
    df_long = _make_hourly_ohlcv("2022-01-01 00:00", "2022-02-22 11:00", seed=22)
    base_long = ml.features(df_long)
    assert base_long.iloc[-1].notna().all()
    check_cuts = list(range(718, 725)) + list(range(742, 748)) + list(range(1198, len(df_long), 5))
    check_cuts.append(len(df_long) - 2)
    for t in sorted(set(check_cuts)):
        trunc = ml.features(df_long.iloc[: t + 1])
        pd.testing.assert_frame_equal(base_long.iloc[: t + 1], trunc)
        mut = ml.features(_mutate_after(df_long, t, seed=400))
        pd.testing.assert_frame_equal(base_long.iloc[: t + 1], mut.iloc[: t + 1])


def test_retrain_times_calendar_based_and_end_invariant() -> None:
    # Exact month start: 2020-01-01 00:00 + 12 months -> 2021-01-01 00:00
    idx1 = pd.date_range("2020-01-01 00:00", "2021-03-15 12:00", freq="h", tz="UTC")
    rt1 = ml.retrain_times(idx1, min_history_months=12)
    assert rt1 == [
        pd.Timestamp("2021-01-01 00:00", tz="UTC"),
        pd.Timestamp("2021-02-01 00:00", tz="UTC"),
        pd.Timestamp("2021-03-01 00:00", tz="UTC"),
    ]

    # Moving the data end later keeps all earlier retrain times identical
    idx1_ext = pd.date_range("2020-01-01 00:00", "2021-05-20 00:00", freq="h", tz="UTC")
    rt1_ext = ml.retrain_times(idx1_ext, min_history_months=12)
    assert rt1_ext[: len(rt1)] == rt1
    assert rt1_ext[len(rt1) :] == [
        pd.Timestamp("2021-04-01 00:00", tz="UTC"),
        pd.Timestamp("2021-05-01 00:00", tz="UTC"),
    ]

    # Mid-month start: 2020-08-11 06:00 + 12 months = 2021-08-11 06:00 -> first month start is 2021-09-01
    idx2 = pd.date_range("2020-08-11 06:00", "2021-10-05 00:00", freq="h", tz="UTC")
    rt2 = ml.retrain_times(idx2, min_history_months=12)
    assert rt2 == [
        pd.Timestamp("2021-09-01 00:00", tz="UTC"),
        pd.Timestamp("2021-10-01 00:00", tz="UTC"),
    ]


def test_purge_and_scaler_fit_only_on_training_rows() -> None:
    df = _make_hourly_ohlcv("2022-01-01 00:00", "2022-05-31 23:00", seed=31)
    H = 24
    T = pd.Timestamp("2022-04-01 00:00", tz="UTC")

    X = ml.features(df).to_numpy(dtype=np.float64)
    y = ml.labels(df, H=H).to_numpy(dtype=np.float64)
    mask = ml.training_mask(df.index, X, y, H=H, retrain_time=T)

    train_positions = np.flatnonzero(mask)
    assert len(train_positions) >= ml.MIN_TRAIN_ROWS
    # Every selected training row must have label bar timestamp <= T
    for i in train_positions:
        assert i + 1 + H < len(df)
        assert df.index[i + 1 + H] <= T
        assert np.all(np.isfinite(X[i]))
        assert np.isfinite(y[i])

    # Boundary check: exact row whose label bar timestamp == T is included; next row (> T) excluded
    t_pos = int(df.index.get_loc(T))
    boundary_i = t_pos - 1 - H
    assert df.index[boundary_i + 1 + H] == T
    assert bool(mask[boundary_i]) is True
    assert bool(mask[boundary_i + 1]) is False

    # Fit logit_l2 pipeline on original vs post-T-mutated data: scaler & coefficients must be identical
    clf_orig = ml.build_model("logit_l2")
    clf_orig.fit(X[mask], y[mask].astype(np.int64))

    df_mut = _mutate_after(df, t_pos, seed=777)
    X_mut = ml.features(df_mut).to_numpy(dtype=np.float64)
    y_mut = ml.labels(df_mut, H=H).to_numpy(dtype=np.float64)
    mask_mut = ml.training_mask(df_mut.index, X_mut, y_mut, H=H, retrain_time=T)
    assert np.array_equal(mask, mask_mut)

    clf_mut = ml.build_model("logit_l2")
    clf_mut.fit(X_mut[mask_mut], y_mut[mask_mut].astype(np.int64))

    assert np.array_equal(clf_orig.named_steps["scaler"].mean_, clf_mut.named_steps["scaler"].mean_)
    assert np.array_equal(clf_orig.named_steps["scaler"].scale_, clf_mut.named_steps["scaler"].scale_)
    assert np.array_equal(clf_orig.named_steps["clf"].coef_, clf_mut.named_steps["clf"].coef_)
    assert np.array_equal(clf_orig.named_steps["clf"].intercept_, clf_mut.named_steps["clf"].intercept_)


def test_positions_from_proba_hysteresis_and_nan_handling() -> None:
    idx = pd.date_range("2022-01-01", periods=10, freq="h", tz="UTC")
    p = pd.Series(
        [np.nan, 0.55, 0.56, np.nan, 0.52, 0.50, 0.49, np.nan, 0.53, 0.60],
        index=idx,
        dtype="float64",
    )
    # p_in=0.55, p_out=0.50:
    # 0: NaN -> 0 (flat before first non-NaN)
    # 1: 0.55 -> 0 (strict > 0.55 required)
    # 2: 0.56 -> 1 (enters long)
    # 3: NaN -> 1 (holds current position)
    # 4: 0.52 -> 1 (inside hysteresis band)
    # 5: 0.50 -> 1 (strict < 0.50 required to exit)
    # 6: 0.49 -> 0 (exits to flat)
    # 7: NaN -> 0 (holds flat)
    # 8: 0.53 -> 0 (still below p_in)
    # 9: 0.60 -> 1 (enters long again)
    sig = ml.positions_from_proba(p, p_in=0.55, p_out=0.50)
    assert sig.dtype == np.int64
    assert sig.index.equals(idx)
    assert sig.to_list() == [0, 0, 1, 1, 1, 1, 0, 0, 0, 1]

    with pytest.raises(ValueError):
        ml.positions_from_proba(p, p_in=0.50, p_out=0.55)
    with pytest.raises(ValueError):
        ml.positions_from_proba(p, p_in=1.0, p_out=0.50)
    with pytest.raises(ValueError):
        ml.positions_from_proba(p, p_in=0.55, p_out=0.0)


def test_ml_walkforward_truncation_and_mutation_no_lookahead() -> None:
    df = _make_hourly_ohlcv("2022-01-01 00:00", "2022-05-31 23:00", seed=41)
    params = {"model": "logit_l2", "H": 24, "p_in": 0.55, "p_out": 0.50, "min_history_months": 1}

    base_proba = ml.walk_forward_proba(df, "logit_l2", H=24, min_history_months=1, cache_dir=None)
    base_sig = ml_walkforward.signals(df, **params)
    assert base_sig.dtype == np.int64
    assert set(base_sig.unique()).issubset({0, 1})
    # Months before enough history (< 200 valid rows) are NaN; April & May have finite predictions
    assert base_proba.loc[: "2022-03-31 23:00"].isna().all()
    assert base_proba.loc["2022-04-01 00:00" :].notna().all()

    # Focused cuts (R13): before first T, just before/at/after each retrain boundary, inside active months
    cut_timestamps = [
        pd.Timestamp("2022-01-15 00:00", tz="UTC"),
        pd.Timestamp("2022-01-31 23:00", tz="UTC"),
        pd.Timestamp("2022-02-01 00:00", tz="UTC"),
        pd.Timestamp("2022-02-01 01:00", tz="UTC"),
        pd.Timestamp("2022-02-28 23:00", tz="UTC"),
        pd.Timestamp("2022-03-01 00:00", tz="UTC"),
        pd.Timestamp("2022-03-31 23:00", tz="UTC"),
        pd.Timestamp("2022-04-01 00:00", tz="UTC"),
        pd.Timestamp("2022-04-01 01:00", tz="UTC"),
        pd.Timestamp("2022-04-15 12:00", tz="UTC"),
        pd.Timestamp("2022-04-30 23:00", tz="UTC"),
        pd.Timestamp("2022-05-01 00:00", tz="UTC"),
        pd.Timestamp("2022-05-01 01:00", tz="UTC"),
        pd.Timestamp("2022-05-15 12:00", tz="UTC"),
    ]
    for ts in cut_timestamps:
        cut = int(df.index.get_loc(ts))
        ml.clear_memo()
        trunc_sig = ml_walkforward.signals(df.iloc[: cut + 1], **params)
        pd.testing.assert_series_equal(base_sig.iloc[: cut + 1], trunc_sig)

        ml.clear_memo()
        mut_sig = ml_walkforward.signals(_mutate_after(df, cut, seed=555), **params)
        pd.testing.assert_series_equal(base_sig.iloc[: cut + 1], mut_sig.iloc[: cut + 1])


def test_disk_cache_hits_env_var_and_append_key_stability(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    df_jun = _make_hourly_ohlcv("2022-01-01 00:00", "2022-06-30 23:00", seed=51)
    df_may = df_jun.loc[: "2022-05-31 23:00"].copy()

    cache_dir = tmp_path / "ml_cache"

    # Env var handling (R2)
    monkeypatch.setenv(ml.CACHE_ENV_VAR, "off")
    assert ml.default_cache_dir() is None
    monkeypatch.setenv(ml.CACHE_ENV_VAR, "")
    assert ml.default_cache_dir() is None
    monkeypatch.setenv(ml.CACHE_ENV_VAR, str(cache_dir))
    assert ml.default_cache_dir() == cache_dir

    # Cache off vs cache on produce identical predictions
    p_off = ml.walk_forward_proba(df_may, "logit_l2", H=24, min_history_months=1, cache_dir=None)
    ml.clear_memo()
    p_on = ml.walk_forward_proba(df_may, "logit_l2", H=24, min_history_months=1, cache_dir=cache_dir)
    pd.testing.assert_series_equal(p_off, p_on)

    subdir = cache_dir / f"logit_l2_H24_m1_{ml.ml_code_fingerprint()}"
    may_files = sorted(p.name for p in subdir.glob("*.npy"))
    assert len(may_files) == 4  # Feb, Mar, Apr, May
    for fname in may_files:
        arr = np.load(subdir / fname, allow_pickle=False)
        assert arr.dtype == np.float64

    # Clearing memo and forcing build_model to fail proves disk cache hits without refitting
    ml.clear_memo()
    with monkeypatch.context() as mp:
        mp.setattr(ml, "build_model", lambda _m: (_ for _ in ()).throw(AssertionError("cache miss")))
        p_hit = ml.walk_forward_proba(
            df_may, "logit_l2", H=24, min_history_months=1, cache_dir=cache_dir
        )
    pd.testing.assert_series_equal(p_off, p_hit)

    # Appending June rows preserves earlier months' keys and only adds 202206_*.npy (R13)
    ml.clear_memo()
    p_jun = ml.walk_forward_proba(df_jun, "logit_l2", H=24, min_history_months=1, cache_dir=cache_dir)
    jun_files = sorted(p.name for p in subdir.glob("*.npy"))
    assert set(may_files).issubset(set(jun_files))
    added = sorted(set(jun_files) - set(may_files))
    assert len(added) == 1 and added[0].startswith("202206_")
    pd.testing.assert_series_equal(p_on, p_jun.iloc[: len(df_may)])

    # Mutating pre-May data changes May's key
    df_mut = df_may.copy()
    df_mut.iloc[10, df_mut.columns.get_loc("close")] *= 1.5
    ml.clear_memo()
    ml.walk_forward_proba(df_mut, "logit_l2", H=24, min_history_months=1, cache_dir=cache_dir)
    after_mut_files = sorted(p.name for p in subdir.glob("*.npy"))
    assert len([f for f in after_mut_files if f.startswith("202205_")]) == 2


def test_reproducibility_logit_and_hgb() -> None:
    df = _make_hourly_ohlcv("2022-01-01 00:00", "2022-05-31 23:00", seed=61)
    for model in ("logit_l2", "hgb"):
        ml.clear_memo()
        p1 = ml.walk_forward_proba(df, model, H=24, min_history_months=1, cache_dir=None)
        ml.clear_memo()
        p2 = ml.walk_forward_proba(df, model, H=24, min_history_months=1, cache_dir=None)
        pd.testing.assert_series_equal(p1, p2)
        assert p1.loc["2022-04-01 00:00" :].notna().all()


def test_ml_walkforward_param_validation_and_v3_grid_count() -> None:
    assert "ml_walkforward" in STRATEGIES
    empty_df = pd.DataFrame(
        {
            "open": pd.Series(dtype="float64"),
            "high": pd.Series(dtype="float64"),
            "low": pd.Series(dtype="float64"),
            "close": pd.Series(dtype="float64"),
        }
    )

    # Valid params on empty df return empty int64 Series
    out = ml_walkforward.signals(empty_df, model="logit_l2", H=24, p_in=0.55, p_out=0.50)
    assert out.empty and out.dtype == np.int64

    # Invalid params raise ValueError BEFORE empty-df fast return (R2)
    invalid_cases = [
        {"model": "rf", "H": 24, "p_in": 0.55, "p_out": 0.50},
        {"model": "logit_l2", "H": 0, "p_in": 0.55, "p_out": 0.50},
        {"model": "logit_l2", "H": -24, "p_in": 0.55, "p_out": 0.50},
        {"model": "logit_l2", "H": True, "p_in": 0.55, "p_out": 0.50},
        {"model": "logit_l2", "H": 24, "p_in": 0.45, "p_out": 0.50},
        {"model": "logit_l2", "H": 24, "p_in": 0.55, "p_out": 0.0},
        {"model": "logit_l2", "H": 24, "p_in": 1.0, "p_out": 0.50},
        {"model": "hgb", "H": 24, "p_in": 0.55, "p_out": 0.50, "min_history_months": 0},
    ]
    for kwargs in invalid_cases:
        with pytest.raises(ValueError):
            ml_walkforward.signals(empty_df, **kwargs)

    # configs/v3_ml.yaml expands to exactly N = 8 configs
    v3_cfg_path = Path(__file__).resolve().parents[1] / "configs" / "v3_ml.yaml"
    v3_cfg = cli.load_config(v3_cfg_path)
    grid = expand_grid("ml_walkforward", v3_cfg["strategies"]["ml_walkforward"])
    assert len(grid) == 8
    assert v3_cfg["split"]["train_wf_start"] == "2022-01-01"
    assert v3_cfg["validation"]["ledger_name"] == "trials_1h_v3.jsonl"
    assert v3_cfg["validation"]["selection_split"] == "train_wf"
    assert v3_cfg["validation"]["pbo_start"] == "2022-01-01"


def test_train_wf_split_boundaries_and_missing_error() -> None:
    df = _make_hourly_ohlcv("2021-12-01 00:00", "2022-03-10 23:00", seed=71)
    cfg = {
        "split": {
            "train_wf_start": "2022-01-01",
            "train_end": "2022-01-31",
            "validation_end": "2022-02-28",
        }
    }
    warmup_df, split_df = cli.split(df, cfg, "train_wf")
    assert warmup_df.index[0] == pd.Timestamp("2021-12-01 00:00", tz="UTC")
    assert warmup_df.index[-1] == pd.Timestamp("2022-01-31 23:00", tz="UTC")
    assert split_df.index[0] == pd.Timestamp("2022-01-01 00:00", tz="UTC")
    assert split_df.index[-1] == pd.Timestamp("2022-01-31 23:00", tz="UTC")

    # Missing train_wf_start raises clear ValueError
    cfg_missing = {"split": {"train_end": "2022-01-31", "validation_end": "2022-02-28"}}
    with pytest.raises(ValueError, match="train_wf_start"):
        cli.split(df, cfg_missing, "train_wf")

    # CLI parser accepts train_wf for sweep and validate
    parser = cli.build_parser()
    for subcmd in ("sweep", "validate"):
        ns = parser.parse_args([subcmd, "--strategy", "ml_walkforward", "--split", "train_wf"])
        assert ns.split == "train_wf"


def test_ledger_name_and_selection_split(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 1. trials.ledger_path honors ledger_name and preserves defaults when omitted
    assert trials.ledger_path("1d", runs_dir=tmp_path) == tmp_path / "trials.jsonl"
    assert trials.ledger_path("1h", runs_dir=tmp_path) == tmp_path / "trials_1h.jsonl"
    assert (
        trials.ledger_path("1h", runs_dir=tmp_path, ledger_name="trials_1h_v3.jsonl")
        == tmp_path / "trials_1h_v3.jsonl"
    )

    # 2. statistics_section uses validation.selection_split for DSR trial Sharpe variance (R5)
    idx = pd.date_range("2023-01-01", periods=80, freq="D", tz="UTC")
    rng = np.random.default_rng(13)
    eq_s = pd.Series(1000.0 * np.cumprod(1.0 + rng.normal(0.002, 0.01, size=len(idx))), index=idx)
    eq_b = pd.Series(1000.0 * np.cumprod(1.0 + rng.normal(0.001, 0.01, size=len(idx))), index=idx)
    base_res = {"portfolio_equity": eq_s, "portfolio_metrics": {"num_trades": 30}}
    bh_res = {"portfolio_equity": eq_b, "portfolio_metrics": {"num_trades": 0}}
    entries = [
        {"strategy": "ml_walkforward", "params": {"H": 24}, "split": "train_wf", "sharpe_daily": 0.10, "num_trades": 40},
        {"strategy": "ml_walkforward", "params": {"H": 168}, "split": "train_wf", "sharpe_daily": 0.30, "num_trades": 40},
        {"strategy": "donchian", "params": {"n_entry": 20}, "split": "train", "sharpe_daily": 0.90, "num_trades": 40},
        {"strategy": "donchian", "params": {"n_entry": 40}, "split": "train", "sharpe_daily": 0.05, "num_trades": 40},
    ]

    stats_wf = validation.statistics_section(
        base_res=base_res,
        bh_res=bh_res,
        configs_tried=2,
        ledger_entries=entries,
        cfg={"bootstrap_runs": 40, "bootstrap_mean_block": 5, "selection_split": "train_wf"},
        rng=np.random.default_rng(1),
    )
    assert stats_wf["deflated_sharpe"]["var_sr_source"] == "ledger train_wf sweeps"
    assert stats_wf["deflated_sharpe"]["var_sr"] == pytest.approx(
        float(np.var([0.10, 0.30], ddof=1)), rel=1e-12
    )

    stats_default = validation.statistics_section(
        base_res=base_res,
        bh_res=bh_res,
        configs_tried=2,
        ledger_entries=entries,
        cfg={"bootstrap_runs": 40, "bootstrap_mean_block": 5},
        rng=np.random.default_rng(1),
    )
    assert stats_default["deflated_sharpe"]["var_sr_source"] == "ledger train sweeps"
    assert stats_default["deflated_sharpe"]["var_sr"] == pytest.approx(
        float(np.var([0.90, 0.05], ddof=1)), rel=1e-12
    )

    # 3. CLI sweep on train_wf writes to configured validation.ledger_name
    data_dir = tmp_path / "data"
    runs_dir = tmp_path / "runs"
    sym = "AAAUSDT"
    df_h = _make_hourly_ohlcv("2022-01-01 00:00", "2022-05-31 23:00", seed=81)
    p = data.processed_path(sym, interval="1h", data_dir=data_dir)
    p.parent.mkdir(parents=True, exist_ok=True)
    df_h.to_parquet(p)

    orig_load = data.load
    orig_pp = data.processed_path
    monkeypatch.setattr(data, "load", lambda s, interval="1d", data_dir=data_dir: orig_load(s, interval=interval, data_dir=data_dir))
    monkeypatch.setattr(data, "processed_path", lambda s, interval="1d", data_dir=data_dir: orig_pp(s, interval=interval, data_dir=data_dir))
    monkeypatch.setattr(cli, "RUNS_DIR", runs_dir)

    cfg = {
        "market": {"symbols": [sym], "interval": "1h"},
        "costs": {"fee_per_side": 0.001, "slippage_per_side": 0.0005},
        "capital": {"initial_usdt": 1000},
        "split": {
            "train_wf_start": "2022-04-01",
            "train_end": "2022-04-30",
            "validation_end": "2022-05-31",
            "final_split": "holdout",
        },
        "strategies": {
            "ml_walkforward": {
                "model": ["logit_l2"],
                "H": [24],
                "p_in": [0.55],
                "p_out": [0.50],
                "min_history_months": [1],
            }
        },
        "validation": {
            "ledger_name": "trials_1h_v3.jsonl",
            "selection_split": "train_wf",
            "min_trades_inference": 0,
            "min_trades_select": 0,
        },
    }
    cfg_path = tmp_path / "v3_test.yaml"
    with open(cfg_path, "w", encoding="utf-8") as f:
        yaml.safe_dump(cfg, f)

    code = cli.main(["sweep", "--strategy", "ml_walkforward", "--split", "train_wf", "--config", str(cfg_path)])
    assert code == 0
    assert (runs_dir / "trials_1h_v3.jsonl").exists()
    assert not (runs_dir / "trials_1h.jsonl").exists()
    recorded = trials.load(runs_dir / "trials_1h_v3.jsonl")
    assert len(recorded) == 1
    assert recorded[0]["split"] == "train_wf"

    # Missing train_wf_start returns exit code 2 from CLI sweep
    cfg_no_wf = dict(cfg, split={"train_end": "2022-04-30", "validation_end": "2022-05-31"})
    cfg_no_wf_path = tmp_path / "v3_no_wf.yaml"
    with open(cfg_no_wf_path, "w", encoding="utf-8") as f:
        yaml.safe_dump(cfg_no_wf, f)
    assert (
        cli.main(["sweep", "--strategy", "ml_walkforward", "--split", "train_wf", "--config", str(cfg_no_wf_path)])
        == 2
    )


# ---------------------------------------------------------------------------
# Phase 2 tests (Q1-Q6, R6-R12)
# ---------------------------------------------------------------------------


def test_ml_param_neighbours_grid_adjacent_and_render_label() -> None:
    params = {"model": "logit_l2", "H": 24, "p_in": 0.55, "p_out": 0.50}

    # R11: grid=None -> no neighbours for ml_walkforward
    assert validation.param_neighbours("ml_walkforward", params, 0.2, grid=None) == []

    # v3 grid dict: same model, grid-adjacent in exactly one of H, p_in, p_out
    v3_grid = {
        "model": ["logit_l2", "hgb"],
        "H": [24, 168],
        "p_in": [0.55, 0.60],
        "p_out": [0.50],
    }
    nbrs = validation.param_neighbours("ml_walkforward", params, 0.2, grid=v3_grid)
    assert len(nbrs) == 2
    assert {"model": "logit_l2", "H": 168, "p_in": 0.55, "p_out": 0.50} in nbrs
    assert {"model": "logit_l2", "H": 24, "p_in": 0.60, "p_out": 0.50} in nbrs
    assert all(n["model"] == "logit_l2" for n in nbrs)

    # Multi-point axes: only immediate grid-adjacent values (skip non-adjacent and invalid p_out > p_in)
    grid_3 = {
        "model": ["logit_l2", "hgb"],
        "H": [12, 24, 168],
        "p_in": [0.52, 0.55, 0.60],
        "p_out": [0.45, 0.50, 0.54],
    }
    nbrs_3 = validation.param_neighbours("ml_walkforward", params, 0.2, grid=grid_3)
    expected_3 = [
        {"model": "logit_l2", "H": 12, "p_in": 0.55, "p_out": 0.50},
        {"model": "logit_l2", "H": 168, "p_in": 0.55, "p_out": 0.50},
        {"model": "logit_l2", "H": 24, "p_in": 0.52, "p_out": 0.50},
        {"model": "logit_l2", "H": 24, "p_in": 0.60, "p_out": 0.50},
        {"model": "logit_l2", "H": 24, "p_in": 0.55, "p_out": 0.45},
        {"model": "logit_l2", "H": 24, "p_in": 0.55, "p_out": 0.54},
    ]
    assert len(nbrs_3) == len(expected_3)
    for exp in expected_3:
        assert exp in nbrs_3

    # Expanded list[dict] grid yields identical neighbours
    expanded = expand_grid("ml_walkforward", grid_3)
    nbrs_list = validation.param_neighbours("ml_walkforward", params, 0.2, grid=expanded)
    assert len(nbrs_list) == len(expected_3)
    for exp in expected_3:
        assert exp in nbrs_list

    # Edge case: p_in=0.52, p_out=0.50 -> p_out=0.54 violates p_out <= p_in and must be excluded
    edge_params = {"model": "logit_l2", "H": 12, "p_in": 0.52, "p_out": 0.50}
    nbrs_edge = validation.param_neighbours("ml_walkforward", edge_params, 0.2, grid=grid_3)
    assert all(n["p_out"] <= n["p_in"] for n in nbrs_edge)
    assert {"model": "logit_l2", "H": 168, "p_in": 0.52, "p_out": 0.50} not in nbrs_edge

    # Non-ML strategies stay unchanged
    don_nbrs = validation.param_neighbours("donchian", {"n_entry": 20, "n_exit": 10}, 0.2)
    assert len(don_nbrs) > 0

    # Render label says "grid neighbours" for ML and "±20%" for non-ML (R11)
    dummy_val = {
        "strategy": "ml_walkforward",
        "symbols": ["AAAUSDT"],
        "seed": 42,
        "random_runs": 1,
        "cost_sensitivity": {},
        "break_even": {"per_coin": {"AAAUSDT": {"status": "unprofitable_at_zero_cost"}}, "portfolio": {"status": "unprofitable_at_zero_cost"}},
        "param_sensitivity": {
            "shift": 0.2,
            "mode": "grid_neighbours",
            "neighbours": [],
            "collapsed_per_coin": {"AAAUSDT": False},
            "collapsed_portfolio": False,
        },
        "random_baseline": {
            "AAAUSDT": {
                "n_runs": 1,
                "n_valid_sharpe": 0,
                "strategy_return": 0.0,
                "strategy_sharpe": None,
                "median_return": 0.0,
                "median_sharpe": None,
                "return_percentile": None,
                "sharpe_percentile": None,
            }
        },
        "yearly": {"per_coin": {"AAAUSDT": []}, "portfolio": []},
        "circuit_breaker": {"per_coin": {"AAAUSDT": []}, "portfolio": []},
        "criteria": {
            "per_coin": {
                "AAAUSDT": {
                    "checks": {f"c{i}": False for i in (1, 2, 3, 5, 6, 7)},
                    "num_trades": 0,
                    "low_sample_warning": True,
                    "status": "fail",
                    "passed": False,
                }
            },
            "portfolio": {
                "checks": {"c1": False, "c2": False, "c3": False, "c4": False},
                "num_trades": 0,
                "passed": False,
            },
            "coins_passing": 0,
            "total_coins": 1,
            "min_coins_pass": 1,
            "min_round_trips": 30,
            "worth_further_study": False,
            "verdict": "insufficient sample",
            "verdict_note": "note",
        },
    }
    md_ml = "\n".join(validation.render_validation_sections(dummy_val))
    assert "grid neighbours" in md_ml
    assert "±20%" not in md_ml

    dummy_non_ml = dict(dummy_val, strategy="donchian", param_sensitivity={
        "shift": 0.2,
        "neighbours": [],
        "collapsed_per_coin": {"AAAUSDT": False},
        "collapsed_portfolio": False,
    })
    md_non_ml = "\n".join(validation.render_validation_sections(dummy_non_ml))
    assert "±20%" in md_non_ml


def test_baseline_comparison_and_project_dsr() -> None:
    idx = pd.date_range("2023-01-01", periods=90, freq="D", tz="UTC")
    rng = np.random.default_rng(7)
    eq_strat_1x = pd.Series(1000.0 * np.cumprod(1.0 + rng.normal(0.003, 0.01, size=len(idx))), index=idx)
    eq_base_1x = pd.Series(1000.0 * np.cumprod(1.0 + rng.normal(0.001, 0.01, size=len(idx))), index=idx)
    eq_bh = pd.Series(1000.0 * np.cumprod(1.0 + rng.normal(0.001, 0.02, size=len(idx))), index=idx)

    strat_1x = {"portfolio_equity": eq_strat_1x, "portfolio_metrics": {"sharpe": 1.2, "num_trades": 40}}
    strat_2x = {"portfolio_equity": eq_strat_1x, "portfolio_metrics": {"sharpe": 0.9, "num_trades": 40}}
    base_1x = {"portfolio_equity": eq_base_1x, "portfolio_metrics": {"sharpe": 1.0, "num_trades": 40}}
    base_2x = {"portfolio_equity": eq_base_1x, "portfolio_metrics": {"sharpe": 0.8, "num_trades": 40}}
    bh_res = {"portfolio_equity": eq_bh, "portfolio_metrics": {"sharpe": 0.5, "num_trades": 0}}

    # Q2 + R12: m2 passes when both 1x and 2x Sharpes >= baseline
    bc_pass = validation.baseline_comparison(
        strat_res_1x=strat_1x,
        strat_res_2x=strat_2x,
        baseline_res_1x=base_1x,
        baseline_res_2x=base_2x,
        baseline_strategy="donchian",
        baseline_params={"n_entry": 720, "n_exit": 336, "band": 0.0},
        n_boot=50,
        mean_block=5,
        rng=np.random.default_rng(44),
    )
    assert bc_pass["m2"] is True
    assert bc_pass["pass_1x"] is True
    assert bc_pass["pass_2x"] is True
    assert bc_pass["strategy_sharpe_1x"] == 1.2
    assert bc_pass["baseline_sharpe_2x"] == 0.8
    assert bc_pass["sharpe_diff_ci"]["ci_low"] is not None
    assert bc_pass["sharpe_diff_ci"]["ci_high"] is not None

    # Fails if either Sharpe is lower or None (R12)
    bc_fail_2x = validation.baseline_comparison(
        strat_res_1x=strat_1x,
        strat_res_2x={"portfolio_equity": eq_strat_1x, "portfolio_metrics": {"sharpe": 0.7}},
        baseline_res_1x=base_1x,
        baseline_res_2x=base_2x,
        baseline_strategy="donchian",
        baseline_params={},
        n_boot=20,
        mean_block=5,
        rng=np.random.default_rng(44),
    )
    assert bc_fail_2x["pass_1x"] is True
    assert bc_fail_2x["pass_2x"] is False
    assert bc_fail_2x["m2"] is False

    bc_fail_none = validation.baseline_comparison(
        strat_res_1x=strat_1x,
        strat_res_2x={"portfolio_equity": eq_strat_1x, "portfolio_metrics": {"sharpe": None}},
        baseline_res_1x=base_1x,
        baseline_res_2x=base_2x,
        baseline_strategy="donchian",
        baseline_params={},
        n_boot=20,
        mean_block=5,
        rng=np.random.default_rng(44),
    )
    assert bc_fail_none["m2"] is False

    # Q3 + R5: Project DSR deduplicates buy_hold and pools selection-split variance across ledgers
    curr_ledger = [
        {"strategy": "ml_walkforward", "params": {"H": 24}, "split": "train_wf", "sharpe_daily": 0.10, "num_trades": 40},
        {"strategy": "ml_walkforward", "params": {"H": 168}, "split": "train_wf", "sharpe_daily": 0.20, "num_trades": 40},
        {"strategy": "buy_hold", "params": {}, "split": "validation", "sharpe_daily": 0.05, "num_trades": 0},
    ]
    v2_ledger = [
        {"strategy": "donchian", "params": {"n_entry": 720}, "split": "train", "sharpe_daily": 0.40, "num_trades": 50},
        {"strategy": "sma_cross", "params": {"fast": 24}, "split": "train", "sharpe_daily": -0.05, "num_trades": 10},
        {"strategy": "buy_hold", "params": {}, "split": "validation", "sharpe_daily": 0.05, "num_trades": 0},
    ]
    stats_full = validation.statistics_section(
        base_res=strat_1x,
        bh_res=bh_res,
        configs_tried=3,
        ledger_entries=curr_ledger,
        cfg={"seed": 42, "bootstrap_runs": 40, "bootstrap_mean_block": 5, "selection_split": "train_wf", "min_trades_inference": 20},
        rng=np.random.default_rng(42),
        base_res_2x=strat_2x,
        baseline_res_1x=base_1x,
        baseline_res_2x=base_2x,
        baseline_strategy="donchian",
        baseline_params={"n_entry": 720},
        baseline_rng=np.random.default_rng(44),
        project_ledger_lists=[v2_ledger],
        project_ledger_names=["trials_1h.jsonl"],
    )
    assert "baseline_comparison" in stats_full
    assert stats_full["baseline_comparison"]["m2"] is True
    assert "deflated_sharpe_project" in stats_full
    dsr_proj = stats_full["deflated_sharpe_project"]
    # Unique configs: ml(24), ml(168), buy_hold (deduped!), donchian(720), sma_cross(24) => 5
    assert dsr_proj["n_trials"] == 5
    # Pooled selection-split entries meeting min_trades_inference=20: 0.10, 0.20, 0.40 (sma_cross has 10 < 20)
    assert dsr_proj["var_sr_source"] == "pooled project ledgers"
    assert dsr_proj["var_sr"] == pytest.approx(float(np.var([0.10, 0.20, 0.40], ddof=1)), rel=1e-12)
    assert dsr_proj["ledger_count"] == 3

    # Without baseline/project_ledgers, keys are absent (v1/v2 untouched)
    stats_plain = validation.statistics_section(
        base_res=strat_1x,
        bh_res=bh_res,
        configs_tried=3,
        ledger_entries=curr_ledger,
        cfg={"seed": 42, "bootstrap_runs": 40, "bootstrap_mean_block": 5, "selection_split": "train_wf", "min_trades_inference": 20},
        rng=np.random.default_rng(42),
    )
    assert "baseline_comparison" not in stats_plain
    assert "deflated_sharpe_project" not in stats_plain
    assert stats_plain["bootstrap"] == stats_full["bootstrap"]
    assert stats_plain["deflated_sharpe"] == stats_full["deflated_sharpe"]


def test_ml_classification_diagnostics_no_peeking_past_split_end() -> None:
    df_full = _make_hourly_ohlcv("2022-01-01 00:00", "2022-06-15 23:00", seed=91)
    H = 24
    warmup_df = df_full.loc[: "2022-05-31 23:00"]
    split_df = df_full.loc["2022-04-01 00:00" : "2022-05-31 23:00"]

    proba = ml.walk_forward_proba(warmup_df, "logit_l2", H=H, min_history_months=1, cache_dir=None)
    diag = ml.classification_diagnostics(
        symbol_probas={"AAAUSDT": proba},
        symbol_split_dfs={"AAAUSDT": split_df},
        H=H,
    )
    assert diag["diagnostic_only"] is True
    pc = diag["per_coin"]["AAAUSDT"]
    # Every bar in split_df has valid proba, so valid count is len(split_df) - (1 + H)
    assert pc["n_obs"] == len(split_df) - (1 + H)
    assert 0.0 <= pc["roc_auc"] <= 1.0
    assert pc["log_loss"] > 0.0
    assert 0.0 <= pc["accuracy"] <= 1.0
    assert diag["pooled"]["n_obs"] == pc["n_obs"]
    assert diag["pooled"]["roc_auc"] == pytest.approx(pc["roc_auc"])


def test_ml_criteria_block_logic_and_m5() -> None:
    base_crit_pass = {"worth_further_study": True, "verdict": "worth further study"}
    sym_m = {
        "AAAUSDT": {"trades_per_year": 25.0, "exposure": 0.45},
        "BBBUSDT": {"trades_per_year": 55.0, "exposure": 0.35},
    }
    port_m = {"exposure": 0.40}
    bh_sym_m = {"AAAUSDT": {"exposure": 1.0}, "BBBUSDT": {"exposure": 1.0}}
    bh_port_m = {"exposure": 1.0}
    stats_m2_pass = {"baseline_comparison": {"m2": True}}

    # Controls not run -> m3 == "not run", cannot be "worth further study (ML)"
    mc_no_ctrl = validation.ml_criteria(
        criteria_result=base_crit_pass,
        symbol_metrics=sym_m,
        portfolio_metrics=port_m,
        bh_symbol_metrics=bh_sym_m,
        bh_portfolio_metrics=bh_port_m,
        statistics=stats_m2_pass,
        controls=None,
        max_trades_per_coin_year=60.0,
    )
    assert mc_no_ctrl["checks"] == {"m1": True, "m2": True, "m3": "not run", "m5": True}
    assert mc_no_ctrl["passed"] is False
    assert mc_no_ctrl["verdict"] != "worth further study (ML)"
    assert mc_no_ctrl["exposure"]["portfolio"] == {"strategy": 0.40, "buy_hold": 1.0}

    # All pass -> "worth further study (ML)"
    ctrl_pass = {
        "timestamp_utc": "2026-12-07T00:00:00+00:00",
        "shuffle": {"real_sharpe": 1.5, "p95_sharpe": 0.8, "n_runs": 10, "n_zero_trade": 0, "m3": True},
        "random_walk": {"mean_sharpe": 0.01, "std_sharpe": 0.2, "n_runs": 10, "suspicious": False},
    }
    mc_pass = validation.ml_criteria(
        criteria_result=base_crit_pass,
        symbol_metrics=sym_m,
        portfolio_metrics=port_m,
        bh_symbol_metrics=bh_sym_m,
        bh_portfolio_metrics=bh_port_m,
        statistics=stats_m2_pass,
        controls=ctrl_pass,
        max_trades_per_coin_year=60.0,
    )
    assert mc_pass["checks"] == {"m1": True, "m2": True, "m3": True, "m5": True}
    assert mc_pass["passed"] is True
    assert mc_pass["verdict"] == "worth further study (ML)"

    # One coin exceeds max_trades_per_coin_year -> m5 fails
    sym_m_high = {
        "AAAUSDT": {"trades_per_year": 25.0, "exposure": 0.45},
        "BBBUSDT": {"trades_per_year": 65.0, "exposure": 0.35},
    }
    mc_m5_fail = validation.ml_criteria(
        criteria_result=base_crit_pass,
        symbol_metrics=sym_m_high,
        portfolio_metrics=port_m,
        bh_symbol_metrics=bh_sym_m,
        bh_portfolio_metrics=bh_port_m,
        statistics=stats_m2_pass,
        controls=ctrl_pass,
        max_trades_per_coin_year=60.0,
    )
    assert mc_m5_fail["checks"]["m5"] is False
    assert mc_m5_fail["m5_per_coin"]["AAAUSDT"]["passed"] is True
    assert mc_m5_fail["m5_per_coin"]["BBBUSDT"]["passed"] is False
    assert mc_m5_fail["passed"] is False
    assert mc_m5_fail["verdict"] == "does not pass (ML)"


def test_shuffle_blocks_and_random_walk_generator() -> None:
    y = np.array([1, 1, 1, 0, 0, 0, 1, 0, 1, 0, 0, 1, 1, 0], dtype=np.int64)
    s1 = ml.shuffle_labels_in_blocks(y, block_len=3, rng=np.random.default_rng(123))
    s2 = ml.shuffle_labels_in_blocks(y, block_len=3, rng=np.random.default_rng(123))
    assert np.array_equal(s1, s2)
    assert len(s1) == len(y)
    # Exact multiset preservation
    assert sorted(s1.tolist()) == sorted(y.tolist())
    assert int(np.sum(s1)) == int(np.sum(y))

    # Martingale GBM OHLCV validity (R9)
    idx = pd.date_range("2022-01-01 00:00", periods=200, freq="h", tz="UTC", name="open_time")
    rw = ml.generate_random_walk_ohlcv(idx, sigma=0.007, rng=np.random.default_rng(99))
    assert list(rw.columns) == ["open", "high", "low", "close", "volume", "filled"]
    assert np.allclose(rw["open"].to_numpy()[1:], rw["close"].to_numpy()[:-1])
    assert (rw["high"] >= np.maximum(rw["open"], rw["close"])).all()
    assert (rw["low"] <= np.minimum(rw["open"], rw["close"])).all()
    assert (rw["low"] > 0.0).all()
    assert (rw["volume"] > 0.0).all()
    assert (~rw["filled"]).all()


def test_ml_controls_and_validate_end_to_end_tiny(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    data_dir = tmp_path / "data"
    runs_dir = tmp_path / "runs"
    symbols = ["AAAUSDT", "BBBUSDT"]
    for i, sym in enumerate(symbols):
        df = _make_hourly_ohlcv("2022-01-01 00:00", "2022-07-31 23:00", seed=120 + i)
        p = data.processed_path(sym, interval="1h", data_dir=data_dir)
        p.parent.mkdir(parents=True, exist_ok=True)
        df.to_parquet(p)

    orig_load = data.load
    orig_pp = data.processed_path
    monkeypatch.setattr(
        data,
        "load",
        lambda s, interval="1d", data_dir=data_dir: orig_load(s, interval=interval, data_dir=data_dir),
    )
    monkeypatch.setattr(
        data,
        "processed_path",
        lambda s, interval="1d", data_dir=data_dir: orig_pp(s, interval=interval, data_dir=data_dir),
    )
    monkeypatch.setattr(cli, "RUNS_DIR", runs_dir)

    # Pre-seed an external v2 project ledger in tmp runs_dir
    ext_ledger = runs_dir / "trials_1h.jsonl"
    trials.record("donchian", {"n_entry": 48, "n_exit": 24, "band": 0.0}, "train", 0.25, num_trades=30, interval="1h", path=ext_ledger)
    trials.record("buy_hold", {}, "validation", 0.10, num_trades=0, interval="1h", path=ext_ledger)

    cfg = {
        "market": {"symbols": symbols, "interval": "1h"},
        "costs": {"fee_per_side": 0.001, "slippage_per_side": 0.0005},
        "capital": {"initial_usdt": 1000},
        "split": {
            "train_wf_start": "2022-04-01",
            "train_end": "2022-04-30",
            "validation_end": "2022-06-30",
            "holdout_end": "2022-07-31",
            "final_split": "holdout",
        },
        "strategies": {
            "ml_walkforward": {
                "model": ["logit_l2"],
                "H": [24],
                "p_in": [0.55, 0.60],
                "p_out": [0.50],
                "min_history_months": [1],
            }
        },
        "baseline": {
            "strategy": "donchian",
            "params": {"n_entry": 48, "n_exit": 24, "band": 0.0},
        },
        "validation": {
            "seed": 42,
            "random_runs": 5,
            "cost_multipliers": [0, 1, 2],
            "param_shift": 0.2,
            "circuit_breaker_thresholds": [0.20],
            "min_round_trips": 5,
            "min_coins_pass": 1,
            "min_trades_inference": 0,
            "min_trades_select": 0,
            "bootstrap_runs": 20,
            "bootstrap_mean_block": 5,
            "pbo_blocks": 4,
            "pbo_start": "2022-04-01",
            "dsr_threshold": 0.95,
            "ledger_name": "trials_1h_v3.jsonl",
            "project_ledgers": ["trials_1h.jsonl"],
            "selection_split": "train_wf",
            "shuffle_runs": {"logit_l2": 3, "hgb": 2},
            "random_walk_runs": 3,
            "max_trades_per_coin_year": 60,
        },
    }
    cfg_path = tmp_path / "v3_e2e.yaml"
    with open(cfg_path, "w", encoding="utf-8") as f:
        yaml.safe_dump(cfg, f)

    params_json = json.dumps(
        {"model": "logit_l2", "H": 24, "p_in": 0.55, "p_out": 0.50, "min_history_months": 1}
    )

    # 1. Validate BEFORE ml-controls -> m3 is "not run"
    rc_val1 = cli.main(
        [
            "validate",
            "--strategy",
            "ml_walkforward",
            "--params",
            params_json,
            "--split",
            "validation",
            "--config",
            str(cfg_path),
        ]
    )
    assert rc_val1 == 0
    val_dirs_1 = sorted(runs_dir.glob("*_ml_walkforward_validation_1h*"))
    assert len(val_dirs_1) == 1
    with open(val_dirs_1[0] / "validation.json", "r", encoding="utf-8") as f:
        v1 = json.load(f)
    assert v1["ml_criteria"]["checks"]["m3"] == "not run"
    assert v1["param_sensitivity"]["mode"] == "grid_neighbours"
    assert len(v1["param_sensitivity"]["neighbours"]) == 1
    assert "baseline_comparison" in v1["statistics"]
    assert "deflated_sharpe_project" in v1["statistics"]
    assert "ml_diagnostics" in v1
    assert v1["ml_diagnostics"]["pooled"]["n_obs"] > 0
    # Baseline runs must NOT be recorded in the ledger (R5)
    v3_ledger_entries = trials.load(runs_dir / "trials_1h_v3.jsonl")
    assert all(e["strategy"] != "donchian" for e in v3_ledger_entries)

    # 2. Run ml-controls twice and verify reproducibility + controls.json discovery
    rc_ctrl1 = cli.main(
        [
            "ml-controls",
            "--params",
            params_json,
            "--split",
            "validation",
            "--config",
            str(cfg_path),
        ]
    )
    assert rc_ctrl1 == 0
    rc_ctrl2 = cli.main(
        [
            "ml-controls",
            "--params",
            params_json,
            "--split",
            "validation",
            "--config",
            str(cfg_path),
        ]
    )
    assert rc_ctrl2 == 0
    ctrl_files = sorted(runs_dir.glob("*_ml_controls_1h*/controls.json"))
    assert len(ctrl_files) == 2
    with open(ctrl_files[0], "r", encoding="utf-8") as f:
        c1 = json.load(f)
    with open(ctrl_files[1], "r", encoding="utf-8") as f:
        c2 = json.load(f)
    assert c1["shuffle"]["sharpes"] == c2["shuffle"]["sharpes"]
    assert c1["random_walk"]["sharpes"] == c2["random_walk"]["sharpes"]
    assert c1["shuffle"]["n_runs"] == 3
    assert c1["random_walk"]["n_runs"] == 3
    assert isinstance(c1["shuffle"]["m3"], bool)
    assert isinstance(c1["random_walk"]["suspicious"], bool)

    # 3. Validate AFTER ml-controls -> picks up newest controls.json and sets bool m3
    rc_val2 = cli.main(
        [
            "validate",
            "--strategy",
            "ml_walkforward",
            "--params",
            params_json,
            "--split",
            "validation",
            "--config",
            str(cfg_path),
        ]
    )
    assert rc_val2 == 0
    val_dirs_2 = sorted(runs_dir.glob("*_ml_walkforward_validation_1h*"))
    assert len(val_dirs_2) == 2
    with open(val_dirs_2[-1] / "validation.json", "r", encoding="utf-8") as f:
        v2 = json.load(f)
    assert isinstance(v2["ml_criteria"]["checks"]["m3"], bool)
    assert v2["ml_criteria"]["controls_path"] is not None
    report_text = (val_dirs_2[-1] / "report.md").read_text(encoding="utf-8")
    assert "ML Criteria (SPEC 17.6)" in report_text
    assert "ML Classification Diagnostics" in report_text
    assert "Baseline Comparison (m2)" in report_text
    assert "Project-Wide Deflated Sharpe Ratio" in report_text
    assert "Exposure vs Buy & Hold" in report_text
    assert "grid neighbours" in report_text

    # 4. Holdout split: R7 -> NO ml_criteria block on holdout, only 8.1.2 holdout gate
    rc_ho = cli.main(
        [
            "validate",
            "--strategy",
            "ml_walkforward",
            "--params",
            params_json,
            "--split",
            "holdout",
            "--config",
            str(cfg_path),
            "--i-know-test-runs-once",
            "--allow-dirty",
        ]
    )
    assert rc_ho == 0
    ho_dirs = sorted(runs_dir.glob("*_ml_walkforward_holdout_1h*"))
    assert len(ho_dirs) == 1
    with open(ho_dirs[0] / "validation.json", "r", encoding="utf-8") as f:
        v_ho = json.load(f)
    assert "ml_criteria" not in v_ho
    assert "holdout_gate" in v_ho["criteria"]
    assert "ml_diagnostics" in v_ho


# --- post-v3 fixes (v3 feedback 3.1 and 3.4) ---


def test_ml_code_fingerprint_stable_and_sensitive(monkeypatch: pytest.MonkeyPatch) -> None:
    fp = ml.ml_code_fingerprint()
    assert fp == ml.ml_code_fingerprint()
    assert len(fp) == 12
    monkeypatch.setattr(ml, "MIN_TRAIN_ROWS", ml.MIN_TRAIN_ROWS + 1)
    fp_rows = ml.ml_code_fingerprint()
    assert fp_rows != fp
    monkeypatch.setattr(ml, "FEATURE_COLUMNS", ml.FEATURE_COLUMNS + ("fake_col",))
    assert ml.ml_code_fingerprint() not in (fp, fp_rows)


def test_hash_sources_sensitive_to_content() -> None:
    a = ml._hash_sources(["def f():\n    return 1\n", "x"])
    assert a == ml._hash_sources(["def f():\n    return 1\n", "x"])
    assert a != ml._hash_sources(["def f():\n    return 2\n", "x"])
    assert ml._hash_sources(["ab", "c"]) != ml._hash_sources(["a", "bc"])


def test_cache_dir_includes_fingerprint_and_changes_with_code(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    df = _make_hourly_ohlcv(seed=11)
    cache_dir = tmp_path / "ml_cache"
    p1 = ml.walk_forward_proba(df, model="logit_l2", H=6, min_history_months=1, cache_dir=cache_dir)
    fp1 = ml.ml_code_fingerprint()
    dirs1 = sorted(d.name for d in cache_dir.iterdir())
    assert dirs1 == [f"logit_l2_H6_m1_{fp1}"]
    files1 = sorted((cache_dir / dirs1[0]).glob("*.npy"))
    assert files1
    mtimes = {f: f.stat().st_mtime_ns for f in files1}

    ml.clear_memo()
    monkeypatch.setattr(ml, "MIN_TRAIN_ROWS", ml.MIN_TRAIN_ROWS + 1)
    fp2 = ml.ml_code_fingerprint()
    p2 = ml.walk_forward_proba(df, model="logit_l2", H=6, min_history_months=1, cache_dir=cache_dir)
    dirs2 = sorted(d.name for d in cache_dir.iterdir())
    assert dirs2 == sorted([f"logit_l2_H6_m1_{fp1}", f"logit_l2_H6_m1_{fp2}"])
    assert sorted((cache_dir / f"logit_l2_H6_m1_{fp2}").glob("*.npy"))
    # Old cache kept, untouched
    assert {f: f.stat().st_mtime_ns for f in files1} == mtimes
    pd.testing.assert_series_equal(p1, p2)


@pytest.mark.parametrize(
    ("sharpes", "expected"),
    [
        ([0.9], None),
        ([0.9, 1.1], None),
        ([0.9, 1.0, 1.1], True),
        ([-0.3, 0.2, -0.1], False),
        ([0.1, -0.2, 0.3, -0.4, 0.0, 0.2, -0.1, 0.1, -0.3, 0.2], False),
        ([1.0, 1.1, 0.9, 1.2, 1.0, 0.95, 1.05, 1.1, 0.9, 1.0], True),
    ],
)
def test_random_walk_suspicious_needs_three_runs(sharpes: list[float], expected) -> None:
    arr = np.asarray(sharpes, dtype=np.float64)
    std = float(np.std(arr, ddof=1)) if len(arr) >= 2 else 0.0
    flag = cli.random_walk_suspicious(float(np.mean(arr)), std, len(arr))
    assert flag is expected
    assert validation.format_suspicious(flag) == {None: "n/a (n<3)", True: "YES", False: "NO"}[expected]
