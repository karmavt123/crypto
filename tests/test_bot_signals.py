"""Tests verifying bot signal targets equal Forward computation on identical parquet candles (SPEC 22.5)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import numpy as np
import pandas as pd

from crypto_bt import forward
from crypto_bt.bot.config import BotConfig, default_repo_root
from crypto_bt.bot.fake_exchange import FakeExchange
from crypto_bt.bot.notify import ListNotifier
from crypto_bt.bot.runner import cmd_init, compute_entry_targets, run_round
from crypto_bt.killswitch import KillSwitchConfig
from crypto_bt.strategies import STRATEGIES


def _write_synthetic_forward_candles(
    forward_dir: Path,
    symbols: list[str],
    start: datetime,
    n_bars: int,
    price_overrides: dict[str, list[float]] | None = None,
) -> dict[str, pd.DataFrame]:
    """Write synthetic 1h OHLCV candles using the exact parquet layout of forward._candle_path."""
    idx = pd.date_range(start, periods=n_bars, freq="1h", tz="UTC", name="open_time")
    out: dict[str, pd.DataFrame] = {}
    rng = np.random.default_rng(42)
    for i, sym in enumerate(symbols):
        if price_overrides and sym in price_overrides:
            closes = np.asarray(price_overrides[sym], dtype=np.float64)
        else:
            # Smooth wave so Donchian 720/336 enters and exits cleanly across symbols
            t = np.arange(n_bars, dtype=np.float64)
            base = 100.0 * (i + 1)
            wave = base * (1.0 + 0.25 * np.sin((t + i * 90.0) / 140.0) + 0.001 * rng.normal(size=n_bars))
            closes = np.maximum(wave, 1.0)
        opens = np.empty(n_bars, dtype=np.float64)
        opens[0] = closes[0]
        opens[1:] = closes[:-1]
        highs = np.maximum(opens, closes) * 1.005
        lows = np.minimum(opens, closes) * 0.995
        df = pd.DataFrame(
            {
                "open": opens,
                "high": highs,
                "low": lows,
                "close": closes,
                "volume": np.full(n_bars, 100.0, dtype=np.float64),
                "quote_volume": closes * 100.0,
                "trades": np.full(n_bars, 50, dtype=np.int64),
                "filled": np.zeros(n_bars, dtype=np.bool_),
            },
            index=idx,
        )
        p = forward._candle_path(forward_dir, sym, "1h")
        p.parent.mkdir(parents=True, exist_ok=True)
        df.to_parquet(p)
        out[sym] = df
    return out


def test_bot_targets_match_forward_exactly_with_real_registry(tmp_path: Path) -> None:
    repo = default_repo_root()
    reg_path = repo / "configs" / "forward_registry.yaml"
    reg = forward.load_registry(reg_path)
    symbols = list(reg["market"]["symbols"])
    entry = next(e for e in reg["entries"] if e["id"] == "donchian_v21")
    strategy_fn = STRATEGIES[entry["strategy"]]
    params = dict(entry["params"])

    # 820 hourly bars (> 720 entry window) with distinct trends so we get both 0 and 1 targets.
    start = datetime(2026, 1, 1, 0, 0, tzinfo=timezone.utc)
    n_bars = 820
    # Force BTCUSDT to break out upward at the end (-> 1) and ETHUSDT to stay flat (-> 0).
    btc_closes = [100.0] * 750 + [100.0 + k * 0.5 for k in range(70)]
    eth_closes = [200.0] * n_bars
    fwd_dir = tmp_path / "forward"
    _write_synthetic_forward_candles(
        fwd_dir,
        symbols,
        start,
        n_bars,
        price_overrides={"BTCUSDT": btc_closes, "ETHUSDT": eth_closes},
    )

    loaded = {sym: forward.load_forward_candles(fwd_dir, sym, "1h") for sym in symbols}

    # Verify across multiple replay cutoffs that compute_entry_targets matches STRATEGIES directly
    # on every symbol without computing slow ml_v3.
    for cut in (725, 760, 800, 820):
        sliced = {sym: df.iloc[:cut] for sym, df in loaded.items()}
        bot_targets = compute_entry_targets(reg, "donchian_v21", sliced, symbols)
        for sym in symbols:
            expected = int(strategy_fn(sliced[sym], **params).iloc[-1])
            assert bot_targets[sym] == expected

    # End-to-end round check: run_round produces identical targets to Forward's strategy function.
    last_bar_open = loaded[symbols[0]].index[-1].to_pydatetime()
    now = last_bar_open + timedelta(hours=1, minutes=20)
    prices = {sym: Decimal(str(round(float(loaded[sym]["close"].iloc[-1]), 4))) for sym in symbols}
    ex = FakeExchange(
        prices=prices,
        balances={"USDT": Decimal("10000")},
        clock_fn=lambda: now,
    )
    ex.set_all_klines_for_bar(last_bar_open, prices)

    cfg = BotConfig(
        mode="testnet",
        base_url="https://testnet.binance.vision",
        registry_path=reg_path,
        forward_dir=fwd_dir,
        strategy_entry="donchian_v21",
        symbols=tuple(symbols),
        state_path=tmp_path / "state.json",
        journal_path=tmp_path / "journal.jsonl",
        lock_path=tmp_path / "bot.lock",
        budget_usdt_per_coin=Decimal("1000"),
        kill_switch=KillSwitchConfig(0.2795, 0.4678, 0.0838, floor_equity=3000.0),
    )
    cmd_init(cfg, ex, now_fn=lambda: now)
    res = run_round(cfg, ex, notifier=ListNotifier(), now_fn=lambda: now)
    assert res["status"] == "ok"
    assert res["targets"]["BTCUSDT"] == 1
    assert res["targets"]["ETHUSDT"] == 0
    for sym in symbols:
        assert res["targets"][sym] == int(strategy_fn(loaded[sym], **params).iloc[-1])
