"""Walk-forward ML features, labels, monthly retraining, disk cache, and hysteresis signals."""

from __future__ import annotations

import functools
import hashlib
import inspect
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

# In-process memo keyed by (cache_dir, model, H, min_history_months, tz, full_df_hash, code fingerprint)
_PROBA_MEMO: dict[tuple[str | None, str, int, int, str, str, str], pd.Series] = {}


def clear_memo() -> None:
    """Clear the in-process walk-forward probability memo."""
    _PROBA_MEMO.clear()


def _hash_sources(sources: list[str]) -> str:
    """Return sha256 hex of a list of source strings (length-prefixed so boundaries matter)."""
    h = hashlib.sha256()
    for src in sources:
        data = src.encode("utf-8")
        h.update(len(data).to_bytes(8, "little"))
        h.update(data)
    return h.hexdigest()


@functools.lru_cache(maxsize=1)
def _code_sources_hash() -> str:
    # Only the source hash is cached (getsource reads files); constants are re-read per call.
    funcs = (features, labels, build_model, training_mask, _filled_bool_array)
    return _hash_sources([inspect.getsource(f) for f in funcs])


def ml_code_fingerprint() -> str:
    """Return a 12-hex fingerprint of the ML code and library versions, used in cache keys."""
    try:
        import sklearn

        sk_version = str(sklearn.__version__)
    except Exception:
        sk_version = "no-sklearn"
    parts = [
        _code_sources_hash(),
        repr(tuple(FEATURE_COLUMNS)),
        repr(int(MIN_TRAIN_ROWS)),
        sk_version,
        str(np.__version__),
        str(pd.__version__),
    ]
    return hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()[:12]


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
    fingerprint = ml_code_fingerprint()
    memo_key = (cache_key, model, h_int, min_hist, tz_key, full_hash, fingerprint)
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
                / f"{model}_H{h_int}_m{min_hist}_{fingerprint}"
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


def _single_classification_metrics(
    y_true: np.ndarray,
    proba: np.ndarray,
) -> dict[str, Any]:
    """Compute ROC-AUC, log-loss, and accuracy for finite binary targets and probabilities."""
    n_obs = int(len(y_true))
    if n_obs == 0:
        return {
            "n_obs": 0,
            "pos_rate": None,
            "mean_proba": None,
            "roc_auc": None,
            "log_loss": None,
            "accuracy": None,
        }

    from sklearn.metrics import accuracy_score, log_loss, roc_auc_score

    y_int = y_true.astype(np.int64)
    p_clip = np.clip(proba.astype(np.float64), 1e-15, 1.0 - 1e-15)
    acc = float(accuracy_score(y_int, (proba > 0.5).astype(np.int64)))
    ll = float(log_loss(y_int, p_clip, labels=[0, 1]))
    auc: float | None
    if len(np.unique(y_int)) >= 2:
        auc_val = float(roc_auc_score(y_int, proba))
        auc = auc_val if math.isfinite(auc_val) else None
    else:
        auc = None

    return {
        "n_obs": n_obs,
        "pos_rate": float(np.mean(y_int)),
        "mean_proba": float(np.mean(proba)),
        "roc_auc": auc,
        "log_loss": ll if math.isfinite(ll) else None,
        "accuracy": acc if math.isfinite(acc) else None,
    }


def classification_diagnostics(
    symbol_probas: dict[str, pd.Series],
    symbol_split_dfs: dict[str, pd.DataFrame],
    H: int,
) -> dict[str, Any]:
    """Compute per-coin and pooled OOS classification diagnostics (SPEC 17.1, R6).

    Labels are computed strictly on each coin's ``split_df`` so bars whose label bar
    ``t + 1 + H`` falls past the split end are excluded (no peeking past split end).
    """
    h_int = int(H)
    per_coin: dict[str, dict[str, Any]] = {}
    pooled_y: list[np.ndarray] = []
    pooled_p: list[np.ndarray] = []

    for sym, split_df in symbol_split_dfs.items():
        proba_full = symbol_probas[sym]
        p_split = proba_full.reindex(split_df.index).to_numpy(dtype=np.float64)
        y_split = labels(split_df, H=h_int).to_numpy(dtype=np.float64)
        valid = np.isfinite(p_split) & np.isfinite(y_split)
        y_v = y_split[valid]
        p_v = p_split[valid]
        per_coin[sym] = _single_classification_metrics(y_v, p_v)
        if len(y_v) > 0:
            pooled_y.append(y_v)
            pooled_p.append(p_v)

    if pooled_y:
        all_y = np.concatenate(pooled_y)
        all_p = np.concatenate(pooled_p)
    else:
        all_y = np.empty(0, dtype=np.float64)
        all_p = np.empty(0, dtype=np.float64)

    return {
        "H": h_int,
        "diagnostic_only": True,
        "per_coin": per_coin,
        "pooled": _single_classification_metrics(all_y, all_p),
    }


def shuffle_labels_in_blocks(
    y: np.ndarray,
    block_len: int,
    rng: Any,
) -> np.ndarray:
    """Permute contiguous blocks of length ``block_len`` in ``y`` (preserving label multiset)."""
    arr = np.asarray(y)
    b = int(block_len)
    if b <= 0:
        raise ValueError(f"block_len must be positive, got {block_len!r}")
    n = len(arr)
    if n <= b:
        return arr.copy()

    if rng is None or isinstance(rng, (int, np.integer)):
        rng = np.random.default_rng(rng)

    blocks = [arr[i : i + b] for i in range(0, n, b)]
    order = rng.permutation(len(blocks))
    return np.concatenate([blocks[int(idx)] for idx in order])


def generate_random_walk_ohlcv(
    index: pd.DatetimeIndex,
    sigma: float = 0.007,
    rng: Any = None,
    start_price: float = 100.0,
) -> pd.DataFrame:
    """Generate martingale geometric random walk OHLCV candles (SPEC 17.5, R9).

    Log-returns have mean ``-0.5 * sigma^2`` and std ``sigma`` so ``E[S_{t+1}/S_t] = 1``.
    """
    sig = float(sigma)
    if not math.isfinite(sig) or sig <= 0.0:
        raise ValueError(f"sigma must be positive and finite, got {sigma!r}")
    if rng is None or isinstance(rng, (int, np.integer)):
        rng = np.random.default_rng(rng)

    n = len(index)
    if n == 0:
        return pd.DataFrame(
            {
                "open": pd.Series(dtype="float64", index=index),
                "high": pd.Series(dtype="float64", index=index),
                "low": pd.Series(dtype="float64", index=index),
                "close": pd.Series(dtype="float64", index=index),
                "volume": pd.Series(dtype="float64", index=index),
                "filled": pd.Series(dtype="bool", index=index),
            },
            index=index,
        )

    log_ret = rng.normal(-0.5 * sig * sig, sig, size=n)
    close = float(start_price) * np.exp(np.cumsum(log_ret))
    open_ = np.empty(n, dtype=np.float64)
    open_[0] = float(start_price)
    if n > 1:
        open_[1:] = close[:-1]

    up_wick = np.exp(np.abs(rng.normal(0.0, 0.3 * sig, size=n)))
    dn_wick = np.exp(-np.abs(rng.normal(0.0, 0.3 * sig, size=n)))
    high = np.maximum(open_, close) * up_wick
    low = np.minimum(open_, close) * dn_wick
    volume = rng.lognormal(mean=5.0, sigma=0.5, size=n)
    filled = np.zeros(n, dtype=np.bool_)

    return pd.DataFrame(
        {
            "open": open_,
            "high": high,
            "low": low,
            "close": close,
            "volume": volume,
            "filled": filled,
        },
        index=index,
    )


def prepare_shuffle_coin_state(
    warmup_df: pd.DataFrame,
    split_df: pd.DataFrame,
    model: str,
    H: int,
    min_history_months: int = 12,
    cache_dir: str | Path | None = None,
) -> dict[str, Any]:
    """Precompute features, labels, base cached probabilities, and split retrain slices for one coin."""
    h_int = int(H)
    min_hist = int(min_history_months)

    base_proba = walk_forward_proba(
        warmup_df,
        model=model,
        H=h_int,
        min_history_months=min_hist,
        cache_dir=cache_dir,
    )
    X_arr = features(warmup_df).to_numpy(dtype=np.float64)
    y_arr = labels(warmup_df, h_int).to_numpy(dtype=np.float64)

    idx_utc = warmup_df.index.tz_convert("UTC") if warmup_df.index.tz is not None else warmup_df.index
    split_idx_utc = (
        split_df.index.tz_convert("UTC") if split_df.index.tz is not None else split_df.index
    )
    split_start_utc = pd.Timestamp(split_idx_utc[0])
    split_end_utc = pd.Timestamp(split_idx_utc[-1])

    times = retrain_times(warmup_df.index, min_history_months=min_hist)
    val_retrains: list[dict[str, Any]] = []
    for t_retrain in times:
        t_utc = t_retrain.tz_convert("UTC") if t_retrain.tzinfo is not None else t_retrain
        next_t_utc = t_utc + pd.DateOffset(months=1)
        if next_t_utc <= split_start_utc or t_utc > split_end_utc:
            continue
        pred_mask = (idx_utc >= t_utc) & (idx_utc < next_t_utc)
        n_pred = int(np.sum(pred_mask))
        if n_pred == 0:
            continue
        # Store masks, not copies: one X_train copy per month would need ~1 GB per coin.
        train_m = training_mask(warmup_df.index, X_arr, y_arr, h_int, t_retrain)
        valid_pred = np.all(np.isfinite(X_arr[pred_mask]), axis=1)
        val_retrains.append(
            {
                "pred_mask": pred_mask,
                "n_pred": n_pred,
                "train_mask": train_m,
                "valid_pred": valid_pred,
            }
        )

    return {
        "index": warmup_df.index,
        "base_proba": base_proba.to_numpy(dtype=np.float64, copy=True),
        "X": X_arr,
        "y": y_arr,
        "val_retrains": val_retrains,
    }


def shuffled_walk_forward_proba(
    coin_state: dict[str, Any],
    model: str,
    H: int,
    rng: Any,
) -> pd.Series:
    """Generate walk-forward probabilities with block-shuffled labels for split retrain months only.

    Pre-split months reuse ``coin_state['base_proba']`` so hysteresis state entering the split
    matches the real run (R10). Never reads or writes the disk cache.
    """
    h_int = int(H)
    proba_arr = coin_state["base_proba"].copy()
    for step in coin_state["val_retrains"]:
        month_proba = np.full(step["n_pred"], np.nan, dtype=np.float64)
        X_all = coin_state["X"]
        y_train = coin_state["y"][step["train_mask"]].astype(np.int64)
        if len(y_train) >= MIN_TRAIN_ROWS and len(np.unique(y_train)) >= 2:
            y_shuf = shuffle_labels_in_blocks(y_train, h_int, rng)
            clf = build_model(model)
            clf.fit(X_all[step["train_mask"]], y_shuf)
            X_pred_valid = X_all[step["pred_mask"]][step["valid_pred"]]
            if len(X_pred_valid) > 0:
                pos_idx = int(np.where(clf.classes_ == 1)[0][0])
                preds = np.asarray(
                    clf.predict_proba(X_pred_valid)[:, pos_idx],
                    dtype=np.float64,
                )
                month_proba[step["valid_pred"]] = preds
        proba_arr[step["pred_mask"]] = month_proba
    return pd.Series(proba_arr, index=coin_state["index"], dtype="float64", name="proba")
