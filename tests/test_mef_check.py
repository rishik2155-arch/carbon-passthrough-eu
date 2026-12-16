"""Cost-based merit order, the price check and the load follower."""

import numpy as np
import pandas as pd

from carbon.stages.build import agreement, load_follower, marginal_technology, price_checked_label

ORDER = ["lignite", "hard_coal", "gas", "oil"]


def hours(**columns) -> pd.DataFrame:
    base = {"fossil_demand": 1500.0, "flex_lignite": 1000.0, "flex_hard_coal": 1000.0, "flex_gas": 1000.0,
            "flex_oil": 100.0, "cost_lignite": 30.0, "cost_hard_coal": 50.0, "cost_gas": 70.0,
            "cost_oil": np.nan, "price": 60.0}
    size = max([len(v) for v in columns.values() if isinstance(v, list)] or [1])
    return pd.DataFrame(base | columns, index=range(size))


def test_coal_and_gas_swap_when_gas_is_cheaper():
    frame = hours(cost_gas=[70.0, 40.0])
    assert marginal_technology(frame, ORDER, by_cost=True).tolist() == ["hard_coal", "gas"]
    assert marginal_technology(frame, ORDER).tolist() == ["hard_coal", "hard_coal"]


def test_technology_without_a_cost_goes_last():
    frame = hours(fossil_demand=3050.0, cost_gas=40.0)
    assert marginal_technology(frame, ORDER, by_cost=True).iloc[0] == "oil"


def test_price_check_moves_labels_down_only_when_clearly_below_cost():
    frame = hours(price=[60.0, 45.0, 25.0, 5.0])
    label = pd.Series(["gas"] * 4)
    # Cost 70. At 60 the gap is within the tolerance of 10. Then coal (50), lignite (30), nothing.
    assert price_checked_label(frame, label, ORDER, 10).tolist() == ["gas", "hard_coal", "lignite", "inframarginal"]


def test_price_check_keeps_labels_it_cannot_judge():
    frame = hours(price=[np.nan, 5.0, 5.0])
    label = pd.Series(["gas", "oil", "inframarginal"])
    assert price_checked_label(frame, label, ORDER, 10).tolist() == ["gas", "oil", "inframarginal"]


def test_load_follower_finds_the_technology_that_moves():
    load = [10000.0 + 1000 * i for i in range(9)]
    frame = pd.DataFrame({"residual_load_fc": load, "out_lignite": 5000.0, "out_gas": [v * 0.5 for v in load]})
    result = load_follower(frame, ["lignite", "gas"], hours=3, min_load_range=1000)
    assert result.iloc[4] == "gas"
    frame["residual_load_fc"] = 10000.0
    assert load_follower(frame, ["lignite", "gas"], hours=3, min_load_range=1000).isna().all()


def test_agreement_counts_only_hours_with_two_technologies():
    first = pd.Series(["gas", "gas", "lignite", "inframarginal"])
    second = pd.Series(["gas", "lignite", "lignite", "gas"])
    share, chance = agreement(first, second, ["lignite", "gas"])
    assert round(share) == 67
    assert 0 < chance < 100
