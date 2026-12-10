"""How big does a per-coin budget ledger get? (evidence for the SPEC 22.3 item 4 hard limits)

The bot puts a coin's whole ledger into each entry (SPEC 18, line "toan bo von cua tai khoan do"), so the
ledger compounds. A fixed per-order limit equal to the starting budget would block the first profitable sell.
This replays ``donchian_v21`` on Train + Validation, 1000 USDT per coin, base costs, and counts how many
exits/entries involve a ledger value above the starting budget.

Run:  python scripts/r5_ledger_growth.py [signal_id]
Diagnostic only (seen data); it is not evidence about the strategy.
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "src"))

import r5_killswitch_sim as r5  # noqa: E402
from crypto_bt import engine_frac, risk  # noqa: E402


def main() -> int:
    sid = sys.argv[1] if len(sys.argv) > 1 else "donchian_v21"
    risk_cfg = risk.load_risk_config(r5.RISK_CONFIG)
    base = risk.load_base_config(risk_cfg, r5.RISK_CONFIG)
    sig = [s for s in risk_cfg["signals"] if str(s["id"]) == sid][0]
    data = r5.build(risk_cfg, base, sig)
    fee = float(base["costs"]["fee_per_side"])
    slip = float(base["costs"]["slippage_per_side"])
    init = float(base["capital"]["initial_usdt"])
    print(f"signal {sid}: initial {init:.0f} USDT per coin, fee {fee}, slippage {slip}")
    tot_exits = tot_over_x = tot_entries = tot_over_e = 0
    for sym, c in data["coins"].items():
        w = data["w_split"][sym].to_numpy(dtype=float)
        eq, _, _ = engine_frac.run_weights(c["open"], c["close"], w, fee=fee, slippage=slip, initial=init, band=0.0)
        eq = np.asarray(eq)
        prev = np.r_[0.0, w[:-1]]
        exits = np.where((prev > 0) & (w == 0))[0]
        entries = np.where((prev == 0) & (w > 0))[0]
        ev = eq[exits] if len(exits) else np.array([])
        en = eq[np.maximum(entries - 1, 0)] if len(entries) else np.array([])
        ox, oe = int((ev > init).sum()), int((en > init).sum())
        tot_exits += len(exits)
        tot_over_x += ox
        tot_entries += len(entries)
        tot_over_e += oe
        print(f"{sym}: final {eq[-1]:.0f}, max {eq.max():.0f}, exits {len(exits)} (value > initial: {ox}), "
              f"entries {len(entries)} (value > initial: {oe})")
    print(f"TOTAL exits {tot_exits}, value > initial: {tot_over_x}; entries {tot_entries}, value > initial: {tot_over_e}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
