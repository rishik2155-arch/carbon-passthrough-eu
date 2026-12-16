"""Fuel prices in common units, and running cost per technology."""

import numpy as np
import pandas as pd
import pytest

from carbon.stages.build import add_technology_costs, fuel_cost_of_label, fuel_price_per_mwh

CONFIG = {
    "fuel_prices": {"coal_mwh_per_tonne": 7.0, "gas_net_per_gross": 0.9, "lignite_eur_per_mwh": 2.0},
    "stack": {"plant_type": {"lignite": "lignite", "hard_coal": "hard_coal", "gas": "ccgt", "oil": "oil"}},
    "technologies": {
        "lignite": {"heat_rate": 2.5, "fuel_emission_factor": 0.4, "fuel": "lignite"},
        "hard_coal": {"heat_rate": 2.5, "fuel_emission_factor": 0.34, "fuel": "coal"},
        "ccgt": {"heat_rate": 2.0, "fuel_emission_factor": 0.2, "fuel": "gas"},
        "oil": {"heat_rate": 3.0, "fuel_emission_factor": 0.3, "fuel": "oil"},
    },
}


def one_hour() -> pd.DataFrame:
    return pd.DataFrame({"coal_usd": [84.0], "usd_per_eur": [1.2], "ttf": [18.0], "eua": [50.0]})


def test_fuel_prices_use_common_units():
    prices = fuel_price_per_mwh(one_hour(), CONFIG).iloc[0]
    assert prices["coal"] == pytest.approx(10.0)  # 84 USD/t = 70 EUR/t = 10 EUR/MWh
    assert prices["gas"] == pytest.approx(20.0)   # net energy costs more than gross
    assert prices["lignite"] == 2.0


def test_cost_is_fuel_plus_carbon():
    row = add_technology_costs(one_hour(), CONFIG).iloc[0]
    assert row["fuel_gas"] == pytest.approx(40.0)
    assert row["cost_gas"] == pytest.approx(40.0 + 0.4 * 50)
    assert row["cost_hard_coal"] == pytest.approx(25.0 + 0.85 * 50)
    assert pd.isna(row["cost_oil"])


def test_fuel_cost_follows_the_label():
    frame = pd.DataFrame({"fuel_lignite": [5.0] * 4, "fuel_gas": [40.0] * 4})
    label = pd.Series(["lignite", "gas", "inframarginal", None])
    cost = fuel_cost_of_label(frame, label, ["lignite", "gas"])
    assert cost.tolist()[:3] == [5.0, 40.0, 0.0]
    assert np.isnan(cost.iloc[3])
