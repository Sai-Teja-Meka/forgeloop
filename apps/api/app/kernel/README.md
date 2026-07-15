# kernel/ — the sealed kernel

This directory holds the RAG pipeline atoms (parse, chunk, embed, retrieve,
rewrite_query, build_prompt, generate, cite, pipeline), the sealed evaluator
(`evaluator.py` + `rubrics/judge_v1.txt`), and — in a later prompt — the
promotion gate.

## The seal

- Code under `selfharness/` may **call** kernel interfaces, but must never
  **write** to files under `kernel/` or alter evaluator rubric files.
- CI enforces this three ways:
  1. the `kernel-seal` job fails any change whose diff touches both
     `apps/api/app/kernel/` and `apps/api/app/selfharness/`;
  2. `tests/test_rubric_pin.py` pins `rubrics/judge_v1.txt` by sha256 — any
     rubric edit fails the suite until a human reviews the diff and updates
     the pin constant (which lives outside both sealed directories);
  3. every eval outcome embeds `evaluator_config_hash` (rubric + judge model
     + weights + budgets), and `assert_comparable` refuses in code to compare
     outcomes produced by different evaluator configurations.
- Kernel rules (from CLAUDE.md): pure single-purpose functions; I/O only
  through injected ports; `mypy --strict`; >= 95% branch coverage;
  property-based tests where sensible.

The self-improvement loop may rewrite its harness. It may never rewrite its judge.
