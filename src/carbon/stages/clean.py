"""Stage 2: clean the raw ENTSO-E series.

Raw files hold one zone and one year each, in the zone's local time.
Here we join the years, move everything to UTC and check daylight saving days.
Outputs go to data/interim/<sub-step>/<dataset>_<zone>.parquet.
"""

from datetime import date, timedelta

import pandas as pd

from carbon.utils import Substep, path_from_config, project_root

# The day-ahead market (SDAC) runs on Central European Time for all our zones,
# including Spain and Portugal, so delivery days are counted in this time zone.
MARKET_TIMEZONE = "Europe/Brussels"

# ENTSO-E series downloaded per zone and year in the download stage.
ENTSOE_DATASETS = [
    "prices",
    "load_forecast",
    "wind_solar_forecast",
    "generation",
    "crossborder_prices",
]


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def zone_files(folder) -> dict:
    """Group yearly raw files by zone: {"DE_LU": [DE_LU_2019.parquet, ...]}.

    Zone names can contain an underscore (DE_LU, DK_1), so we split off the year only.
    """
    files = {}
    for path in sorted(folder.glob("*.parquet")):
        zone = path.stem.rsplit("_", 1)[0]
        files.setdefault(zone, []).append(path)
    return files


def to_utc(frame: pd.DataFrame) -> pd.DataFrame:
    """Convert a tz-aware index to UTC, sort it and drop repeated timestamps.

    Yearly chunks overlap by one interval at each year end, so the same
    timestamp can appear twice. We keep the first value.
    """
    frame = frame.copy()
    frame.index = pd.DatetimeIndex(frame.index).tz_convert("UTC")
    frame.index.name = "timestamp_utc"
    frame = frame.sort_index()
    frame = frame[~frame.index.duplicated(keep="first")]
    return frame


def hours_in_local_day(day: date, timezone: str = MARKET_TIMEZONE) -> int:
    """23 on the spring daylight saving day, 25 in autumn, 24 otherwise."""
    start = pd.Timestamp(day, tz=timezone)
    end = pd.Timestamp(day + timedelta(days=1), tz=timezone)
    return int((end - start) / pd.Timedelta(hours=1))


def add_local_time(frame: pd.DataFrame, timezone: str = MARKET_TIMEZONE) -> pd.DataFrame:
    """Add the market delivery date and local hour (0 to 23) to a UTC-indexed frame.

    On the autumn day the local hour 2 appears twice; in spring it is missing.
    The UTC index stays the key, so no hour is lost or doubled.
    """
    frame = frame.copy()
    local = frame.index.tz_convert(timezone)
    frame["delivery_date"] = local.normalize().tz_localize(None)
    frame["local_hour"] = local.hour
    return frame


def days_with_missing_hours(frame: pd.DataFrame, timezone: str = MARKET_TIMEZONE) -> pd.DataFrame:
    """Compare the hours found per delivery day with the hours that day should have.

    frame needs a UTC index and a delivery_date column (from add_local_time).
    Hours are counted on the UTC clock, so 15-minute rows count once per hour.
    """
    hours = pd.Series(frame.index.floor("h"), index=frame.index)
    found = hours.groupby(frame["delivery_date"].values).nunique()
    days = pd.DataFrame({"found": found})
    days["expected"] = [hours_in_local_day(day.date(), timezone) for day in days.index]
    return days[days["found"] != days["expected"]]


def to_hourly(frame: pd.DataFrame) -> pd.DataFrame:
    """Average 15-minute rows into UTC hours; hourly rows pass through unchanged.

    Prices are averaged (the hourly price is the mean of the four quarter prices),
    and so are MW values (mean power over the hour equals MWh in that hour).
    n_rows counts the source rows: 1 for hourly data, 4 for full 15-minute data.
    Anything else means a partial hour, marked complete = False.
    """
    value_columns = [c for c in frame.columns if c not in ("delivery_date", "local_hour")]
    hour = frame.index.floor("h")

    hourly = frame[value_columns].groupby(hour).mean()
    hourly["n_rows"] = frame.groupby(hour).size()
    hourly["complete"] = hourly["n_rows"].isin([1, 4])
    hourly.index.name = "timestamp_utc"

    # Delivery date and local hour come from the UTC hour itself, so DST days stay right.
    return add_local_time(hourly)


def full_hour_index(config: dict) -> pd.DatetimeIndex:
    """Every UTC hour whose CET delivery day lies inside the project period."""
    start = pd.Timestamp(config["period"]["start"], tz=MARKET_TIMEZONE)
    # DateOffset adds one calendar day; Timedelta(days=1) would add 24 hours and miss DST days.
    end = pd.Timestamp(config["period"]["end"], tz=MARKET_TIMEZONE) + pd.DateOffset(days=1)
    # Step through UTC hours: a range in local time would give 24 hours on DST days.
    return pd.date_range(start.tz_convert("UTC"), end.tz_convert("UTC"), freq="h", inclusive="left")


def fill_short_gaps(series: pd.Series, max_hours: int) -> pd.Series:
    """Interpolate runs of missing values that are at most max_hours long.

    Longer runs, and runs at the start or end of the series, stay missing.
    (pandas' interpolate(limit=...) would fill the first hours of a long gap too.)
    """
    missing = series.isna()
    run_id = (missing != missing.shift()).cumsum()
    run_length = missing.groupby(run_id).transform("size")
    short_gap = missing & (run_length <= max_hours)

    interpolated = series.interpolate(method="time", limit_area="inside")
    return series.where(~short_gap, interpolated)


def handle_gaps(hourly: pd.DataFrame, full_index: pd.DatetimeIndex, max_hours: int) -> pd.DataFrame:
    """Put a series on the full hourly grid and fill short gaps column by column.

    Adds two flags: row_missing (the hour was absent in the source) and
    filled (at least one value in the row was interpolated).
    """
    value_columns = [c for c in hourly.columns if c not in ("delivery_date", "local_hour", "n_rows", "complete")]
    frame = hourly.reindex(full_index)
    frame.index.name = "timestamp_utc"
    frame["row_missing"] = frame["n_rows"].isna()

    before = frame[value_columns].isna()
    for column in value_columns:
        # Columns that never report in a stretch (e.g. nuclear after 2023) stay empty.
        frame[column] = fill_short_gaps(frame[column], max_hours)
    frame["filled"] = (before & frame[value_columns].notna()).any(axis=1)

    frame["n_rows"] = frame["n_rows"].fillna(0).astype(int)
    frame["complete"] = frame["complete"].astype("boolean").fillna(False).astype(bool)
    frame = frame.drop(columns=["delivery_date", "local_hour"])
    return add_local_time(frame)


def flag_price_hours(frame: pd.DataFrame, floor: float) -> pd.DataFrame:
    """Add flags for negative prices and prices at the harmonised floor.

    Negative prices are kept: they are real market outcomes. The flags let the
    regressions drop or separate hours where renewables set the price.
    """
    frame = frame.copy()
    frame["negative"] = frame["value"] < 0
    frame["at_floor"] = frame["value"] <= floor + 0.01
    return frame


def negative_share_table(frames: dict) -> pd.DataFrame:
    """Share of hours with a negative price, by zone (rows) and year (columns), in percent."""
    shares = {}
    for zone, frame in frames.items():
        priced = frame[frame["value"].notna()]
        shares[zone] = priced.groupby(priced["delivery_date"].dt.year)["negative"].mean() * 100
    return pd.DataFrame(shares).T.round(2)


def output_path(config: dict, substep: str, dataset: str, zone: str):
    return path_from_config(config, "interim") / substep / f"{dataset}_{zone}.parquet"


# ---------------------------------------------------------------------------
# Sub-steps
# ---------------------------------------------------------------------------

def clean_utc(config: dict, force: bool) -> dict:
    raw_folder = path_from_config(config, "raw") / "entsoe"
    written, skipped, duplicates = 0, 0, 0

    for dataset in ENTSOE_DATASETS:
        for zone, paths in zone_files(raw_folder / dataset).items():
            out_file = output_path(config, "utc", dataset, zone)
            if out_file.exists() and not force:
                skipped += 1
                continue

            joined = pd.concat([pd.read_parquet(path) for path in paths])
            # Each yearly file has its own offset (+01:00 or +02:00); go via UTC first.
            joined.index = pd.to_datetime(joined.index, utc=True)
            cleaned = to_utc(joined)
            duplicates += len(joined) - len(cleaned)

            out_file.parent.mkdir(parents=True, exist_ok=True)
            cleaned.to_parquet(out_file)
            written += 1

    out_folder = path_from_config(config, "interim") / "utc"
    return {
        "produced": [f"{out_folder.relative_to(project_root())}/<dataset>_<zone>.parquet"],
        "numbers": {
            "files written / already there": f"{written} / {skipped}",
            "repeated timestamps dropped": f"{duplicates:,}",
        },
    }


def clean_dst(config: dict, force: bool) -> dict:
    # Add delivery date and local hour; flag days whose hour count does not fit the calendar.
    in_folder = path_from_config(config, "interim") / "utc"
    written, skipped = 0, 0
    incomplete = {}
    dst_days_ok = True

    for in_file in sorted(in_folder.glob("*.parquet")):
        dataset_zone = in_file.stem
        out_file = path_from_config(config, "interim") / "dst" / in_file.name
        if out_file.exists() and not force:
            skipped += 1
            continue

        frame = add_local_time(pd.read_parquet(in_file))
        # Keep only delivery days inside the project period (the raw pull runs one hour past the end).
        first_day = pd.Timestamp(config["period"]["start"])
        last_day = pd.Timestamp(config["period"]["end"])
        frame = frame[frame["delivery_date"].between(first_day, last_day)]
        bad_days = days_with_missing_hours(frame)
        if len(bad_days):
            incomplete[dataset_zone] = len(bad_days)
        # A short or long day that appears as a bad day would mean our DST logic is off.
        if (bad_days["found"] > bad_days["expected"]).any():
            dst_days_ok = False

        out_file.parent.mkdir(parents=True, exist_ok=True)
        frame.to_parquet(out_file)
        written += 1

    numbers = {
        "files written / already there": f"{written} / {skipped}",
        "more hours than the calendar allows": "none" if dst_days_ok else "YES, check DST logic",
    }
    if incomplete:
        worst = sorted(incomplete.items(), key=lambda item: -item[1])[:6]
        numbers["series with incomplete days"] = len(incomplete)
        numbers["most incomplete days"] = ", ".join(f"{name}: {count}" for name, count in worst)

    out_folder = path_from_config(config, "interim") / "dst"
    return {
        "produced": [f"{out_folder.relative_to(project_root())}/<dataset>_<zone>.parquet"],
        "numbers": numbers,
    }


def clean_hourly(config: dict, force: bool) -> dict:
    # One row per UTC hour for every series; the panel is hourly before and after Oct 2025.
    in_folder = path_from_config(config, "interim") / "dst"
    written, skipped = 0, 0
    quarter_hours, partial_hours, hours_out = 0, 0, 0

    for in_file in sorted(in_folder.glob("*.parquet")):
        out_file = path_from_config(config, "interim") / "hourly" / in_file.name
        if out_file.exists() and not force:
            skipped += 1
            continue

        hourly = to_hourly(pd.read_parquet(in_file))
        quarter_hours += int((hourly["n_rows"] == 4).sum())
        partial_hours += int((~hourly["complete"]).sum())
        hours_out += len(hourly)

        out_file.parent.mkdir(parents=True, exist_ok=True)
        hourly.to_parquet(out_file)
        written += 1

    out_folder = path_from_config(config, "interim") / "hourly"
    return {
        "produced": [f"{out_folder.relative_to(project_root())}/<dataset>_<zone>.parquet"],
        "numbers": {
            "files written / already there": f"{written} / {skipped}",
            "hourly rows": f"{hours_out:,}",
            "hours built from 4 quarter-hours": f"{quarter_hours:,}",
            "partial hours (kept, marked incomplete)": partial_hours,
        },
    }


def clean_gaps(config: dict, force: bool) -> dict:
    # Full hourly grid; short gaps filled, long gaps left missing and flagged.
    in_folder = path_from_config(config, "interim") / "hourly"
    full_index = full_hour_index(config)
    max_hours = config["max_gap_hours"]
    written, skipped = 0, 0
    report = []

    for in_file in sorted(in_folder.glob("*.parquet")):
        out_file = path_from_config(config, "interim") / "gaps" / in_file.name
        if out_file.exists() and not force:
            skipped += 1
            continue

        frame = handle_gaps(pd.read_parquet(in_file), full_index, max_hours)
        missing_rows = int(frame["row_missing"].sum())
        filled_rows = int(frame["filled"].sum())
        still_missing = int(frame["row_missing"].sum() - (frame["row_missing"] & frame["filled"]).sum())
        if missing_rows:
            report.append(f"{in_file.stem}: {missing_rows} absent, {filled_rows} filled, {still_missing} left")

        out_file.parent.mkdir(parents=True, exist_ok=True)
        frame.to_parquet(out_file)
        written += 1

    out_folder = path_from_config(config, "interim") / "gaps"
    numbers = {
        "files written / already there": f"{written} / {skipped}",
        "hours per series": f"{len(full_index):,}",
        "fill rule": f"interpolate gaps up to {max_hours} hours",
    }
    for line in report:
        name, detail = line.split(": ", 1)
        numbers[name] = detail
    return {
        "produced": [f"{out_folder.relative_to(project_root())}/<dataset>_<zone>.parquet"],
        "numbers": numbers,
    }


def clean_negative_prices(config: dict, force: bool) -> dict:
    # Flag negative and floor prices for our zones and the neighbours; summary table by year.
    in_folder = path_from_config(config, "interim") / "gaps"
    out_folder = path_from_config(config, "interim") / "negative_prices"
    table_file = path_from_config(config, "tables") / "negative_price_share.csv"
    floor = config["price_floor"]
    frames = {}
    written, skipped = 0, 0

    price_files = sorted(in_folder.glob("prices_*.parquet")) + sorted(in_folder.glob("crossborder_prices_*.parquet"))
    for in_file in price_files:
        zone = in_file.stem.replace("crossborder_prices_", "").replace("prices_", "")
        out_file = out_folder / in_file.name
        if out_file.exists() and not force:
            frames[zone] = pd.read_parquet(out_file)
            skipped += 1
            continue

        frame = flag_price_hours(pd.read_parquet(in_file), floor)
        out_file.parent.mkdir(parents=True, exist_ok=True)
        frame.to_parquet(out_file)
        frames[zone] = frame
        written += 1

    table = negative_share_table(frames)
    table_file.parent.mkdir(parents=True, exist_ok=True)
    table.to_csv(table_file, index_label="zone")

    numbers = {"files written / already there": f"{written} / {skipped}"}
    for zone in config["countries"]:
        frame = frames[zone]
        numbers[f"{zone} negative hours"] = (
            f"{int(frame['negative'].sum()):,} "
            f"({frame['negative'].mean() * 100:.1f}%), at floor: {int(frame['at_floor'].sum())}, "
            f"2026 share: {table.loc[zone].get(2026, float('nan')):.1f}%"
        )
    return {
        "produced": [
            f"{out_folder.relative_to(project_root())}/<prices file>.parquet",
            str(table_file.relative_to(project_root())),
        ],
        "numbers": numbers,
    }


SUBSTEPS = [
    Substep(
        name="utc",
        title="Join yearly files and convert timestamps to UTC",
        commit="Add clean stage: join yearly files and convert to UTC",
        run=clean_utc,
    ),
    Substep(
        name="dst",
        title="Add delivery date and local hour, check daylight saving days",
        commit="Add DST handling with delivery date and local hour",
        run=clean_dst,
    ),
    Substep(
        name="hourly",
        title="Average 15-minute data into hours",
        commit="Aggregate 15-minute data to hourly",
        run=clean_hourly,
    ),
    Substep(
        name="gaps",
        title="Full hourly grid, fill short gaps, flag long ones",
        commit="Fill short gaps and flag long ones on a full hourly grid",
        run=clean_gaps,
    ),
    Substep(
        name="negative_prices",
        title="Flag negative and floor prices",
        commit="Flag negative and floor prices, table of negative hours by year",
        run=clean_negative_prices,
    ),
]
