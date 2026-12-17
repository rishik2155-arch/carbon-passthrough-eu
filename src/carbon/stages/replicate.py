"""Stage 4: pass-through regressions for each zone.

See docs/notes_regression.md for the model and the choices behind it.
Each sub-step writes one table to output/tables/.
"""

import pandas as pd
import statsmodels.api as sm

from carbon.stages.build import build_path, emission_rates, fuel_cost_of_label
from carbon.utils import Substep, path_from_config, project_root

# Versions of the regression: name -> (label column, keep inframarginal hours).
VERSIONS = {
    "main": ("marginal_tech_cost", True),
    "fossil_hours_only": ("marginal_tech_cost", False),
    "price_checked_label": ("marginal_tech_price_checked", True),
}


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def regression_sample(frame: pd.DataFrame, config: dict, label_column: str, keep_inframarginal: bool) -> pd.DataFrame:
    """Hours with a price, carbon cost and fuel cost, for one version of the label.

    Adds carbon_cost and fuel_cost (EUR/MWh) and the day, week and weekday columns.
    """
    label = frame[label_column]
    sample = frame[["price", "eua", "delivery_date", "local_hour"]].copy()
    sample["carbon_cost"] = label.map(emission_rates(config)).astype(float) * frame["eua"]
    sample["fuel_cost"] = fuel_cost_of_label(frame, label, config["stack"]["merit_order"])
    if not keep_inframarginal:
        sample = sample[label != "inframarginal"]
    sample = sample.dropna(subset=["price", "carbon_cost", "fuel_cost"])

    calendar = sample["delivery_date"].dt.isocalendar()
    sample["day"] = sample["delivery_date"]
    sample["week"] = calendar["year"].astype(int) * 100 + calendar["week"].astype(int)
    sample["weekday"] = sample["delivery_date"].dt.day_of_week
    return sample


def fixed_effects_ols(sample: pd.DataFrame, regressors: list[str], dummies: list[str], group: str):
    """OLS of price on regressors and dummies, with fixed effects for group.

    Fixed effects are removed by subtracting group means from every column, which
    gives the same coefficients as one dummy per group. Errors are clustered by group.
    Returns the statsmodels result and the within R2.
    """
    columns = sample[["price"] + regressors].astype(float)
    for name in dummies:
        columns = columns.join(pd.get_dummies(sample[name], prefix=name, drop_first=True, dtype=float))
    within = columns - columns.groupby(sample[group]).transform("mean")
    groups = pd.factorize(sample[group])[0]
    result = sm.OLS(within["price"], within.drop(columns="price")).fit(
        cov_type="cluster", cov_kwds={"groups": groups}
    )
    within_r2 = 1 - result.ssr / (within["price"] ** 2).sum()
    return result, within_r2


def ols_table(config: dict, group: str, dummies: list[str]) -> pd.DataFrame:
    """Pass-through estimates for every zone and version with fixed effects for group."""
    rows = []
    for zone in config["countries"]:
        frame = pd.read_parquet(build_path(config, zone))
        for version, (label_column, keep_inframarginal) in VERSIONS.items():
            sample = regression_sample(frame, config, label_column, keep_inframarginal)
            result, within_r2 = fixed_effects_ols(sample, ["carbon_cost", "fuel_cost"], dummies, group)
            low, high = result.conf_int().loc["carbon_cost"]
            rows.append({
                "zone": zone,
                "version": version,
                "fixed_effects": group,
                "beta": result.params["carbon_cost"],
                "beta_se": result.bse["carbon_cost"],
                "beta_low": low,
                "beta_high": high,
                "phi": result.params["fuel_cost"],
                "phi_se": result.bse["fuel_cost"],
                "within_r2": within_r2,
                "hours": len(sample),
                "groups": sample[group].nunique(),
            })
    return pd.DataFrame(rows).round(4)


def save_ols_table(config: dict, name: str, table: pd.DataFrame) -> dict:
    out_file = path_from_config(config, "tables") / f"{name}.csv"
    out_file.parent.mkdir(parents=True, exist_ok=True)
    table.to_csv(out_file, index=False)
    numbers = {
        f"{row.zone} {row.version}": f"beta {row.beta:.2f} (se {row.beta_se:.2f}), "
                                     f"fuel {row.phi:.2f} (se {row.phi_se:.2f}), {row.hours:,} hours"
        for row in table.itertuples()
    }
    return {"produced": [str(out_file.relative_to(project_root()))], "numbers": numbers}


# ---------------------------------------------------------------------------
# Sub-steps
# ---------------------------------------------------------------------------

def replicate_ols_day_fe(config: dict, force: bool) -> dict:
    # Compare hours within the same day. Hour dummies take out the usual daily shape.
    return save_ols_table(config, "ols_day_fe", ols_table(config, "day", ["local_hour"]))


def replicate_ols_week_fe(config: dict, force: bool) -> dict:
    # Compare hours within the same calendar week. Weekday dummies separate weekends from working days.
    return save_ols_table(config, "ols_week_fe", ols_table(config, "week", ["local_hour", "weekday"]))


SUBSTEPS = [
    Substep(
        name="ols_day_fe",
        title="OLS pass-through with day fixed effects",
        commit="Add OLS pass-through with day fixed effects",
        run=replicate_ols_day_fe,
    ),
    Substep(
        name="ols_week_fe",
        title="OLS pass-through with week fixed effects",
        commit="Add OLS pass-through with week fixed effects",
        run=replicate_ols_week_fe,
    ),
]
