import datetime as dt
import zoneinfo

import pytest

import pytilpack.datetime


@pytest.mark.parametrize(
    "iso_str,tz,remove_tz,expected",
    [
        (
            "2023-12-25T10:30:00",
            None,
            False,
            dt.datetime(2023, 12, 25, 10, 30, 0),
        ),
        (
            "2023-12-25T10:30:00.123456",
            None,
            False,
            dt.datetime(2023, 12, 25, 10, 30, 0, 123456),
        ),
        (
            "2023-12-25T10:30",
            None,
            False,
            dt.datetime(2023, 12, 25, 10, 30, 0),
        ),
        (
            "2023-12-25T10:30:00Z",
            None,
            False,
            dt.datetime(2023, 12, 25, 10, 30, 0, tzinfo=dt.UTC),
        ),
        (
            "2023-12-25T10:30:00+09:00",
            None,
            False,
            dt.datetime(
                2023,
                12,
                25,
                10,
                30,
                0,
                tzinfo=dt.timezone(dt.timedelta(hours=9)),
            ),
        ),
        (
            "2023-12-25T10:30:00+00:00",
            "Asia/Tokyo",
            False,
            dt.datetime(2023, 12, 25, 19, 30, 0, tzinfo=zoneinfo.ZoneInfo("Asia/Tokyo")),
        ),
        (
            "2023-12-25T10:30:00+00:00",
            zoneinfo.ZoneInfo("America/New_York"),
            False,
            dt.datetime(2023, 12, 25, 5, 30, 0, tzinfo=zoneinfo.ZoneInfo("America/New_York")),
        ),
        (
            "2023-12-25T10:30:00+09:00",
            None,
            True,
            dt.datetime(2023, 12, 25, 10, 30, 0),
        ),
        (
            "2023-12-25T10:30:00Z",
            "Asia/Tokyo",
            True,
            dt.datetime(2023, 12, 25, 19, 30, 0),
        ),
    ],
)
def test_fromiso(
    iso_str: str,
    tz: zoneinfo.ZoneInfo | str | None,
    remove_tz: bool,
    expected: dt.datetime,
) -> None:
    actual = pytilpack.datetime.fromiso(iso_str, tz, remove_tz)
    assert actual == expected
    assert actual.utcoffset() == expected.utcoffset()
    if remove_tz:
        assert actual.tzinfo is None
    elif tz is not None:
        if isinstance(tz, str):
            assert actual.tzinfo == zoneinfo.ZoneInfo(tz)
        else:
            assert actual.tzinfo == tz


@pytest.mark.parametrize(
    "year,month,expected_is_valid,expected_prev,expected_this,expected_next",
    [
        (2023, 1, True, dt.date(2022, 12, 1), dt.date(2023, 1, 1), dt.date(2023, 2, 1)),
        (2023, 6, True, dt.date(2023, 5, 1), dt.date(2023, 6, 1), dt.date(2023, 7, 1)),
        (2023, 12, True, dt.date(2023, 11, 1), dt.date(2023, 12, 1), dt.date(2024, 1, 1)),
        (2022, 12, True, dt.date(2022, 11, 1), dt.date(2022, 12, 1), dt.date(2023, 1, 1)),
        (2023, 0, False, None, None, None),
        (2023, 13, False, None, None, None),
        (2023, -1, False, None, None, None),
    ],
)
def test_year_month(
    year: int,
    month: int,
    expected_is_valid: bool,
    expected_prev: dt.date | None,
    expected_this: dt.date | None,
    expected_next: dt.date | None,
) -> None:
    ym = pytilpack.datetime.YearMonth(year, month)

    assert ym.is_valid == expected_is_valid

    if expected_is_valid:
        assert ym.prev_month == expected_prev
        assert ym.this_month == expected_this
        assert ym.next_month == expected_next
    else:
        with pytest.raises(ValueError):
            _ = ym.prev_month
        with pytest.raises(ValueError):
            _ = ym.this_month
        with pytest.raises(ValueError):
            _ = ym.next_month


@pytest.mark.parametrize(
    "year,month,day,expected_is_valid,expected_prev,expected_this,expected_next",
    [
        (2023, 1, 1, True, dt.date(2022, 12, 31), dt.date(2023, 1, 1), dt.date(2023, 1, 2)),
        (2023, 6, 15, True, dt.date(2023, 6, 14), dt.date(2023, 6, 15), dt.date(2023, 6, 16)),
        (2023, 12, 31, True, dt.date(2023, 12, 30), dt.date(2023, 12, 31), dt.date(2024, 1, 1)),
        (2024, 2, 29, True, dt.date(2024, 2, 28), dt.date(2024, 2, 29), dt.date(2024, 3, 1)),
        (2023, 2, 29, False, None, None, None),
        (2023, 2, 28, True, dt.date(2023, 2, 27), dt.date(2023, 2, 28), dt.date(2023, 3, 1)),
        (2023, 4, 31, False, None, None, None),
        (2023, 1, 0, False, None, None, None),
        (2023, 1, 32, False, None, None, None),
        (2023, 0, 1, False, None, None, None),
        (2023, 13, 1, False, None, None, None),
    ],
)
def test_year_month_day(
    year: int,
    month: int,
    day: int,
    expected_is_valid: bool,
    expected_prev: dt.date | None,
    expected_this: dt.date | None,
    expected_next: dt.date | None,
) -> None:
    ymd = pytilpack.datetime.YearMonthDay(year, month, day)

    assert ymd.is_valid == expected_is_valid

    if expected_is_valid:
        assert ymd.prev_day == expected_prev
        assert ymd.this_day == expected_this
        assert ymd.next_day == expected_next
    else:
        with pytest.raises(ValueError):
            _ = ymd.prev_day
        with pytest.raises(ValueError):
            _ = ymd.this_day
        with pytest.raises(ValueError):
            _ = ymd.next_day


def test_invalid_date_messages() -> None:
    with pytest.raises(ValueError, match="Invalid date: year=2024, month=13. Specify month in 1-12"):
        _ = pytilpack.datetime.YearMonth(2024, 13).next_month
    with pytest.raises(ValueError, match="Invalid date: year=2024, month=2, day=30. Specify an existing date"):
        _ = pytilpack.datetime.YearMonthDay(2024, 2, 30).prev_day


def test_toutc() -> None:
    midnight = dt.datetime(2025, 1, 1)
    assert pytilpack.datetime.toutc(midnight) == midnight.replace(tzinfo=dt.UTC)
    converted = pytilpack.datetime.toutc(midnight.replace(tzinfo=zoneinfo.ZoneInfo("Asia/Tokyo")))
    assert converted.isoformat() == "2024-12-31T15:00:00+00:00"


@pytest.mark.parametrize("value", [10**12, -(10**12), 10**30, -(10**30)])
def test_is_valid_huge_integer(value: int) -> None:
    assert not pytilpack.datetime.YearMonth(value, 1).is_valid
    assert not pytilpack.datetime.YearMonth(2020, value).is_valid
    assert not pytilpack.datetime.YearMonthDay(value, 1, 1).is_valid
    assert not pytilpack.datetime.YearMonthDay(2020, value, 1).is_valid
    assert not pytilpack.datetime.YearMonthDay(2020, 1, value).is_valid


@pytest.mark.parametrize("year,expected", [(0, False), (1, True), (9999, True), (10000, False)])
def test_is_valid_year_boundary(year: int, expected: bool) -> None:
    assert pytilpack.datetime.YearMonth(year, 1).is_valid is expected
    assert pytilpack.datetime.YearMonthDay(year, 1, 1).is_valid is expected
