"""Offline synthetic tests for Phase 1 ML walk-forward (SPEC section 17, P1-P5, R1-R5, R13)."""

from __future__ import annotations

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

    subdir = cache_dir / "logit_l2_H24_m1"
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
