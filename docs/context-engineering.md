# Context engineering

Loop engineering fixed *who drives* the agent. Context engineering fixes *what
the agent is looking at*. Universal Loop implements two abstractions, both
deterministic, both local, both free — no second model API bill.

## 1. Context as a variable

A loop that pastes a 200 KB pytest log, a 5 000-line file dump, and a research
digest into every prompt spends the host's window on bytes it already read. Two
iterations later the goal has scrolled out of scope.

Instead, store the artifact once and hand the host a **handle**:

```bash
python -m pytest -q > /tmp/pytest.log
loop context put pytest_log --file /tmp/pytest.log
loop context put schema --file db/schema.sql --tag db
loop context ls
```

The prompt receives an *index*, not the contents:

```text
## Stored context variables
- `@ctx:pytest_log` — 4182 lines / 214.6KB from `/tmp/pytest.log`
  > ============ test session starts ============ platform linux …
- `@ctx:schema` — 612 lines / 31.2KB from `db/schema.sql`
```

The host then queries what it needs, recursively, at whatever depth the task
demands:

```bash
loop context peek pytest_log --grep '^(FAILED|ERROR)'
loop context peek pytest_log --grep 'AssertionError' -C 4
loop context peek schema --lines 120:180
loop context peek pytest_log --tail 40
```

Guarantees:

| Property | Value |
| --- | --- |
| Single artifact cap | 4 MB, truncated with an explicit marker (never silently) |
| Peek response cap | 32 KB — a peek can't blow the window it protects |
| Ledger budget | `loop context prune --budget-mb 64`, coldest evicted first |
| Persistence | `.loop/context/vars/` + JSON index; survives resume and crash |
| Naming | `[A-Za-z0-9._-]{1,64}` — no traversal, no shell metacharacters |

`@ctx:name` handles inside a prompt can also be expanded inline
(`ContextLedger.expand_handles`) with a bounded excerpt, so a handle typo shows
up as a visible marker instead of an empty prompt.

## 2. Durable context files

A skill says *how to do a class of work*. A context file says *what is true
about this repository*: the package manager, the test command that actually
works, the constraint someone learned the hard way at 2am.

```bash
loop context add test-invocation \
  --kind instruction \
  --scope 'tests/**' --scope pyproject.toml \
  --confidence 0.9 \
  --body 'Run `python -m pytest -q`. Bare `pytest` misses the src layout.'

loop context show --goal "fix the failing auth test"
```

Each file is Markdown with front matter under `.loop/context/`:

```markdown
---
name: "test-invocation"
kind: "instruction"
scope: ["tests/**", "pyproject.toml"]
confidence: 0.9
evidence: ["run:abc123 verification passed"]
uses: 7
---
Run `python -m pytest -q`. Bare `pytest` misses the src layout.
```

Selection is **deterministic**: `confidence + scope match + goal keyword
overlap`, same inputs → same prompt. That is what keeps a failure reproducible.
Files are injected as data, under an explicit header telling the host to trust
its own observation over a stale note.

## 3. Self-improvement, with the safety that usually gets skipped

An agent that rewrites its own instructions from its own claims launders a
hallucination into permanent project truth. So:

1. **Evidence gate** — proposals are generated only from runs the deterministic
   verification plane passed. A self-reported success produces zero proposals.
2. **Small edits** — one append-only bullet per proposal, ≤400 chars, ≤3 per
   run. No rewrites, no deletions, no reordering.
3. **Provenance** — every applied edit lands in `.loop/context/JOURNAL.jsonl`
   with the run id and evidence string. Any line is traceable and revertible.
4. **Human gate** — edits auto-apply only at autonomy **L3**. Below that they
   are recorded for review.
5. **Injection screen** — a proposed line matching a smuggling pattern is
   dropped, not written.
6. **Corroboration over duplication** — a lesson a second verified run repeats
   raises confidence instead of appending the same bullet twice.

```bash
loop context learn                # propose from the latest run (read-only)
loop context learn <run-id> --apply
loop context journal --limit 20   # full provenance
loop context revert               # undo the last learned edit
```

No model call happens in the learning path. Proposals are derived
deterministically from the run record, which is why the same run always yields
the same proposal.

## Command reference

| Command | Purpose |
| --- | --- |
| `loop context ls` | List variables and durable context files |
| `loop context put NAME --file F` | Store an artifact (`--value`, or stdin) |
| `loop context peek NAME` | Slice it: `--head/--tail/--lines A:B/--grep RE -C N` |
| `loop context rm NAME` | Delete a variable |
| `loop context prune` | `--budget-mb`, `--keep N`, `--max-age-days` |
| `loop context add NAME --body …` | Hand-author a durable context file |
| `loop context show [--goal G]` | Print the block a prompt would receive |
| `loop context learn [RUN] [--apply]` | Evidence-gated context edits |
| `loop context journal` | Append-only provenance log |
| `loop context revert` | Undo the last learned edit |

Every command accepts `--path` to target another project root, and the global
`--json` flag for machine-readable output.

## How it plugs into the loop

```text
SKILL_SELECTION ──► context selection (deterministic, soft-fail)
                      ├─ durable context files, ranked by goal + scope
                      └─ artifact-ledger index (handles, not bytes)
                              │
BOUNDED_EXECUTION ──► NEXT_PROMPT.md
                        ## Project context (evidence-backed, local)
                        ## Stored context variables
                              │
VERIFICATION ──► FINAL_REPORT ──► context learning (verified runs only)
                                    ├─ L3: applied + journalled
                                    └─ L1/L2: recorded for `loop context learn`
```

Context selection and context learning are both soft-fail: a missing or
malformed context file never takes down a run that would otherwise verify.
