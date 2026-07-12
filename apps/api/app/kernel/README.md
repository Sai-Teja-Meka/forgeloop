# kernel/ — the sealed kernel

This directory will hold the RAG pipeline atoms (parse, chunk, embed, retrieve,
build_prompt, generate, cite), the evaluator, and the promotion gate.

## The seal

- Code under `selfharness/` may **call** kernel interfaces, but must never
  **write** to files under `kernel/` or alter evaluator rubric files.
- CI enforces this: the `kernel-seal` job fails any change whose diff touches
  both `apps/api/app/kernel/` and `apps/api/app/selfharness/`.
- Kernel rules (from CLAUDE.md): pure single-purpose functions; I/O only
  through injected ports; `mypy --strict`; >= 95% branch coverage;
  property-based tests where sensible.

The self-improvement loop may rewrite its harness. It may never rewrite its judge.
