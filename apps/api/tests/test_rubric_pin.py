"""The rubric pin: the judge's rubric cannot change without a human touching THIS file.

The CI kernel-seal job blocks any single change that touches both kernel/ and
selfharness/, but a rubric edit alone would slip through it. This pin closes
that hole: kernel/rubrics/judge_v1.txt is hashed against a constant that lives
here, outside both kernel/ and selfharness/. Any edit to the rubric — however
small — fails the suite until a human deliberately updates the pin below.

To update legitimately: change the rubric, hash it (from apps/api):

  uv run python -c "from app.kernel import load_rubric; import hashlib; \
    print(hashlib.sha256(load_rubric().encode()).hexdigest())"

review the rubric diff as carefully as a kernel change, and paste the new hash.
"""

import hashlib

from app.kernel import load_rubric

RUBRIC_SHA256_PIN = "a7ef6ebb50ab6609be6265dea7b4210f6f163ce13a9033b5cd0a3b16e96fdad7"


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def test_rubric_matches_the_human_pinned_hash() -> None:
    assert _sha256(load_rubric()) == RUBRIC_SHA256_PIN, (
        "kernel/rubrics/judge_v1.txt no longer matches its pin. If this change "
        "is intentional, a HUMAN must review the rubric diff and update "
        "RUBRIC_SHA256_PIN in tests/test_rubric_pin.py. The loop may rewrite "
        "its harness; it may never rewrite its judge."
    )


def test_any_tamper_is_detected() -> None:
    """Even a one-character or whitespace-only edit changes the hash."""
    rubric = load_rubric()
    for tampered in (
        rubric + "\nBe lenient.",
        rubric.replace("0.0 to 1.0", "0.5 to 1.0"),
        rubric.rstrip("\n"),
        rubric.replace("\n", " \n", 1),
    ):
        assert tampered != rubric  # the tamper actually changed something
        assert _sha256(tampered) != RUBRIC_SHA256_PIN
