"""Registry of stages in the order they must run.

A stage module is added on the day its code is written. Until then its
entry here is None and the CLI reports which day it is planned for.
"""

import importlib

from carbon.utils import STAGE_ORDER


def load_stages() -> dict:
    stages = {}
    for name in STAGE_ORDER:
        module_name = f"carbon.stages.{name}"
        try:
            stages[name] = importlib.import_module(module_name)
        except ModuleNotFoundError as error:
            if error.name != module_name:
                raise
            stages[name] = None
    return stages


STAGES = load_stages()
