# Prompt token budget

The loop already bounded iterations, repairs, changed files/lines, wall-clock
and (when the host reports it) dollars. It did **not** bound the quantity that
actually drives cost and quietly degrades reasoning: **how many tokens the
prompt spends**. This is that brake.

Everything here is deterministic and offline. No model call, no tokenizer
download, no second API bill.

## The estimate

`uloop.context.budget.estimate_tokens` takes the max of the two standard
heuristics — `chars / 4` and `words * 1.3`. It deliberately errs high: trimming
slightly too much is recoverable (the host pulls the slice it needs), handing a
host a prompt its window rejects is not.

## What gets trimmed, in what order

`enforce_prompt_budget` shrinks a compiled prompt until it fits. It only ever
touches sections on this list, most expendable first:

1. Stored context variables
2. Project context (evidence-backed, local)
3. Relevant project facts
4. Architecture decisions
5. Skills to follow
6. Design rules
7. Previous verified failure
8. Engineering discipline (contract)
9. Declaration protocol
10. Permitted commands
11. Prohibited actions

Two passes: first every listed section is **shrunk** to its leading lines, then
— only if still over — sections are **dropped** outright.

Anything not on that list is an invariant and is never touched: the goal
summary, the bounded task, the exact success criteria, the allowed and
prohibited file scope, the required evidence, the stop condition and the return
protocol. Those sections define what "done" means; a budget that could erase
them would trade cost for correctness.

## No silent truncation

A trim that the operator cannot see would be a new honesty gap, so there are
none:

- The prompt itself carries a visible marker wherever bytes were removed.
- `write_next_prompt` writes `.loop/evidence/<run-id>/prompt_budget.json` with
  the ceiling, tokens before/after, and one record per trim (section, action,
  tokens before/after).

If every trimmable section is already gone and the prompt still exceeds the
ceiling, it is hard-truncated with a marker and `hard_truncated: true` in the
report. A bounded prompt beats a complete one the host refuses.

## Configuration

| Where | Key | Default |
| --- | --- | --- |
| `config.yaml` | `budget.max_prompt_tokens` | `24000` |
| environment | `ULOOP_MAX_PROMPT_TOKENS` | — (overrides config) |
| `config.yaml` | `budget.context_ledger_mb` | `64.0` |
| environment | `ULOOP_CONTEXT_LEDGER_BYTES` | — (overrides config) |

The floor is 1 200 tokens — below that the invariant sections do not fit, so a
lower value is an operator mistake rather than an instruction.

Enforcement lives in `compile_prompt`, which **every** host adapter funnels
through, so adding a new host cannot accidentally bypass the budget.

## Ledger auto-eviction

`ContextLedger.put` now prunes on every write: coldest-updated-first eviction
until the ledger fits `budget_bytes`. The variable just written is never the
victim. An unattended L3 run therefore cannot grow `.loop/context/vars/`
without bound, and no one has to remember to run `loop context prune`.

## Inspecting the envelope

```bash
loop context budget            # ceiling, index cost, ledger usage
loop context budget --max-tokens 8000
```

`inline_tokens_avoided` is the interesting number: what pasting every stored
artifact inline would have cost the window, versus the handful of tokens the
handle index actually spends.
