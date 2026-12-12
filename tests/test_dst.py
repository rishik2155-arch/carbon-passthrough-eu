"""Daylight saving: the market day in CET has 23, 24 or 25 hours."""

from datetime import date

import pandas as pd

from carbon.stages.clean import add_local_time, days_with_missing_hours, hours_in_local_day


def utc_hours(start: str, end: str) -> pd.DataFrame:
    index = pd.date_range(start, end, freq="h", tz="UTC", inclusive="left")
    return pd.DataFrame({"value": range(len(index))}, index=index)


def test_hours_in_local_day():
    assert hours_in_local_day(date(2024, 3, 31)) == 23   # clocks go forward
    assert hours_in_local_day(date(2024, 10, 27)) == 25  # clocks go back
    assert hours_in_local_day(date(2024, 6, 15)) == 24


def test_spring_day_skips_local_hour_2():
    # 2024-03-31 in CET runs from 23:00 UTC on the 30th to 22:00 UTC on the 31st.
    frame = add_local_time(utc_hours("2024-03-30 23:00", "2024-03-31 22:00"))
    assert len(frame) == 23
    assert (frame["delivery_date"] == pd.Timestamp("2024-03-31")).all()
    assert 2 not in frame["local_hour"].values
    assert frame["local_hour"].tolist()[:3] == [0, 1, 3]


def test_autumn_day_repeats_local_hour_2():
    # 2024-10-27 in CET runs from 22:00 UTC on the 26th to 23:00 UTC on the 27th.
    frame = add_local_time(utc_hours("2024-10-26 22:00", "2024-10-27 23:00"))
    assert len(frame) == 25
    assert (frame["delivery_date"] == pd.Timestamp("2024-10-27")).all()
    assert (frame["local_hour"] == 2).sum() == 2


def test_full_dst_days_are_not_flagged():
    frame = add_local_time(utc_hours("2024-03-29 23:00", "2024-10-28 23:00"))
    assert days_with_missing_hours(frame).empty


def test_missing_hour_is_flagged():
    frame = add_local_time(utc_hours("2024-06-14 22:00", "2024-06-15 22:00"))
    frame = frame.drop(frame.index[5])
    bad = days_with_missing_hours(frame)
    assert list(bad.index) == [pd.Timestamp("2024-06-15")]
    assert bad.iloc[0]["found"] == 23 and bad.iloc[0]["expected"] == 24


def test_quarter_hours_count_once_per_hour():
    index = pd.date_range("2025-10-25 22:00", "2025-10-26 23:00", freq="15min", tz="UTC", inclusive="left")
    frame = add_local_time(pd.DataFrame({"value": 1.0}, index=index))
    assert days_with_missing_hours(frame).empty
