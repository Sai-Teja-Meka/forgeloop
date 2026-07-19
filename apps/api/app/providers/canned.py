"""The canned provider: deterministic, in-process, dev/test only.

Exists so the golden-journey e2e, demos, and load smoke can drive the REAL
stack (API, worker, arena, gate) without a live LLM's nondeterminism or a
multi-gigabyte model in CI. The factory refuses to construct it when
FORGELOOP_ENV=production — same tripwire doctrine as the auth bypass.

Behavior is tuned so the self-improvement loop is exercising something real:
- judge prompts (detected by the rubric's verdict contract) get a fixed,
  well-formed verdict;
- pipeline prompts answer WELL (cited) when the system prompt carries the
  proposer's grounding rule, and poorly (uncited) otherwise — so a candidate
  harness that adds the rule measurably beats the incumbent, exactly like
  the hermetic test fakes.
"""

from app.kernel.types import Answer, Prompt, ProviderName, Usage

# Mirrors the tail of selfharness.proposer.GROUNDING_RULE. A literal, not an
# import: providers must not depend on selfharness. test_providers pins the
# two strings against each other so drift fails the suite.
GROUNDING_MARKER = "say so instead of guessing"

# The judge rubric instructs a JSON verdict with these fields; their presence
# in a system prompt is the judge-call signature. Pinned against load_rubric()
# in test_providers.
JUDGE_MARKER = '"score"'

STRONG_REPLY = "It is so [1]."
WEAK_REPLY = "I cannot say."
JUDGE_REPLY = '{"score": 0.9, "reasons": ["canned judge: fixed verdict"]}'


class CannedProvider:
    """ChatProvider port implementation; pure function of the prompt."""

    @property
    def name(self) -> ProviderName:
        return "canned"

    async def complete(
        self, prompt: Prompt, *, model: str, temperature: float, max_tokens: int
    ) -> Answer:
        if JUDGE_MARKER in prompt.system:
            text = JUDGE_REPLY
        elif GROUNDING_MARKER in prompt.system:
            text = STRONG_REPLY
        else:
            text = WEAK_REPLY
        return Answer(
            text=text,
            provider="canned",
            model=model,
            usage=Usage(input_tokens=10, output_tokens=10, cost_usd=0.0, latency_ms=1),
        )
