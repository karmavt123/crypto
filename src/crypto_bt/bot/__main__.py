"""CLI entrypoint for the v5 trading bot: `python -m crypto_bt.bot <command>`."""

from __future__ import annotations

import argparse
from decimal import Decimal
import json
import sys
from typing import Sequence

from crypto_bt.bot.config import BotConfig, Credentials, load_config, load_credentials
from crypto_bt.bot.exchange import BinanceSpot, DryRunExchange, Exchange
from crypto_bt.bot.notify import Notifier, NullNotifier, TelegramNotifier
from crypto_bt.bot.runner import (
    cmd_clear_fault,
    cmd_drill,
    cmd_init,
    cmd_rearm,
    cmd_reset_books,
    cmd_status,
    run_round,
)
from crypto_bt.bot.store import Journal, redact_text


def build_exchange(cfg: BotConfig, creds: Credentials) -> Exchange:
    """Construct the Exchange client for the configured mode."""
    if cfg.mode == "dry-run":
        public_client = BinanceSpot(
            cfg.base_url,
            read_only=True,
            timeout_s=cfg.http.timeout_s,
            recv_window_ms=cfg.http.recv_window_ms,
        )
        return DryRunExchange(
            public_client,
            slippage=cfg.paper.slippage,
            fee_rate=cfg.paper.fee,
        )
    return BinanceSpot(
        cfg.base_url,
        api_key=creds.api_key,
        api_secret=creds.api_secret,
        read_only=False,
        timeout_s=cfg.http.timeout_s,
        recv_window_ms=cfg.http.recv_window_ms,
    )


def build_notifier(cfg: BotConfig, creds: Credentials, journal: Journal) -> Notifier:
    if creds.telegram_bot_token and creds.telegram_chat_id:
        return TelegramNotifier(
            creds.telegram_bot_token,
            creds.telegram_chat_id,
            journal=journal,
            secrets=creds.secrets_to_redact(),
            timeout_s=cfg.http.timeout_s,
        )
    return NullNotifier()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m crypto_bt.bot",
        description="v5 spot trading bot (SPEC 22).",
    )
    parser.add_argument("--config", default=None, help="Path to bot YAML config file")
    parser.add_argument(
        "--live-confirmed",
        action="store_true",
        default=False,
        help="Required explicit confirmation flag when mode is 'live'",
    )

    # Allow --config and --live-confirmed either before or after the subcommand.
    sub_common = argparse.ArgumentParser(add_help=False)
    sub_common.add_argument("--config", default=argparse.SUPPRESS, help="Path to bot YAML config file")
    sub_common.add_argument(
        "--live-confirmed",
        action="store_true",
        default=argparse.SUPPRESS,
        help="Required explicit confirmation flag when mode is 'live'",
    )

    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("init", parents=[sub_common], help="Initialize baselines, strategy books, and state")
    sub.add_parser("run", parents=[sub_common], help="Run one hourly round")
    sub.add_parser("status", parents=[sub_common], help="Show current bot state and kill-switch status")
    sub.add_parser("clear-fault", parents=[sub_common], help="Clear tier-4 technical fault only")
    sub.add_parser("rearm", parents=[sub_common], help="Clear all kill-switch latches and restart equity peak")
    sub.add_parser(
        "reset-books",
        parents=[sub_common],
        help="Re-record baselines and reset books (non-live only)",
    )

    p_drill = sub.add_parser(
        "drill", parents=[sub_common], help="Execute a small drill order (non-live only)"
    )
    p_drill.add_argument("side", choices=("buy", "sell"), help="Order side")
    p_drill.add_argument("symbol", help="Trading pair symbol, e.g. BTCUSDT")
    p_drill.add_argument("usdt", help="Approximate notional amount in USDT")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not args.config:
        parser.error("--config PATH is required")
    secrets: tuple[str, ...] = ()
    notifier: Notifier | None = None
    run_failed = False
    try:
        cfg = load_config(args.config)
        if args.command == "status":
            out = cmd_status(cfg)
            print(json.dumps(out, indent=2, sort_keys=True))
            return 0

        creds = load_credentials(cfg)
        secrets = creds.secrets_to_redact()
        exchange = build_exchange(cfg, creds)
        journal = Journal(cfg.journal_path, secrets=secrets)
        notifier = build_notifier(cfg, creds, journal)

        if args.command == "init":
            out = cmd_init(
                cfg,
                exchange,
                notifier=notifier,
                live_confirmed=args.live_confirmed,
                secrets=secrets,
            )
        elif args.command == "run":
            try:
                out = run_round(
                    cfg,
                    exchange,
                    notifier=notifier,
                    live_confirmed=args.live_confirmed,
                    secrets=secrets,
                )
            except Exception:
                run_failed = True
                raise
        elif args.command == "clear-fault":
            out = cmd_clear_fault(
                cfg,
                exchange,
                live_confirmed=args.live_confirmed,
                secrets=secrets,
            )
        elif args.command == "rearm":
            out = cmd_rearm(
                cfg,
                exchange,
                live_confirmed=args.live_confirmed,
                secrets=secrets,
            )
        elif args.command == "reset-books":
            out = cmd_reset_books(cfg, exchange, secrets=secrets)
        elif args.command == "drill":
            out = cmd_drill(
                cfg,
                exchange,
                side=args.side,
                symbol=args.symbol,
                usdt_amount=Decimal(str(args.usdt)),
                notifier=notifier,
                secrets=secrets,
            )
        else:
            parser.error(f"Unknown command: {args.command}")
            return 2

        print(redact_text(json.dumps(out, indent=2, sort_keys=True), secrets))
        return 0
    except Exception as exc:
        msg = redact_text(f"{type(exc).__name__}: {exc}", secrets)
        if run_failed and notifier is not None:
            try:
                notifier.send(f"Bot run failed: {msg}", level="ERROR")
            except Exception:
                pass
        print(msg, file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
