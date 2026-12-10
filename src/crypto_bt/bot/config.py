"""Bot configuration loading, validation, mode URL mapping, and credential resolution."""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
import json
import math
import os
from pathlib import Path
from typing import Any, Mapping

import yaml

from crypto_bt.killswitch import KillSwitchConfig

VALID_MODES = ("dry-run", "testnet", "live")

MODE_BASE_URLS: dict[str, str] = {
    "dry-run": "https://api.binance.com",
    "testnet": "https://testnet.binance.vision",
    "live": "https://api.binance.com",
}

LIVE_CONFIRM_TEXT = "I, Khoa, start live trading"


class LiveConfirmationError(PermissionError):
    """Raised when live mode is requested without both CLI flag and confirmation file."""


def _to_decimal(val: Any, name: str) -> Decimal:
    if isinstance(val, bool) or val is None:
        raise ValueError(f"{name} must be a finite number, got {val!r}")
    try:
        d = Decimal(str(val))
    except (InvalidOperation, ValueError) as exc:
        raise ValueError(f"{name} must be a valid decimal number, got {val!r}") from exc
    if not d.is_finite():
        raise ValueError(f"{name} must be finite, got {val!r}")
    return d


def _to_pos_float(val: Any, name: str) -> float:
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        raise ValueError(f"{name} must be a positive number, got {val!r}")
    f = float(val)
    if not math.isfinite(f) or f <= 0.0:
        raise ValueError(f"{name} must be a positive finite number, got {val!r}")
    return f


def _to_pos_int(val: Any, name: str) -> int:
    if isinstance(val, bool) or not isinstance(val, int) or val <= 0:
        raise ValueError(f"{name} must be a positive integer, got {val!r}")
    return int(val)


def default_repo_root() -> Path:
    """Return the repository root inferred from this module's location."""
    # .../src/crypto_bt/bot/config.py -> parents[3] is repo root
    return Path(__file__).resolve().parents[3]


@dataclass(frozen=True)
class LimitsConfig:
    buy_max_ledger_mult: Decimal = Decimal("1.05")
    daily_buy_cap_mult: Decimal = Decimal("2.0")

    def __post_init__(self) -> None:
        if not self.buy_max_ledger_mult.is_finite() or self.buy_max_ledger_mult <= 0:
            raise ValueError("buy_max_ledger_mult must be positive")
        if not self.daily_buy_cap_mult.is_finite() or self.daily_buy_cap_mult <= 0:
            raise ValueError("daily_buy_cap_mult must be positive")


@dataclass(frozen=True)
class SafetyConfig:
    skip_fault_hours: float = 24.0
    clock_skew_max_s: float = 5.0
    price_dev_max: Decimal = Decimal("0.10")
    downtime_alert_hours: float = 3.0
    pending_max_rounds: int = 3

    def __post_init__(self) -> None:
        _to_pos_float(self.skip_fault_hours, "safety.skip_fault_hours")
        _to_pos_float(self.clock_skew_max_s, "safety.clock_skew_max_s")
        if not self.price_dev_max.is_finite() or self.price_dev_max <= 0:
            raise ValueError("safety.price_dev_max must be positive")
        _to_pos_float(self.downtime_alert_hours, "safety.downtime_alert_hours")
        _to_pos_int(self.pending_max_rounds, "safety.pending_max_rounds")


@dataclass(frozen=True)
class PaperConfig:
    slippage: Decimal = Decimal("0.0005")
    fee: Decimal = Decimal("0.001")

    def __post_init__(self) -> None:
        if not self.slippage.is_finite() or self.slippage < 0:
            raise ValueError("paper.slippage must be non-negative")
        if not self.fee.is_finite() or self.fee < 0:
            raise ValueError("paper.fee must be non-negative")


@dataclass(frozen=True)
class ReconcileConfig:
    default_tolerance: Decimal = Decimal("0.00001")
    tolerances: dict[str, Decimal] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.default_tolerance.is_finite() or self.default_tolerance < 0:
            raise ValueError("reconcile.default_tolerance must be non-negative")
        for asset, tol in self.tolerances.items():
            if not tol.is_finite() or tol < 0:
                raise ValueError(f"reconcile.tolerances[{asset!r}] must be non-negative")

    def tolerance_for(self, asset: str) -> Decimal:
        return self.tolerances.get(asset, self.default_tolerance)


@dataclass(frozen=True)
class HttpConfig:
    timeout_s: float = 10.0
    recv_window_ms: int = 5000

    def __post_init__(self) -> None:
        _to_pos_float(self.timeout_s, "http.timeout_s")
        _to_pos_int(self.recv_window_ms, "http.recv_window_ms")
        if self.recv_window_ms > 60000:
            raise ValueError("http.recv_window_ms must not exceed 60000")


@dataclass(frozen=True)
class BotConfig:
    mode: str
    base_url: str
    registry_path: Path
    forward_dir: Path
    strategy_entry: str
    symbols: tuple[str, ...]
    state_path: Path
    journal_path: Path
    lock_path: Path
    budget_usdt_per_coin: Decimal
    kill_switch: KillSwitchConfig
    limits: LimitsConfig = field(default_factory=LimitsConfig)
    safety: SafetyConfig = field(default_factory=SafetyConfig)
    paper: PaperConfig = field(default_factory=PaperConfig)
    reconcile: ReconcileConfig = field(default_factory=ReconcileConfig)
    http: HttpConfig = field(default_factory=HttpConfig)
    key_file: Path | None = None
    live_confirm_file: Path | None = None

    @property
    def total_budget_usdt(self) -> Decimal:
        return self.budget_usdt_per_coin * Decimal(len(self.symbols))


@dataclass(frozen=True)
class Credentials:
    """Loaded API and notification credentials. Repr always masks all secrets."""

    api_key: str = ""
    api_secret: str = ""
    telegram_bot_token: str = ""
    telegram_chat_id: str = ""

    def __repr__(self) -> str:
        return "Credentials(***)"

    def secrets_to_redact(self) -> tuple[str, ...]:
        vals = [self.api_key, self.api_secret, self.telegram_bot_token]
        return tuple(v for v in vals if v)


def _validate_key_file_outside_repo(key_file: Path, repo_root: Path) -> Path:
    resolved_key = key_file.expanduser().resolve()
    resolved_root = repo_root.resolve()
    if resolved_key.is_relative_to(resolved_root):
        raise ValueError(
            f"key_file ({key_file}) must be located outside the repository directory"
        )
    return resolved_key


def load_config(
    path: str | Path,
    *,
    repo_root: Path | None = None,
) -> BotConfig:
    """Load and validate a bot YAML config file."""
    cfg_path = Path(path)
    with open(cfg_path, "r", encoding="utf-8") as f:
        raw = yaml.safe_load(f)
    if not isinstance(raw, dict):
        raise ValueError(f"Bot config at {cfg_path} must be a YAML mapping")

    if "base_url" in raw:
        raise ValueError("base_url cannot be configured in YAML; it is hard-coded by mode")

    mode = raw.get("mode", "dry-run")
    if not isinstance(mode, str) or mode not in VALID_MODES:
        raise ValueError(f"mode must be one of {VALID_MODES}, got {mode!r}")
    base_url = MODE_BASE_URLS[mode]

    registry_path = Path(raw.get("registry_path", "configs/forward_registry.yaml"))
    forward_dir = Path(raw.get("forward_dir", "data/forward"))
    strategy_entry = str(raw.get("strategy_entry", "donchian_v21")).strip()
    if not strategy_entry:
        raise ValueError("strategy_entry must be a non-empty string")

    raw_symbols = raw.get("symbols")
    if not isinstance(raw_symbols, list) or not raw_symbols:
        raise ValueError("symbols must be a non-empty list")
    if any(not isinstance(s, str) or not s.strip() for s in raw_symbols):
        raise ValueError("symbols must contain non-empty strings")
    if len(set(raw_symbols)) != len(raw_symbols):
        raise ValueError("symbols must not contain duplicates")
    symbols = tuple(s.strip().upper() for s in raw_symbols)

    state_path = Path(raw.get("state_path", f"data/bot/{mode}_state.json"))
    journal_path = Path(raw.get("journal_path", f"data/bot/{mode}_journal.jsonl"))
    lock_path = Path(raw.get("lock_path", f"data/bot/{mode}.lock"))

    budget = _to_decimal(raw.get("budget_usdt_per_coin", 1000), "budget_usdt_per_coin")
    if budget <= 0:
        raise ValueError("budget_usdt_per_coin must be positive")

    ks_raw = raw.get("kill_switch")
    if not isinstance(ks_raw, dict):
        raise ValueError("kill_switch mapping is required")
    floor_raw = ks_raw.get("floor_equity")
    floor_val: float | None
    if floor_raw is None:
        floor_val = None
    else:
        floor_val = _to_pos_float(floor_raw, "kill_switch.floor_equity")
    ks_cfg = KillSwitchConfig(
        warn_dd=float(ks_raw["warn_dd"]),
        stop_new_dd=float(ks_raw["stop_new_dd"]),
        daily_loss_limit=float(ks_raw["daily_loss_limit"]),
        floor_equity=floor_val,
        flatten_on_fault=bool(ks_raw.get("flatten_on_fault", False)),
        flatten_on_day_halt=bool(ks_raw.get("flatten_on_day_halt", False)),
    )

    lim_raw = raw.get("limits") or {}
    if not isinstance(lim_raw, dict):
        raise ValueError("limits must be a mapping")
    limits_cfg = LimitsConfig(
        buy_max_ledger_mult=_to_decimal(
            lim_raw.get("buy_max_ledger_mult", "1.05"), "limits.buy_max_ledger_mult"
        ),
        daily_buy_cap_mult=_to_decimal(
            lim_raw.get("daily_buy_cap_mult", "2.0"), "limits.daily_buy_cap_mult"
        ),
    )

    saf_raw = raw.get("safety") or {}
    if not isinstance(saf_raw, dict):
        raise ValueError("safety must be a mapping")
    safety_cfg = SafetyConfig(
        skip_fault_hours=float(saf_raw.get("skip_fault_hours", 24.0)),
        clock_skew_max_s=float(saf_raw.get("clock_skew_max_s", 5.0)),
        price_dev_max=_to_decimal(
            saf_raw.get("price_dev_max", "0.10"), "safety.price_dev_max"
        ),
        downtime_alert_hours=float(saf_raw.get("downtime_alert_hours", 3.0)),
        pending_max_rounds=int(saf_raw.get("pending_max_rounds", 3)),
    )

    paper_raw = raw.get("paper") or {}
    if not isinstance(paper_raw, dict):
        raise ValueError("paper must be a mapping")
    paper_cfg = PaperConfig(
        slippage=_to_decimal(paper_raw.get("slippage", "0.0005"), "paper.slippage"),
        fee=_to_decimal(paper_raw.get("fee", "0.001"), "paper.fee"),
    )

    rec_raw = raw.get("reconcile") or {}
    if not isinstance(rec_raw, dict):
        raise ValueError("reconcile must be a mapping")
    tols_raw = rec_raw.get("tolerances") or {}
    if not isinstance(tols_raw, dict):
        raise ValueError("reconcile.tolerances must be a mapping")
    tolerances = {
        str(k).upper(): _to_decimal(v, f"reconcile.tolerances.{k}")
        for k, v in tols_raw.items()
    }
    reconcile_cfg = ReconcileConfig(
        default_tolerance=_to_decimal(
            rec_raw.get("default_tolerance", "0.00001"), "reconcile.default_tolerance"
        ),
        tolerances=tolerances,
    )

    http_raw = raw.get("http") or {}
    if not isinstance(http_raw, dict):
        raise ValueError("http must be a mapping")
    http_cfg = HttpConfig(
        timeout_s=float(http_raw.get("timeout_s", 10.0)),
        recv_window_ms=int(http_raw.get("recv_window_ms", 5000)),
    )

    key_file_raw = raw.get("key_file")
    key_file_path: Path | None = None
    if key_file_raw is not None and str(key_file_raw).strip():
        root = default_repo_root() if repo_root is None else Path(repo_root)
        key_file_path = _validate_key_file_outside_repo(Path(str(key_file_raw)), root)

    confirm_raw = raw.get("live_confirm_file")
    confirm_path = (
        Path(str(confirm_raw)).expanduser()
        if confirm_raw is not None and str(confirm_raw).strip()
        else None
    )

    return BotConfig(
        mode=mode,
        base_url=base_url,
        registry_path=registry_path,
        forward_dir=forward_dir,
        strategy_entry=strategy_entry,
        symbols=symbols,
        state_path=state_path,
        journal_path=journal_path,
        lock_path=lock_path,
        budget_usdt_per_coin=budget,
        kill_switch=ks_cfg,
        limits=limits_cfg,
        safety=safety_cfg,
        paper=paper_cfg,
        reconcile=reconcile_cfg,
        http=http_cfg,
        key_file=key_file_path,
        live_confirm_file=confirm_path,
    )


def _parse_key_file(path: Path) -> dict[str, str]:
    text = path.read_text(encoding="utf-8")
    suffix = path.suffix.lower()
    if suffix == ".json":
        data = json.loads(text)
        if not isinstance(data, dict):
            raise ValueError("key_file JSON must be an object")
        return {str(k): str(v) for k, v in data.items() if v is not None}
    if suffix in (".yaml", ".yml"):
        data = yaml.safe_load(text)
        if data is None:
            return {}
        if not isinstance(data, dict):
            raise ValueError("key_file YAML must be a mapping")
        return {str(k): str(v) for k, v in data.items() if v is not None}
    out: dict[str, str] = {}
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if "=" in stripped:
            k, v = stripped.split("=", 1)
            k = k.strip()
            v = v.strip().strip('"').strip("'")
            if k:
                out[k] = v
    return out


def load_credentials(
    cfg: BotConfig,
    *,
    env: Mapping[str, str] | None = None,
    repo_root: Path | None = None,
) -> Credentials:
    """Load credentials for the configured mode from env vars and/or external key_file.

    Env vars take precedence over key_file. Mode is never inferred from env vars.
    """
    source: dict[str, str] = {}
    if cfg.key_file is not None:
        root = default_repo_root() if repo_root is None else Path(repo_root)
        resolved = _validate_key_file_outside_repo(cfg.key_file, root)
        if not resolved.exists():
            raise FileNotFoundError(f"Configured key_file does not exist: {cfg.key_file}")
        source.update(_parse_key_file(resolved))

    env_map = os.environ if env is None else env
    for k in (
        "BINANCE_TESTNET_API_KEY",
        "BINANCE_TESTNET_API_SECRET",
        "BINANCE_API_KEY",
        "BINANCE_API_SECRET",
        "TELEGRAM_BOT_TOKEN",
        "TELEGRAM_CHAT_ID",
    ):
        val = env_map.get(k)
        if val is not None and val != "":
            source[k] = val

    if cfg.mode == "dry-run":
        api_key = ""
        api_secret = ""
    elif cfg.mode == "testnet":
        api_key = source.get("BINANCE_TESTNET_API_KEY", "")
        api_secret = source.get("BINANCE_TESTNET_API_SECRET", "")
    elif cfg.mode == "live":
        api_key = source.get("BINANCE_API_KEY", "")
        api_secret = source.get("BINANCE_API_SECRET", "")
    else:
        raise ValueError(f"Unsupported mode: {cfg.mode!r}")

    return Credentials(
        api_key=api_key,
        api_secret=api_secret,
        telegram_bot_token=source.get("TELEGRAM_BOT_TOKEN", ""),
        telegram_chat_id=source.get("TELEGRAM_CHAT_ID", ""),
    )


def verify_live_confirmation(cfg: BotConfig, live_confirmed_flag: bool) -> None:
    """Refuse live mode unless both CLI --live-confirmed and exact confirm file are present."""
    if cfg.mode != "live":
        return
    if not live_confirmed_flag:
        raise LiveConfirmationError(
            "Live mode requires the explicit --live-confirmed CLI flag"
        )
    if cfg.live_confirm_file is None:
        raise LiveConfirmationError(
            "Live mode requires live_confirm_file to be configured"
        )
    if not cfg.live_confirm_file.exists():
        raise LiveConfirmationError(
            f"Live confirmation file not found: {cfg.live_confirm_file}"
        )
    content = cfg.live_confirm_file.read_text(encoding="utf-8")
    # Allow a single trailing newline added by text editors, nothing else.
    if content.rstrip("\r\n") != LIVE_CONFIRM_TEXT:
        raise LiveConfirmationError(
            f"Live confirmation file must contain exact text {LIVE_CONFIRM_TEXT!r}"
        )
