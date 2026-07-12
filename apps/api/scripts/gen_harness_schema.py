"""Regenerate the committed harness JSON Schema from the kernel Harness type.

Run after any change to the harness models in app/kernel/types.py:

    uv run python scripts/gen_harness_schema.py

The schema is derived, never hand-edited; test_harness_schema.py fails CI
whenever the committed file and the derivation disagree.
"""

from app.harness.schema import SCHEMA_PATH, write_harness_schema


def main() -> None:
    write_harness_schema()
    print(f"wrote {SCHEMA_PATH}")


if __name__ == "__main__":
    main()
