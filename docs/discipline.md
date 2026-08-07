# The discipline plane

Karpathy's four principles as machine-checked controls — not prose in a
`CLAUDE.md` that the model is trusted to remember.

Most projects encode coding discipline as advice: "keep it simple", "make
surgical changes", "state your assumptions". Advice is unverifiable. A model
that ignores it looks exactly like a model that followed it, because the only
evidence is the model's own narration.

Universal Loop treats discipline as a **contract with a verifier**:

1. the charter is injected into every bounded-execution prompt, and
2. every principle has a deterministic gate that runs on the resulting diff.

A violation becomes evidence at a path, with the same status as a failing test.
No model call happens anywhere in this plane, so the same diff and the same
session note always produce the same report.

## The four principles and their gates

| Principle | Gate | What is actually checked |
| --- | --- | --- |
| Think before coding | `declaration` | The host emitted a parseable declaration block. Silence on a non-trivial diff **fails**; an unresolved `AMBIGUITY:` **warns** and asks for the operator. |
| Simplicity first | `simplicity` | Net added lines, files touched, new files, new abstractions against a budget; speculative-code shapes (`for future use`, `just in case`, deferred TODOs) in added lines. |
| Surgical changes | `surgical` | Files outside the task's declared `allowed_files` **fail**. Comment/doc lines deleted without replacement, and formatting-only churn (added and removed text identical modulo whitespace), **warn**. |
| Goal-driven execution | `evidence` | The deterministic verification plane passed. Without it, success cannot be claimed regardless of what the session note says. |

## The declaration protocol

The prompt asks the host to end its session with a machine-readable block:

```
ASSUMPTION: the caller always passes a non-empty value
AMBIGUITY: which timezone should timestamps use?
TRADEOFF: skipped caching to keep the change small
PUSHBACK: the requested retry loop hides the real connection error
OUT_OF_SCOPE: `parse_config` also swallows errors — noticed, not touched
```

Parsing is line-based and literal (leading bullets and `>` quotes are tolerated).
`ASSUMPTION: none` is an explicit, auditable claim of relying on nothing
unstated. An empty block on a non-trivial change fails the `declaration` gate:
**silence is treated as an unmanaged assumption, not as certainty** — which is
precisely the failure mode the principle exists to catch.

Every block is appended to `.loop/discipline/DECLARATIONS.jsonl` with a run id,
so `loop discipline journal` answers a question no chat transcript can: *what
have my agents been quietly believing?*

## Advisory below L3, blocking at L3

- **L1 / L2** — findings land in `.loop/evidence/<run-id>/discipline.json` and
  in run warnings. A discipline finding never blocks a run a human is watching.
- **L3 (unattended)** — `strict=True`. Warnings become failures and a failed
  gate marks the verification failed, so the run cannot report success.

Budget overruns (`net +N lines exceeds budget`) fail at every level: a bounded
task that grew tenfold is no longer the task that was approved.

## CLI

```bash
loop discipline charter                      # the contract, as injected
loop discipline check --allow 'src/*'        # score the working-tree diff
loop discipline check --note NOTE.md --strict
loop discipline journal --limit 20           # the declaration ledger
```

`loop discipline check` exits non-zero when a gate fails, so it drops into CI or
a pre-commit hook unchanged. It reads the working tree directly — untracked
files are included as synthetic create hunks, because that is exactly where an
agent's new code lives and plain `git diff` omits it.

## Honest limits

- The gates read a diff, not intent. A genuinely necessary 900-line change fails
  the size budget; raise the budget for that task rather than deleting the gate.
- `allowed_files` must be declared for the `surgical` gate to make a scope claim.
  With no allow-list it reports `passed` rather than pretending to know.
- Abstraction detection is regex-shaped (`class X`, `interface X`, `*Factory`),
  so it catches the common overengineering tells, not every one.
- A host that fabricates a declaration block passes the `declaration` gate. That
  is why `evidence` exists: the verification plane, not the narration, decides
  whether the run succeeded.
- Everything is soft-fail inside the engine: a malformed note or an unreadable
  diff can never take down a run that would otherwise verify.
