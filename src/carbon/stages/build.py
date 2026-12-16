"""Stage 3: build the variables the regressions need.

Each sub-step reads the zone file from the step before, adds columns and writes
data/processed/build_<zone>.parquet again. The first step starts from the panel.
"""

import numpy as np
import pandas as pd

from carbon.stages.clean import lagged_daily
from carbon.utils import Substep, path_from_config, project_root

FORECAST_COLUMNS = ["solar_fc", "wind_onshore_fc", "wind_offshore_fc"]


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def zero_before_first_report(series: pd.Series) -> tuple[pd.Series, pd.Series]:
    """Treat a forecast as 0 before ENTSO-E first publishes it.

    PL solar starts in Apr 2020 and PL offshore wind in Jun 2026; before that the
    technology was too small to forecast (or did not exist). Gaps after the first
    report stay missing. Returns the series and a flag for the zero-filled hours.
    """
    first = series.first_valid_index()
    filled = pd.Series(False, index=series.index)
    if first is None:
        return series.fillna(0.0), ~filled
    before = series.index < first
    filled[before] = True
    series = series.copy()
    series[before] = 0.0
    return series, filled


def residual_load(frame: pd.DataFrame) -> tuple[pd.Series, pd.Series]:
    """Load forecast minus wind and solar forecasts (MW), and a zero-fill flag."""
    total_variable = pd.Series(0.0, index=frame.index)
    any_filled = pd.Series(False, index=frame.index)
    for column in FORECAST_COLUMNS:
        series, filled = zero_before_first_report(frame[column])
        total_variable = total_variable + series
        any_filled = any_filled | filled
    return frame["load_fc"] - total_variable, any_filled


def technology_output(frame: pd.DataFrame, columns: list[str]) -> pd.Series:
    """Sum of the ENTSO-E columns that make up one technology (MW).

    Columns a zone does not report count as zero. An hour where every reported
    column is missing stays missing.
    """
    present = [c for c in columns if c in frame.columns]
    if not present:
        return pd.Series(0.0, index=frame.index)
    return frame[present].sum(axis=1, min_count=1)


def floor_and_capacity(output: pd.Series, window_days: int, floor_quantile: float) -> tuple[pd.Series, pd.Series]:
    """Rolling floor (low quantile) and capacity (maximum) of hourly output over the past window.

    The window looks back only, including the current hour, so a plant closure
    shows up in capacity within one window.
    """
    rolling = output.rolling(f"{window_days}D", min_periods=24)
    floor = rolling.quantile(floor_quantile)
    capacity = rolling.max()
    return floor, capacity


def add_supply_stack(frame: pd.DataFrame, stack: dict) -> pd.DataFrame:
    """Add output, floor, capacity and flexible block per technology, plus fossil demand.

    flex = capacity - floor (never below zero).
    fossil_demand = fossil output above the floors, the amount the flexible blocks must cover.
    """
    frame = frame.copy()
    fossil_output = pd.Series(0.0, index=frame.index)
    fossil_floor = pd.Series(0.0, index=frame.index)
    for tech in stack["merit_order"]:
        output = technology_output(frame, stack["columns"][tech])
        floor, capacity = floor_and_capacity(output, stack["window_days"], stack["floor_quantile"])
        frame[f"out_{tech}"] = output
        frame[f"floor_{tech}"] = floor
        frame[f"cap_{tech}"] = capacity
        frame[f"flex_{tech}"] = (capacity - floor).clip(lower=0)
        fossil_output = fossil_output + output
        fossil_floor = fossil_floor + floor
    frame["fossil_output"] = fossil_output
    frame["fossil_demand"] = fossil_output - fossil_floor
    return frame


def marginal_technology(frame: pd.DataFrame, merit_order: list[str], by_cost: bool = False) -> pd.Series:
    """Label each hour with the technology whose flexible block covers the last MW of fossil demand.

    Walk the merit order adding flexible blocks; the first non-empty block where the
    running total reaches fossil_demand is marginal (a demand exactly on an edge
    belongs to the lower block).
    - fossil_demand <= 0: no fossil plant is flexing, label "inframarginal".
    - fossil_demand above the whole stack: the dearest block with room is marginal.
    - fossil_demand missing: label missing.

    With by_cost, the order in each hour follows cost_<tech>, cheapest first, so coal
    and gas can swap. A technology without a cost (oil) goes last.
    """
    demand = frame["fossil_demand"].to_numpy()
    flex = np.column_stack([frame[f"flex_{tech}"].fillna(0).to_numpy() for tech in merit_order])
    if by_cost:
        cost = np.column_stack([frame[f"cost_{tech}"].to_numpy(dtype=float) for tech in merit_order])
        order = np.argsort(np.where(np.isnan(cost), np.inf, cost), axis=1, kind="stable")
    else:
        order = np.tile(np.arange(len(merit_order)), (len(frame), 1))
    flex = np.take_along_axis(flex, order, axis=1)
    running_total = flex.cumsum(axis=1)

    has_room = flex > 0
    reaches = (running_total >= demand[:, None]) & has_room
    first_reached = reaches.argmax(axis=1)
    none_reached = ~reaches.any(axis=1)

    # Dearest block with any room, for demand above the whole stack.
    last_with_room = flex.shape[1] - 1 - has_room[:, ::-1].argmax(axis=1)
    position = np.where(none_reached, last_with_room, first_reached)
    choice = order[np.arange(len(frame)), position]

    labels = np.array(merit_order, dtype=object)[choice]
    labels = np.where(demand <= 0, "inframarginal", labels)
    labels = np.where(np.isnan(demand), None, labels)
    return pd.Series(labels, index=frame.index, name="marginal_tech")


def price_checked_label(frame: pd.DataFrame, label: pd.Series, merit_order: list[str], tolerance: float) -> pd.Series:
    """Move a label down when the price is clearly below that technology's running cost.

    The new label is the dearest technology with room whose cost is at most
    price + tolerance, or "inframarginal" if there is none.
    For robustness checks only: it uses the price, which the regressions explain.
    """
    limit = frame["price"].to_numpy() + tolerance
    own_cost = np.full(len(frame), np.nan)
    best_cost = np.full(len(frame), -np.inf)
    best = np.full(len(frame), "inframarginal", dtype=object)
    for tech in merit_order:
        cost = frame[f"cost_{tech}"].to_numpy(dtype=float)
        own_cost = np.where(label == tech, cost, own_cost)
        fits = (cost <= limit) & (frame[f"flex_{tech}"].to_numpy() > 0) & (cost > best_cost)
        best = np.where(fits, tech, best)
        best_cost = np.where(fits, cost, best_cost)
    too_dear = own_cost > limit
    return pd.Series(np.where(too_dear, best, label), index=frame.index)


def load_follower(frame: pd.DataFrame, merit_order: list[str], hours: int, min_load_range: float) -> pd.Series:
    """Technology whose output moves most with residual load within +-hours of each hour.

    For each technology: slope of output on the residual load forecast in the window.
    The largest positive slope wins. Missing where residual load is too flat.
    """
    width = 2 * hours + 1
    load = frame["residual_load_fc"]
    window = load.rolling(width, center=True)
    variance = window.var()
    slopes = pd.DataFrame({
        tech: frame[f"out_{tech}"].rolling(width, center=True).cov(load) / variance for tech in merit_order
    })
    moving = (window.max() - window.min() >= min_load_range) & (slopes.max(axis=1) > 0)
    follower = pd.Series(None, index=frame.index, dtype=object)
    follower[moving] = slopes[moving].idxmax(axis=1)
    return follower


def agreement(first: pd.Series, second: pd.Series, technologies: list[str]) -> tuple[float, float]:
    """Share of hours (%) where two labels agree, and the share expected by chance.

    Only hours where both name a technology count.
    """
    both = first.isin(technologies) & second.isin(technologies)
    a, b = first[both], second[both]
    by_chance = (a.value_counts(normalize=True) * b.value_counts(normalize=True)).sum()
    return float((a == b).mean() * 100), float(by_chance * 100)


def emission_rates(config: dict) -> dict:
    """CO2 per MWh of electricity (t/MWh) for each stack block, plus 0 for inframarginal hours.

    Rate = heat rate (MWh fuel per MWh electricity) times fuel emission factor (t CO2 per MWh fuel).
    """
    rates = {"inframarginal": 0.0}
    for tech, plant in config["stack"]["plant_type"].items():
        values = config["technologies"][plant]
        rates[tech] = values["heat_rate"] * values["fuel_emission_factor"]
    return rates


def fuel_price_per_mwh(frame: pd.DataFrame, config: dict) -> pd.DataFrame:
    """Fuel prices in EUR per MWh of fuel, for lignite, coal and gas.

    Needs the columns coal_usd (USD/t), usd_per_eur and ttf (EUR per gross MWh),
    all already lagged one day.
    """
    units = config["fuel_prices"]
    prices = pd.DataFrame(index=frame.index)
    prices["lignite"] = units["lignite_eur_per_mwh"]
    prices["coal"] = frame["coal_usd"] / frame["usd_per_eur"] / units["coal_mwh_per_tonne"]
    prices["gas"] = frame["ttf"] / units["gas_net_per_gross"]
    return prices


def add_technology_costs(frame: pd.DataFrame, config: dict) -> pd.DataFrame:
    """Add fuel_<tech> and cost_<tech> (EUR per MWh of electricity) for each stack block.

    fuel_<tech> = heat rate * fuel price
    cost_<tech> = fuel_<tech> + emission rate * EUA price

    Oil has no price series. It is marginal in almost no hours, so its cost stays missing.
    """
    frame = frame.copy()
    prices = fuel_price_per_mwh(frame, config)
    rates = emission_rates(config)
    for tech, plant in config["stack"]["plant_type"].items():
        values = config["technologies"][plant]
        if values["fuel"] in prices:
            fuel = values["heat_rate"] * prices[values["fuel"]]
        else:
            fuel = pd.Series(np.nan, index=frame.index)
        frame[f"fuel_{tech}"] = fuel
        frame[f"cost_{tech}"] = fuel + rates[tech] * frame["eua"]
    return frame


def fuel_cost_of_label(frame: pd.DataFrame, label: pd.Series, merit_order: list[str]) -> pd.Series:
    """Fuel cost of the labelled technology in each hour; zero for inframarginal hours."""
    cost = pd.Series(np.nan, index=frame.index)
    cost[label == "inframarginal"] = 0.0
    for tech in merit_order:
        hours = label == tech
        cost[hours] = frame.loc[hours, f"fuel_{tech}"]
    return cost


def congestion(frame: pd.DataFrame, neighbours: list[str], tolerance: float, min_share: float) -> pd.DataFrame:
    """Share of borders with a price difference above tolerance, and the congested flag.

    Equal prices mean the border had room and both zones formed one market.
    Borders without a neighbour price in an hour are left out of the share.
    Returns congestion_share (0 to 1) and congested (1, 0 or missing).
    """
    gaps = pd.DataFrame({n: (frame["price"] - frame[f"price_{n}"]).abs() for n in neighbours})
    share = (gaps > tolerance).where(gaps.notna()).astype(float).mean(axis=1)
    congested = (share >= min_share).astype(float).where(share.notna())
    return pd.DataFrame({"congestion_share": share, "congested": congested})


def build_path(config: dict, zone: str):
    return path_from_config(config, "processed") / f"build_{zone}.parquet"


# ---------------------------------------------------------------------------
# Sub-steps
# ---------------------------------------------------------------------------

def build_residual_load(config: dict, force: bool) -> dict:
    # Residual load forecast: known before the auction, later the basis of the instrument.
    numbers = {}
    produced = []
    for zone in config["countries"]:
        out_file = build_path(config, zone)
        produced.append(str(out_file.relative_to(project_root())))
        panel = pd.read_parquet(path_from_config(config, "processed") / f"panel_{zone}.parquet")

        panel["residual_load_fc"], panel["residual_fc_zero_filled"] = residual_load(panel)
        panel.to_parquet(out_file)

        res = panel["residual_load_fc"]
        corr = panel[["price", "residual_load_fc"]].corr().iloc[0, 1]
        numbers[zone] = (
            f"mean {res.mean() / 1000:.1f} GW, below zero {(res < 0).mean() * 100:.1f}% of hours, "
            f"missing {int(res.isna().sum())}, corr with price {corr:.2f}"
        )
    return {"produced": produced, "numbers": numbers}


def build_supply_stack(config: dict, force: bool) -> dict:
    # Floors, capacities and flexible blocks per fossil technology, hour by hour.
    stack = config["stack"]
    numbers = {"window / floor quantile": f"{stack['window_days']} days / {stack['floor_quantile']}"}
    produced = []
    for zone in config["countries"]:
        path = build_path(config, zone)
        produced.append(str(path.relative_to(project_root())))
        frame = add_supply_stack(pd.read_parquet(path), stack)
        frame.to_parquet(path)

        parts = []
        for tech in stack["merit_order"]:
            cap = frame[f"cap_{tech}"].mean() / 1000
            floor_share = (frame[f"floor_{tech}"] / frame[f"cap_{tech}"]).mean() * 100
            if cap >= 0.05:
                parts.append(f"{tech} cap {cap:.1f} GW floor {floor_share:.0f}%")
        numbers[zone] = ", ".join(parts)
    return {"produced": produced, "numbers": numbers}


def build_marginal_tech(config: dict, force: bool) -> dict:
    # Label every hour with its price-setting technology (or "inframarginal").
    merit_order = config["stack"]["merit_order"]
    numbers = {}
    produced = []
    for zone in config["countries"]:
        path = build_path(config, zone)
        produced.append(str(path.relative_to(project_root())))
        frame = pd.read_parquet(path)
        frame["marginal_tech"] = marginal_technology(frame, merit_order)
        frame.to_parquet(path)

        share = frame["marginal_tech"].value_counts(normalize=True) * 100
        price = frame.groupby("marginal_tech")["price"].mean()
        numbers[zone] = ", ".join(
            f"{tech} {share[tech]:.0f}% ({price[tech]:.0f} EUR)" for tech in share.index
        )
    numbers["format"] = "share of hours (mean price)"
    return {"produced": produced, "numbers": numbers}


def build_emission_intensity(config: dict, force: bool) -> dict:
    # e_m: emission rate of the marginal technology in each hour.
    rates = emission_rates(config)
    numbers = {"rates (tCO2/MWh)": ", ".join(f"{k} {v:.2f}" for k, v in rates.items())}
    produced = []
    for zone in config["countries"]:
        path = build_path(config, zone)
        produced.append(str(path.relative_to(project_root())))
        frame = pd.read_parquet(path)
        frame["e_m"] = frame["marginal_tech"].map(rates).astype(float)
        frame.to_parquet(path)

        by_year = frame.groupby(frame["delivery_date"].dt.year)["e_m"].mean()
        numbers[zone] = (
            f"mean e_m {frame['e_m'].mean():.2f}, missing {int(frame['e_m'].isna().sum())}, "
            f"{by_year.index[0]}: {by_year.iloc[0]:.2f}, {by_year.index[-1]}: {by_year.iloc[-1]:.2f}"
        )
    return {"produced": produced, "numbers": numbers}


def build_fuel_cost(config: dict, force: bool) -> dict:
    # Fuel and full running cost per technology, and the fuel cost of the marginal one.
    merit_order = config["stack"]["merit_order"]
    rate = pd.read_parquet(path_from_config(config, "raw") / "fx" / "eurusd.parquet")["usd_per_eur"]
    numbers = {}
    produced = []
    for zone in config["countries"]:
        path = build_path(config, zone)
        produced.append(str(path.relative_to(project_root())))
        frame = pd.read_parquet(path)
        frame["usd_per_eur"] = lagged_daily(rate, frame["delivery_date"], config["lags"]["fuel_days"])
        frame = add_technology_costs(frame, config)
        frame["fuel_cost"] = fuel_cost_of_label(frame, frame["marginal_tech"], merit_order)
        frame.to_parquet(path)
        numbers[zone] = f"mean fuel cost of marginal technology {frame['fuel_cost'].mean():.1f} EUR/MWh"

    # Fuel and carbon prices are the same in every zone, so one zone shows the costs.
    year = frame["delivery_date"].dt.year
    for tech in ["lignite", "hard_coal", "gas"]:
        by_year = frame.groupby(year)[f"cost_{tech}"].mean()
        numbers[f"{tech} cost with carbon"] = ", ".join(f"{y}: {v:.0f}" for y, v in by_year.items())
    coal_dearer = (frame["cost_hard_coal"] > frame["cost_gas"]).groupby(year).mean() * 100
    numbers["coal dearer than gas, % of hours"] = ", ".join(f"{y}: {v:.0f}" for y, v in coal_dearer.items())
    return {"produced": produced, "numbers": numbers}


def build_mef_check(config: dict, force: bool) -> dict:
    # Final label with a cost-based merit order, then two checks: price against cost, and load following.
    merit_order = config["stack"]["merit_order"]
    check = config["mef_check"]
    rates = emission_rates(config)
    numbers = {}
    produced = []
    rows = []
    for zone in config["countries"]:
        path = build_path(config, zone)
        produced.append(str(path.relative_to(project_root())))
        frame = pd.read_parquet(path)

        fixed = frame["marginal_tech"]
        label = marginal_technology(frame, merit_order, by_cost=True)
        checked = price_checked_label(frame, label, merit_order, check["price_tolerance"])
        follower = load_follower(frame, merit_order, check["follow_hours"], check["min_load_range"])

        # The main regressions use marginal_tech_cost; the others are for robustness.
        frame["marginal_tech_cost"] = label
        frame["marginal_tech_price_checked"] = checked
        frame["load_follower"] = follower
        frame["e_m"] = label.map(rates).astype(float)
        frame["e_m_fixed_order"] = fixed.map(rates).astype(float)
        frame["e_m_price_checked"] = checked.map(rates).astype(float)
        frame["fuel_cost"] = fuel_cost_of_label(frame, label, merit_order)
        frame.to_parquet(path)

        known = label.notna() & frame["price"].notna()
        moved = (checked != label)[known].mean() * 100
        agree_fixed, _ = agreement(fixed, follower, merit_order)
        agree_cost, chance = agreement(label, follower, merit_order)
        for name, labels in [("fixed_order", fixed), ("cost_order", label), ("price_checked", checked),
                             ("load_follower", follower)]:
            share = labels.value_counts(normalize=True) * 100
            rows.append({"zone": zone, "label": name} | {t: round(share.get(t, 0.0), 1)
                                                         for t in ["inframarginal"] + merit_order})
        numbers[zone] = (
            f"swapped by cost {(label != fixed)[known].mean() * 100:.0f}%, price below cost {moved:.0f}%, "
            f"agrees with load follower {agree_cost:.0f}% (fixed order {agree_fixed:.0f}%, chance {chance:.0f}%), "
            f"mean e_m {frame['e_m'].mean():.2f}"
        )

    table_file = path_from_config(config, "tables") / "marginal_tech_shares.csv"
    table_file.parent.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(rows).to_csv(table_file, index=False)
    produced.append(str(table_file.relative_to(project_root())))
    return {"produced": produced, "numbers": numbers}


def build_congestion(config: dict, force: bool) -> dict:
    # Flag hours when the zone's price splits from its neighbours.
    rule = config["congestion"]
    numbers = {}
    produced = []
    for zone in config["countries"]:
        path = build_path(config, zone)
        produced.append(str(path.relative_to(project_root())))
        frame = pd.read_parquet(path)
        flags = congestion(frame, config["neighbours"][zone], rule["price_tolerance"], rule["min_border_share"])
        frame[["congestion_share", "congested"]] = flags
        frame.to_parquet(path)

        by_year = frame.groupby(frame["delivery_date"].dt.year)["congested"].mean() * 100
        numbers[zone] = (
            f"congested {frame['congested'].mean() * 100:.0f}% of hours "
            f"({by_year.index[0]}: {by_year.iloc[0]:.0f}%, {by_year.index[-1]}: {by_year.iloc[-1]:.0f}%), "
            f"missing {int(frame['congested'].isna().sum())}"
        )
    return {"produced": produced, "numbers": numbers}


SUBSTEPS = [
    Substep(
        name="residual_load",
        title="Residual load forecast (load minus wind and solar forecasts)",
        commit="Add build stage: residual load forecast",
        run=build_residual_load,
    ),
    Substep(
        name="supply_stack",
        title="Supply stack: floor, capacity and flexible block per fossil technology",
        commit="Add supply stack with data-based floors and capacities",
        run=build_supply_stack,
    ),
    Substep(
        name="marginal_tech",
        title="Marginal (price-setting) technology per hour",
        commit="Add marginal technology per hour with tests",
        run=build_marginal_tech,
    ),
    Substep(
        name="emission_intensity",
        title="Emission intensity e_m of the marginal technology",
        commit="Add emission intensity of the marginal technology",
        run=build_emission_intensity,
    ),
    Substep(
        name="fuel_cost",
        title="Fuel and carbon cost per technology",
        commit="Add fuel and carbon cost per technology",
        run=build_fuel_cost,
    ),
    Substep(
        name="mef_check",
        title="Cost-based merit order, and checks on the marginal technology",
        commit="Add cost-based merit order and marginal technology checks",
        run=build_mef_check,
    ),
    Substep(
        name="congestion",
        title="Congestion flag from price differences with neighbours",
        commit="Add congestion flag and the DVC build stage",
        run=build_congestion,
    ),
]
