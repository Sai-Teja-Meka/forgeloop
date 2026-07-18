"""The self-improvement loop: miner, proposer, arena orchestration.

Consumes kernel interfaces read-only — the evaluator, the quality scorer,
and the promotion gate all live inside the seal (see README.md in this
directory for the seal rules). The loop may rewrite its harness; it may
never rewrite its judge.
"""
