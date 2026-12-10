"""Atomic state persistence, cross-platform process lock, and secret-redacting JSONL journal."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Sequence
from decimal import Decimal
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import time
from typing import Any
from urllib.parse import quote_plus

_TELEGRAM_TOKEN_RE = re.compile(r"bot\d+:[A-Za-z0-9_-]{20,}")


class LockBusyError(RuntimeError):
    """Raised when another bot process already holds the lock file."""


def dec_str(value: Decimal) -> str:
    """Format a Decimal as a plain fixed-point string (never scientific notation)."""
    if not value.is_finite():
        raise ValueError(f"Non-finite Decimal cannot be formatted: {value!r}")
    s = format(value, "f")
    if "." in s:
        s = s.rstrip("0").rstrip(".")
    return "0" if s in ("", "-0") else s


def redact_text(text: str, secrets: Iterable[str]) -> str:
    """Replace any configured secret string (and Telegram token patterns) with '***'."""
    out = text
    candidates: set[str] = set()
    for s in secrets:
        if s:
            candidates.add(s)
            enc = quote_plus(s)
            if enc != s:
                candidates.add(enc)
    for secret in sorted(candidates, key=len, reverse=True):
        out = out.replace(secret, "***")
    out = _TELEGRAM_TOKEN_RE.sub("bot***", out)
    return out


def _sanitize_for_json(obj: Any, secrets: Sequence[str]) -> Any:
    if isinstance(obj, Decimal):
        return dec_str(obj)
    if isinstance(obj, Path):
        return redact_text(str(obj), secrets)
    if isinstance(obj, str):
        return redact_text(obj, secrets)
    if isinstance(obj, dict):
        return {
            redact_text(str(k), secrets): _sanitize_for_json(v, secrets)
            for k, v in obj.items()
        }
    if isinstance(obj, (list, tuple)):
        return [_sanitize_for_json(v, secrets) for v in obj]
    return obj


def atomic_write_text(
    target: Path,
    content: str,
    *,
    max_retries: int = 5,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> None:
    """Write text atomically via temp file + fsync + os.replace (with Windows retry)."""
    target = Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        prefix=f".{target.name}.", suffix=".tmp", dir=target.parent
    )
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(content)
            f.flush()
            os.fsync(f.fileno())
        last_err: PermissionError | None = None
        for attempt in range(max_retries):
            try:
                os.replace(tmp_path, target)
                return
            except PermissionError as exc:
                # Windows antivirus / indexer can briefly lock target during os.replace.
                last_err = exc
                if attempt + 1 < max_retries:
                    sleep_fn(0.05 * (attempt + 1))
        assert last_err is not None
        raise last_err
    except Exception:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def load_state(path: Path) -> dict[str, Any]:
    """Load state JSON from disk."""
    p = Path(path)
    if not p.exists():
        raise FileNotFoundError(f"Bot state file not found at {p}; run 'init' first.")
    with open(p, "r", encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, dict):
        raise ValueError(f"Invalid bot state format at {p}")
    return data


def save_state(
    path: Path,
    state: dict[str, Any],
    *,
    secrets: Sequence[str] = (),
    max_retries: int = 5,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> None:
    """Atomically persist bot state JSON (with Decimal formatting and secret redaction)."""
    cleaned = _sanitize_for_json(state, secrets)
    text = json.dumps(cleaned, indent=2, sort_keys=True) + "\n"
    if secrets:
        text = redact_text(text, secrets)
    atomic_write_text(path, text, max_retries=max_retries, sleep_fn=sleep_fn)


class ProcessLock:
    """Non-blocking process lock using msvcrt.locking on Windows and fcntl.flock elsewhere."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self._fd: int | None = None

    def acquire(self) -> None:
        if self._fd is not None:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(str(self.path), os.O_CREAT | os.O_RDWR)
        try:
            if sys.platform == "win32":
                import msvcrt

                os.lseek(fd, 0, os.SEEK_SET)
                msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            os.close(fd)
            raise LockBusyError(
                f"Another bot process already holds lock {self.path}"
            ) from exc
        self._fd = fd

    def release(self) -> None:
        if self._fd is None:
            return
        fd = self._fd
        self._fd = None
        try:
            if sys.platform == "win32":
                import msvcrt

                os.lseek(fd, 0, os.SEEK_SET)
                msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
            else:
                import fcntl

                fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)

    def __enter__(self) -> "ProcessLock":
        self.acquire()
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.release()


class Journal:
    """Append-only JSON Lines journal that redacts all configured secrets."""

    def __init__(self, path: str | Path, secrets: Sequence[str] = ()) -> None:
        self.path = Path(path)
        self._secrets: tuple[str, ...] = tuple(s for s in secrets if s)

    def write(self, event: str, ts_utc: str, **fields: Any) -> None:
        record: dict[str, Any] = {"ts_utc": ts_utc, "event": event}
        record.update(fields)
        sanitized = _sanitize_for_json(record, self._secrets)
        line = json.dumps(sanitized, sort_keys=True)
        line = redact_text(line, self._secrets)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.path, "a", encoding="utf-8", newline="\n") as f:
            f.write(line + "\n")
            f.flush()
            os.fsync(f.fileno())
