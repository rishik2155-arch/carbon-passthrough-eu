"""Stage 0: set up folders, git, DVC and check the ENTSO-E token."""

import os
import subprocess

from dotenv import load_dotenv

from carbon.utils import Substep, console, path_from_config, project_root


def setup_project(config: dict, force: bool) -> dict:
    root = project_root()
    produced = []

    # 1. Folders from the config
    for key in ["raw", "manual", "interim", "processed", "tables", "figures", "paper"]:
        folder = path_from_config(config, key)
        if not folder.exists():
            folder.mkdir(parents=True)
            produced.append(f"created {folder.relative_to(root)}/")

    # 2. Git repository
    if not (root / ".git").exists():
        subprocess.run(["git", "init", "-b", "main"], cwd=root, check=True)
        produced.append("git init")

    # 3. DVC repository
    if not (root / ".dvc").exists():
        subprocess.run(["dvc", "init", "-q"], cwd=root, check=True)
        produced.append("dvc init")

    # 4. ENTSO-E token, read from .env (never committed)
    load_dotenv(root / ".env")
    token = os.getenv("ENTSOE_API_KEY", "").strip()
    if token:
        token_status = "found"
    else:
        token_status = "missing"
        console.print(
            "[yellow]ENTSOE_API_KEY not found in .env. Request one at "
            "transparency.entsoe.eu (register, then email transparency@entsoe.eu "
            "with subject 'Restful API access'). Needed from Day 2.[/yellow]"
        )

    if not produced:
        produced.append("everything already in place")

    return {
        "produced": produced,
        "numbers": {
            "countries": ", ".join(config["countries"]),
            "period": f"{config['period']['start']} to {config['period']['end']}",
            "ENTSO-E token": token_status,
        },
    }


SUBSTEPS = [
    Substep(
        name="setup",
        title="Folders, git, DVC and ENTSO-E token check",
        commit="Initialise DVC and data folders",
        run=setup_project,
    ),
]
