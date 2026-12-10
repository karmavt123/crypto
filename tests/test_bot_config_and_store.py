"""Tests for bot config validation, live confirmation, process lock, atomic state, and secret redaction."""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
import json
from pathlib import Path
from unittest.mock import MagicMock

import pytest
import requests
import yaml

from crypto_bt.bot import __main__ as bot_main
from crypto_bt.bot.config import (
    Credentials,
    LIVE_CONFIRM_TEXT,
    LiveConfirmationError,
    MODE_BASE_URLS,
    default_repo_root,
    load_config,
    load_credentials,
    verify_live_confirmation,
)
from crypto_bt.bot.notify import ListNotifier, TelegramNotifier
from crypto_bt.bot.store import (
    Journal,
    LockBusyError,
    ProcessLock,
    atomic_write_text,
    dec_str,
    load_state,
    redact_text,
    save_state,
)


def _write_yaml(path: Path, data: dict) -> Path:
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    return path


def _minimal_cfg_dict(tmp_path: Path, mode: str = "dry-run") -> dict:
    return {
        "mode": mode,
        "registry_path": str(tmp_path / "reg.yaml"),
        "forward_dir": str(tmp_path / "fwd"),
        "strategy_entry": "donchian_v21",
        "symbols": ["BTCUSDT", "ETHUSDT"],
        "state_path": str(tmp_path / "state.json"),
        "journal_path": str(tmp_path / "journal.jsonl"),
        "lock_path": str(tmp_path / "bot.lock"),
        "budget_usdt_per_coin": 1000,
        "kill_switch": {
            "warn_dd": 0.2795,
            "stop_new_dd": 0.4678,
            "daily_loss_limit": 0.0838,
            "floor_equity": 1200.0,
            "flatten_on_fault": False,
            "flatten_on_day_halt": False,
        },
    }


def test_example_configs_load_with_hardcoded_urls() -> None:
    repo = default_repo_root()
    dry = load_config(repo / "configs" / "bot_dryrun.example.yaml", repo_root=repo)
    assert dry.mode == "dry-run"
    assert dry.base_url == "https://api.binance.com"
    assert dry.budget_usdt_per_coin == Decimal("1000")
    assert dry.kill_switch.warn_dd == pytest.approx(0.2795)
    assert dry.kill_switch.stop_new_dd == pytest.approx(0.4678)
    assert dry.kill_switch.daily_loss_limit == pytest.approx(0.0838)
    assert dry.kill_switch.floor_equity == pytest.approx(3000.0)
    assert dry.limits.buy_max_ledger_mult == Decimal("1.05")
    assert dry.limits.daily_buy_cap_mult == Decimal("2.0")
    assert dry.safety.skip_fault_hours == 24.0
    assert dry.safety.clock_skew_max_s == 5.0
    assert dry.safety.price_dev_max == Decimal("0.10")
    assert dry.paper.slippage == Decimal("0.0005")
    assert dry.paper.fee == Decimal("0.001")

    test_cfg = load_config(repo / "configs" / "bot_testnet.example.yaml", repo_root=repo)
    assert test_cfg.mode == "testnet"
    assert test_cfg.base_url == "https://testnet.binance.vision"


def test_config_rejects_custom_base_url_and_invalid_mode(tmp_path: Path) -> None:
    raw = _minimal_cfg_dict(tmp_path)
    raw["base_url"] = "https://evil.example.com"
    with pytest.raises(ValueError, match="base_url"):
        load_config(_write_yaml(tmp_path / "bad_url.yaml", raw))

    raw2 = _minimal_cfg_dict(tmp_path, mode="paper")
    with pytest.raises(ValueError, match="mode"):
        load_config(_write_yaml(tmp_path / "bad_mode.yaml", raw2))


def test_live_mode_refused_without_flag_and_exact_confirm_file(tmp_path: Path) -> None:
    confirm_file = tmp_path / "confirm.txt"
    raw = _minimal_cfg_dict(tmp_path, mode="live")
    raw["live_confirm_file"] = str(confirm_file)
    cfg = load_config(_write_yaml(tmp_path / "live.yaml", raw))
    assert cfg.base_url == MODE_BASE_URLS["live"]

    # Missing CLI flag even when file is valid
    confirm_file.write_text(LIVE_CONFIRM_TEXT + "\n", encoding="utf-8")
    with pytest.raises(LiveConfirmationError):
        verify_live_confirmation(cfg, live_confirmed_flag=False)

    # Missing file even when CLI flag is True
    confirm_file.unlink()
    with pytest.raises(LiveConfirmationError):
        verify_live_confirmation(cfg, live_confirmed_flag=True)

    # Wrong text in confirm file
    confirm_file.write_text("I start live trading", encoding="utf-8")
    with pytest.raises(LiveConfirmationError):
        verify_live_confirmation(cfg, live_confirmed_flag=True)

    # Exact text + CLI flag passes
    confirm_file.write_text(LIVE_CONFIRM_TEXT + "\n", encoding="utf-8")
    verify_live_confirmation(cfg, live_confirmed_flag=True)

    # Mode is never inferred from env vars (dry-run stays dry-run even with live keys in env)
    dry_cfg = load_config(_write_yaml(tmp_path / "dry.yaml", _minimal_cfg_dict(tmp_path, "dry-run")))
    creds = load_credentials(
        dry_cfg,
        env={"BINANCE_API_KEY": "live_key_123", "BINANCE_API_SECRET": "live_sec_456"},
    )
    assert dry_cfg.mode == "dry-run"
    assert creds.api_key == "" and creds.api_secret == ""


def test_key_file_inside_repo_refused_outside_accepted(tmp_path: Path) -> None:
    fake_repo = tmp_path / "repo"
    fake_repo.mkdir()
    inside_key = fake_repo / "secrets.env"
    inside_key.write_text("BINANCE_TESTNET_API_KEY=k1\nBINANCE_TESTNET_API_SECRET=s1\n", encoding="utf-8")

    raw_in = _minimal_cfg_dict(tmp_path, mode="testnet")
    raw_in["key_file"] = str(inside_key)
    with pytest.raises(ValueError, match="outside the repository"):
        load_config(_write_yaml(tmp_path / "in.yaml", raw_in), repo_root=fake_repo)

    outside_key = tmp_path / "outside_secrets.env"
    outside_key.write_text(
        "BINANCE_TESTNET_API_KEY=testkey_abc\n"
        "BINANCE_TESTNET_API_SECRET=testsec_xyz\n"
        "TELEGRAM_BOT_TOKEN=123456:ABCDEF_tok_secret_value_99\n"
        "TELEGRAM_CHAT_ID=987654321\n",
        encoding="utf-8",
    )
    raw_out = _minimal_cfg_dict(tmp_path, mode="testnet")
    raw_out["key_file"] = str(outside_key)
    cfg = load_config(_write_yaml(tmp_path / "out.yaml", raw_out), repo_root=fake_repo)
    creds = load_credentials(cfg, env={}, repo_root=fake_repo)
    assert creds.api_key == "testkey_abc"
    assert creds.api_secret == "testsec_xyz"
    assert creds.telegram_bot_token == "123456:ABCDEF_tok_secret_value_99"
    assert creds.telegram_chat_id == "987654321"
    assert "testkey_abc" not in repr(creds)
    assert "testsec_xyz" not in repr(creds)


def test_dec_str_never_scientific_notation() -> None:
    assert dec_str(Decimal("1E-7")) == "0.0000001"
    assert dec_str(Decimal("0.00000001")) == "0.00000001"
    assert dec_str(Decimal("1E+3")) == "1000"
    assert dec_str(Decimal("123.4500")) == "123.45"
    assert dec_str(Decimal("-0.000")) == "0"
    assert "e" not in dec_str(Decimal("1E-8")).lower()


def test_atomic_write_retries_on_windows_permission_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "state.json"
    real_replace = __import__("os").replace
    calls = {"n": 0}

    def flaky_replace(src, dst):
        calls["n"] += 1
        if calls["n"] < 3:
            raise PermissionError("simulated AV lock")
        return real_replace(src, dst)

    monkeypatch.setattr("crypto_bt.bot.store.os.replace", flaky_replace)
    sleeps: list[float] = []
    atomic_write_text(target, '{"ok": true}\n', sleep_fn=sleeps.append)
    assert calls["n"] == 3
    assert len(sleeps) == 2
    assert json.loads(target.read_text(encoding="utf-8")) == {"ok": True}

    save_state(target, {"val": Decimal("1E-7")}, sleep_fn=lambda _: None)
    assert load_state(target) == {"val": "0.0000001"}


def test_process_lock_blocks_second_holder(tmp_path: Path) -> None:
    lock_file = tmp_path / "bot.lock"
    lock1 = ProcessLock(lock_file)
    lock2 = ProcessLock(lock_file)
    with lock1:
        with pytest.raises(LockBusyError):
            lock2.acquire()
    # Released after exiting context manager
    with lock2:
        pass


def test_secrets_never_appear_in_journal_or_telegram_error_logs(tmp_path: Path) -> None:
    api_key = "SUPER_SECRET_API_KEY_999"
    api_secret = "SUPER_SECRET_API_SECRET_888"
    tg_token = "123456789:AAH_SUPER_SECRET_TELEGRAM_TOKEN_XYZ"
    secrets = (api_key, api_secret, tg_token)

    journal_path = tmp_path / "journal.jsonl"
    journal = Journal(journal_path, secrets=secrets)
    journal.write(
        "test_event",
        "2026-12-10T00:00:00+00:00",
        msg=f"leaked {api_key} and {api_secret}",
        nested={"url": f"https://api.telegram.org/bot{tg_token}/sendMessage"},
    )

    session = MagicMock(spec=requests.Session)
    session.post.side_effect = requests.ConnectionError(
        f"Failed posting to https://api.telegram.org/bot{tg_token}/sendMessage with {api_key}"
    )
    notifier = TelegramNotifier(
        tg_token,
        "12345",
        journal=journal,
        secrets=secrets,
        session=session,
        now_fn=lambda: datetime(2026, 12, 10, 0, 1, tzinfo=timezone.utc),
    )
    # Must swallow error and log redacted message
    notifier.send(f"Alert containing {api_secret}", level="ERROR")

    raw_text = journal_path.read_text(encoding="utf-8")
    for s in secrets:
        assert s not in raw_text
    assert "***" in raw_text
    assert "bot***" in raw_text
    assert redact_text(f"key={api_key}", secrets) == "key=***"


def test_journal_redacts_telegram_token_via_regex_without_secrets(tmp_path: Path) -> None:
    raw_token = "123456789:AAAAbbbbCCCCddddEEEE12345"
    journal_path = tmp_path / "journal_no_secrets.jsonl"
    journal = Journal(journal_path)
    journal.write(
        "notify_error",
        "2026-12-10T00:00:00+00:00",
        error=f"POST https://api.telegram.org/bot{raw_token}/sendMessage failed",
    )

    raw_text = journal_path.read_text(encoding="utf-8")
    assert raw_token not in raw_text
    assert "123456789" not in raw_text
    assert "AAAAbbbbCCCCddddEEEE12345" not in raw_text
    assert "https://api.telegram.org/bot***/sendMessage" in raw_text
    assert redact_text(f"err bot{raw_token} end", ()) == "err bot*** end"


def test_cli_run_notifies_redacted_error_without_masking_and_other_cmds_unchanged(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    cfg_path = _write_yaml(tmp_path / "cfg.yaml", _minimal_cfg_dict(tmp_path, mode="dry-run"))
    fake_creds = Credentials(
        api_key="KEY_SECRET_111",
        api_secret="SEC_SECRET_222",
        telegram_bot_token="987654321:ZZZZyyyyXXXXwwwwVVVV12345",
        telegram_chat_id="555",
    )
    monkeypatch.setattr(bot_main, "load_credentials", lambda cfg: fake_creds)
    monkeypatch.setattr(bot_main, "build_exchange", lambda cfg, creds: MagicMock())

    def boom_run(*args, **kwargs):
        raise RuntimeError(
            "boom KEY_SECRET_111 bot987654321:ZZZZyyyyXXXXwwwwVVVV12345"
        )

    monkeypatch.setattr(bot_main, "run_round", boom_run)

    # 1) `run` sends redacted ERROR alert, prints redacted error to stderr, returns 1.
    notif = ListNotifier()
    monkeypatch.setattr(bot_main, "build_notifier", lambda cfg, creds, journal: notif)
    rc = bot_main.main(["--config", str(cfg_path), "run"])
    err = capsys.readouterr().err
    assert rc == 1
    assert len(notif.messages) == 1
    level, alert_msg = notif.messages[0]
    assert level == "ERROR"
    assert "RuntimeError" in alert_msg and "boom" in alert_msg
    assert "KEY_SECRET_111" not in alert_msg
    assert "987654321:ZZZZyyyyXXXXwwwwVVVV12345" not in alert_msg
    assert "KEY_SECRET_111" not in err
    assert "987654321:ZZZZyyyyXXXXwwwwVVVV12345" not in err
    assert "RuntimeError" in err and "boom" in err

    # 2) Notifier failure must NOT mask the original exception on stderr or exit code.
    failing_notif = MagicMock()
    failing_notif.send.side_effect = OSError("telegram unreachable")
    monkeypatch.setattr(bot_main, "build_notifier", lambda cfg, creds, journal: failing_notif)
    rc2 = bot_main.main(["--config", str(cfg_path), "run"])
    err2 = capsys.readouterr().err
    assert rc2 == 1
    assert failing_notif.send.call_count == 1
    assert "RuntimeError" in err2 and "boom" in err2
    assert "telegram unreachable" not in err2

    # 3) Other commands (e.g. `init`) do NOT notify on exception.
    notif_init = ListNotifier()
    monkeypatch.setattr(bot_main, "build_notifier", lambda cfg, creds, journal: notif_init)

    def boom_init(*args, **kwargs):
        raise RuntimeError("init exploded")

    monkeypatch.setattr(bot_main, "cmd_init", boom_init)
    rc3 = bot_main.main(["--config", str(cfg_path), "init"])
    err3 = capsys.readouterr().err
    assert rc3 == 1
    assert notif_init.messages == []
    assert "init exploded" in err3
