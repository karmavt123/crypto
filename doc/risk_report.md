# SPEC 19 risk report (2026-12-09)

Code and pre-registered config: commit `81d68fc` (risk config sha256 LF `90128e3d7ae9…`).
All runs below are from that commit with a clean tree. Holdout never run.

Runs:
- `runs/20261209T031325Z_risk_train/` (Part B, Train)
- `runs/20261209T031348Z_risk_validation/` (Part B, Validation)
- `runs/20261209T031407Z_risk_killswitch/` (Part A, Train + Validation pooled, 2x costs)

## Part B: volatility overlays — verdict: none passes

Criteria (SPEC 19.4, both splits): relative MDD reduction >= 20%, daily Sharpe drop <= 0.10, return > 0 at 2x costs.

| Signal | Overlay | Train MDD base -> overlay | Train | Validation MDD base -> overlay | Validation |
|---|---|---|---|---|---|
| donchian_v21 | VT | -55.0% -> -29.3% | PASS | -33.8% -> -33.5% | FAIL |
| donchian_v21 | DVT | -55.0% -> -30.1% | PASS | -33.8% -> -33.7% | FAIL |
| sma_v21 | VT | -51.3% -> -37.2% | PASS | -40.1% -> -40.1% | FAIL |
| sma_v21 | DVT | -51.3% -> -36.4% | PASS | -40.1% -> -40.1% | FAIL |

Why it fails on Validation: sigma* is the Train median of the EWMA sigma, and Validation volatility is
much lower than Train (BTC VT median 0.48 vs sigma* 0.67; SOL 0.82 vs 1.27). The overlay scales down only when
sigma_hat > sigma*, which happened on 0% of Validation bars for BTC, BNB, SOL, 2-5% for ETH and 21% for XRP
(50% on Train by construction). So on Validation the overlay is almost always off (1-2 rebalances in total).
It did not hurt (Sharpe change within ±0.02) but did not cut drawdown either.

Reading: a fixed sigma* taken from one regime is fragile; the Train result mostly reflects the 2018 and 2022
high-vol crashes, which a Train-median target catches by construction. Per SPEC 17.2 the target is not re-tuned
on these results. Consequence (SPEC 19.6): no second forward registry.

## Part A: kill-switch thresholds for the live strategies (pooled Train + Validation, 2x costs)

| Strategy | Realised MDD | Warn (median 1y MDD) | Stop new entries (q95) | q99 | Daily loss limit (99.5%) |
|---|---:|---:|---:|---:|---:|
| donchian_v21 | -55.5% | -28.0% | -46.8% | -55.5% | 8.4% |
| sma_v21 | -52.2% | -29.7% | -48.0% | -56.1% | 9.0% |

Bootstrap: stationary, mean block 20 days, 2000 paths of 365 days, seed 42.
Rules (SPEC 19.3): warn = notify only; stop new = no new entries until reviewed; daily loss limit = review
the day's fills. The hard capital floor is decided at v5 (real money).

Bailey-Lopez de Prado MaxQL95 (report only, normal approximation): 25.9% / 25.1% with raw mean,
51.8% / 50.1% with half the mean. The realised -55% shows again that the raw-mean value is too lenient.
