"""Point-in-time news headline logger (shadow mode).

Collects headlines from public RSS/Atom feeds and appends them to local files so
that, months from now, there is a clean record of what was visible and when.
Nothing here is used by the backtester or by any trading decision.

Design notes
------------
* Only the title, link and timestamps are stored (no article text or summary).
* ``fetched_at_utc`` is the first time *we* saw an item. It is the only
  timestamp that is trustworthy for point-in-time use. ``published_utc`` comes
  from the feed and may be wrong, missing or edited later.
* Feeds only keep their latest 20 to 50 items, so run this often (hourly).
* One failing feed never stops the others. Every run appends one line per feed
  to ``fetch_log.jsonl`` so broken feed URLs are easy to spot.

Usage::

    python -m crypto_bt.newslog              # fetch all feeds once
    python -m crypto_bt.newslog --list       # show configured feeds
    python -m crypto_bt.newslog --dir D:/some/folder
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Callable, Iterable

# Feed URLs. The first three were confirmed on public pages (Dec 2026); the
# rest are widely used but NOT verified here. Check ``fetch_log.jsonl`` after
# the first run and delete or fix any feed whose status is "error".
FEEDS: dict[str, str] = {
    "coindesk": "https://www.coindesk.com/arc/outboundfeeds/rss/",
    "cointelegraph": "https://cointelegraph.com/rss",
    "theblock": "https://www.theblock.co/rss.xml",
    "fed_press_all": "https://www.federalreserve.gov/feeds/press_all.xml",
    "fed_speeches": "https://www.federalreserve.gov/feeds/speeches_and_testimony.xml",
    "bbc_business": "https://feeds.bbci.co.uk/news/business/rss.xml",
    "bbc_world": "https://feeds.bbci.co.uk/news/world/rss.xml",
}

USER_AGENT = "crypto-bt-newslog/0.1 (personal research; headlines only)"
MAX_TITLE_CHARS = 500
MAX_FEED_BYTES = 5_000_000

Fetcher = Callable[[str], bytes]


def default_news_dir() -> Path:
    """``<repo>/data/news`` (``data/`` is already git-ignored)."""
    return Path(__file__).resolve().parents[2] / "data" / "news"


def http_fetch(url: str, timeout: float = 20.0) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 (fixed https list)
        data = resp.read(MAX_FEED_BYTES + 1)
    if len(data) > MAX_FEED_BYTES:
        raise ValueError(f"feed larger than {MAX_FEED_BYTES} bytes")
    return data


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag


def _text(elem: ET.Element | None) -> str:
    if elem is None or elem.text is None:
        return ""
    return elem.text.strip()


def _clean_title(raw: str) -> str:
    text = re.sub(r"<[^>]+>", "", raw)
    text = re.sub(r"\s+", " ", text).strip()
    return text[:MAX_TITLE_CHARS]


def parse_time(raw: str | None) -> str | None:
    """Parse an RFC 822 or ISO 8601 timestamp into an ISO UTC string, else None."""
    if not raw:
        return None
    raw = raw.strip()
    dt: datetime | None = None
    try:
        dt = parsedate_to_datetime(raw)
    except (TypeError, ValueError, IndexError):
        dt = None
    if dt is None:
        try:
            dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        except ValueError:
            return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).isoformat()


def parse_feed(data: bytes) -> list[dict]:
    """Parse RSS 2.0 or Atom into ``[{title, link, guid, published_raw}]``."""
    if b"<!ENTITY" in data:
        raise ValueError("refusing XML with entity declarations")
    root = ET.fromstring(data)
    items: list[dict] = []
    for elem in root.iter():
        name = _local(elem.tag)
        if name not in ("item", "entry"):
            continue
        title = link = guid = published = ""
        for child in elem:
            cname = _local(child.tag)
            if cname == "title":
                title = _clean_title(_text(child))
            elif cname == "link":
                link = child.attrib.get("href", "").strip() or _text(child)
            elif cname in ("guid", "id"):
                guid = _text(child)
            elif cname in ("pubDate", "published", "updated", "date"):
                if not published:
                    published = _text(child)
        if title:
            items.append(
                {"title": title, "link": link, "guid": guid, "published_raw": published}
            )
    return items


def item_id(source: str, item: dict) -> str:
    key = item.get("guid") or item.get("link") or item["title"]
    return hashlib.sha1(f"{source}|{key}".encode("utf-8")).hexdigest()[:16]


def _load_seen(path: Path) -> set[str]:
    if not path.exists():
        return set()
    return {line.strip() for line in path.read_text(encoding="utf-8").splitlines() if line.strip()}


def _append_lines(path: Path, lines: Iterable[str]) -> None:
    lines = list(lines)
    if not lines:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8", newline="\n") as f:
        for line in lines:
            f.write(line + "\n")


def run_once(
    news_dir: Path,
    feeds: dict[str, str] | None = None,
    fetcher: Fetcher = http_fetch,
    now: datetime | None = None,
) -> list[dict]:
    """Fetch every feed once. Returns one status dict per feed."""
    feeds = FEEDS if feeds is None else feeds
    now = now or datetime.now(timezone.utc)
    fetched_at = now.astimezone(timezone.utc).isoformat()
    day_file = news_dir / f"{now.astimezone(timezone.utc):%Y-%m-%d}.jsonl"
    seen_path = news_dir / "seen_ids.txt"
    seen = _load_seen(seen_path)

    statuses: list[dict] = []
    for source, url in feeds.items():
        status = {"ts": fetched_at, "source": source, "status": "ok", "items": 0, "new": 0, "error": None}
        try:
            items = parse_feed(fetcher(url))
            status["items"] = len(items)
            records: list[str] = []
            new_ids: list[str] = []
            for item in items:
                iid = item_id(source, item)
                if iid in seen:
                    continue
                seen.add(iid)
                new_ids.append(iid)
                records.append(
                    json.dumps(
                        {
                            "id": iid,
                            "source": source,
                            "title": item["title"],
                            "link": item["link"],
                            "published_raw": item["published_raw"],
                            "published_utc": parse_time(item["published_raw"]),
                            "fetched_at_utc": fetched_at,
                        },
                        ensure_ascii=False,
                        sort_keys=True,
                    )
                )
            _append_lines(day_file, records)
            _append_lines(seen_path, new_ids)
            status["new"] = len(records)
        except Exception as exc:  # one broken feed must not stop the others
            status["status"] = "error"
            status["error"] = f"{type(exc).__name__}: {exc}"[:300]
        statuses.append(status)

    _append_lines(
        news_dir / "fetch_log.jsonl",
        (json.dumps(s, ensure_ascii=False, sort_keys=True) for s in statuses),
    )
    return statuses


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="crypto_bt.newslog", description=__doc__.split("\n")[0])
    parser.add_argument("--dir", default=None, help="Output folder (default: <repo>/data/news)")
    parser.add_argument("--list", action="store_true", help="List configured feeds and exit")
    args = parser.parse_args(argv)

    if args.list:
        for name, url in FEEDS.items():
            print(f"{name}\t{url}")
        return 0

    news_dir = Path(args.dir) if args.dir else default_news_dir()
    statuses = run_once(news_dir)
    for s in statuses:
        extra = f" ({s['error']})" if s["error"] else ""
        print(f"{s['source']}: {s['status']} items={s['items']} new={s['new']}{extra}")
    # Non-zero only if nothing worked, so a scheduler can flag a dead network.
    return 0 if any(s["status"] == "ok" for s in statuses) else 1


if __name__ == "__main__":
    sys.exit(main())
