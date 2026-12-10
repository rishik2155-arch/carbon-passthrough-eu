"""carbon: step-by-step CLI for the carbon pass-through research project.

Rules:
- Stages run in order: init, download, clean, build, replicate, extend, finalize.
- Each call runs only the next unfinished sub-step of a stage, then stops.
- Before the next sub-step, a git commit made after the last one must exist.
- This tool reads git history but never creates, edits or backdates commits.
- There is no run-all command. 'dvc repro' rebuilds everything for reviewers.
"""

import typer
from rich.panel import Panel
from rich.table import Table

from carbon.stages import STAGES
from carbon.utils import (
    STAGE_ORDER,
    commit_count,
    console,
    first_planned_day_of_stage,
    has_commit_after,
    load_config,
    load_progress,
    mark_substep_done,
    new_progress,
    plan_for_day,
    planned_day_of_substep,
    planned_substeps_of_stage,
    project_day,
    save_progress,
)

app = typer.Typer(
    help="Carbon cost pass-through in European power prices (DE, ES, PL, 2019-2026).",
    no_args_is_help=True,
    add_completion=False,
)


# ---------------------------------------------------------------------------
# Checks before running a sub-step
# ---------------------------------------------------------------------------

def require_progress() -> dict:
    progress = load_progress()
    if progress is None:
        console.print("[red]No .carbon_progress.json yet. Run: carbon init[/red]")
        raise typer.Exit(1)
    return progress


def require_previous_stage_done(progress: dict, stage: str) -> None:
    index = STAGE_ORDER.index(stage)
    if index == 0:
        return
    previous = STAGE_ORDER[index - 1]
    if progress["stages"][previous]["status"] != "done":
        console.print(f"[red]Stage '{previous}' is not finished. Run: carbon {previous}[/red]")
        raise typer.Exit(1)


def require_commit_since_last_substep(progress: dict) -> None:
    last = progress.get("last_finished")
    if last is None:
        return
    if has_commit_after(last["at"]):
        return
    console.print(
        Panel(
            f"Last sub-step [bold]{last['stage']}.{last['substep']}[/bold] has no commit yet.\n\n"
            "Commit your work first, then run this again:\n\n"
            f"  git add .\n"
            f"  git commit -m \"{last['commit']}\"",
            title="Waiting for a commit",
            border_style="yellow",
        )
    )
    raise typer.Exit(1)


def next_substep(progress: dict, stage: str):
    done = progress["stages"][stage]["substeps"]
    for substep in STAGES[stage].SUBSTEPS:
        if substep.name not in done:
            return substep
    return None


def stage_after(stage: str) -> str | None:
    index = STAGE_ORDER.index(stage)
    return STAGE_ORDER[index + 1] if index + 1 < len(STAGE_ORDER) else None


def suggested_next_command(progress: dict, stage: str) -> str:
    if progress["stages"][stage]["status"] != "done":
        return f"carbon {stage}"
    following = stage_after(stage)
    return f"carbon {following}" if following else "carbon status"


# ---------------------------------------------------------------------------
# Running one sub-step
# ---------------------------------------------------------------------------

def run_one_substep(stage: str, force: bool, yes: bool) -> None:
    config = load_config()

    if stage == "init":
        progress = load_progress() or new_progress()
    else:
        progress = require_progress()
        require_previous_stage_done(progress, stage)

    require_commit_since_last_substep(progress)

    if STAGES[stage] is None:
        day = first_planned_day_of_stage(config, stage)
        console.print(f"[yellow]The code for stage '{stage}' is not written yet. "
                      f"It is planned to start on Day {day}.[/yellow]")
        raise typer.Exit(1)

    substep = next_substep(progress, stage)
    if substep is None:
        console.print(f"[green]Stage '{stage}' is already complete.[/green] "
                      f"Next: {suggested_next_command(progress, stage)}")
        return

    today = project_day(progress)
    planned = planned_day_of_substep(config, stage, substep.name)
    if planned is not None and planned > today and not yes:
        console.print(f"[yellow]{stage}.{substep.name} is planned for Day {planned}; "
                      f"today is Day {today}.[/yellow]")
        if not typer.confirm("Work ahead of plan?", default=False):
            raise typer.Exit(0)

    console.print(f"[bold]Running {stage}.{substep.name}[/bold]: {substep.title}")
    result = substep.run(config, force)

    # Count against the full plan, not only the sub-steps written so far.
    total = len(planned_substeps_of_stage(config, stage))
    mark_substep_done(progress, stage, substep, total)
    save_progress(progress)
    print_substep_summary(config, progress, stage, substep, result)


def print_substep_summary(config, progress, stage, substep, result) -> None:
    day = project_day(progress)
    done_count = len(progress["stages"][stage]["substeps"])
    total = len(planned_substeps_of_stage(config, stage))

    lines = [f"[bold green]Sub-step done:[/bold green] {stage}.{substep.name} "
             f"({done_count}/{total} in this stage)", ""]

    lines.append("[bold]Produced[/bold]")
    for item in result.get("produced", []):
        lines.append(f"  {item}")
    for key, value in result.get("numbers", {}).items():
        lines.append(f"  {key}: {value}")

    lines += [
        "",
        "[bold]Suggested commit[/bold]",
        "  git add .",
        f"  git commit -m \"{substep.commit}\"",
        "",
        f"[bold]Project day[/bold] {day} of 14",
    ]
    plan = plan_for_day(config, day)
    if plan:
        lines.append(f"[bold]Today's focus[/bold] {plan['focus']}")
    lines.append(f"[bold]Next command[/bold] {suggested_next_command(progress, stage)}")

    console.print(Panel("\n".join(lines), border_style="green"))


# ---------------------------------------------------------------------------
# Stage commands (one per stage, no run-all)
# ---------------------------------------------------------------------------

FORCE = typer.Option(False, "--force", help="Redo the work even if outputs exist.")
YES = typer.Option(False, "--yes", "-y", help="Skip the 'ahead of plan' question.")


@app.command()
def init(force: bool = FORCE, yes: bool = YES):
    """Create folders, git and DVC, check the ENTSO-E token."""
    run_one_substep("init", force, yes)


@app.command()
def download(force: bool = FORCE, yes: bool = YES):
    """Download the next raw data source."""
    run_one_substep("download", force, yes)


@app.command()
def clean(force: bool = FORCE, yes: bool = YES):
    """Run the next cleaning step."""
    run_one_substep("clean", force, yes)


@app.command()
def build(force: bool = FORCE, yes: bool = YES):
    """Build the next analysis variable."""
    run_one_substep("build", force, yes)


@app.command()
def replicate(force: bool = FORCE, yes: bool = YES):
    """Run the next replication estimate."""
    run_one_substep("replicate", force, yes)


@app.command()
def extend(force: bool = FORCE, yes: bool = YES):
    """Run the next extension."""
    run_one_substep("extend", force, yes)


@app.command()
def finalize(force: bool = FORCE, yes: bool = YES):
    """Produce the next final output."""
    run_one_substep("finalize", force, yes)


# ---------------------------------------------------------------------------
# Overview commands
# ---------------------------------------------------------------------------

@app.command()
def status():
    """Project day, stages done, sub-steps left, commits and remaining plan."""
    config = load_config()
    progress = require_progress()
    day = project_day(progress)

    console.print(f"[bold]Project day {day} of 14[/bold] (started {progress['start_date']}), "
                  f"commits so far: {commit_count()}")

    table = Table(title="Stages")
    table.add_column("Stage")
    table.add_column("Status")
    table.add_column("Done")
    table.add_column("Left")
    for stage in STAGE_ORDER:
        info = progress["stages"][stage]
        all_names = planned_substeps_of_stage(config, stage)
        left = [n for n in all_names if n not in info["substeps"]]
        status_text = info["status"] if STAGES[stage] else "not written yet"
        table.add_row(stage, status_text, f"{len(all_names) - len(left)}/{len(all_names)}",
                      ", ".join(left) if left else "-")
    console.print(table)

    remaining = Table(title="Remaining plan")
    remaining.add_column("Day")
    remaining.add_column("Focus")
    for entry in config["plan"]:
        if entry["day"] >= day:
            marker = " (today)" if entry["day"] == day else ""
            remaining.add_row(f"{entry['day']}{marker}", entry["focus"])
    console.print(remaining)


@app.command()
def today():
    """Today's planned tasks from the 14-day plan."""
    config = load_config()
    progress = require_progress()
    day = project_day(progress)
    plan = plan_for_day(config, day)

    if plan is None:
        console.print(f"Day {day}: outside the 14-day plan. Run carbon status.")
        return

    lines = [f"[bold]Focus:[/bold] {plan['focus']}", ""]
    for item in plan.get("substeps", []):
        stage, name = item.split(".")
        done = name in progress["stages"][stage]["substeps"]
        mark = "[green]done[/green]" if done else "todo"
        lines.append(f"  {mark}  carbon {stage}  ({name})")
    for note in plan.get("notes", []):
        lines.append(f"  note: {note}")
    console.print(Panel("\n".join(lines), title=f"Day {day} of 14"))


if __name__ == "__main__":
    app()
