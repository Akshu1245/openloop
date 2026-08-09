# Runtime ecosystem

OpenLoop is not trying to replace every agent framework. It owns control, evidence,
verification and governed cross-run learning; runtimes own model interaction and their native
tools.

| Runtime | What OpenLoop uses | Boundary |
|---|---|---|
| Agent Zero | Host detection, bounded prompt handoff, skills/subagent capability model | No upstream code vendored; unknown headless invocation is not guessed |
| Hermes Agent | Host detection, bounded prompt handoff, portable skill concepts | Hermes memory/skill writes do not bypass OpenLoop verification/promotion |
| OpenClaw | Host detection and local gateway compatibility | Plugins remain trusted upstream code; adapter presence grants no plugin permission |
| VoltAgent | Operator-configured workflow command | Application entrypoint is explicit through `LOOP_VOLTAGENT_CMD` |
| Claude Code / Codex / Gemini | Existing native CLI adapters | Capability and authentication remain host-owned |

## Portable skills

OpenLoop reads standard Markdown skills with YAML front matter. Supported metadata includes:

```yaml
---
name: release-check
description: Verify a release candidate before packaging.
version: 1.2.0
author: project contributors
license: MIT
tags: [release, verification]
triggers: [publish, package, release]
allowed_tools: [shell, filesystem]
---
```

Selection uses the cheap metadata first. Only the most relevant skill bodies enter the bounded
task context or isolated host-home projection.

## VoltAgent bridge

VoltAgent applications choose their own workflow code, so OpenLoop does not prescribe a fake
universal command. Configure a runner that accepts the generated bounded prompt path:

```bash
export LOOP_VOLTAGENT_CMD='node ./scripts/openloop-runner.mjs --prompt {prompt}'
loop start --host voltagent --goal "Repair and verify the regression"
```

Available placeholders are `{prompt}`, `{cwd}` and `{run_id}`. The generic subprocess bridge
uses argument parsing rather than a shell pipeline.

## Upstream references

- Agent Zero: <https://github.com/agent0ai/agent-zero>
- Hermes Agent: <https://github.com/NousResearch/hermes-agent>
- OpenClaw: <https://github.com/openclaw/openclaw>
- VoltAgent: <https://github.com/VoltAgent/voltagent>

These are interoperability targets and design references. OpenLoop's adapters are original
code in this repository; this release does not vendor those projects.
