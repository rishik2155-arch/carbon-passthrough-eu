"""Emission rates per stack block."""

from carbon.stages.build import emission_rates
from carbon.utils import load_config


def test_rates_are_heat_rate_times_fuel_factor():
    config = {
        "stack": {"plant_type": {"gas": "ccgt"}},
        "technologies": {"ccgt": {"heat_rate": 2.0, "fuel_emission_factor": 0.2}},
    }
    assert emission_rates(config) == {"inframarginal": 0.0, "gas": 0.4}


def test_project_rates_are_in_the_usual_range():
    rates = emission_rates(load_config())
    # Typical plant values: lignite about 1.0, coal about 0.85, gas about 0.37 tCO2/MWh.
    assert 0.9 < rates["lignite"] < 1.1
    assert 0.75 < rates["hard_coal"] < 0.95
    assert 0.33 < rates["gas"] < 0.42
    assert rates["lignite"] > rates["hard_coal"] > rates["gas"] > rates["inframarginal"]
