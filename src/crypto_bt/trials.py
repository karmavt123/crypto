"""Persistent trials ledger for multiple-testing accounting (SPEC 8.3)."""

from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path

import numpy as np
import pandas as pd

DEFAULT_LEDGER_PATH = Path("runs") / "trials.jsonl"


def ledger_path(
    interval: str = "1d",
    runs_dir: str | Path = Path("runs"),
    ledger_name: str | None = None,
) -> Path:
    """Return ledger JSONL path (``ledger_name`` relative to ``runs_dir`` if set, else per-interval)."""
    base = Path(runs_dir)
    if ledger_name is not None and str(ledger_name).strip() != "":
        return base / str(ledger_name).strip()
    if interval == "1d":
        return base / "trials.jsonl"
    return base / f"trials_{interval}.jsonl"


def canonical_params(params: dict | None) -> str:
    """Return canonical JSON representation of strategy params for deduplication."""
    return json.dumps(params or {}, sort_keys=True, separators=(",", ":"))


def _resample_daily_if_subdaily(equity: pd.Series) -> pd.Series:
    """Resample sub-daily DatetimeIndex equity to daily (last per UTC day); unchanged otherwise."""
    eq = equity.astype("float64")
    if isinstance(eq.index, pd.DatetimeIndex) and len(eq) >= 2:
        diffs = eq.index.to_series().diff().iloc[1:]
        min_step = diffs.min()
        if pd.notna(min_step) and min_step < pd.Timedelta(days=1):
            idx = eq.index
            eq_utc = eq.copy()
            if idx.tz is None:
                eq_utc.index = idx.tz_localize("UTC")
            else:
                eq_utc.index = idx.tz_convert("UTC")
            return eq_utc.resample("1D").last().dropna()
    return eq


def compute_sharpe_daily(equity: pd.Series) -> float | None:
    """Compute non-annualised daily Sharpe (mean / std, ddof=1) of an equity curve.

    Sub-daily DatetimeIndex curves are resampled to daily (last value per UTC day)
    before computing returns; daily curves are unchanged. Returns None when fewer
    than 2 daily returns exist or standard deviation is zero / non-finite.
    """
    eq = _resample_daily_if_subdaily(equity)
    if len(eq) < 3:
        return None
    daily_returns = eq.pct_change(fill_method=None).dropna()
    if len(daily_returns) < 2:
        return None
    r = daily_returns.to_numpy(dtype=np.float64)
    if not np.isfinite(r).all():
        return None
    mean_r = float(np.mean(r))
    std_r = float(np.std(r, ddof=1))
    if std_r <= 0.0 or not np.isfinite(std_r):
        return None
    val = float(mean_r / std_r)
    return val if np.isfinite(val) else None


def record(
    strategy: str,
    params: dict | None,
    split: str,
    sharpe_daily: float | None,
    path: str | Path | None = None,
    timestamp: datetime | None = None,
    num_trades: int | None = None,
    interval: str | None = None,
) -> dict:
    """Append a single evaluated configuration to the JSONL ledger."""
    eff_interval = interval if interval is not None else "1d"
    lp = Path(path) if path is not None else ledger_path(eff_interval)
    lp.parent.mkdir(parents=True, exist_ok=True)

    now_utc = timestamp or datetime.now(timezone.utc)
    if now_utc.tzinfo is None:
        now_utc = now_utc.replace(tzinfo=timezone.utc)
    else:
        now_utc = now_utc.astimezone(timezone.utc)

    sd: float | None
    if sharpe_daily is None:
        sd = None
    else:
        val = float(sharpe_daily)
        sd = val if np.isfinite(val) else None

    entry = {
        "timestamp": now_utc.isoformat(),
        "strategy": strategy,
        "params": dict(params) if params is not None else {},
        "split": split,
        "sharpe_daily": sd,
        "num_trades": int(num_trades) if num_trades is not None else None,
        "interval": eff_interval,
    }
    with open(lp, "a", encoding="utf-8") as f:
        f.write(json.dumps(entry, sort_keys=True) + "\n")
    return entry


def load(path: str | Path | None = None, interval: str = "1d") -> list[dict]:
    """Load all trial entries from the JSONL ledger (empty list if missing)."""
    lp = Path(path) if path is not None else ledger_path(interval)
    if not lp.exists():
        return []
    entries: list[dict] = []
    with open(lp, "r", encoding="utf-8") as f:
        for line in f:
            stripped = line.strip()
            if not stripped:
                continue
            entries.append(json.loads(stripped))
    return entries


def configs_tried(path: str | Path | None = None, interval: str = "1d") -> int:
    """Count distinct (strategy, canonical params JSON) pairs across the ledger."""
    entries = load(path=path, interval=interval)
    seen: set[tuple[str, str]] = set()
    for entry in entries:
        seen.add((str(entry["strategy"]), canonical_params(entry.get("params"))))
    return len(seen)
