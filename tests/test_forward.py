"""Offline tests for SPEC section 18 step F1 (forward test signal logging & reporting)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pytest
import yaml

from crypto_bt import cli, data, forward


SYMBOLS = ["SYMAUSDT", "SYMBUSDT"]
INTERVAL = "1h"


def _make_hourly_df(
    start_iso: str,
    n_bars: int,
    seed: int,
    base_price: float = 100.0,
) -> pd.DataFrame:
    """Create a deterministic, valid hourly OHLCV DataFrame with gentle oscillations."""
    rng = np.random.default_rng(seed)
    idx = pd.date_range(start_iso, periods=n_bars, freq="1h", tz="UTC")
    t = np.arange(n_bars, dtype=np.float64)
    # Combine a multi-day wave with small noise so breakout & SMA strategies generate trades.
    step_ret = 0.0025 * np.sin(2.0 * np.pi * t / 72.0) + rng.normal(0.0001, 0.004, size=n_bars)
    close = base_price * np.exp(np.cumsum(step_ret))
    open_ = np.empty_like(close)
    open_[0] = base_price
    open_[1:] = close[:-1]
    spread = rng.uniform(0.0005, 0.004, size=n_bars)
    high = np.maximum(open_, close) * (1.0 + spread)
    low = np.minimum(open_, close) * (1.0 - spread)
    volume = rng.uniform(50.0, 500.0, size=n_bars)
    quote_volume = volume * close
    trades = rng.integers(20, 400, size=n_bars, dtype=np.int64)

    df = pd.DataFrame(
        {
            "open": open_.astype("float64"),
            "high": high.astype("float64"),
            "low": low.astype("float64"),
            "close": close.astype("float64"),
            "volume": volume.astype("float64"),
            "quote_volume": quote_volume.astype("float64"),
            "trades": trades,
            "filled": np.zeros(n_bars, dtype=np.bool_),
        },
        index=idx,
    )
    df.index.name = "open_time"
    data.validate(df, interval=INTERVAL)
    return df


def _df_to_kline_rows(df: pd.DataFrame) -> list[list[Any]]:
    rows: list[list[Any]] = []
    for ts, r in df.iterrows():
        open_ms = int(pd.Timestamp(ts).timestamp() * 1000)
        close_ms = open_ms + 3_600_000 - 1
        rows.append(
            [
                open_ms,
                float(r["open"]),
                float(r["high"]),
                float(r["low"]),
                float(r["close"]),
                float(r["volume"]),
                close_ms,
                float(r["quote_volume"]),
                int(r["trades"]),
                0.0,
                0.0,
                "0",
            ]
        )
    return rows


def _make_registry_dict(
    symbols: list[str] | None = None,
    entries: list[dict[str, Any]] | None = None,
    n_registered: int | None = None,
    forward_days_required: int = 92,
    max_gap_bars: int = 6,
) -> dict[str, Any]:
    syms = list(SYMBOLS if symbols is None else symbols)
    ents = (
        [
            {"id": "bh", "strategy": "buy_hold", "params": {}},
            {
                "id": "donchian_small",
                "strategy": "donchian",
                "params": {"n_entry": 24, "n_exit": 12, "band": 0.0},
            },
            {
                "id": "sma_small",
                "strategy": "sma_cross",
                "params": {"fast": 6, "slow": 24, "band": 0.005},
            },
        ]
        if entries is None
        else entries
    )
    n_reg = (len(ents) - 1) if n_registered is None else n_registered
    return {
        "registry_version": 1,
        "label": "information, not a gate",
        "n_registered": n_reg,
        "market": {"symbols": syms, "interval": INTERVAL},
        "costs": {"fee_per_side": 0.001, "slippage_per_side": 0.0005},
        "capital": {"initial_usdt": 1000},
        "forward_days_required": forward_days_required,
        "max_gap_bars": max_gap_bars,
        "entries": ents,
    }


def _write_registry(path: Path, reg: dict[str, Any]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(reg, sort_keys=False), encoding="utf-8")
    return path


def _write_source_processed(source_data_dir: Path, dfs: dict[str, pd.DataFrame]) -> None:
    proc = source_data_dir / "processed"
    proc.mkdir(parents=True, exist_ok=True)
    for sym, df in dfs.items():
        df.to_parquet(proc / f"{sym}_{INTERVAL}.parquet")


def _good_git_info() -> dict[str, Any]:
    return {"commit": "deadbeef1234", "dirty": False, "registry_committed": True}


def _make_exchange_fetcher(
    exchange_dfs: dict[str, pd.DataFrame],
    now_box: list[datetime],
    drop_timestamps: dict[str, set[pd.Timestamp]] | None = None,
) -> forward.Fetcher:
    drops = drop_timestamps or {}

    def _fetcher(symbol: str, interval: str, start_iso: str) -> list[list[Any]]:
        assert interval == INTERVAL
        start_ts = pd.Timestamp(start_iso)
        if start_ts.tzinfo is None:
            start_ts = start_ts.tz_localize("UTC")
        else:
            start_ts = start_ts.tz_convert("UTC")
        now_ts = pd.Timestamp(now_box[0])
        if now_ts.tzinfo is None:
            now_ts = now_ts.tz_localize("UTC")
        else:
            now_ts = now_ts.tz_convert("UTC")

        df = exchange_dfs[symbol]
        # Serve all bars that have opened on or before now (including an in-progress last bar).
        sub = df.loc[(df.index >= start_ts) & (df.index <= now_ts)]
        if symbol in drops:
            sub = sub.loc[~sub.index.isin(drops[symbol])]
        return _df_to_kline_rows(sub)

    return _fetcher


def _setup_env(
    tmp_path: Path,
    warmup_bars: int = 72,
    forward_bars: int = 48,
    start_iso: str = "2026-12-01T00:00:00Z",
) -> tuple[Path, Path, Path, dict[str, pd.DataFrame], pd.Timestamp]:
    total_bars = warmup_bars + forward_bars
    exchange_dfs = {
        SYMBOLS[0]: _make_hourly_df(start_iso, total_bars, seed=101, base_price=100.0),
        SYMBOLS[1]: _make_hourly_df(start_iso, total_bars, seed=202, base_price=50.0),
    }
    source_dfs = {sym: df.iloc[:warmup_bars].copy() for sym, df in exchange_dfs.items()}
    source_dir = tmp_path / "src_data"
    _write_source_processed(source_dir, source_dfs)

    reg_path = _write_registry(tmp_path / "forward_registry.yaml", _make_registry_dict())
    fwd_dir = tmp_path / "forward"
    t0 = exchange_dfs[SYMBOLS[0]].index[warmup_bars]
    return reg_path, fwd_dir, source_dir, exchange_dfs, t0


# 1. init writes candles/state, t0 is ceil-hour, refuses second init, refuses uncommitted registry.
def test_init_creates_state_and_candles_and_enforces_guards(tmp_path: Path) -> None:
    reg_path, fwd_dir, source_dir, _, t0 = _setup_env(tmp_path, warmup_bars=48, forward_bars=12)

    # Check forward_t0 exact hour vs fractional hour.
    exact = datetime(2026, 12, 3, 0, 0, 0, tzinfo=timezone.utc)
    assert forward.forward_t0(exact) == pd.Timestamp("2026-12-03T00:00:00Z")
    fractional = datetime(2026, 12, 3, 0, 15, 30, tzinfo=timezone.utc)
    assert forward.forward_t0(fractional) == pd.Timestamp("2026-12-03T01:00:00Z")

    # Uncommitted registry must be refused without creating state.json.
    uncommitted_dir = tmp_path / "forward_uncommitted"
    with pytest.raises(RuntimeError, match="committed"):
        forward.init(
            reg_path,
            uncommitted_dir,
            source_data_dir=source_dir,
            now=t0 - timedelta(minutes=20),
            git_info=lambda: {"commit": "abc", "dirty": True, "registry_committed": False},
        )
    assert not (uncommitted_dir / "state.json").exists()

    # Valid init with fractional time 20 minutes before t0 -> t0 ceils to exact t0.
    init_now = (t0 - timedelta(minutes=20)).to_pydatetime()
    state = forward.init(
        reg_path,
        fwd_dir,
        source_data_dir=source_dir,
        now=init_now,
        git_info=_good_git_info,
    )
    assert state["t0_utc"] == t0.isoformat()
    assert state["registry_sha256"] == forward.registry_sha256(reg_path)
    assert state["git_commit"] == "deadbeef1234"
    assert state["git_dirty"] is False
    assert state["symbols"] == SYMBOLS
    assert state["interval"] == INTERVAL
    assert state["label"] == "information, not a gate"
    assert (fwd_dir / "state.json").exists()

    for sym in SYMBOLS:
        p = fwd_dir / "candles" / f"{sym}_{INTERVAL}.parquet"
        assert p.exists()
        df = forward.load_forward_candles(fwd_dir, sym, INTERVAL)
        assert len(df) == 48
        assert "filled" in df.columns

    # Second init must be refused.
    with pytest.raises(RuntimeError, match="already initialized"):
        forward.init(
            reg_path,
            fwd_dir,
            source_data_dir=source_dir,
            now=init_now,
            git_info=_good_git_info,
        )


# 2. Repeatable: two update calls with the same now -> new_bars 0, bytes unchanged, no extra signal line.
def test_update_is_idempotent(tmp_path: Path) -> None:
    reg_path, fwd_dir, source_dir, exchange_dfs, t0 = _setup_env(tmp_path)
    forward.init(reg_path, fwd_dir, source_data_dir=source_dir, now=t0, git_info=_good_git_info)

    now1 = (t0 + timedelta(hours=4, minutes=10)).to_pydatetime()
    fetcher = _make_exchange_fetcher(exchange_dfs, [now1])

    st1 = forward.update(reg_path, fwd_dir, fetcher=fetcher, now=now1, git_commit="deadbeef1234")
    assert all(s["status"] == "ok" and s["new_bars"] == 4 for s in st1)

    bytes_before = {
        sym: (fwd_dir / "candles" / f"{sym}_{INTERVAL}.parquet").read_bytes() for sym in SYMBOLS
    }
    sig_lines_before = (fwd_dir / "signals.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(sig_lines_before) == 1
    sig_payload = json.loads(sig_lines_before[0])
    assert sig_payload["git_commit"] == "deadbeef1234"
    assert set(sig_payload["targets"].keys()) == {"bh", "donchian_small", "sma_small"}

    # Second call with the exact same now: nothing new.
    st2 = forward.update(reg_path, fwd_dir, fetcher=fetcher, now=now1, git_commit="deadbeef1234")
    assert all(s["status"] == "ok" and s["new_bars"] == 0 for s in st2)

    bytes_after = {
        sym: (fwd_dir / "candles" / f"{sym}_{INTERVAL}.parquet").read_bytes() for sym in SYMBOLS
    }
    assert bytes_after == bytes_before
    sig_lines_after = (fwd_dir / "signals.jsonl").read_text(encoding="utf-8").splitlines()
    assert sig_lines_after == sig_lines_before


# 3. Closed candles only: row whose close_time >= now is not stored.
def test_update_ignores_unclosed_candles(tmp_path: Path) -> None:
    reg_path, fwd_dir, source_dir, exchange_dfs, t0 = _setup_env(tmp_path)
    forward.init(reg_path, fwd_dir, source_data_dir=source_dir, now=t0, git_info=_good_git_info)

    # Bar at t0 closes at t0 + 59m59.999s; bar at t0 + 1h closes at t0 + 1h59m59.999s.
    # At now = t0 + 1h30m, bar t0 is closed and bar t0 + 1h is unclosed.
    now_mid = (t0 + timedelta(hours=1, minutes=30)).to_pydatetime()

    def _fetcher_with_unclosed(symbol: str, interval: str, start_iso: str) -> list[list[Any]]:
        sub = exchange_dfs[symbol].loc[(exchange_dfs[symbol].index >= t0) & (exchange_dfs[symbol].index <= t0 + timedelta(hours=1))]
        return _df_to_kline_rows(sub)

    statuses = forward.update(reg_path, fwd_dir, fetcher=_fetcher_with_unclosed, now=now_mid)
    assert all(s["new_bars"] == 1 for s in statuses)
    for sym in SYMBOLS:
        df = forward.load_forward_candles(fwd_dir, sym, INTERVAL)
        assert df.index[-1] == t0

    # Exact boundary: close_time_ms == now_ms must also be excluded.
    next_bar_ts = t0 + timedelta(hours=1)
    exact_close_now = (
        next_bar_ts + pd.Timedelta(hours=1) - pd.Timedelta(milliseconds=1)
    ).to_pydatetime()
    statuses_boundary = forward.update(
        reg_path, fwd_dir, fetcher=_fetcher_with_unclosed, now=exact_close_now
    )
    assert all(s["new_bars"] == 0 for s in statuses_boundary)
    for sym in SYMBOLS:
        df = forward.load_forward_candles(fwd_dir, sym, INTERVAL)
        assert df.index[-1] == t0


# 4. Catch-up equals continuous over 10 hours.
def test_catchup_equals_continuous(tmp_path: Path) -> None:
    reg_path, _, source_dir, exchange_dfs, t0 = _setup_env(tmp_path)
    fwd_cont = tmp_path / "fwd_cont"
    fwd_catch = tmp_path / "fwd_catch"

    forward.init(reg_path, fwd_cont, source_data_dir=source_dir, now=t0, git_info=_good_git_info)
    forward.init(reg_path, fwd_catch, source_data_dir=source_dir, now=t0, git_info=_good_git_info)

    now_box = [t0.to_pydatetime()]
    fetcher = _make_exchange_fetcher(exchange_dfs, now_box)

    for h in range(1, 11):
        now_box[0] = (t0 + timedelta(hours=h, minutes=10)).to_pydatetime()
        st = forward.update(reg_path, fwd_cont, fetcher=fetcher, now=now_box[0])
        assert all(s["status"] == "ok" and s["new_bars"] == 1 for s in st)

    # Single catch-up update at hour 10.
    now_end = (t0 + timedelta(hours=10, minutes=10)).to_pydatetime()
    now_box[0] = now_end
    st_catch = forward.update(reg_path, fwd_catch, fetcher=fetcher, now=now_end)
    assert all(s["status"] == "ok" and s["new_bars"] == 10 for s in st_catch)

    reg = forward.load_registry(reg_path)
    candles_cont = {sym: forward.load_forward_candles(fwd_cont, sym, INTERVAL) for sym in SYMBOLS}
    candles_catch = {sym: forward.load_forward_candles(fwd_catch, sym, INTERVAL) for sym in SYMBOLS}

    for sym in SYMBOLS:
        pd.testing.assert_frame_equal(candles_cont[sym], candles_catch[sym])

    sim_cont = forward.simulate(reg, candles_cont, t0)
    sim_catch = forward.simulate(reg, candles_catch, t0)
    for entry in reg["entries"]:
        eid = entry["id"]
        pd.testing.assert_series_equal(
            sim_cont[eid]["portfolio_equity"],
            sim_catch[eid]["portfolio_equity"],
        )


# 5. No look-ahead: truncating candles at cut points gives identical positions before the cut.
def test_compute_positions_no_lookahead(tmp_path: Path) -> None:
    reg_path, _, _, exchange_dfs, _ = _setup_env(tmp_path, warmup_bars=72, forward_bars=88)
    reg = forward.load_registry(reg_path)
    full_pos = forward.compute_positions(reg, exchange_dfs)

    for cut in (30, 50, 72, 95, 120, 159):
        trunc_candles = {sym: df.iloc[:cut].copy() for sym, df in exchange_dfs.items()}
        trunc_pos = forward.compute_positions(reg, trunc_candles)
        for entry in reg["entries"]:
            eid = entry["id"]
            for sym in SYMBOLS:
                pd.testing.assert_series_equal(
                    trunc_pos[eid][sym],
                    full_pos[eid][sym].iloc[:cut],
                )


# 6. Registry locked: modifying registry after init makes update and report raise.
def test_registry_locked_after_init(tmp_path: Path) -> None:
    reg_path, fwd_dir, source_dir, exchange_dfs, t0 = _setup_env(tmp_path)
    forward.init(reg_path, fwd_dir, source_data_dir=source_dir, now=t0, git_info=_good_git_info)

    # Modify registry file bytes.
    reg_path.write_text(reg_path.read_text(encoding="utf-8") + "# tampered\n", encoding="utf-8")

    now1 = (t0 + timedelta(hours=2, minutes=10)).to_pydatetime()
    fetcher = _make_exchange_fetcher(exchange_dfs, [now1])

    with pytest.raises(RuntimeError, match="SHA-256 mismatch"):
        forward.update(reg_path, fwd_dir, fetcher=fetcher, now=now1)

    with pytest.raises(RuntimeError, match="SHA-256 mismatch"):
        forward.report(reg_path, fwd_dir, now=now1)


def test_registry_sha256_ignores_line_endings(tmp_path: Path) -> None:
    text = yaml.safe_dump(_make_registry_dict(), sort_keys=False)
    lf = tmp_path / "lf.yaml"
    crlf = tmp_path / "crlf.yaml"
    cr = tmp_path / "cr.yaml"
    lf.write_bytes(text.encode())
    crlf.write_bytes(text.replace("\n", "\r\n").encode())
    cr.write_bytes(text.replace("\n", "\r").encode())
    assert forward.registry_sha256(lf) == forward.registry_sha256(crlf) == forward.registry_sha256(cr)

    changed = tmp_path / "changed.yaml"
    changed.write_bytes(text.replace("n_entry: 24", "n_entry: 25").encode())
    assert "n_entry: 24" in text
    assert forward.registry_sha256(changed) != forward.registry_sha256(lf)


def test_update_accepts_registry_converted_to_crlf(tmp_path: Path) -> None:
    reg_path, fwd_dir, source_dir, exchange_dfs, t0 = _setup_env(tmp_path)
    forward.init(reg_path, fwd_dir, source_data_dir=source_dir, now=t0, git_info=_good_git_info)
    reg_path.write_bytes(reg_path.read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n"))

    now1 = (t0 + timedelta(hours=2, minutes=10)).to_pydatetime()
    results = forward.update(reg_path, fwd_dir, fetcher=_make_exchange_fetcher(exchange_dfs, [now1]), now=now1)
    assert all(r["status"] == "ok" for r in results)

    reg_path.write_bytes(reg_path.read_bytes().replace(b"n_entry: 24", b"n_entry: 25"))
    with pytest.raises(RuntimeError, match="SHA-256 mismatch"):
        forward.update(reg_path, fwd_dir, fetcher=_make_exchange_fetcher(exchange_dfs, [now1]), now=now1)


# 7. data/processed untouched: sha256 of every source processed file unchanged before/after.
def test_source_processed_dir_untouched(tmp_path: Path) -> None:
    reg_path, fwd_dir, source_dir, exchange_dfs, t0 = _setup_env(tmp_path)
    proc_dir = source_dir / "processed"
    hashes_before = {p.name: data.file_sha256(p) for p in sorted(proc_dir.iterdir())}

    forward.init(reg_path, fwd_dir, source_data_dir=source_dir, now=t0, git_info=_good_git_info)
    now1 = (t0 + timedelta(hours=12, minutes=10)).to_pydatetime()
    forward.update(
        reg_path,
        fwd_dir,
        fetcher=_make_exchange_fetcher(exchange_dfs, [now1]),
        now=now1,
    )
    forward.report(reg_path, fwd_dir, now=now1, n_boot=50)

    hashes_after = {p.name: data.file_sha256(p) for p in sorted(proc_dir.iterdir())}
    assert hashes_after == hashes_before


# 8. Gap handling: > max_gap_bars -> warning + filled; <= max_gap_bars -> ok + filled.
def test_gap_warning_and_ok(tmp_path: Path) -> None:
    reg_path, _, source_dir, exchange_dfs, t0 = _setup_env(tmp_path)

    # Case A: 8 consecutive missing hours (> max_gap_bars=6) -> warning, filled bars inserted.
    fwd_warn = tmp_path / "fwd_warn"
    forward.init(reg_path, fwd_warn, source_data_dir=source_dir, now=t0, git_info=_good_git_info)
    missing_8 = {t0 + pd.Timedelta(hours=h) for h in range(1, 9)}
    now_warn = (t0 + timedelta(hours=11, minutes=10)).to_pydatetime()
    fetcher_8 = _make_exchange_fetcher(exchange_dfs, [now_warn], drop_timestamps={SYMBOLS[0]: missing_8})

    st_warn = forward.update(reg_path, fwd_warn, fetcher=fetcher_8, now=now_warn)
    by_sym = {s["symbol"]: s for s in st_warn}
    assert by_sym[SYMBOLS[0]]["status"] == "warning"
    assert by_sym[SYMBOLS[0]]["filled_new"] == 8
    assert by_sym[SYMBOLS[0]]["new_bars"] == 11
    assert by_sym[SYMBOLS[0]]["error"] is not None
    assert by_sym[SYMBOLS[1]]["status"] == "ok"
    assert by_sym[SYMBOLS[1]]["filled_new"] == 0

    df_warn = forward.load_forward_candles(fwd_warn, SYMBOLS[0], INTERVAL)
    for ts in missing_8:
        assert bool(df_warn.loc[ts, "filled"]) is True
        assert float(df_warn.loc[ts, "volume"]) == 0.0

    # Subsequent normal update preserves previously filled=True flags unchanged.
    now_next = (t0 + timedelta(hours=12, minutes=10)).to_pydatetime()
    fetcher_next = _make_exchange_fetcher(exchange_dfs, [now_next], drop_timestamps={SYMBOLS[0]: missing_8})
    st_next = forward.update(reg_path, fwd_warn, fetcher=fetcher_next, now=now_next)
    assert all(s["status"] == "ok" and s["new_bars"] == 1 and s["filled_new"] == 0 for s in st_next)
    df_warn2 = forward.load_forward_candles(fwd_warn, SYMBOLS[0], INTERVAL)
    for ts in missing_8:
        assert bool(df_warn2.loc[ts, "filled"]) is True

    # Case B: 2 consecutive missing hours (<= max_gap_bars=6) -> ok, filled bars inserted.
    fwd_ok = tmp_path / "fwd_ok"
    forward.init(reg_path, fwd_ok, source_data_dir=source_dir, now=t0, git_info=_good_git_info)
    missing_2 = {t0 + pd.Timedelta(hours=h) for h in range(1, 3)}
    now_ok = (t0 + timedelta(hours=5, minutes=10)).to_pydatetime()
    fetcher_2 = _make_exchange_fetcher(exchange_dfs, [now_ok], drop_timestamps={SYMBOLS[0]: missing_2})

    st_ok = forward.update(reg_path, fwd_ok, fetcher=fetcher_2, now=now_ok)
    by_sym_ok = {s["symbol"]: s for s in st_ok}
    assert by_sym_ok[SYMBOLS[0]]["status"] == "ok"
    assert by_sym_ok[SYMBOLS[0]]["filled_new"] == 2
    assert by_sym_ok[SYMBOLS[0]]["error"] is None
    df_ok = forward.load_forward_candles(fwd_ok, SYMBOLS[0], INTERVAL)
    for ts in missing_2:
        assert bool(df_ok.loc[ts, "filled"]) is True


# 9. simulate: first position flat; with bh first fill is at second forward bar's open.
def test_simulate_first_position_flat_and_bh_first_fill(tmp_path: Path) -> None:
    reg_path, _, _, exchange_dfs, t0 = _setup_env(tmp_path, warmup_bars=48, forward_bars=24)
    reg = forward.load_registry(reg_path)
    initial = float(reg["capital"]["initial_usdt"])

    sim = forward.simulate(reg, exchange_dfs, t0, cost_mult=1.0)
    bh_res = sim["bh"]

    expected_keys = {
        "symbol_equities",
        "symbol_trades",
        "symbol_metrics",
        "portfolio_equity",
        "portfolio_trades",
        "portfolio_metrics",
    }
    assert set(bh_res.keys()) == expected_keys

    for sym in SYMBOLS:
        fwd_df = exchange_dfs[sym].loc[exchange_dfs[sym].index >= t0]
        eq = bh_res["symbol_equities"][sym]
        trades = bh_res["symbol_trades"][sym]

        # First forward bar is flat (equity == initial).
        assert eq.index[0] == t0
        assert float(eq.iloc[0]) == pytest.approx(initial)

        # Engine executes signal[0] (at t0) on open[1] (second forward bar).
        assert len(trades) == 1
        assert trades[0]["side"] == "buy"
        assert trades[0]["index"] == 1
        assert trades[0]["date"] == fwd_df.index[1].isoformat()
        assert float(trades[0]["price"]) == pytest.approx(float(fwd_df["open"].iloc[1]))

    # Less than 2 forward bars -> empty result.
    last_bar = exchange_dfs[SYMBOLS[0]].index[-1]
    sim_short = forward.simulate(reg, exchange_dfs, last_bar, cost_mult=1.0)
    for sym in SYMBOLS:
        assert sim_short["bh"]["symbol_equities"][sym].empty
        assert sim_short["bh"]["symbol_trades"][sym] == []
    assert sim_short["bh"]["portfolio_equity"].empty


# 10. report before day 92, after day 92, and with < 2 forward bars.
def test_report_before_and_after_92_days(tmp_path: Path) -> None:
    # A. Before day 92 (and also 0 forward bars right after init).
    reg_path, fwd_dir, source_dir, exchange_dfs, t0 = _setup_env(
        tmp_path / "short", warmup_bars=48, forward_bars=120
    )
    forward.init(reg_path, fwd_dir, source_data_dir=source_dir, now=t0, git_info=_good_git_info)

    md_empty, data_empty = forward.report(reg_path, fwd_dir, now=t0, n_boot=50)
    assert "not enough forward data" in md_empty
    assert data_empty["has_enough_data"] is False

    now_5d = (t0 + timedelta(days=5, minutes=10)).to_pydatetime()
    forward.update(
        reg_path,
        fwd_dir,
        fetcher=_make_exchange_fetcher(exchange_dfs, [now_5d]),
        now=now_5d,
    )
    md_pre, data_pre = forward.report(
        reg_path, fwd_dir, now=now_5d, seed=42, n_boot=100, mean_block=5
    )
    assert "information, not a gate" in md_pre
    assert "N = 2" in md_pre
    assert "needs 92 days" in md_pre
    assert data_pre["bootstrap_ci"] is None
    assert "needs 92 days" in data_pre["bootstrap_ci_status"]
    assert Path(data_pre["report_md_path"]).exists()
    assert Path(data_pre["report_json_path"]).exists()
    # Verify JSON is strict and readable.
    loaded_json = json.loads(Path(data_pre["report_json_path"]).read_text(encoding="utf-8"))
    assert loaded_json["n_registered"] == 2

    # B. After day 92 (95 days of forward hourly data = 2280 bars after t0).
    reg_path_l, fwd_dir_l, source_dir_l, exchange_dfs_l, t0_l = _setup_env(
        tmp_path / "long", warmup_bars=48, forward_bars=95 * 24
    )
    forward.init(
        reg_path_l, fwd_dir_l, source_data_dir=source_dir_l, now=t0_l, git_info=_good_git_info
    )
    now_95d = (t0_l + timedelta(days=95, minutes=10)).to_pydatetime()
    forward.update(
        reg_path_l,
        fwd_dir_l,
        fetcher=_make_exchange_fetcher(exchange_dfs_l, [now_95d]),
        now=now_95d,
    )
    md_post, data_post = forward.report(
        reg_path_l, fwd_dir_l, now=now_95d, seed=42, n_boot=200, mean_block=10
    )
    assert "information, not a gate" in md_post
    assert "N = 2" in md_post
    assert "needs 92 days" not in md_post
    assert data_post["days_elapsed"] >= 92.0
    assert data_post["bootstrap_ci_status"] == "computed"
    ci_map = data_post["bootstrap_ci"]
    assert isinstance(ci_map, dict)
    assert set(ci_map.keys()) == {"donchian_small", "sma_small"}
    for eid in ("donchian_small", "sma_small"):
        ci = ci_map[eid]
        assert ci["point"] is not None
        assert ci["ci_low"] is not None and ci["ci_high"] is not None
        assert ci["ci_low"] <= ci["ci_high"]
        gate = data_post["entries"][eid]["gate"]
        assert set(gate["checks"].keys()) == {"h1", "h2", "h3", "h4"}


# 11. load_registry rejects invalid registries and accepts frozen configs/forward_registry.yaml.
def test_load_registry_validation(tmp_path: Path) -> None:
    # Real frozen registry in repo must validate cleanly.
    repo_reg = Path(__file__).resolve().parents[1] / "configs" / "forward_registry.yaml"
    loaded_real = forward.load_registry(repo_reg)
    assert loaded_real["n_registered"] == 4
    assert [e["id"] for e in loaded_real["entries"]] == [
        "bh",
        "donchian_v21",
        "sma_v21",
        "rsi_v21",
        "ml_v3",
    ]

    # Duplicate ids.
    dup_reg = _make_registry_dict(
        entries=[
            {"id": "bh", "strategy": "buy_hold", "params": {}},
            {"id": "dup", "strategy": "donchian", "params": {"n_entry": 24, "n_exit": 12, "band": 0.0}},
            {"id": "dup", "strategy": "sma_cross", "params": {"fast": 6, "slow": 24, "band": 0.0}},
        ]
    )
    with pytest.raises(ValueError, match="Duplicate"):
        forward.load_registry(_write_registry(tmp_path / "dup.yaml", dup_reg))

    # Unknown strategy.
    unk_reg = _make_registry_dict(
        entries=[
            {"id": "bh", "strategy": "buy_hold", "params": {}},
            {"id": "x", "strategy": "does_not_exist", "params": {}},
        ]
    )
    with pytest.raises(ValueError, match="Unknown strategy"):
        forward.load_registry(_write_registry(tmp_path / "unk.yaml", unk_reg))

    # Invalid params (n_exit >= n_entry filtered out by expand_grid).
    bad_params_reg = _make_registry_dict(
        entries=[
            {"id": "bh", "strategy": "buy_hold", "params": {}},
            {"id": "bad_d", "strategy": "donchian", "params": {"n_entry": 12, "n_exit": 24, "band": 0.0}},
        ]
    )
    with pytest.raises(ValueError, match="Invalid|rejected"):
        forward.load_registry(_write_registry(tmp_path / "bad_params.yaml", bad_params_reg))

    # Missing required params (empty params for sma_cross).
    missing_params_reg = _make_registry_dict(
        entries=[
            {"id": "bh", "strategy": "buy_hold", "params": {}},
            {"id": "bad_s", "strategy": "sma_cross", "params": {}},
        ]
    )
    with pytest.raises(ValueError):
        forward.load_registry(_write_registry(tmp_path / "missing_params.yaml", missing_params_reg))

    # Missing bh.
    no_bh_reg = _make_registry_dict(
        entries=[
            {"id": "d1", "strategy": "donchian", "params": {"n_entry": 24, "n_exit": 12, "band": 0.0}},
        ]
    )
    with pytest.raises(ValueError, match="buy_hold"):
        forward.load_registry(_write_registry(tmp_path / "no_bh.yaml", no_bh_reg))

    # buy_hold with wrong id.
    wrong_bh_id = _make_registry_dict(
        entries=[
            {"id": "baseline", "strategy": "buy_hold", "params": {}},
            {"id": "d1", "strategy": "donchian", "params": {"n_entry": 24, "n_exit": 12, "band": 0.0}},
        ]
    )
    with pytest.raises(ValueError, match="bh"):
        forward.load_registry(_write_registry(tmp_path / "wrong_bh.yaml", wrong_bh_id))


def test_update_one_failing_symbol_and_cli_subcommands(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    reg_path, fwd_dir, source_dir, exchange_dfs, t0 = _setup_env(tmp_path)

    # CLI forward-update before init -> prints Error to stderr, returns 1.
    rc_uninit = cli.main(["forward-update", "--registry", str(reg_path), "--dir", str(fwd_dir)])
    assert rc_uninit == 1
    assert "Error:" in capsys.readouterr().err

    forward.init(reg_path, fwd_dir, source_data_dir=source_dir, now=t0, git_info=_good_git_info)
    now1 = (t0 + timedelta(hours=3, minutes=10)).to_pydatetime()
    base_fetcher = _make_exchange_fetcher(exchange_dfs, [now1])

    def _flaky_fetcher(symbol: str, interval: str, start_iso: str) -> list[list[Any]]:
        if symbol == SYMBOLS[0]:
            raise OSError("simulated outage")
        return base_fetcher(symbol, interval, start_iso)

    real_update = forward.update
    monkeypatch.setattr(
        forward,
        "update",
        lambda registry_path, forward_dir: real_update(
            registry_path, forward_dir, fetcher=_flaky_fetcher, now=now1
        ),
    )
    rc_err = cli.main(["forward-update", "--registry", str(reg_path), "--dir", str(fwd_dir)])
    out_err = capsys.readouterr().out
    assert rc_err == 1
    assert f"{SYMBOLS[0]}: error" in out_err
    assert f"{SYMBOLS[1]}: ok" in out_err

    # Next run with healthy fetcher returns 0.
    monkeypatch.setattr(
        forward,
        "update",
        lambda registry_path, forward_dir: real_update(
            registry_path, forward_dir, fetcher=base_fetcher, now=now1
        ),
    )
    rc_ok = cli.main(["forward-update", "--registry", str(reg_path), "--dir", str(fwd_dir)])
    assert rc_ok == 0
    capsys.readouterr()

    # CLI forward-report prints path of written report and returns 0.
    rc_rep = cli.main(["forward-report", "--registry", str(reg_path), "--dir", str(fwd_dir)])
    rep_out = capsys.readouterr().out.strip()
    assert rc_rep == 0
    assert Path(rep_out).exists()
    assert rep_out.endswith(".md")


def test_ml_walkforward_optional(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    pytest.importorskip("sklearn")
    monkeypatch.setenv("CRYPTO_BT_ML_CACHE", "off")

    sym = "MLTESTUSDT"
    # ~3.6 months of hourly data: 1200-bar SMA warm-up + >=200 training rows + ~2 weeks forward.
    n_bars = 2600
    df = _make_hourly_df("2026-01-01T00:00:00Z", n_bars, seed=77, base_price=100.0)
    reg = _make_registry_dict(
        symbols=[sym],
        entries=[
            {"id": "bh", "strategy": "buy_hold", "params": {}},
            {
                "id": "ml_small",
                "strategy": "ml_walkforward",
                "params": {
                    "model": "logit_l2",
                    "H": 24,
                    "p_in": 0.55,
                    "p_out": 0.50,
                    "min_history_months": 3,
                },
            },
        ],
        n_registered=1,
    )
    reg_path = _write_registry(tmp_path / "ml_reg.yaml", reg)
    loaded_reg = forward.load_registry(reg_path)
    candles = {sym: df}
    pos = forward.compute_positions(loaded_reg, candles)
    assert set(pos["ml_small"][sym].unique()).issubset({0, 1})

    t0 = df.index[2400]
    sim = forward.simulate(loaded_reg, candles, t0)
    assert len(sim["ml_small"]["portfolio_equity"]) == n_bars - 2400
