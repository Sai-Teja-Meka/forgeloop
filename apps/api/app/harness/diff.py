"""Key-level structured diff between two harness versions.

Deliberately not a text diff: the unit of change is a dotted schema key
(e.g. "retrieval.top_k") with its old and new JSON values, which is what the
web diff viewer renders and what the future proposer/arena reason about.
Lists (prompt blocks, rules) are compared as whole values at their key.
"""

from collections.abc import Iterator
from typing import Literal

from pydantic import BaseModel, JsonValue

from app.kernel.types import Harness

DiffOp = Literal["added", "removed", "changed"]


class HarnessChange(BaseModel, frozen=True):
    key: str
    op: DiffOp
    from_value: JsonValue = None
    to_value: JsonValue = None


def _walk(a: JsonValue, b: JsonValue, prefix: str) -> Iterator[HarnessChange]:
    if isinstance(a, dict) and isinstance(b, dict):
        for key in sorted(a.keys() | b.keys()):
            path = f"{prefix}.{key}" if prefix else key
            if key not in b:
                yield HarnessChange(key=path, op="removed", from_value=a[key])
            elif key not in a:
                yield HarnessChange(key=path, op="added", to_value=b[key])
            else:
                yield from _walk(a[key], b[key], path)
    elif a != b:
        yield HarnessChange(key=prefix, op="changed", from_value=a, to_value=b)


def harness_diff(a: Harness, b: Harness) -> list[HarnessChange]:
    """Every key whose value differs between a and b, in key order."""
    return list(_walk(a.model_dump(mode="json"), b.model_dump(mode="json"), ""))
