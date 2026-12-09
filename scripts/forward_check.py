"""Independent check of the live forward test (read only: nothing under data/ is written)."""
import json
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

from crypto_bt import data, forward, ml

FWD = Path("data/forward")
REG = Path("configs/forward_registry.yaml")
state = json.loads((FWD / "state.json").read_text())
reg = forward.load_registry(REG)
t0 = pd.Timestamp(state["t0_utc"])
syms = state["symbols"]
candles = {s: forward.load_forward_candles(FWD, s, "1h") for s in syms}
now = datetime.now(timezone.utc)

print("=== 1. candle integrity")
for s, df in candles.items():
    idx = df.index
    steps = idx.to_series().diff().dropna().unique()
    proc = data.load(s, "1h", data_dir=Path("data"))
    pref = df.loc[: proc.index[-1]]
    same_prefix = pref.index.equals(proc.index) and all(
        np.array_equal(pref[c].to_numpy(), proc[c].to_numpy()) for c in proc.columns
    )
    fw = df.loc[df.index >= t0]
    rows = data.fetch_klines(s, interval="1h", start_date=t0.isoformat())
    ex = data.normalize_klines(rows, now=now)
    ex = ex.loc[ex.index <= fw.index[-1]]
    cols = ["open", "high", "low", "close", "volume"]
    match = ex.index.equals(fw.index) and np.allclose(ex[cols].to_numpy(), fw[cols].to_numpy(), rtol=0, atol=0)
    print(f"{s}: rows={len(df)} steps={list(steps)} dup={idx.duplicated().any()} filled_total={int(df['filled'].sum())} "
          f"filled_fwd={int(fw['filled'].sum())} prefix_eq_processed={same_prefix} fwd_bars={len(fw)} "
          f"fwd_eq_binance_refetch={match} last={fw.index[-1]}")

print("\n=== 2. strategy state, recomputed independently")
pos = forward.compute_positions(reg, candles)
params = {e["id"]: e["params"] for e in reg["entries"]}


def stateful(enter, exit_, valid):
    out, p = [], 0
    for e, x, v in zip(enter, exit_, valid):
        if not v:
            p = 0
        elif p == 0 and e:
            p = 1
        elif p == 1 and x:
            p = 0
        out.append(p)
    return np.array(out)


def last_long(series):
    on = series[series == 1]
    return on.index[-1] if len(on) else None


for s, df in candles.items():
    c, h, l = df["close"], df["high"], df["low"]
    fw = df.index >= t0
    print(f"--- {s}")
    # Donchian
    p = params["donchian_v21"]
    up = h.rolling(p["n_entry"]).max().shift(1)
    lo = l.rolling(p["n_exit"]).min().shift(1)
    mine = stateful((c > up).to_numpy(), (c < lo).to_numpy(), (up.notna() & lo.notna()).to_numpy())
    theirs = pos["donchian_v21"][s].to_numpy()
    gap = (c / up - 1)[fw]
    print(f"  donchian: match={np.array_equal(mine, theirs)} pos_now={theirs[-1]} last_long={last_long(pos['donchian_v21'][s])} "
          f"fwd max close/upper-1={gap.max():+.2%} (need >0)")
    # SMA
    p = params["sma_v21"]
    f_, sl = c.rolling(p["fast"]).mean(), c.rolling(p["slow"]).mean()
    mine = stateful((f_ > sl * (1 + p["band"])).to_numpy(), (f_ < sl * (1 - p["band"])).to_numpy(),
                    (f_.notna() & sl.notna()).to_numpy())
    theirs = pos["sma_v21"][s].to_numpy()
    gap = (f_ / sl - 1)[fw]
    print(f"  sma: match={np.array_equal(mine, theirs)} pos_now={theirs[-1]} last_long={last_long(pos['sma_v21'][s])} "
          f"fwd max fast/slow-1={gap.max():+.2%} (need >{p['band']:+.0%})")
    # RSI (own Wilder implementation)
    p = params["rsi_v21"]
    d = c.diff()
    ag = d.clip(lower=0).ewm(alpha=1 / p["period"], adjust=False, min_periods=p["period"]).mean()
    al = (-d).clip(lower=0).ewm(alpha=1 / p["period"], adjust=False, min_periods=p["period"]).mean()
    rsi = 100 - 100 / (1 + ag / al)
    theirs = pos["rsi_v21"][s]
    print(f"  rsi: pos_now={int(theirs.iloc[-1])} last_long={last_long(theirs)} fwd min RSI={rsi[fw].min():.1f} "
          f"(enter <{p['buy_th']}) last RSI={rsi.iloc[-1]:.1f}")
    # ML
    p = params["ml_v3"]
    pr = ml.walk_forward_proba(df, model=p["model"], H=p["H"], min_history_months=12, cache_dir=ml.default_cache_dir())
    mine = ml.positions_from_proba(pr, p_in=p["p_in"], p_out=p["p_out"]).to_numpy()
    theirs = pos["ml_v3"][s]
    print(f"  ml: match={np.array_equal(mine, theirs.to_numpy())} pos_now={int(theirs.iloc[-1])} last_long={last_long(theirs)} "
          f"fwd max p={pr[fw].max():.3f} (enter >{p['p_in']}) last p={pr.iloc[-1]:.3f}")

print("\n=== 3. signals.jsonl audit vs recomputed positions")
lines = [json.loads(x) for x in (FWD / "signals.jsonl").read_text().splitlines()]
bad = 0
for ln in lines:
    for eid, per in ln["targets"].items():
        for s, v in per.items():
            ts = pd.Timestamp(ln["last_bar"][s])
            if int(pos[eid][s].loc[ts]) != v:
                bad += 1
print(f"lines={len(lines)} mismatches={bad}")

print("\n=== 4. bh by hand (enter at open of first bar after t0, costs both ways at the end)")
fee, slip = reg["costs"]["fee_per_side"], reg["costs"]["slippage_per_side"]
tot = 0.0
for s, df in candles.items():
    fw = df.loc[df.index >= t0]
    entry = fw["open"].iloc[1] * (1 + slip)
    units = 1000 * (1 - fee) / entry
    eq = units * fw["close"].iloc[-1]
    tot += eq
    print(f"{s}: entry_open={fw['open'].iloc[1]} last_close={fw['close'].iloc[-1]} mark_equity={eq:.2f}")
print(f"portfolio mark-to-market return={tot / (1000 * len(syms)) - 1:+.4%} (report: -0.72%)")
