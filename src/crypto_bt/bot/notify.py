"""Notification protocol and Telegram / Null / List implementations."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from datetime import datetime, timezone
from typing import Protocol

import requests

from crypto_bt.bot.store import Journal, redact_text


class Notifier(Protocol):
    def send(self, message: str, level: str = "INFO") -> None: ...


class NullNotifier:
    """No-op notifier when notifications are disabled."""

    def send(self, message: str, level: str = "INFO") -> None:
        return None


class ListNotifier:
    """In-memory notifier for deterministic testing."""

    def __init__(self) -> None:
        self.messages: list[tuple[str, str]] = []

    def send(self, message: str, level: str = "INFO") -> None:
        self.messages.append((level, message))


class TelegramNotifier:
    """Telegram Bot API notifier. Errors are swallowed into the journal with tokens redacted."""

    def __init__(
        self,
        bot_token: str,
        chat_id: str,
        *,
        journal: Journal | None = None,
        secrets: Sequence[str] = (),
        timeout_s: float = 10.0,
        session: requests.Session | None = None,
        now_fn: Callable[[], datetime] | None = None,
    ) -> None:
        self._bot_token = bot_token
        self._chat_id = chat_id
        self._journal = journal
        all_secrets = list(secrets)
        if bot_token:
            all_secrets.append(bot_token)
        self._secrets: tuple[str, ...] = tuple(s for s in all_secrets if s)
        self._timeout_s = float(timeout_s)
        self._session = session if session is not None else requests.Session()
        self._now_fn = now_fn if now_fn is not None else (lambda: datetime.now(timezone.utc))

    def __repr__(self) -> str:
        return "TelegramNotifier(***)"

    def send(self, message: str, level: str = "INFO") -> None:
        if not self._bot_token or not self._chat_id:
            return
        safe_text = redact_text(f"[{level}] {message}", self._secrets)
        url = f"https://api.telegram.org/bot{self._bot_token}/sendMessage"
        try:
            resp = self._session.post(
                url,
                json={"chat_id": self._chat_id, "text": safe_text},
                timeout=self._timeout_s,
            )
            if resp.status_code >= 400:
                self._log_error(
                    f"telegram_http_error status={resp.status_code} body={resp.text[:200]}"
                )
        except Exception as exc:
            # Never include the request URL (which contains the bot token) in the log.
            self._log_error(f"telegram_send_failed {type(exc).__name__}: {exc}")

    def _log_error(self, detail: str) -> None:
        if self._journal is None:
            return
        ts = self._now_fn()
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=timezone.utc)
        self._journal.write(
            "notify_error",
            ts.astimezone(timezone.utc).isoformat(),
            error=redact_text(detail, self._secrets),
        )
