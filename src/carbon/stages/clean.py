"""Stage 2: clean the raw ENTSO-E series.

Raw files hold one zone and one year each, in the zone's local time.
Here we join the years, move everything to UTC and check daylight saving days.
Outputs go to data/interim/<sub-step>/<dataset>_<zone>.parquet.
"""

import pandas as pd

from carbon.utils import Substep, path_from_config, project_root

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


SUBSTEPS = [
    Substep(
        name="utc",
        title="Join yearly files and convert timestamps to UTC",
        commit="Add clean stage: join yearly files and convert to UTC",
        run=clean_utc,
    ),
]
