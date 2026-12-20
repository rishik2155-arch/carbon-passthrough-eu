"""2SLS recovers the true pass-through when the label is noisy and OLS does not."""

import numpy as np
import pandas as pd
import pytest

from carbon.stages.replicate import fixed_effects_iv, fixed_effects_ols


def made_up_market(days: int = 400, seed: int = 3, wrong_share: float = 0.3) -> pd.DataFrame:
    """Coal sets the price in tight hours, gas otherwise. 30% of labels are wrong.

    The true price is carbon cost + fuel cost of the real technology, plus a direct
    scarcity effect of residual load that the decile controls must absorb.
    """
    rng = np.random.default_rng(seed)
    n = days * 24
    day = np.repeat(np.arange(days), 24)
    hour = np.tile(np.arange(24), days)
    eua = (20 + np.cumsum(rng.normal(0, 2, days)).clip(-15, 80))[day]
    coal = (10 + rng.normal(0, 1, days))[day]
    gas = (20 + rng.normal(0, 3, days))[day]
    residual = rng.normal(0, 1, n) + np.sin(hour / 4)
    is_coal = residual > 0
    price = np.where(is_coal, 0.85 * eua + 2.5 * coal, 0.37 * eua + 1.85 * gas)
    price = price + 5 * residual + rng.normal(0, 3, n)

    wrong = rng.random(n) < wrong_share
    labelled_coal = np.where(wrong, ~is_coal, is_coal)
    frame = pd.DataFrame({
        "price": price,
        "carbon_cost": np.where(labelled_coal, 0.85, 0.37) * eua,
        "fuel_cost": np.where(labelled_coal, 2.5 * coal, 1.85 * gas),
        "eua": eua, "coal": coal, "gas": gas,
        "day": day, "local_hour": hour,
        "year": 2020 + day // 200,
    })
    frame["decile"] = pd.Series(residual).groupby(frame["year"]).transform(lambda s: pd.qcut(s, 10, labels=False))
    return frame


def test_iv_recovers_full_pass_through_with_correct_labels():
    iv = fixed_effects_iv(made_up_market(wrong_share=0.0), "day", ["local_hour"])
    assert iv.params["carbon_cost"] == pytest.approx(1.0, abs=0.05)
    assert iv.params["fuel_cost"] == pytest.approx(1.0, abs=0.05)


def test_wrong_labels_push_ols_down_and_iv_up_but_not_the_ratio():
    # A wrong yes/no label inflates 2SLS by about 1 / (1 - 2 * error rate).
    data = made_up_market(wrong_share=0.2)
    ols, _ = fixed_effects_ols(data, ["carbon_cost", "fuel_cost"], ["local_hour"], "day")
    iv = fixed_effects_iv(data, "day", ["local_hour"])
    assert ols.params["carbon_cost"] < 0.85
    assert iv.params["carbon_cost"] == pytest.approx(1 / (1 - 2 * 0.2), abs=0.15)
    assert iv.params["carbon_cost"] / iv.params["fuel_cost"] == pytest.approx(1.0, abs=0.1)


def test_newey_west_runs_and_gives_positive_errors():
    data = made_up_market(days=100)
    iv = fixed_effects_iv(data, "day", ["local_hour"], cov="newey_west")
    assert (iv.std_errors[["carbon_cost", "fuel_cost"]] > 0).all()


def test_drop_collinear_keeps_full_rank():
    from carbon.stages.replicate import drop_collinear

    frame = pd.DataFrame({"a": [1.0, 0, 1, 0], "b": [0.0, 1, 0, 1], "c": [1.0, 1, 1, 1], "d": [1.0, 2, 3, 4]})
    kept = drop_collinear(frame)
    assert kept.shape[1] == 3
    assert np.linalg.matrix_rank(kept.to_numpy()) == 3


def test_first_stage_finds_strong_instruments_in_made_up_market():
    from carbon.stages.replicate import first_stage_row

    row = first_stage_row(fixed_effects_iv(made_up_market(wrong_share=0.0), "day", ["local_hour"]))
    assert row["f_carbon"] > 10 and row["f_fuel"] > 10
    assert not row["weak_carbon"]
    assert row["shea_r2_carbon"] > 0.5
    # Valid instruments in the made-up market: the over-identification test does not reject.
    assert row["overid_p"] > 0.01
