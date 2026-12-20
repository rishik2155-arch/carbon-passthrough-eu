"""Stage 4: pass-through regressions for each zone.

See docs/notes_regression.md for the model and the choices behind it.
Each sub-step writes one table to output/tables/.
"""

import numpy as np
import pandas as pd
import statsmodels.api as sm
from linearmodels.iv import IV2SLS
from scipy.linalg import qr

from carbon.stages.build import build_path, emission_rates, fuel_cost_of_label, fuel_price_per_mwh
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


# Instrumented versions: name -> keep inframarginal hours.
IV_VERSIONS = {"main": True, "fossil_hours_only": False}
IV_DECILES = 10


def add_instrument_inputs(sample: pd.DataFrame, frame: pd.DataFrame, config: dict) -> pd.DataFrame:
    """Add residual load decile (within year), year and the day-ahead coal and gas prices."""
    year = frame["delivery_date"].dt.year
    decile = frame.groupby(year)["residual_load_fc"].transform(lambda s: pd.qcut(s, IV_DECILES, labels=False))
    prices = fuel_price_per_mwh(frame, config)
    extra = pd.DataFrame({"decile": decile, "year": year, "coal": prices["coal"], "gas": prices["gas"]})
    return sample.join(extra).dropna(subset=["decile", "coal", "gas"])


def demean(columns: pd.DataFrame, groups: pd.Series) -> pd.DataFrame:
    """Subtract group means, then drop columns with nothing left (absorbed by the fixed effects)."""
    within = columns - columns.groupby(groups).transform("mean")
    keep = within.abs().max() > 1e-9
    return within.loc[:, keep]


def drop_collinear(columns: pd.DataFrame) -> pd.DataFrame:
    """Keep a set of columns of full rank, dropping those the others already explain.

    Needed for week fixed effects: weeks that span New Year make some year
    dummies an exact mix of the others.
    """
    _, r, pivot = qr(columns.to_numpy(), mode="economic", pivoting=True)
    diagonal = np.abs(np.diag(r))
    rank = int((diagonal > diagonal.max() * 1e-10).sum())
    return columns.iloc[:, sorted(pivot[:rank])]


def iv_design(sample: pd.DataFrame, group: str, dummies: list[str]):
    """Outcome, controls, endogenous variables and instruments, all within group.

    Controls: the given dummies, year, and decile x year (scarcity and other direct
    effects of residual load). Instruments: decile x EUA, decile x coal, decile x gas.
    The lowest decile is the reference in both.
    """
    parts = [pd.get_dummies(sample[name], prefix=name, drop_first=True, dtype=float) for name in dummies]
    parts.append(pd.get_dummies(sample["year"], prefix="year", drop_first=True, dtype=float))
    decile_year = sample["decile"].astype(int).astype(str) + "_" + sample["year"].astype(str)
    decile_year = pd.get_dummies(decile_year, prefix="dy", dtype=float)
    parts.append(decile_year.loc[:, ~decile_year.columns.str.startswith("dy_0_")])
    controls = pd.concat(parts, axis=1)

    deciles = pd.get_dummies(sample["decile"].astype(int), prefix="d", dtype=float).iloc[:, 1:]
    instruments = pd.concat(
        [deciles.mul(sample[price], axis=0).add_suffix(f"_x_{price}") for price in ["eua", "coal", "gas"]], axis=1
    )

    groups = sample[group]
    outcome = sample["price"] - sample.groupby(groups)["price"].transform("mean")
    endogenous = demean(sample[["carbon_cost", "fuel_cost"]], groups)
    return outcome, drop_collinear(demean(controls, groups)), endogenous, demean(instruments, groups)


def fixed_effects_iv(sample: pd.DataFrame, group: str, dummies: list[str], cov: str = "clustered"):
    """2SLS of price on carbon and fuel cost, instrumented, with fixed effects for group.

    cov "clustered" clusters by group; cov "newey_west" uses a 168-hour Bartlett
    window on the hourly series (the sample must be in time order).
    """
    outcome, controls, endogenous, instruments = iv_design(sample, group, dummies)
    model = IV2SLS(outcome, controls, endogenous, instruments)
    if cov == "clustered":
        return model.fit(cov_type="clustered", clusters=pd.Series(pd.factorize(sample[group])[0], index=sample.index))
    return model.fit(cov_type="kernel", kernel="bartlett", bandwidth=168)


def carbon_to_fuel_ratio(result) -> tuple[float, float]:
    """beta / phi with a delta-method standard error.

    A wrong technology label scales both coefficients by about the same factor,
    so the ratio is more robust than beta alone (see docs/notes_instrument.md).
    """
    beta, phi = result.params["carbon_cost"], result.params["fuel_cost"]
    cov = result.cov.loc[["carbon_cost", "fuel_cost"], ["carbon_cost", "fuel_cost"]].to_numpy()
    gradient = np.array([1 / phi, -beta / phi**2])
    return float(beta / phi), float(np.sqrt(gradient @ cov @ gradient))


def iv_fits(config: dict, cov: str = "clustered"):
    """Yield (zone, version, fixed effects, 2SLS result) for every combination."""
    for zone in config["countries"]:
        frame = pd.read_parquet(build_path(config, zone))
        for version, keep_inframarginal in IV_VERSIONS.items():
            sample = regression_sample(frame, config, "marginal_tech_cost", keep_inframarginal)
            sample = add_instrument_inputs(sample, frame, config).sort_index()
            for group, dummies in [("day", ["local_hour"]), ("week", ["local_hour", "weekday"])]:
                yield zone, version, group, fixed_effects_iv(sample, group, dummies, cov)


def tsls_rows(config: dict, cov: str = "clustered") -> pd.DataFrame:
    """2SLS estimates for every zone, version and fixed effects choice."""
    rows = []
    for zone, version, group, result in iv_fits(config, cov):
        low, high = result.conf_int().loc["carbon_cost"]
        ratio, ratio_se = carbon_to_fuel_ratio(result)
        rows.append({
            "zone": zone, "version": version, "fixed_effects": group, "errors": cov,
            "beta": result.params["carbon_cost"], "beta_se": result.std_errors["carbon_cost"],
            "beta_low": low, "beta_high": high,
            "phi": result.params["fuel_cost"], "phi_se": result.std_errors["fuel_cost"],
            "beta_over_phi": ratio, "beta_over_phi_se": ratio_se,
            "hours": int(result.nobs),
        })
    return pd.DataFrame(rows).round(4)


def first_stage_row(result) -> dict:
    """Strength of the instruments for each endogenous variable, and the over-identification test.

    f_* is the robust Wald statistic of the excluded instruments divided by their
    number, comparable with the usual rule of thumb of 10. shea_r2_* is the partial
    R2 that allows for the other endogenous variable.
    """
    diagnostics = result.first_stage.diagnostics
    row = {}
    for name, short in [("carbon_cost", "carbon"), ("fuel_cost", "fuel")]:
        wald = diagnostics.loc[name, "f.stat"]
        instruments = int(str(diagnostics.loc[name, "f.dist"]).split("(")[1].rstrip(")"))
        row[f"f_{short}"] = wald / instruments
        row[f"partial_r2_{short}"] = diagnostics.loc[name, "partial.rsquared"]
        row[f"shea_r2_{short}"] = diagnostics.loc[name, "shea.rsquared"]
    overid = result.wooldridge_overid
    row.update({"overid_stat": overid.stat, "overid_df": overid.df, "overid_p": overid.pval})
    row["weak_carbon"] = row["f_carbon"] < 10
    return row


def save_table(config: dict, name: str, table: pd.DataFrame, numbers: dict) -> dict:
    out_file = path_from_config(config, "tables") / f"{name}.csv"
    out_file.parent.mkdir(parents=True, exist_ok=True)
    table.to_csv(out_file, index=False)
    return {"produced": [str(out_file.relative_to(project_root()))], "numbers": numbers}


def replicate_tsls(config: dict, force: bool) -> dict:
    # Residual load deciles times day-ahead prices instrument carbon and fuel cost.
    table = tsls_rows(config)
    numbers = {
        f"{r.zone} {r.version} {r.fixed_effects}": f"beta {r.beta:.2f} ({r.beta_se:.2f}), fuel {r.phi:.2f} ({r.phi_se:.2f}), "
                                                  f"ratio {r.beta_over_phi:.2f} ({r.beta_over_phi_se:.2f})"
        for r in table.itertuples()
    }
    return save_table(config, "tsls", table, numbers)


def replicate_first_stage(config: dict, force: bool) -> dict:
    # How well the instruments predict carbon and fuel cost, and whether they agree.
    rows = [
        {"zone": zone, "version": version, "fixed_effects": group} | first_stage_row(result)
        for zone, version, group, result in iv_fits(config)
    ]
    table = pd.DataFrame(rows).round(4)
    numbers = {
        f"{r.zone} {r.version} {r.fixed_effects}": (
            f"F carbon {r.f_carbon:.1f}, F fuel {r.f_fuel:.1f}, Shea R2 carbon {r.shea_r2_carbon:.3f}, "
            f"over-id p {r.overid_p:.3f}"
        )
        for r in table.itertuples()
    }
    return save_table(config, "first_stage", table, numbers)


def replicate_newey_west(config: dict, force: bool) -> dict:
    # Same 2SLS, with Newey-West errors (168-hour window) next to the clustered ones.
    clustered = pd.read_csv(path_from_config(config, "tables") / "tsls.csv")
    hac = tsls_rows(config, cov="newey_west")
    keys = ["zone", "version", "fixed_effects"]
    table = clustered[keys + ["beta", "beta_se", "phi_se", "beta_over_phi_se"]].merge(
        hac[keys + ["beta", "beta_se", "beta_low", "beta_high", "phi", "phi_se", "beta_over_phi", "beta_over_phi_se"]],
        on=keys, suffixes=("_clustered", "_nw"),
    )
    if not (table["beta_clustered"] - table["beta_nw"]).abs().lt(1e-3).all():
        raise SystemExit("Newey-West and clustered runs gave different coefficients")
    table = table.drop(columns="beta_clustered").rename(columns={"beta_nw": "beta"})
    numbers = {
        f"{r.zone} {r.version} {r.fixed_effects}": (
            f"beta {r.beta:.2f}, se clustered {r.beta_se_clustered:.2f}, Newey-West {r.beta_se_nw:.2f}"
        )
        for r in table.itertuples()
    }
    return save_table(config, "tsls_newey_west", table.round(4), numbers)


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
    Substep(
        name="tsls",
        title="2SLS pass-through: residual load deciles times day-ahead prices",
        commit="Add 2SLS pass-through with residual load instruments",
        run=replicate_tsls,
    ),
    Substep(
        name="first_stage",
        title="First stage: instrument strength and over-identification test",
        commit="Add first-stage diagnostics for the 2SLS",
        run=replicate_first_stage,
    ),
    Substep(
        name="newey_west",
        title="Newey-West errors for the 2SLS",
        commit="Add Newey-West errors for the 2SLS",
        run=replicate_newey_west,
    ),
]
