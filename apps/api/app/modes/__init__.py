"""Mode templates: the five ragai modes expressed purely as data.

Each YAML in this directory is a serialized kernel Harness — default parameter
sets plus prompt blocks, no code. A workspace's `mode` column names one of
these files; in Prompt 4 the chosen template seeds harness_versions v1.
"""

from functools import lru_cache
from pathlib import Path

import yaml

from app.kernel.types import Harness

_MODES_DIR = Path(__file__).parent


class UnknownModeError(ValueError):
    """No mode template with that name exists."""


def available_modes() -> frozenset[str]:
    return frozenset(path.stem for path in _MODES_DIR.glob("*.yaml"))


@lru_cache
def load_mode(name: str) -> Harness:
    if name not in available_modes():
        raise UnknownModeError(f"no mode template named {name!r}")
    raw = (_MODES_DIR / f"{name}.yaml").read_text(encoding="utf-8")
    return Harness.model_validate(yaml.safe_load(raw))
