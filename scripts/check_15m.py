"""SPEC 21.2 check (step B1): 15m candles agree with 1h candles; count and list gaps. Read only.

For every hour where neither the 1h bar nor any of its four 15m bars is filled:
close(last 15m) == close(1h) and sum(volume) ~= volume on all data; from 2018-01-01 also
open(first 15m) == open(1h), max(high) == high, min(low) == low. Exit code 1 on any mismatch.
"""
from __future__ import annotations

import sys

import numpy as np
import pandas as pd

from crypto_bt import data

SYMBOLS = ["BTCUSDT", "ETHUSDT", "BNBUSDT", "SOLUSDT", "XRPUSDT"]


def gap_runs(filled: pd.Series) -> list[tuple[pd.Timestamp, int]]:
    """(start, length in bars) for each run of filled bars."""
    f = filled.to_numpy(dtype=bool)
    runs, i = [], 0
    while i < len(f):
        if f[i]:
            j = i
            while j < len(f) and f[j]:
                j += 1
            runs.append((filled.index[i], j - i))
            i = j
        else:
            i += 1
    return runs


def check(symbol: str) -> bool:
    m15 = data.load(symbol, interval="15m")
    h1 = data.load(symbol, interval="1h")
    hour = m15.index.floor("1h")
    g = m15.groupby(hour)
    agg = pd.DataFrame({
        "open": g["open"].first(),
        "close": g["close"].last(),
        "high": g["high"].max(),
        "low": g["low"].min(),
        "volume": g["volume"].sum(),
        "n": g["open"].size(),
        "any_filled": g["filled"].any(),
    })
    common = agg.index.intersection(h1.index)
    a, h = agg.loc[common], h1.loc[common]
    ok_rows = (~a["any_filled"]) & (~h["filled"]) & (a["n"] == 4)
    a, h = a[ok_rows], h[ok_rows]
    # SPEC 21.2: close checked everywhere; open/high/low from 2018-01-01 (51 known 2017 Binance aggregation quirks).
    strict = a.index >= pd.Timestamp("2018-01-01", tz="UTC")
    vol_rel = (a["volume"] - h["volume"]).abs() / h["volume"].where(h["volume"] > 0)
    masks = {
        "close": a["close"] != h["close"],
        "volume": vol_rel > 1e-9,
        **{c: (a[c] != h[c]) & strict for c in ("open", "high", "low")},
    }
    bad = {c: int(m.sum()) for c, m in masks.items()}
    early = int((((a["open"] != h["open"]) | (a["high"] != h["high"]) | (a["low"] != h["low"])) & ~strict).sum())
    runs = gap_runs(m15["filled"])
    longest = max(runs, key=lambda r: r[1]) if runs else None
    print(f"{symbol}: 15m {m15.index[0]} .. {m15.index[-1]}, {len(m15)} bars, filled {int(m15['filled'].sum())}")
    print(f"  hours compared {len(a)} (of {len(common)} common), mismatches {bad}, max volume rel diff {np.nanmax(vol_rel):.2e}, 2017 open/high/low differences allowed by SPEC 21.2: {early}")
    if longest:
        print(f"  gaps: {len(runs)}, longest {longest[1] * 15 / 60:.2f} h starting {longest[0]}")
    for c, n in bad.items():
        if n:
            idx = a.index[masks[c]][:3]
            for t in idx:
                print(f"    {c} mismatch at {t}: 15m {a.at[t, c]} vs 1h {h.at[t, c]}")
    return not any(bad.values())


if __name__ == "__main__":
    results = [check(s) for s in SYMBOLS]
    print("ALL OK" if all(results) else "MISMATCH FOUND")
    sys.exit(0 if all(results) else 1)
