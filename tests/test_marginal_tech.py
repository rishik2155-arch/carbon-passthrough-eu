"""Marginal technology: where fossil demand runs out in the merit-ordered stack."""

import numpy as np
import pandas as pd

from carbon.stages.build import marginal_technology

ORDER = ["lignite", "hard_coal", "gas", "oil"]


def label(demand, flex):
    """One hour: demand in MW and flexible block per technology (dict)."""
    frame = pd.DataFrame({"fossil_demand": [demand]} | {f"flex_{k}": [v] for k, v in flex.items()})
    return marginal_technology(frame, ORDER).iloc[0]


FLEX = {"lignite": 1000.0, "hard_coal": 2000.0, "gas": 3000.0, "oil": 100.0}


def test_no_demand_above_floors_is_inframarginal():
    assert label(0.0, FLEX) == "inframarginal"
    assert label(-250.0, FLEX) == "inframarginal"


def test_demand_inside_first_block():
    assert label(400.0, FLEX) == "lignite"


def test_demand_on_a_block_edge_belongs_to_the_lower_block():
    assert label(1000.0, FLEX) == "lignite"
    assert label(1000.1, FLEX) == "hard_coal"


def test_demand_reaches_gas():
    assert label(4500.0, FLEX) == "gas"


def test_demand_above_the_whole_stack_goes_to_the_dearest_running_block():
    assert label(99999.0, FLEX) == "oil"
    assert label(99999.0, FLEX | {"oil": 0.0}) == "gas"


def test_empty_blocks_are_skipped():
    # Spain has no lignite: a small demand is met by hard coal, not lignite.
    assert label(10.0, FLEX | {"lignite": 0.0}) == "hard_coal"


def test_missing_demand_gives_missing_label():
    assert pd.isna(label(np.nan, FLEX))


def test_many_hours_at_once():
    frame = pd.DataFrame({
        "fossil_demand": [-1.0, 500.0, 2500.0, 5000.0],
        "flex_lignite": 1000.0, "flex_hard_coal": 2000.0, "flex_gas": 3000.0, "flex_oil": 100.0,
    })
    assert marginal_technology(frame, ORDER).tolist() == ["inframarginal", "lignite", "hard_coal", "gas"]
