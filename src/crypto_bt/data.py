"""Download, normalize, validate, and load Binance kline data."""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd
import requests

from crypto_bt import timeframe

KLINES_URL = "https://data-api.binance.vision/api/v3/klines"
DATA_DIR = Path("data")
SCHEMA_COLS = ["open", "high", "low", "close", "volume", "quote_volume", "trades"]
REQUIRED_OHLCV_COLS = ("open", "high", "low", "close", "volume")


def raw_path(symbol: str, interval: str = "1d", data_dir: Path = DATA_DIR) -> Path:
    return Path(data_dir) / "raw" / f"{symbol}_{interval}.json"


def processed_path(symbol: str, interval: str = "1d", data_dir: Path = DATA_DIR) -> Path:
    return Path(data_dir) / "processed" / f"{symbol}_{interval}.parquet"


def file_sha256(path: str | Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def fetch_klines(
    symbol: str,
    interval: str = "1d",
    start_date: str = "2017-01-01",
    limit: int = 1000,
    timeout: int = 30,
) -> list[list]:
    """Paginate Binance public klines from start_date (UTC) until no more rows."""
    start_ts = pd.Timestamp(start_date, tz="UTC")
    start_ms = int(start_ts.timestamp() * 1000)

    rows: list[list] = []
    while True:
        resp = requests.get(
            KLINES_URL,
            params={
                "symbol": symbol,
                "interval": interval,
                "limit": limit,
                "startTime": start_ms,
            },
            timeout=timeout,
        )
        resp.raise_for_status()
        batch = resp.json()
        if not batch:
            break
        rows.extend(batch)
        next_start = int(batch[-1][0]) + 1
        if next_start <= start_ms:
            break
        start_ms = next_start

    return rows


def normalize_klines(raw_rows: list[list], now: datetime | None = None) -> pd.DataFrame:
    """Convert raw Binance kline arrays to SPEC 5.2 schema and drop unclosed candles."""
    if now is None:
        now_ts = pd.Timestamp.now(tz="UTC")
    else:
        now_ts = pd.Timestamp(now)
        if now_ts.tzinfo is None:
            now_ts = now_ts.tz_localize("UTC")
        else:
            now_ts = now_ts.tz_convert("UTC")

    now_ms = int(now_ts.timestamp() * 1000)

    open_times: list[int] = []
    records: list[tuple[float, float, float, float, float, float, int]] = []
    for row in raw_rows:
        close_time_ms = int(row[6])
        if close_time_ms >= now_ms:
            continue
        open_times.append(int(row[0]))
        records.append(
            (
                float(row[1]),
                float(row[2]),
                float(row[3]),
                float(row[4]),
                float(row[5]),
                float(row[7]),
                int(row[8]),
            )
        )

    index = pd.to_datetime(open_times, unit="ms", utc=True)
    index.name = "open_time"
    df = pd.DataFrame(records, index=index, columns=SCHEMA_COLS)
    for col in ("open", "high", "low", "close", "volume", "quote_volume"):
        df[col] = df[col].astype("float64")
    df["trades"] = df["trades"].astype("int64")
    return df


def fill_gaps(df: pd.DataFrame, interval: str) -> pd.DataFrame:
    """Fill missing bars with flat candles (o=h=l=c=prev close, volume=0) and add bool ``filled`` column."""
    expected_step = timeframe.interval_timedelta(interval)
    if df.empty:
        out = df.copy()
        out["filled"] = pd.Series(dtype="bool", index=out.index)
        return out

    if not isinstance(df.index, pd.DatetimeIndex):
        raise ValueError("Index must be a DatetimeIndex")
    if df.index.has_duplicates:
        dups = df.index[df.index.duplicated()].unique()
        dup_str = ", ".join(str(d) for d in dups[:10])
        raise ValueError(f"Duplicate index timestamps detected: {dup_str}")
    if not df.index.is_monotonic_increasing:
        raise ValueError("Index is not sorted in ascending order")

    full_index = pd.date_range(df.index[0], df.index[-1], freq=expected_step)
    if not df.index.isin(full_index).all():
        bad_ts = df.index[~df.index.isin(full_index)][:5]
        bad_str = ", ".join(str(t) for t in bad_ts)
        raise ValueError(f"Timestamps not aligned to {interval} grid: {bad_str}")

    is_missing = ~full_index.isin(df.index)
    out = df.reindex(full_index)
    out.index.name = "open_time"

    if is_missing.any():
        prev_close = out["close"].ffill()
        for col in ("open", "high", "low", "close"):
            out.loc[is_missing, col] = prev_close.loc[is_missing]
        out.loc[is_missing, "volume"] = 0.0
        if "quote_volume" in out.columns:
            out.loc[is_missing, "quote_volume"] = 0.0
        if "trades" in out.columns:
            out.loc[is_missing, "trades"] = 0

    for col in ("open", "high", "low", "close", "volume"):
        out[col] = out[col].astype("float64")
    if "quote_volume" in out.columns:
        out["quote_volume"] = out["quote_volume"].astype("float64")
    if "trades" in out.columns:
        out["trades"] = out["trades"].astype("int64")
    out["filled"] = pd.Series(is_missing, index=full_index, dtype="bool")
    return out


def validate(df: pd.DataFrame, interval: str = "1d") -> None:
    """Validate OHLCV DataFrame for the given interval; raise ValueError on any integrity violation."""
    expected_step = timeframe.interval_timedelta(interval)

    if df.empty:
        raise ValueError("DataFrame is empty")

    if not isinstance(df.index, pd.DatetimeIndex):
        raise ValueError("Index must be a DatetimeIndex")

    missing_cols = [c for c in REQUIRED_OHLCV_COLS if c not in df.columns]
    if missing_cols:
        raise ValueError(f"Missing required columns: {missing_cols}")

    if df.index.has_duplicates:
        dups = df.index[df.index.duplicated()].unique()
        dup_str = ", ".join(str(d) for d in dups[:10])
        raise ValueError(f"Duplicate index timestamps detected: {dup_str}")

    if not df.index.is_monotonic_increasing:
        raise ValueError("Index is not sorted in ascending order")

    if len(df) > 1:
        diffs = df.index.to_series().diff().iloc[1:]
        bad = diffs[diffs != expected_step]
        if not bad.empty:
            gaps: list[str] = []
            for ts, delta in bad.items():
                prev_ts = ts - delta
                if interval == "1d":
                    if delta > expected_step:
                        missing = pd.date_range(
                            prev_ts + expected_step,
                            ts - expected_step,
                            freq="D",
                        )
                        if missing.empty:
                            gaps.append(f"{prev_ts.isoformat()} -> {ts.isoformat()} (step: {delta})")
                        elif len(missing) <= 5:
                            missing_str = ", ".join(str(d.date()) for d in missing)
                            gaps.append(
                                f"{prev_ts.date()} -> {ts.date()} (missing: {missing_str})"
                            )
                        else:
                            missing_str = (
                                f"{missing[0].date()}..{missing[-1].date()} ({len(missing)} days)"
                            )
                            gaps.append(
                                f"{prev_ts.date()} -> {ts.date()} (missing: {missing_str})"
                            )
                    else:
                        gaps.append(f"{prev_ts.isoformat()} -> {ts.isoformat()} (step: {delta})")
                else:
                    if delta > expected_step:
                        missing = pd.date_range(
                            prev_ts + expected_step,
                            ts - expected_step,
                            freq=expected_step,
                        )
                        if missing.empty:
                            gaps.append(f"{prev_ts.isoformat()} -> {ts.isoformat()} (step: {delta})")
                        else:
                            gaps.append(
                                f"{prev_ts.isoformat()} -> {ts.isoformat()} "
                                f"(missing {len(missing)} bars)"
                            )
                    else:
                        gaps.append(f"{prev_ts.isoformat()} -> {ts.isoformat()} (step: {delta})")
            if interval == "1d":
                raise ValueError(f"Missing days / non-daily gaps found: {'; '.join(gaps)}")
            raise ValueError(f"Missing bars / non-{interval} gaps found: {'; '.join(gaps)}")

    ohlcv = df[list(REQUIRED_OHLCV_COLS)]
    if ohlcv.isna().any().any():
        raise ValueError("NaN values detected in OHLCV columns")
    if not np.isfinite(ohlcv.to_numpy(dtype=np.float64)).all():
        raise ValueError("Non-finite values detected in OHLCV columns")

    prices = df[["open", "high", "low", "close"]]
    if (prices <= 0).any().any():
        raise ValueError("Non-positive price detected")

    if (df["volume"] < 0).any():
        raise ValueError("Negative volume detected")

    oc_min = df[["open", "close"]].min(axis=1)
    if (df["low"] > oc_min).any():
        bad_idx = df.index[df["low"] > oc_min][0]
        raise ValueError(f"Candle violates low <= min(open, close) at {bad_idx}")

    oc_max = df[["open", "close"]].max(axis=1)
    if (df["high"] < oc_max).any():
        bad_idx = df.index[df["high"] < oc_max][0]
        raise ValueError(f"Candle violates high >= max(open, close) at {bad_idx}")


def download_symbol(
    symbol: str,
    interval: str = "1d",
    data_dir: Path = DATA_DIR,
    start_date: str = "2017-01-01",
    use_cache: bool = False,
) -> pd.DataFrame:
    """Download raw klines (or reuse cached raw JSON), normalize, fill gaps if non-1d, validate, and save Parquet."""
    r_path = raw_path(symbol, interval=interval, data_dir=data_dir)
    if use_cache:
        if not r_path.exists():
            raise FileNotFoundError(
                f"Cached raw file not found at {r_path}; run without --use-cache to download."
            )
        with open(r_path, "r", encoding="utf-8") as f:
            rows = json.load(f)
    else:
        rows = fetch_klines(symbol, interval=interval, start_date=start_date)
        r_path.parent.mkdir(parents=True, exist_ok=True)
        with open(r_path, "w", encoding="utf-8") as f:
            json.dump(rows, f)

    df = normalize_klines(rows, now=datetime.now(timezone.utc))
    if interval != "1d":
        df = fill_gaps(df, interval=interval)
    validate(df, interval=interval)

    p_path = processed_path(symbol, interval=interval, data_dir=data_dir)
    p_path.parent.mkdir(parents=True, exist_ok=True)
    df.to_parquet(p_path)
    return df


def load(symbol: str, interval: str = "1d", data_dir: Path = DATA_DIR) -> pd.DataFrame:
    """Load processed Parquet for a symbol and validate it."""
    p_path = processed_path(symbol, interval=interval, data_dir=data_dir)
    df = pd.read_parquet(p_path)
    if isinstance(df.index, pd.DatetimeIndex):
        if df.index.tz is None:
            df.index = df.index.tz_localize("UTC")
        else:
            df.index = df.index.tz_convert("UTC")
    df.index.name = "open_time"
    validate(df, interval=interval)
    return df
