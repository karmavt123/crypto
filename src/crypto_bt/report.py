"""Write run outputs: CSVs, metrics JSON, PNG charts, manifest, and report.md."""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import platform
import subprocess

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

from crypto_bt import timeframe

SYMBOL_TRADE_COLS = [
    "date",
    "side",
    "index",
    "price",
    "fill_price",
    "qty",
    "fee",
    "slippage_cost",
    "reason",
    "pnl",
]

PORTFOLIO_TRADE_COLS = ["symbol"] + SYMBOL_TRADE_COLS


def config_sha256(config: dict) -> str:
    """Return deterministic SHA-256 hex digest of a configuration dictionary."""
    return hashlib.sha256(
        json.dumps(config, sort_keys=True, default=str).encode("utf-8")
    ).hexdigest()


def _git_commit() -> str | None:
    try:
        proc = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError:
        return None
    if proc.returncode != 0:
        return None
    commit = proc.stdout.strip()
    return commit or None


def _git_dirty() -> bool | None:
    try:
        proc = subprocess.run(
            ["git", "status", "--porcelain"],
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError:
        return None
    if proc.returncode != 0:
        return None
    return bool(proc.stdout.strip())


def create_unique_dir(base_dir: Path) -> Path:
    """Create ``base_dir``, or ``<base_dir>_2``, ``<base_dir>_3``, ... on collision.

    Uses ``mkdir(exist_ok=False)`` in a retry loop so concurrent or rapid runs
    within the same second never overwrite an existing folder.
    """
    base_dir.parent.mkdir(parents=True, exist_ok=True)
    candidate = base_dir
    suffix = 2
    while True:
        try:
            candidate.mkdir(exist_ok=False)
            return candidate
        except FileExistsError:
            candidate = base_dir.parent / f"{base_dir.name}_{suffix}"
            suffix += 1


def _plot_x(index: pd.Index):
    if isinstance(index, pd.DatetimeIndex) and index.tz is not None:
        return index.tz_localize(None)
    return index


def _save_equity_plot(equity: pd.Series, path: Path, title: str) -> None:
    fig, ax = plt.subplots(figsize=(10, 4.5))
    if not equity.empty:
        vals = equity.to_numpy(dtype="float64")
        ax.plot(_plot_x(equity.index), vals, linewidth=1.4)
        if (vals > 0.0).any():
            ax.set_yscale("log")
    else:
        ax.set_yscale("log")
    ax.set_title(title)
    ax.set_xlabel("Date (UTC)")
    ax.set_ylabel("Equity (USDT, log scale)")
    ax.grid(True, which="both", alpha=0.3)
    fig.autofmt_xdate()
    fig.tight_layout()
    fig.savefig(path, dpi=120)
    plt.close(fig)


def _save_drawdown_plot(equity: pd.Series, path: Path, title: str) -> None:
    fig, ax = plt.subplots(figsize=(10, 4.0))
    if not equity.empty:
        eq = equity.astype("float64")
        running_max = eq.cummax()
        dd_pct = ((eq / running_max) - 1.0) * 100.0
        x = _plot_x(equity.index)
        y = dd_pct.to_numpy(dtype="float64")
        ax.fill_between(x, y, 0.0, alpha=0.3, color="tab:red")
        ax.plot(x, y, linewidth=1.1, color="tab:red")
    ax.set_title(title)
    ax.set_xlabel("Date (UTC)")
    ax.set_ylabel("Drawdown (%)")
    ax.grid(True, alpha=0.3)
    fig.autofmt_xdate()
    fig.tight_layout()
    fig.savefig(path, dpi=120)
    plt.close(fig)


def _write_entity(
    out_dir: Path,
    label: str,
    strategy: str,
    split_name: str,
    equity: pd.Series,
    trades: list[dict],
    metrics_dict: dict,
    trade_cols: list[str],
) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)

    eq_df = equity.to_frame(name="equity")
    if eq_df.index.name is None:
        eq_df.index.name = "open_time"
    eq_df.to_csv(out_dir / "equity.csv")

    trades_df = pd.DataFrame(trades, columns=trade_cols) if trades else pd.DataFrame(columns=trade_cols)
    trades_df.to_csv(out_dir / "trades.csv", index=False)

    with open(out_dir / "metrics.json", "w", encoding="utf-8") as f:
        json.dump(metrics_dict, f, indent=2)

    _save_equity_plot(
        equity,
        out_dir / "equity.png",
        title=f"{label} — Equity ({strategy}, {split_name})",
    )
    _save_drawdown_plot(
        equity,
        out_dir / "drawdown.png",
        title=f"{label} — Drawdown ({strategy}, {split_name})",
    )


def _fmt_pct(val: float | None) -> str:
    return "N/A" if val is None else f"{val * 100.0:.2f}%"


def _fmt_num(val: float | None, decimals: int = 2) -> str:
    return "N/A" if val is None else f"{val:.{decimals}f}"


def _fmt_int(val: int | None) -> str:
    return "N/A" if val is None else str(val)


def _fmt_dur(val: int | float | None) -> str:
    if val is None:
        return "N/A"
    if isinstance(val, (int, np.integer)) and not isinstance(val, bool):
        return str(int(val))
    return f"{float(val):.2f}"


def _render_report_md(
    timestamp_utc: str,
    strategy: str,
    split_name: str,
    config: dict,
    data_manifest: dict[str, dict],
    symbol_metrics: dict[str, dict],
    portfolio_metrics: dict,
    configs_tried: int,
    params: dict | None = None,
    extra_sections: list[str] | None = None,
) -> str:
    costs = config["costs"]
    capital = config["capital"]
    fee = float(costs["fee_per_side"])
    slippage = float(costs["slippage_per_side"])
    initial = float(capital["initial_usdt"])
    params_json = json.dumps(params or {}, sort_keys=True)
    interval = config.get("market", {}).get("interval", "1d")
    ppy = timeframe.periods_per_year(interval)
    ppy_label = str(int(ppy)) if ppy.is_integer() else f"{ppy:g}"

    lines: list[str] = [
        f"# Backtest Report — `{strategy}` ({split_name})",
        "",
        f"- **Run timestamp (UTC):** {timestamp_utc}",
        f"- **Strategy:** `{strategy}`",
        f"- **Params:** `{params_json}`",
        f"- **Split:** `{split_name}`",
        f"- **Interval:** `{interval}` (bar-level annualisation: `sqrt({ppy_label})`)",
        f"- **Configs tried:** {configs_tried}",
        "",
        "## Metrics Summary (Measured from Historical Data under Assumed Costs)",
        "",
        "| Asset | Total Return | CAGR | Max DD | Max DD Dur (d) | Sharpe | Sortino | Calmar | Round Trips | Trades/Yr | Turnover/Yr | Win Rate | Avg PnL (USDT) | Exposure | Costs (% Init) |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]

    rows = list(symbol_metrics.items()) + [("portfolio", portfolio_metrics)]
    for label, m in rows:
        display = "**portfolio**" if label == "portfolio" else label
        lines.append(
            "| {label} | {tr} | {cagr} | {mdd} | {mdd_dur} | {sharpe} | {sortino} | {calmar} | {nt} | {tpy} | {topy} | {wr} | {apnl} | {exp} | {costs} |".format(
                label=display,
                tr=_fmt_pct(m.get("total_return")),
                cagr=_fmt_pct(m.get("cagr")),
                mdd=_fmt_pct(m.get("max_drawdown")),
                mdd_dur=_fmt_dur(m.get("max_drawdown_duration_days")),
                sharpe=_fmt_num(m.get("sharpe")),
                sortino=_fmt_num(m.get("sortino")),
                calmar=_fmt_num(m.get("calmar")),
                nt=_fmt_int(m.get("num_trades")),
                tpy=_fmt_num(m.get("trades_per_year")),
                topy=_fmt_num(m.get("turnover_per_year")),
                wr=_fmt_pct(m.get("win_rate")),
                apnl=_fmt_num(m.get("avg_pnl")),
                exp=_fmt_pct(m.get("exposure")),
                costs=_fmt_pct(m.get("total_costs_pct")),
            )
        )

    lines.extend(
        [
            "",
            "## Data Coverage (Measured from Data)",
            "",
            "| Symbol | Dataset First Date | Dataset Last Date | Split First Date | Split Last Date | Split Bars |",
            "|---|---|---|---|---|---:|",
        ]
    )
    for sym, info in data_manifest.items():
        lines.append(
            f"| {sym} | {info['first_date']} | {info['last_date']} | "
            f"{info['split_first_date']} | {info['split_last_date']} | {info['split_rows']} |"
        )
    total_fills_on_filled = sum(
        int(info.get("fills_on_filled_bars", 0) or 0) for info in data_manifest.values()
    )
    lines.extend(
        [
            "",
            f"- **Fills on gap-filled bars (total across symbols):** `{total_fills_on_filled}`",
        ]
    )

    candle_desc = "daily" if interval == "1d" else f"{interval}"
    bar_unit = "day" if interval == "1d" else f"bar ({interval})"

    lines.extend(
        [
            "",
            "## Measured Values vs. Assumptions",
            "",
            "### Measured from Data",
            f"- Historical {candle_desc} OHLCV candles from Binance (`data/processed/<SYMBOL>_{interval}.parquet`), verified via SHA-256 in `manifest.json`.",
            "- Per-symbol dataset date boundaries and split bar counts above.",
            "- Equity curves, total return, CAGR, max drawdown, drawdown duration, Sharpe, Sortino, Calmar, round-trip count, win rate, average PnL, exposure, and total realized fee+slippage cost computed under the assumed execution/cost model.",
            "",
            "### Assumptions (Not Measured from Execution Data)",
            f"- **Fee per side:** `{fee:.4%}` (configured assumption in `costs.fee_per_side`, not measured from account fills).",
            f"- **Slippage per side:** `{slippage:.4%}` (configured assumption in `costs.slippage_per_side`, not measured from orderbook/fills).",
            f"- **Initial capital:** `{initial:.2f}` USDT per symbol (independent accounts, combined without rebalancing).",
            f"- **Execution model:** Signal computed on {bar_unit} `t` close executes at {bar_unit} `t+1` open; long-only, all-in/all-out; no minimum order size, no funding, no borrowing, no taxes.",
            "- **Risk-free rate:** `0.0` (used for Sharpe and Sortino).",
            "- **Universe selection:** Fixed list of major symbols (subject to survivorship bias; see `doc/SPEC.md` section 15).",
            "",
        ]
    )
    if extra_sections:
        for section in extra_sections:
            text = section.strip("\n")
            if text:
                lines.append(text)
                lines.append("")
    return "\n".join(lines)


def write_run(
    strategy: str,
    split_name: str,
    config: dict,
    symbol_equities: dict[str, pd.Series],
    symbol_trades: dict[str, list[dict]],
    symbol_metrics: dict[str, dict],
    portfolio_equity: pd.Series,
    portfolio_trades: list[dict],
    portfolio_metrics: dict,
    data_manifest: dict[str, dict],
    runs_dir: str | Path = Path("runs"),
    configs_tried: int = 1,
    timestamp: datetime | None = None,
    params: dict | None = None,
    seed: int | None = None,
    extra_sections: list[str] | None = None,
) -> Path:
    """Write a complete run folder with per-symbol, portfolio, manifest, and report outputs."""
    now_utc = timestamp or datetime.now(timezone.utc)
    if now_utc.tzinfo is None:
        now_utc = now_utc.replace(tzinfo=timezone.utc)
    else:
        now_utc = now_utc.astimezone(timezone.utc)

    ts_slug = now_utc.strftime("%Y%m%dT%H%M%SZ")
    ts_iso = now_utc.isoformat()

    interval = config.get("market", {}).get("interval", "1d")
    interval_suffix = "" if interval == "1d" else f"_{interval}"
    run_dir = create_unique_dir(Path(runs_dir) / f"{ts_slug}_{strategy}_{split_name}{interval_suffix}")

    for symbol, eq in symbol_equities.items():
        _write_entity(
            out_dir=run_dir / symbol,
            label=symbol,
            strategy=strategy,
            split_name=split_name,
            equity=eq,
            trades=symbol_trades[symbol],
            metrics_dict=symbol_metrics[symbol],
            trade_cols=SYMBOL_TRADE_COLS,
        )

    _write_entity(
        out_dir=run_dir / "portfolio",
        label="portfolio",
        strategy=strategy,
        split_name=split_name,
        equity=portfolio_equity,
        trades=portfolio_trades,
        metrics_dict=portfolio_metrics,
        trade_cols=PORTFOLIO_TRADE_COLS,
    )

    cfg_sha256 = config_sha256(config)

    manifest = {
        "timestamp_utc": ts_iso,
        "git_commit": _git_commit(),
        "git_dirty": _git_dirty(),
        "python_version": platform.python_version(),
        "package_versions": {
            "numpy": np.__version__,
            "pandas": pd.__version__,
        },
        "config_sha256": cfg_sha256,
        "strategy": strategy,
        "params": dict(params) if params is not None else {},
        "seed": seed,
        "split": split_name,
        "configs_tried": int(configs_tried),
        "data": data_manifest,
        "config": config,
    }
    with open(run_dir / "manifest.json", "w", encoding="utf-8") as f:
        json.dump(manifest, f, indent=2)

    report_md = _render_report_md(
        timestamp_utc=ts_iso,
        strategy=strategy,
        split_name=split_name,
        config=config,
        data_manifest=data_manifest,
        symbol_metrics=symbol_metrics,
        portfolio_metrics=portfolio_metrics,
        configs_tried=int(configs_tried),
        params=params,
        extra_sections=extra_sections,
    )
    with open(run_dir / "report.md", "w", encoding="utf-8") as f:
        f.write(report_md)

    return run_dir
