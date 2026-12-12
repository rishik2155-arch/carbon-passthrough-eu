"""Gap filling: short gaps interpolated, long gaps left missing."""

import numpy as np
import pandas as pd

from carbon.stages.clean import fill_short_gaps, full_hour_index, handle_gaps, to_hourly, add_local_time


def hourly_series(values, start="2024-06-01 00:00") -> pd.Series:
    index = pd.date_range(start, periods=len(values), freq="h", tz="UTC")
    return pd.Series(values, index=index, dtype=float)


def test_short_gap_is_interpolated():
    filled = fill_short_gaps(hourly_series([10, np.nan, np.nan, 40]), max_hours=3)
    assert filled.tolist() == [10.0, 20.0, 30.0, 40.0]


def test_long_gap_stays_missing_entirely():
    filled = fill_short_gaps(hourly_series([10, np.nan, np.nan, np.nan, np.nan, 60]), max_hours=3)
    assert filled.isna().sum() == 4


def test_gaps_at_the_edges_are_not_filled():
    filled = fill_short_gaps(hourly_series([np.nan, 10, 20, np.nan]), max_hours=3)
    assert pd.isna(filled.iloc[0]) and pd.isna(filled.iloc[-1])


def test_full_hour_index_respects_dst():
    config = {"period": {"start": "2024-10-27", "end": "2024-10-27"}}
    index = full_hour_index(config)
    assert len(index) == 25
    assert index[0] == pd.Timestamp("2024-10-26 22:00", tz="UTC")


def test_missing_repeated_autumn_hour_is_filled_and_flagged():
    config = {"period": {"start": "2024-10-27", "end": "2024-10-27"}}
    index = full_hour_index(config)
    source = add_local_time(pd.DataFrame({"value": np.arange(25.0)}, index=index).drop(index[3]))
    frame = handle_gaps(to_hourly(source), index, max_hours=3)
    assert len(frame) == 25
    assert frame["row_missing"].sum() == 1
    assert frame["filled"].sum() == 1
    assert frame["value"].iloc[3] == 3.0
