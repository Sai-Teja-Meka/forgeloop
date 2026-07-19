"""The canned provider: deterministic, in-process, dev/test only.

Exists so the golden-journey e2e, demos, and load smoke can drive the REAL
stack (API, worker, arena, gate) without a live LLM's nondeterminism or a
multi-gigabyte model in CI. The factory refuses to construct it when
FORGELOOP_ENV=production — same tripwire doctrine as the auth bypass.

Behavior is tuned so the self-improvement loop is exercising something real:
- judge prompts (detected by the rubric's verdict contract) get a fixed,
  well-formed verdict;
- pipeline prompts ALWAYS cite [1] (so a query shows citations from the very
  first call), but only carry the expected fact ("grounded") when the system
  prompt holds the proposer's grounding rule. A candidate harness that adds
  the rule therefore beats the incumbent on the deterministic expected-facts
  check — a real, measurable delta the arena and gate can act on.
"""

from app.kernel.types import Answer, Prompt, ProviderName, Usage

# Mirrors a phrase from selfharness.proposer.GROUNDING_RULE. A literal, not an
# import: providers must not depend on selfharness. test_canned_provider pins
# it against the real rule so drift fails the suite.
GROUNDING_MARKER = "say so instead of guessing"

# The judge rubric instructs a JSON verdict with these fields; their presence
# in a system prompt is the judge-call signature. Pinned against load_rubric().
JUDGE_MARKER = '"score"'

# Both pipeline replies cite [1]; only STRONG contains the fact "grounded".
STRONG_REPLY = "The answer is grounded in the retrieved data [1]."
WEAK_REPLY = "It might be something like that [1]."
# The expected_fact a golden set uses to separate the two (STRONG has it).
QUALITY_FACT = "grounded"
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
