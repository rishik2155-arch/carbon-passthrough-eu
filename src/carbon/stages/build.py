"""Stage 3: build the variables the regressions need.

Each sub-step reads the zone file from the step before, adds columns and writes
data/processed/build_<zone>.parquet again. The first step starts from the panel.
"""

import pandas as pd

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
]
