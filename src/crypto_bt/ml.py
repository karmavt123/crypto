"""Walk-forward ML features, labels, monthly retraining, disk cache, and hysteresis signals."""

from __future__ import annotations

import hashlib
import math
import os
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

VALID_MODELS: tuple[str, ...] = ("logit_l2", "hgb")
MIN_TRAIN_ROWS: int = 200
DEFAULT_CACHE_DIR: Path = Path("runs") / "ml_cache"
CACHE_ENV_VAR: str = "CRYPTO_BT_ML_CACHE"

FEATURE_COLUMNS: tuple[str, ...] = (
    "log_ret_1",
    "log_ret_6",
    "log_ret_24",
    "log_ret_72",
    "log_ret_168",
    "log_ret_720",
    "vol_24",
    "vol_168",
    "vol_ratio_24_168",
    "donchian_pos_168",
    "donchian_pos_720",
    "close_sma_168",
    "close_sma_1200",
    "vol_zscore_24_720",
)

# In-process memo keyed by (cache_dir, model, H, min_history_months, tz, full_df_hash) -> proba Series
_PROBA_MEMO: dict[tuple[str | None, str, int, int, str, str], pd.Series] = {}


def clear_memo() -> None:
    """Clear the in-process walk-forward probability memo."""
    _PROBA_MEMO.clear()


def default_cache_dir() -> Path | None:
    """Return disk cache directory, honoring CRYPTO_BT_ML_CACHE ('' or 'off' disables)."""
    raw = os.environ.get(CACHE_ENV_VAR)
    if raw is None:
        return DEFAULT_CACHE_DIR
    cleaned = raw.strip()
    if cleaned == "" or cleaned.lower() == "off":
        return None
    return Path(cleaned)


def _filled_bool_array(df: pd.DataFrame) -> np.ndarray:
    """Return boolean array for df['filled'], treating missing column or NA as False."""
    if "filled" not in df.columns:
        return np.zeros(len(df), dtype=np.bool_)
    col = df["filled"]
    if pd.api.types.is_bool_dtype(col):
        return col.to_numpy(dtype=np.bool_, na_value=False)
    return np.asarray([bool(x) if pd.notna(x) else False for x in col], dtype=np.bool_)


def features(df: pd.DataFrame) -> pd.DataFrame:
    """Compute 14 strictly causal OHLCV features (no time-of-day or weekday).

    Price windows use full ``min_periods``; volume windows use ``min_periods = 80%``
    and mask rows where ``filled == True`` to NaN before rolling. Any ``+/-inf``
    values from zero denominators are replaced by NaN.
    """
    if df.empty:
        return pd.DataFrame(
            {col: pd.Series(dtype="float64", index=df.index) for col in FEATURE_COLUMNS},
            index=df.index,
        )

    close = df["close"].astype("float64")
    high = df["high"].astype("float64")
    low = df["low"].astype("float64")

    vol = df["volume"].astype("float64").copy()
    filled_mask = _filled_bool_array(df)
    if np.any(filled_mask):
        vol = vol.mask(pd.Series(filled_mask, index=df.index), np.nan)

    cols: dict[str, pd.Series] = {}

    # 1. Log-returns over 1, 6, 24, 72, 168, 720 bars (full min_periods)
    with np.errstate(divide="ignore", invalid="ignore"):
        for k in (1, 6, 24, 72, 168, 720):
            ratio = close / close.shift(k)
            cols[f"log_ret_{k}"] = np.log(ratio.where(ratio > 0.0))

    # 2. Realised volatility (std of 1-bar log-returns) over 24 and 168 bars + ratio
    lr1 = cols["log_ret_1"]
    vol_24 = lr1.rolling(window=24, min_periods=24).std()
    vol_168 = lr1.rolling(window=168, min_periods=168).std()
    with np.errstate(divide="ignore", invalid="ignore"):
        vol_ratio = vol_24 / vol_168
    cols["vol_24"] = vol_24
    cols["vol_168"] = vol_168
    cols["vol_ratio_24_168"] = vol_ratio

    # 3. Donchian position (close - low_N) / (high_N - low_N), including bar t
    for n in (168, 720):
        high_n = high.rolling(window=n, min_periods=n).max()
        low_n = low.rolling(window=n, min_periods=n).min()
        with np.errstate(divide="ignore", invalid="ignore"):
            cols[f"donchian_pos_{n}"] = (close - low_n) / (high_n - low_n)

    # 4. Close / SMA_N - 1
    for n in (168, 1200):
        sma_n = close.rolling(window=n, min_periods=n).mean()
        with np.errstate(divide="ignore", invalid="ignore"):
            cols[f"close_sma_{n}"] = close / sma_n - 1.0

    # 5. Volume z-score: (mean last 24 bars - mean prior 720 bars) / std prior 720 bars
    min_24 = int(math.ceil(0.8 * 24))
    min_720 = int(math.ceil(0.8 * 720))
    vol_mean_24 = vol.rolling(window=24, min_periods=min_24).mean()
    vol_prior = vol.shift(24)
    vol_mean_720 = vol_prior.rolling(window=720, min_periods=min_720).mean()
    vol_std_720 = vol_prior.rolling(window=720, min_periods=min_720).std()
    with np.errstate(divide="ignore", invalid="ignore"):
        cols["vol_zscore_24_720"] = (vol_mean_24 - vol_mean_720) / vol_std_720

    out = pd.DataFrame(cols, index=df.index, dtype="float64")
    out = out.replace([np.inf, -np.inf], np.nan)
    return out


def labels(df: pd.DataFrame, H: int) -> pd.Series:
    """Binary label: 1.0 if open[t+1+H]/open[t+1] - 1 > 0 else 0.0; NaN if out-of-range or open NaN."""
    if isinstance(H, bool) or not isinstance(H, (int, np.integer)) or int(H) <= 0:
        raise ValueError(f"H must be a positive integer, got {H!r}")
    h_int = int(H)
    if df.empty:
        return pd.Series(dtype="float64", index=df.index, name=f"label_H{h_int}")

    o = df["open"].to_numpy(dtype=np.float64)
    n = len(o)
    out = np.full(n, np.nan, dtype=np.float64)
    if n > 1 + h_int:
        o_entry = o[1 : n - h_int]
        o_exit = o[1 + h_int : n]
        valid = np.isfinite(o_entry) & np.isfinite(o_exit) & (o_entry > 0.0)
        with np.errstate(divide="ignore", invalid="ignore"):
            ret = np.where(valid, o_exit / o_entry - 1.0, np.nan)
        out[: n - 1 - h_int] = np.where(valid, np.where(ret > 0.0, 1.0, 0.0), np.nan)
    return pd.Series(out, index=df.index, dtype="float64", name=f"label_H{h_int}")


def retrain_times(
    index: pd.Index,
    min_history_months: int = 12,
) -> list[pd.Timestamp]:
    """First day of each calendar month (00:00 UTC) >= index[0] + min_history_months up to index[-1].

    Schedule is calendar-based and anchored solely on ``index[0]``, never on ``index[-1]``.
    """
    if (
        isinstance(min_history_months, bool)
        or not isinstance(min_history_months, (int, np.integer))
        or int(min_history_months) <= 0
    ):
        raise ValueError(
            f"min_history_months must be a positive integer, got {min_history_months!r}"
        )
    if len(index) == 0:
        return []
    if not isinstance(index, pd.DatetimeIndex):
        raise TypeError(f"index must be a DatetimeIndex, got {type(index).__name__}")

    first_ts = pd.Timestamp(index[0])
    last_ts = pd.Timestamp(index[-1])
    if index.tz is not None:
        first_utc = first_ts.tz_convert("UTC")
        last_utc = last_ts.tz_convert("UTC")
    else:
        first_utc = first_ts
        last_utc = last_ts

    cutoff = first_utc + pd.DateOffset(months=int(min_history_months))
    cur = pd.Timestamp(year=cutoff.year, month=cutoff.month, day=1, tz=first_utc.tz)
    if cur < cutoff:
        cur = cur + pd.DateOffset(months=1)

    times: list[pd.Timestamp] = []
    while cur <= last_utc:
        ts = cur.tz_convert(index.tz) if index.tz is not None else cur
        times.append(ts)
        cur = cur + pd.DateOffset(months=1)
    return times


def month_chained_hashes(df: pd.DataFrame) -> tuple[dict[tuple[int, int], str], str]:
    """Compute calendar-month chained SHA-256 hashes over timestamps, OHLCV, and filled."""
    if df.empty:
        return {}, hashlib.sha256(b"").hexdigest()

    idx = df.index
    if not isinstance(idx, pd.DatetimeIndex):
        raise TypeError(f"df.index must be a DatetimeIndex, got {type(idx).__name__}")
    idx_utc = idx.tz_convert("UTC") if idx.tz is not None else idx

    ts_i8 = np.ascontiguousarray(idx_utc.asi8, dtype=np.int64)
    ohlcv = np.ascontiguousarray(
        df[["open", "high", "low", "close", "volume"]].to_numpy(dtype=np.float64),
        dtype=np.float64,
    )
    filled = np.ascontiguousarray(_filled_bool_array(df), dtype=np.bool_)

    years = idx_utc.year.to_numpy(dtype=np.int64)
    months = idx_utc.month.to_numpy(dtype=np.int64)
    ym = years * 100 + months
    change_idx = np.flatnonzero(ym[1:] != ym[:-1]) + 1
    starts = np.concatenate(([0], change_idx))
    ends = np.concatenate((change_idx, [len(df)]))

    prev_digest = b""
    hashes: dict[tuple[int, int], str] = {}
    for s, e in zip(starts, ends):
        yr = int(years[s])
        mo = int(months[s])
        h = hashlib.sha256()
        h.update(prev_digest)
        h.update(f"{yr:04d}-{mo:02d}:{int(e - s)}:".encode("ascii"))
        h.update(ts_i8[s:e].tobytes())
        h.update(ohlcv[s:e].tobytes())
        h.update(filled[s:e].tobytes())
        prev_digest = h.digest()
        hashes[(yr, mo)] = prev_digest.hex()

    return hashes, prev_digest.hex()


def training_mask(
    index: pd.DatetimeIndex,
    X: np.ndarray,
    y: np.ndarray,
    H: int,
    retrain_time: pd.Timestamp,
) -> np.ndarray:
    """Boolean mask of purged, finite training rows at retrain time T.

    Row i is included iff label bar ``i + 1 + H`` exists with timestamp ``<= T``
    (open[T] is known at T), all features ``X[i]`` are finite, and ``y[i]`` is finite.
    """
    n = len(index)
    mask = np.zeros(n, dtype=np.bool_)
    h_int = int(H)
    if n <= 1 + h_int:
        return mask

    if index.tz is not None:
        idx_utc = index.tz_convert("UTC")
        t_utc = (
            retrain_time.tz_localize("UTC")
            if retrain_time.tzinfo is None
            else retrain_time.tz_convert("UTC")
        )
    else:
        idx_utc = index
        t_utc = (
            retrain_time.tz_localize(None)
            if retrain_time.tzinfo is not None
            else retrain_time
        )

    label_times = idx_utc[1 + h_int :]
    n_cand = len(label_times)
    purged = label_times <= t_utc
    finite_x = np.all(np.isfinite(X[:n_cand]), axis=1)
    finite_y = np.isfinite(y[:n_cand])
    mask[:n_cand] = purged & finite_x & finite_y
    return mask


def build_model(model: str) -> Any:
    """Construct an unfitted sklearn classifier lazily so package imports work without sklearn."""
    if model == "logit_l2":
        from sklearn.linear_model import LogisticRegression
        from sklearn.pipeline import Pipeline
        from sklearn.preprocessing import StandardScaler

        return Pipeline(
            [
                ("scaler", StandardScaler()),
                ("clf", LogisticRegression(C=1.0, max_iter=1000)),
            ]
        )
    if model == "hgb":
        from sklearn.ensemble import HistGradientBoostingClassifier

        return HistGradientBoostingClassifier(
            max_depth=3,
            learning_rate=0.05,
            max_iter=100,
            l2_regularization=1.0,
            min_samples_leaf=200,
            early_stopping=False,
            random_state=0,
        )
    raise ValueError(f"Unknown model {model!r}; expected one of {VALID_MODELS}")


def walk_forward_proba(
    df: pd.DataFrame,
    model: str,
    H: int,
    min_history_months: int = 12,
    cache_dir: str | Path | None = None,
) -> pd.Series:
    """Expanding-window monthly walk-forward predicted probabilities P(y_t = 1).

    For each retrain time T, fits on purged finite rows with label bar timestamp <= T
    and predicts bars in [T, next T). Uses per-month float64 .npy disk cache when
    ``cache_dir`` is provided and an in-process memo keyed by full-df chained hash.
    """
    if model not in VALID_MODELS:
        raise ValueError(f"Unknown model {model!r}; expected one of {VALID_MODELS}")
    if isinstance(H, bool) or not isinstance(H, (int, np.integer)) or int(H) <= 0:
        raise ValueError(f"H must be a positive integer, got {H!r}")
    if (
        isinstance(min_history_months, bool)
        or not isinstance(min_history_months, (int, np.integer))
        or int(min_history_months) <= 0
    ):
        raise ValueError(
            f"min_history_months must be a positive integer, got {min_history_months!r}"
        )

    h_int = int(H)
    min_hist = int(min_history_months)
    if df.empty:
        return pd.Series(dtype="float64", index=df.index, name="proba")

    cache_root: Path | None = Path(cache_dir) if cache_dir is not None else None
    cache_key: str | None = str(cache_root.resolve()) if cache_root is not None else None

    m_hashes, full_hash = month_chained_hashes(df)
    tz_key = str(df.index.tz)
    memo_key = (cache_key, model, h_int, min_hist, tz_key, full_hash)
    cached_series = _PROBA_MEMO.get(memo_key)
    if cached_series is not None:
        return cached_series.copy()

    times = retrain_times(df.index, min_history_months=min_hist)
    proba_arr = np.full(len(df), np.nan, dtype=np.float64)

    idx_utc = df.index.tz_convert("UTC") if df.index.tz is not None else df.index
    X_arr: np.ndarray | None = None
    y_arr: np.ndarray | None = None

    for t_retrain in times:
        t_utc = t_retrain.tz_convert("UTC") if t_retrain.tzinfo is not None else t_retrain
        month_key = (t_utc.year, t_utc.month)
        month_hash = m_hashes.get(month_key)
        if month_hash is None:
            continue

        next_t_utc = t_utc + pd.DateOffset(months=1)
        pred_mask = (idx_utc >= t_utc) & (idx_utc < next_t_utc)
        n_pred = int(np.sum(pred_mask))
        if n_pred == 0:
            continue

        cache_file: Path | None = None
        if cache_root is not None:
            # Local probability cache (.npy float64, allow_pickle=False); do not load untrusted files.
            cache_file = (
                cache_root
                / f"{model}_H{h_int}_m{min_hist}"
                / f"{t_utc:%Y%m}_{month_hash[:16]}.npy"
            )
            if cache_file.exists():
                loaded = np.load(cache_file, allow_pickle=False)
                if loaded.dtype == np.float64 and loaded.shape == (n_pred,):
                    proba_arr[pred_mask] = loaded
                    continue

        if X_arr is None or y_arr is None:
            X_arr = features(df).to_numpy(dtype=np.float64)
            y_arr = labels(df, h_int).to_numpy(dtype=np.float64)

        month_proba = np.full(n_pred, np.nan, dtype=np.float64)
        train_m = training_mask(df.index, X_arr, y_arr, h_int, t_retrain)
        if int(np.sum(train_m)) >= MIN_TRAIN_ROWS:
            y_train = y_arr[train_m].astype(np.int64)
            if len(np.unique(y_train)) >= 2:
                clf = build_model(model)
                clf.fit(X_arr[train_m], y_train)

                X_pred = X_arr[pred_mask]
                valid_pred = np.all(np.isfinite(X_pred), axis=1)
                if np.any(valid_pred):
                    pos_idx = int(np.where(clf.classes_ == 1)[0][0])
                    preds = np.asarray(
                        clf.predict_proba(X_pred[valid_pred])[:, pos_idx],
                        dtype=np.float64,
                    )
                    month_proba[valid_pred] = preds

        proba_arr[pred_mask] = month_proba
        if cache_file is not None:
            cache_file.parent.mkdir(parents=True, exist_ok=True)
            tmp_file = cache_file.with_name(f".{cache_file.name}.{os.getpid()}.tmp")
            with open(tmp_file, "wb") as f:
                np.save(f, month_proba, allow_pickle=False)
            os.replace(tmp_file, cache_file)

    result = pd.Series(proba_arr, index=df.index, dtype="float64", name="proba")
    _PROBA_MEMO[memo_key] = result
    return result.copy()


def positions_from_proba(
    p: pd.Series,
    p_in: float,
    p_out: float,
) -> pd.Series:
    """Convert predicted probabilities to 0/1 positions with hysteresis.

    Flat -> long when ``p > p_in``; long -> flat when ``p < p_out``;
    NaN keeps current position (flat before the first non-NaN probability).
    """
    if isinstance(p_in, bool) or isinstance(p_out, bool):
        raise ValueError("p_in and p_out must be floats, not bool")
    p_in_f = float(p_in)
    p_out_f = float(p_out)
    if not (math.isfinite(p_in_f) and math.isfinite(p_out_f) and 0.0 < p_out_f <= p_in_f < 1.0):
        raise ValueError(
            f"Require 0 < p_out <= p_in < 1, got p_out={p_out!r}, p_in={p_in!r}"
        )

    if p.empty:
        return pd.Series(dtype="int64", index=p.index, name="signal")

    p_arr = p.to_numpy(dtype=np.float64)
    n = len(p_arr)
    out = np.zeros(n, dtype=np.int64)
    pos = 0
    for t in range(n):
        val = p_arr[t]
        if np.isfinite(val):
            if pos == 0:
                if val > p_in_f:
                    pos = 1
            else:
                if val < p_out_f:
                    pos = 0
        out[t] = pos
    return pd.Series(out, index=p.index, dtype="int64", name="signal")
