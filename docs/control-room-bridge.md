# Control room bridge

`loop start --dashboard <url>` streams a run's real state into the OpenLoop
control room and lets an operator stop it. Off by default: with no `--dashboard`
and no `ULOOP_DASHBOARD_URL`, the bridge is never constructed and the loop
behaves exactly as before.

```bash
loop start --goal "fix flaky auth test" \
  --allow "tests/**" --allow "src/auth/**" \
  --dashboard https://your-control-room.example \
  --dashboard-token "$ULOOP_DASHBOARD_TOKEN"

loop dashboard ping --url https://your-control-room.example   # check first
```

Environment equivalents: `ULOOP_DASHBOARD_URL` (`ULOOP_DASHBOARD` also accepted),
`ULOOP_DASHBOARD_TOKEN`, `ULOOP_DASHBOARD_TIMEOUT` (seconds, clamped 0.5–60).

## What it reports

| Event | When | Payload |
| --- | --- | --- |
| `run.start` | once, at `loop start` | host, truncated goal, autonomy, worktree, phase list |
| `phase.start` / `phase.end` | every phase transition | phase name, `passed` / `failed`, failure detail |
| `budget` | after every phase | iterations, repairs, wall seconds, prompt tokens, cost |
| `gate` | after verification | each verification check and each discipline gate |
| `approval.request` | run hits an approval gate | gate name and reason |
| `log` | waiting on a host or an approval | level + reason |
| `run.end` | terminal status only | `passed` / `failed` / `stopped`, report path |
| `heartbeat` | non-terminal yield (paused, waiting) | status |

Prompt-token counts are read from `.loop/evidence/<run-id>/prompt_budget.json`,
so the number on the dashboard is the number the budget enforcer actually
measured — not a second, drifting estimate.

## What it never sends

No diffs, no file contents, no prompts, no test output, no environment. Only run
identifiers, phase names, statuses, gate names and numbers. Goal text is
truncated to 500 characters and log messages to 4 000 because both are
operator-typed and rendered in the UI.

## Stop semantics — read this before trusting the button

Stop is **cooperative**, delivered at the next phase boundary. The bridge cannot
kill a host mid tool-call; anything claiming otherwise would be lying to the
operator. In practice that means a stop lands in seconds during control-plane
phases and after the current host invocation returns during execution. The run
terminates as `cancelled` with an `operator_stop` entry in `.loop/runs.jsonl`.

`pause` terminates the loop as `paused` (resume with `loop resume`). `resume`
delivered to an already-running loop is acknowledged and ignored. A latched
global emergency stop on the dashboard is honoured even with no per-run command
queued.

## Fail-open by design

The bridge is observability plus a stop channel — never a dependency:

- every network call is wrapped; failures are counted, never raised;
- after 3 consecutive failures the bridge disables itself for the rest of the
  run and logs `dashboard_disabled` once;
- a 200 response with an unparseable body yields zero commands rather than an
  error;
- unknown command kinds are discarded instead of guessed at.

A control room that is down, slow, or compromised cannot change the outcome of a
run. The worst it can do is stop one.
