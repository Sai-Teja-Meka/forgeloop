# selfharness/ — the self-improvement loop

This directory will hold the trace miner, the harness proposer, and the
validation arena (Prompt 7). It consumes kernel interfaces read-only.

## The seal (the other side)

- Nothing in this directory may write to files under `apps/api/app/kernel/`
  or alter evaluator rubric files.
- CI enforces this: the `kernel-seal` job fails any change whose diff touches
  both this directory and `kernel/`.
- All harness mutations must be bounded by the harness JSON Schema whitelist
  and judged only by the sealed evaluator.

The loop may rewrite its harness. It may never rewrite its judge.
