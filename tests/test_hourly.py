"""15-minute to hourly aggregation."""

import pandas as pd

from carbon.stages.clean import add_local_time, to_hourly


def frame_from(index, values) -> pd.DataFrame:
    return add_local_time(pd.DataFrame({"value": values}, index=index))


def test_four_quarters_average_to_their_mean():
    index = pd.date_range("2025-11-03 10:00", periods=8, freq="15min", tz="UTC")
    hourly = to_hourly(frame_from(index, [10, 20, 30, 40, -5, 5, 15, 25]))
    assert hourly["value"].tolist() == [25.0, 10.0]
    assert hourly["n_rows"].tolist() == [4, 4]
    assert hourly["complete"].all()


def test_hourly_rows_pass_through():
    index = pd.date_range("2024-06-01 00:00", periods=5, freq="h", tz="UTC")
    hourly = to_hourly(frame_from(index, [1.0, 2.0, 3.0, 4.0, 5.0]))
    assert hourly["value"].tolist() == [1.0, 2.0, 3.0, 4.0, 5.0]
    assert (hourly["n_rows"] == 1).all()


def test_switch_from_hourly_to_quarter_hours_is_seamless():
    # Day-ahead prices moved to 15 minutes on 2025-10-01 (delivery day in CET).
    hourly_part = pd.date_range("2025-09-30 20:00", "2025-09-30 22:00", freq="h", tz="UTC", inclusive="left")
    quarter_part = pd.date_range("2025-09-30 22:00", "2025-09-30 23:00", freq="15min", tz="UTC", inclusive="left")
    frame = frame_from(hourly_part.append(quarter_part), [50.0, 60.0, 70.0, 80.0, 90.0, 100.0])
    hourly = to_hourly(frame)
    assert len(hourly) == 3
    assert hourly["value"].tolist() == [50.0, 60.0, 85.0]
    assert hourly.index.to_series().diff().dropna().eq(pd.Timedelta("1h")).all()


def test_partial_hour_is_marked_incomplete():
    index = pd.date_range("2025-11-03 10:00", periods=3, freq="15min", tz="UTC")
    hourly = to_hourly(frame_from(index, [10.0, 20.0, 30.0]))
    assert hourly["value"].iloc[0] == 20.0
    assert not hourly["complete"].iloc[0]


def test_autumn_dst_day_gives_25_hours():
    index = pd.date_range("2025-10-25 22:00", "2025-10-26 23:00", freq="15min", tz="UTC", inclusive="left")
    hourly = to_hourly(frame_from(index, 1.0))
    assert len(hourly) == 25
    assert (hourly["delivery_date"] == pd.Timestamp("2025-10-26")).all()
    assert (hourly["local_hour"] == 2).sum() == 2


def test_missing_values_in_one_column_do_not_drop_the_hour():
    index = pd.date_range("2024-06-01 00:00", periods=4, freq="15min", tz="UTC")
    frame = add_local_time(pd.DataFrame({"Nuclear": [None] * 4, "Solar": [1.0, 2.0, 3.0, 4.0]}, index=index))
    hourly = to_hourly(frame)
    assert len(hourly) == 1
    assert pd.isna(hourly["Nuclear"].iloc[0])
    assert hourly["Solar"].iloc[0] == 2.5
