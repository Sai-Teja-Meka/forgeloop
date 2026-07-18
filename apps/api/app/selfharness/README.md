# selfharness/ — the self-improvement loop

The trace miner (`miner.py`), the harness proposer (`proposer.py`), the
validation arena (`arena.py`), and the run orchestration (`loop.py`,
`jobs.py`). It consumes kernel interfaces read-only; the quality scorer and
the promotion gate live inside the seal (`kernel/gate.py`).

## The seal (the other side)

- Nothing in this directory may write to files under `apps/api/app/kernel/`
  or alter evaluator rubric files.
- CI enforces this: the `kernel-seal` job fails any change whose diff touches
  both this directory and `kernel/`. Keep kernel commits in separate pushes
  from selfharness commits.
- All harness mutations must be bounded by the harness JSON Schema whitelist
  and `harness.inert.json` (globally inert keys, conditionally inert keys
  under their condition, `applies_at: ingest` keys — all excluded), and are
  judged only by the sealed evaluator.

## Arena invariants (do not weaken)

1. The paired bootstrap runs on quality components ONLY; latency/cost are
   separate budget gates measured after warm-up. Environmental noise must
   never be able to produce a significant result.
2. Replays are interleaved A,B,A,B… in one process so drift hits both sides.
3. An incumbent replay of a traced query must reproduce the trace's
   `prompt_hash` through `build_prompt`, or the run aborts loudly.
4. Both sides' `evaluator_config_hash` pass `assert_comparable` before any
   comparison.
5. Both sides are built through `apply_settings_overrides` — the exact path
   production queries use.

The loop may rewrite its harness. It may never rewrite its judge.
