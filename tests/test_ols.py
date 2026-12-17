"""Fixed effects regression: known answers and the regression sample."""

import numpy as np
import pandas as pd
import pytest
import statsmodels.api as sm

from carbon.stages.replicate import fixed_effects_ols, regression_sample
from carbon.utils import load_config


def made_up_hours(days: int = 60) -> pd.DataFrame:
    """Price with true beta 0.9 and phi 1.1, a large day effect and an hour effect."""
    rng = np.random.default_rng(1)
    n = days * 24
    day = np.repeat(np.arange(days), 24)
    hour = np.tile(np.arange(24), days)
    day_effect = rng.normal(0, 50, days)[day]
    # Costs move with the day effect, so leaving it out would bias beta.
    carbon = 20 + 0.5 * day_effect + rng.normal(0, 10, n)
    fuel = 40 - 0.3 * carbon + rng.normal(0, 10, n)
    price = 0.9 * carbon + 1.1 * fuel + day_effect + 2 * np.sin(hour) + rng.normal(0, 1, n)
    return pd.DataFrame({"price": price, "carbon_cost": carbon, "fuel_cost": fuel, "day": day, "local_hour": hour})


def test_recovers_the_true_coefficients():
    result, within_r2 = fixed_effects_ols(made_up_hours(), ["carbon_cost", "fuel_cost"], ["local_hour"], "day")
    assert result.params["carbon_cost"] == pytest.approx(0.9, abs=0.02)
    assert result.params["fuel_cost"] == pytest.approx(1.1, abs=0.02)
    assert 0.9 < within_r2 < 1


def test_same_as_one_dummy_per_day():
    data = made_up_hours(days=20)
    ours, _ = fixed_effects_ols(data, ["carbon_cost", "fuel_cost"], ["local_hour"], "day")
    dummies = pd.get_dummies(data[["day", "local_hour"]].astype(str), drop_first=True, dtype=float)
    full = sm.OLS(data["price"], sm.add_constant(data[["carbon_cost", "fuel_cost"]].join(dummies))).fit()
    assert ours.params["carbon_cost"] == pytest.approx(full.params["carbon_cost"])
    assert ours.params["fuel_cost"] == pytest.approx(full.params["fuel_cost"])


def test_sample_costs_and_missing_hours():
    frame = pd.DataFrame({
        "price": [50.0, 60.0, np.nan, 10.0],
        "eua": 100.0,
        "delivery_date": pd.Timestamp("2024-12-30"),
        "local_hour": [0, 1, 2, 3],
        "label": ["gas", "oil", "gas", "inframarginal"],
        "fuel_lignite": 5.0, "fuel_hard_coal": 20.0, "fuel_gas": 40.0, "fuel_oil": np.nan,
    })
    config = load_config()
    sample = regression_sample(frame, config, "label", keep_inframarginal=True)
    # Oil has no fuel cost and hour 2 has no price.
    assert sample["local_hour"].tolist() == [0, 3]
    assert sample["carbon_cost"].tolist() == pytest.approx([1.85 * 0.202 * 100, 0.0])
    assert sample["fuel_cost"].tolist() == [40.0, 0.0]
    # 30 Dec 2024 belongs to ISO week 1 of 2025.
    assert sample["week"].tolist() == [202501, 202501]
    assert len(regression_sample(frame, config, "label", keep_inframarginal=False)) == 1
