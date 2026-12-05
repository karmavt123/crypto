"""Persistent trials ledger for multiple-testing accounting (SPEC 8.3)."""

from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path

import numpy as np
import pandas as pd

DEFAULT_LEDGER_PATH = Path("runs") / "trials.jsonl"


def canonical_params(params: dict | None) -> str:
    """Return canonical JSON representation of strategy params for deduplication."""
    return json.dumps(params or {}, sort_keys=True, separators=(",", ":"))


def compute_sharpe_daily(equity: pd.Series) -> float | None:
    """Compute non-annualised daily Sharpe (mean / std, ddof=1) of an equity curve.

    Returns None when fewer than 2 daily returns exist or standard deviation is
    zero / non-finite.
    """
    if len(equity) < 3:
        return None
    eq = equity.astype("float64")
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
) -> dict:
    """Append a single evaluated configuration to the JSONL ledger."""
    ledger_path = Path(path) if path is not None else DEFAULT_LEDGER_PATH
    ledger_path.parent.mkdir(parents=True, exist_ok=True)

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
    }
    with open(ledger_path, "a", encoding="utf-8") as f:
        f.write(json.dumps(entry, sort_keys=True) + "\n")
    return entry


def load(path: str | Path | None = None) -> list[dict]:
    """Load all trial entries from the JSONL ledger (empty list if missing)."""
    ledger_path = Path(path) if path is not None else DEFAULT_LEDGER_PATH
    if not ledger_path.exists():
        return []
    entries: list[dict] = []
    with open(ledger_path, "r", encoding="utf-8") as f:
        for line in f:
            stripped = line.strip()
            if not stripped:
                continue
            entries.append(json.loads(stripped))
    return entries


def configs_tried(path: str | Path | None = None) -> int:
    """Count distinct (strategy, canonical params JSON) pairs across the ledger."""
    entries = load(path=path)
    seen: set[tuple[str, str]] = set()
    for entry in entries:
        seen.add((str(entry["strategy"]), canonical_params(entry.get("params"))))
    return len(seen)
