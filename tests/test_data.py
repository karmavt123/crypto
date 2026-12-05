"""Unit tests for data normalization and validation."""

from __future__ import annotations

from datetime import datetime, timezone

import pandas as pd
import pytest

from crypto_bt import data


def _valid_df(n: int = 5) -> pd.DataFrame:
    index = pd.date_range("2020-01-01", periods=n, freq="D", tz="UTC", name="open_time")
    return pd.DataFrame(
        {
            "open": [100.0] * n,
            "high": [110.0] * n,
            "low": [90.0] * n,
            "close": [105.0] * n,
            "volume": [1000.0] * n,
            "quote_volume": [105000.0] * n,
            "trades": [500] * n,
        },
        index=index,
    )


def test_validate_accepts_clean_df() -> None:
    data.validate(_valid_df())


def test_validate_rejects_missing_day() -> None:
    df = _valid_df(5).drop(pd.Timestamp("2020-01-03", tz="UTC"))
    with pytest.raises(ValueError, match="2020-01-03"):
        data.validate(df)


def test_validate_rejects_duplicate_day() -> None:
    df = _valid_df(4)
    dup = pd.concat([df, df.iloc[[1]]]).sort_index()
    with pytest.raises(ValueError, match="[Dd]uplicate"):
        data.validate(dup)


def test_validate_rejects_high_below_close() -> None:
    df = _valid_df(4)
    df.loc[df.index[2], "high"] = 102.0  # close is 105.0
    with pytest.raises(ValueError, match="high"):
        data.validate(df)


def test_validate_rejects_low_above_open() -> None:
    df = _valid_df(4)
    df.loc[df.index[1], "low"] = 101.0  # open is 100.0
    with pytest.raises(ValueError, match="low"):
        data.validate(df)


def test_validate_rejects_unsorted_index() -> None:
    df = _valid_df(4).iloc[[0, 2, 1, 3]]
    with pytest.raises(ValueError, match="sorted"):
        data.validate(df)


def test_validate_rejects_non_positive_price_and_negative_volume() -> None:
    df_price = _valid_df(3)
    df_price.loc[df_price.index[0], "low"] = 0.0
    with pytest.raises(ValueError, match="[Nn]on-positive"):
        data.validate(df_price)

    df_vol = _valid_df(3)
    df_vol.loc[df_vol.index[0], "volume"] = -1.0
    with pytest.raises(ValueError, match="[Nn]egative volume"):
        data.validate(df_vol)


def test_normalize_klines_drops_unclosed_candles() -> None:
    day1_open = int(datetime(2020, 1, 1, 0, 0, tzinfo=timezone.utc).timestamp() * 1000)
    day1_close = int(datetime(2020, 1, 1, 23, 59, 59, 999000, tzinfo=timezone.utc).timestamp() * 1000)
    day2_open = int(datetime(2020, 1, 2, 0, 0, tzinfo=timezone.utc).timestamp() * 1000)
    day2_close = int(datetime(2020, 1, 2, 23, 59, 59, 999000, tzinfo=timezone.utc).timestamp() * 1000)

    raw_rows = [
        [day1_open, "100", "110", "90", "105", "50", day1_close, "5250", 120, "25", "2625", "0"],
        [day2_open, "105", "115", "95", "110", "60", day2_close, "6600", 140, "30", "3300", "0"],
    ]

    now = datetime(2020, 1, 2, 12, 0, tzinfo=timezone.utc)
    df = data.normalize_klines(raw_rows, now=now)

    assert len(df) == 1
    assert df.index[0] == pd.Timestamp("2020-01-01", tz="UTC")
    assert list(df.columns) == data.SCHEMA_COLS
    data.validate(df)
