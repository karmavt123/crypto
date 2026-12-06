"""Offline tests for the news headline logger (no network)."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

from crypto_bt import newslog

RSS = b"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0"><channel><title>t</title>
<item><title>Fed holds rates</title><link>https://ex.com/a</link>
<guid>a-1</guid><pubDate>Wed, 02 Dec 2026 14:00:00 GMT</pubDate></item>
<item><title><![CDATA[Bitcoin <b>jumps</b>   5%]]></title><link>https://ex.com/b</link>
<pubDate>Wed, 02 Dec 2026 21:30:00 +0700</pubDate></item>
<item><link>https://ex.com/no-title</link></item>
</channel></rss>"""

ATOM = b"""<?xml version="1.0" encoding="utf-8"?>
<feed xmlns="http://www.w3.org/2005/Atom"><title>t</title>
<entry><title>ETF inflows rise</title><id>urn:uuid:1</id>
<link href="https://ex.com/c"/><updated>2026-12-03T01:02:03Z</updated></entry>
</feed>"""

NOW = datetime(2026, 12, 5, 8, 0, tzinfo=timezone.utc)


def test_parse_rss_titles_links_and_skips_untitled() -> None:
    items = newslog.parse_feed(RSS)
    assert [i["title"] for i in items] == ["Fed holds rates", "Bitcoin jumps 5%"]
    assert items[0]["link"] == "https://ex.com/a"
    assert items[0]["guid"] == "a-1"


def test_parse_atom_uses_href_and_id() -> None:
    (item,) = newslog.parse_feed(ATOM)
    assert item["link"] == "https://ex.com/c"
    assert item["guid"] == "urn:uuid:1"
    assert item["published_raw"] == "2026-12-03T01:02:03Z"


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("Wed, 02 Dec 2026 14:00:00 GMT", "2026-12-02T14:00:00+00:00"),
        ("Wed, 02 Dec 2026 21:30:00 +0700", "2026-12-02T14:30:00+00:00"),
        ("2026-12-03T01:02:03Z", "2026-12-03T01:02:03+00:00"),
        ("2026-12-03T08:02:03+07:00", "2026-12-03T01:02:03+00:00"),
        ("not a date", None),
        ("", None),
        (None, None),
    ],
)
def test_parse_time(raw, expected) -> None:
    assert newslog.parse_time(raw) == expected


def test_entity_declarations_are_rejected() -> None:
    evil = b'<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "aaaa">]><rss><channel/></rss>'
    with pytest.raises(ValueError):
        newslog.parse_feed(evil)


def test_item_id_is_stable_and_source_specific() -> None:
    item = {"title": "T", "link": "L", "guid": "G", "published_raw": ""}
    assert newslog.item_id("a", item) == newslog.item_id("a", dict(item))
    assert newslog.item_id("a", item) != newslog.item_id("b", item)


def test_run_once_writes_records_and_dedupes(tmp_path: Path) -> None:
    feeds = {"x": "u1", "y": "u2"}
    data = {"u1": RSS, "u2": ATOM}
    first = newslog.run_once(tmp_path, feeds, fetcher=lambda u: data[u], now=NOW)
    assert [(s["source"], s["new"]) for s in first] == [("x", 2), ("y", 1)]

    day = tmp_path / "2026-12-05.jsonl"
    rows = [json.loads(line) for line in day.read_text(encoding="utf-8").splitlines()]
    assert len(rows) == 3
    assert all(r["fetched_at_utc"] == NOW.isoformat() for r in rows)
    assert rows[1]["published_utc"] == "2026-12-02T14:30:00+00:00"

    # Second run with the same content: nothing new, nothing duplicated.
    second = newslog.run_once(tmp_path, feeds, fetcher=lambda u: data[u], now=NOW)
    assert [s["new"] for s in second] == [0, 0]
    assert len(day.read_text(encoding="utf-8").splitlines()) == 3

    log = [json.loads(line) for line in (tmp_path / "fetch_log.jsonl").read_text().splitlines()]
    assert len(log) == 4 and all(entry["status"] == "ok" for entry in log)


def test_one_failing_feed_does_not_stop_others(tmp_path: Path) -> None:
    def fetcher(url: str) -> bytes:
        if url == "bad":
            raise OSError("network down")
        return ATOM

    statuses = newslog.run_once(tmp_path, {"bad": "bad", "ok": "good"}, fetcher=fetcher, now=NOW)
    by_name = {s["source"]: s for s in statuses}
    assert by_name["bad"]["status"] == "error" and "network down" in by_name["bad"]["error"]
    assert by_name["ok"]["status"] == "ok" and by_name["ok"]["new"] == 1


def test_main_exit_code(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def all_fail(url: str) -> bytes:
        raise OSError("offline")

    monkeypatch.setattr(newslog, "http_fetch", all_fail)
    monkeypatch.setattr(newslog, "FEEDS", {"a": "u"})
    # run_once binds http_fetch as a default argument, so patch via run_once.
    real_run_once = newslog.run_once
    monkeypatch.setattr(newslog, "run_once", lambda d: real_run_once(d, {"a": "u"}, fetcher=all_fail))
    assert newslog.main(["--dir", str(tmp_path)]) == 1

    monkeypatch.setattr(newslog, "run_once", lambda d: real_run_once(d, {"a": "u"}, fetcher=lambda u: ATOM))
    assert newslog.main(["--dir", str(tmp_path)]) == 0


def test_list_flag_prints_feeds(capsys: pytest.CaptureFixture[str]) -> None:
    assert newslog.main(["--list"]) == 0
    out = capsys.readouterr().out
    assert "coindesk" in out and "https://" in out
