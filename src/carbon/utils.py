"""Shared helpers: paths, config, progress file, git checks and printing."""

import json
import subprocess
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Callable

import yaml
from rich.console import Console

console = Console()

PROGRESS_FILE = ".carbon_progress.json"
CONFIG_FILE = "configs/config.yaml"

STAGE_ORDER = ["init", "download", "clean", "build", "replicate", "extend", "finalize"]

# A work day starts at 05:00, so a session that runs past midnight
# still counts as the day it started.
DAY_STARTS_AT_HOUR = 5


@dataclass
class Substep:
    name: str
    title: str
    commit: str
    run: Callable[[dict, bool], dict] = field(repr=False)


# ---------------------------------------------------------------------------
# Paths and config
# ---------------------------------------------------------------------------

def project_root() -> Path:
    """Walk up from the current folder until we find pyproject.toml."""
    here = Path.cwd().resolve()
    for folder in [here, *here.parents]:
        if (folder / "pyproject.toml").exists() and (folder / "src" / "carbon").exists():
            return folder
    raise SystemExit("Not inside the carbon project folder (no pyproject.toml found).")


def load_config() -> dict:
    path = project_root() / CONFIG_FILE
    if not path.exists():
        raise SystemExit(f"Missing {CONFIG_FILE}.")
    with open(path) as f:
        return yaml.safe_load(f)


def path_from_config(config: dict, key: str) -> Path:
    return project_root() / config["paths"][key]


# ---------------------------------------------------------------------------
# Progress file
# ---------------------------------------------------------------------------

def progress_path() -> Path:
    return project_root() / PROGRESS_FILE


def new_progress() -> dict:
    return {
        "start_date": work_date().isoformat(),
        "stages": {stage: {"status": "pending", "substeps": {}} for stage in STAGE_ORDER},
        "last_finished": None,
    }


def load_progress() -> dict | None:
    path = progress_path()
    if not path.exists():
        return None
    with open(path) as f:
        return json.load(f)


def save_progress(progress: dict) -> None:
    with open(progress_path(), "w") as f:
        json.dump(progress, f, indent=2)
        f.write("\n")


def mark_substep_done(progress: dict, stage: str, substep: Substep, total_substeps: int) -> None:
    now = datetime.now()
    stage_info = progress["stages"][stage]
    stage_info["substeps"][substep.name] = now.isoformat(timespec="seconds")
    if len(stage_info["substeps"]) >= total_substeps:
        stage_info["status"] = "done"
    else:
        stage_info["status"] = "in_progress"
    progress["last_finished"] = {
        "stage": stage,
        "substep": substep.name,
        "at": now.timestamp(),
        "commit": substep.commit,
    }


# ---------------------------------------------------------------------------
# Project calendar
# ---------------------------------------------------------------------------

def work_date(now: datetime | None = None) -> date:
    """Calendar date of the work day, with the day boundary at DAY_STARTS_AT_HOUR."""
    now = now or datetime.now()
    return (now - timedelta(hours=DAY_STARTS_AT_HOUR)).date()


def project_day(progress: dict, now: datetime | None = None) -> int:
    """Day 1 is the work day carbon init was first run."""
    start = date.fromisoformat(progress["start_date"])
    return (work_date(now) - start).days + 1


def plan_for_day(config: dict, day: int) -> dict | None:
    for entry in config["plan"]:
        if entry["day"] == day:
            return entry
    return None


def planned_substeps_of_stage(config: dict, stage: str) -> list[str]:
    """Sub-step names for a stage, in plan order, read from config.yaml."""
    names = []
    for entry in config["plan"]:
        for item in entry.get("substeps", []):
            item_stage, item_name = item.split(".")
            if item_stage == stage:
                names.append(item_name)
    return names


def first_planned_day_of_stage(config: dict, stage: str) -> int | None:
    for entry in config["plan"]:
        for item in entry.get("substeps", []):
            if item.split(".")[0] == stage:
                return entry["day"]
    return None


def planned_day_of_substep(config: dict, stage: str, substep_name: str) -> int | None:
    for entry in config["plan"]:
        for item in entry.get("substeps", []):
            if item == f"{stage}.{substep_name}":
                return entry["day"]
    return None


# ---------------------------------------------------------------------------
# Git checks (read only: this tool never creates or edits commits)
# ---------------------------------------------------------------------------

def git(*args: str) -> str:
    result = subprocess.run(
        ["git", *args], cwd=project_root(), capture_output=True, text=True
    )
    if result.returncode != 0:
        return ""
    return result.stdout.strip()


def last_commit_time() -> float | None:
    out = git("log", "-1", "--format=%ct")
    return float(out) if out else None


def commit_count() -> int:
    out = git("rev-list", "--count", "HEAD")
    return int(out) if out else 0


def has_commit_after(timestamp: float) -> bool:
    last = last_commit_time()
    return last is not None and last > timestamp
