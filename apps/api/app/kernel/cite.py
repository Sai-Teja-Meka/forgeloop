"""cite(): resolve [n] markers in an answer to the chunks they cite."""

import re
from collections.abc import Sequence

from .types import Answer, Citation, CitedAnswer, ScoredChunk

_MARKER = re.compile(r"\[(\d+)\]")


def cite(answer: Answer, chunks: Sequence[ScoredChunk]) -> CitedAnswer:
    """Markers index into `chunks` 1-based, in the order build_prompt numbered them.

    Invalid markers (out of range) are dropped; each occurrence of a valid
    marker yields one Citation whose claim is the answer span since the
    previous marker.
    """
    text = answer.text
    citations: list[Citation] = []
    span_start = 0
    for match in _MARKER.finditer(text):
        number = int(match.group(1))
        # A claim reads like the sentence it came from: absorb punctuation
        # immediately after the marker into this span, not the next one.
        span_end = match.end()
        while span_end < len(text) and text[span_end] in ".,;:!?":
            span_end += 1
        claim = text[span_start:span_end].strip()
        span_start = span_end
        if 1 <= number <= len(chunks):
            citations.append(
                Citation(marker=number, chunk_id=chunks[number - 1].chunk_id, claim=claim)
            )
    return CitedAnswer(answer=answer, citations=tuple(citations))
