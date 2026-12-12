"""Run every sub-step of one stage in one go, without the commit check.

Used by dvc repro. The day-to-day CLI still runs one sub-step at a time.
Examples:
    python -m carbon.repro download          (reuse cached raw files)
    python -m carbon.repro clean --force     (rebuild every output)
"""

import sys

from carbon.stages import STAGES
from carbon.utils import console, load_config


def main() -> None:
    args = sys.argv[1:]
    force = "--force" in args
    args = [a for a in args if a != "--force"]
    if len(args) != 1:
        raise SystemExit("Usage: python -m carbon.repro <stage> [--force]")

    stage = args[0]
    module = STAGES.get(stage)
    if module is None:
        raise SystemExit(f"Stage '{stage}' is not written yet")

    config = load_config()
    for substep in module.SUBSTEPS:
        console.print(f"[bold]{stage}.{substep.name}[/bold]: {substep.title}")
        # Without --force, files that already exist are reused (right for raw downloads).
        # Derived stages use --force in dvc.yaml so a code change rebuilds them.
        substep.run(config, force)


if __name__ == "__main__":
    main()
