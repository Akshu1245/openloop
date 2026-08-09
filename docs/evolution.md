# Governed evolution

OpenLoop improves *project behavior* without letting an agent certify its own rewrite.

## Lifecycle

`verified run → candidate → safety scan → benchmark → promote/reject → observe → rollback`

Verified runs can automatically stage two conservative forms of learning:

1. **Context candidates** — small evidence-backed facts/instructions already accepted by the
   context-learning rules.
2. **Skill candidates** — reusable procedures derived from commands that a verified run
   recorded as successfully exercised.

An operator can also stage a `SKILL.md` with `loop evolve stage-skill PATH`.

## Promotion gate

A candidate is not promotion-eligible unless all of these are true:

- no safety finding quarantined it;
- baseline has at least 3 evaluated cases;
- candidate has at least 3 evaluated cases;
- an evidence path actually exists on disk;
- regressions = 0;
- candidate pass rate is strictly greater than baseline pass rate.

Equal scores are not an improvement. A successful anecdote is not a benchmark.

`loop evolve evaluate` records evaluation results; it does not manufacture them. For agent
behavior, run the same task set against baseline and candidate configurations and save the
result artifact before recording the score.

## Safety boundary

Staged skills are screened for obvious instruction override, root-destructive commands,
encoded PowerShell, secret exfiltration and remote-pipe-to-shell shapes. This is a guardrail,
not a proof of safety.

Prompt and routing candidate types are deliberately non-self-activating in 0.2. Core safety,
verification and promotion policy must change through normal reviewed code changes.

## Rollback

Promotion records the previous artifact plus the SHA-256 of the activated artifact. Rollback
only proceeds when the current artifact still matches that hash. If a person or another tool
has changed it since promotion, OpenLoop refuses to overwrite the drift.

## Why not automatic promotion?

Automatic proposal generation removes repetitive bookkeeping. Automatic promotion would put
the evaluator, candidate author and release authority in one feedback loop, which makes a
single bad evaluation capable of permanently poisoning later runs. OpenLoop intentionally
keeps that boundary explicit.
