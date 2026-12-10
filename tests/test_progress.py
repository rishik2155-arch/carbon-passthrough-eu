from datetime import date, datetime, timedelta

from carbon.stages import STAGES
from carbon.utils import (
    STAGE_ORDER,
    load_config,
    new_progress,
    planned_day_of_substep,
    planned_substeps_of_stage,
    project_day,
)


def test_project_day_counts_from_start():
    progress = new_progress()
    assert project_day(progress) == 1

    progress["start_date"] = (date.fromisoformat(progress["start_date"]) - timedelta(days=4)).isoformat()
    assert project_day(progress) == 5


def test_session_past_midnight_counts_as_previous_day():
    progress = {"start_date": "2026-12-09"}
    assert project_day(progress, now=datetime(2026, 12, 9, 22, 0)) == 1
    assert project_day(progress, now=datetime(2026, 12, 10, 2, 9)) == 1
    assert project_day(progress, now=datetime(2026, 12, 10, 15, 45)) == 2


def test_written_stages_match_the_plan():
    config = load_config()
    for stage in STAGE_ORDER:
        module = STAGES[stage]
        if module is None:
            continue
        # A stage is written one sub-step at a time, so the written list
        # must match the start of the planned list, in the same order.
        written = [substep.name for substep in module.SUBSTEPS]
        planned = planned_substeps_of_stage(config, stage)
        assert written == planned[: len(written)]


def test_plan_days_follow_stage_order():
    config = load_config()
    last_day = 0
    for stage in STAGE_ORDER:
        for name in planned_substeps_of_stage(config, stage):
            day = planned_day_of_substep(config, stage, name)
            assert day >= last_day
            last_day = day
