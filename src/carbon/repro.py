"""Run every sub-step of one stage in one go, without the commit check.

Used by dvc repro. The day-to-day CLI still runs one sub-step at a time.
Example: python -m carbon.repro download
"""

import sys

from carbon.stages import STAGES
from carbon.utils import console, load_config


def main() -> None:
    if len(sys.argv) != 2:
        raise SystemExit("Usage: python -m carbon.repro <stage>")

    stage = sys.argv[1]
    module = STAGES.get(stage)
    if module is None:
        raise SystemExit(f"Stage '{stage}' is not written yet")

    config = load_config()
    for substep in module.SUBSTEPS:
        console.print(f"[bold]{stage}.{substep.name}[/bold]: {substep.title}")
        # force=False: cached raw files are reused, only missing ones are fetched.
        substep.run(config, False)


if __name__ == "__main__":
    main()
