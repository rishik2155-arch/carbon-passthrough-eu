"""Supply stack: technology output, rolling floor and capacity, fossil demand."""

import numpy as np
import pandas as pd

from carbon.stages.build import add_supply_stack, floor_and_capacity, technology_output

STACK = {
    "window_days": 2,
    "floor_quantile": 0.0,
    "merit_order": ["coal", "gas"],
    "columns": {"coal": ["gen_coal_a", "gen_coal_b"], "gas": ["gen_gas"]},
}


def hourly(values, start="2024-01-01") -> pd.DatetimeIndex:
    return pd.date_range(start, periods=len(values), freq="h", tz="UTC")


def test_technology_output_sums_columns_and_skips_absent_ones():
    index = hourly([0, 0])
    frame = pd.DataFrame({"gen_coal_a": [100.0, np.nan], "gen_coal_b": [50.0, np.nan]}, index=index)
    out = technology_output(frame, ["gen_coal_a", "gen_coal_b", "gen_not_reported"])
    assert out.iloc[0] == 150.0
    assert pd.isna(out.iloc[1])
    assert (technology_output(frame, ["gen_missing"]) == 0).all()


def test_floor_and_capacity_follow_a_closure():
    # 3 days at 100-200 MW, then the plant closes (0 MW) for 3 days.
    values = [100.0, 200.0] * 36 + [0.0] * 72
    output = pd.Series(values, index=hourly(values))
    floor, capacity = floor_and_capacity(output, window_days=2, floor_quantile=0.0)
    assert capacity.iloc[71] == 200.0 and floor.iloc[71] == 100.0
    # Two days after closure the window holds only zeros.
    assert capacity.iloc[-1] == 0.0


def test_fossil_demand_is_output_above_floors():
    values = [10.0, 30.0] * 24
    index = hourly(values)
    frame = pd.DataFrame({"gen_coal_a": values, "gen_gas": [5.0] * 48}, index=index)
    stack = add_supply_stack(frame, STACK)
    last = stack.iloc[-1]
    assert last["floor_coal"] == 10.0 and last["cap_coal"] == 30.0 and last["flex_coal"] == 20.0
    assert last["flex_gas"] == 0.0
    # Output 30 + 5, floors 10 + 5, so 20 MW above the floors.
    assert last["fossil_demand"] == 20.0
