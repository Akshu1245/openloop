# Host Compatibility Matrix

Honesty policy: capabilities are **probed at runtime**. This document records the *design contract*, not a guarantee that every binary on every machine supports headless automation.

| Host ID | Detection | Default mode | Headless | Resume | Skills | MCP | Notes |
|---------|-----------|--------------|----------|--------|--------|-----|-------|
| `prompt_file` | Always | prompt-file | No | Manual via `HOST_DONE.json` | N/A | N/A | Always works; no API key |
| `subprocess` | Shell present | prompt-file unless `LOOP_SUBPROCESS_CMD` | If configured | No | N/A | N/A | Generic |
| `claude_code` | `claude` on PATH | native or prompt-file | Probed (`-p`) | Claimed if help ok | Claimed | Claimed | Falls back on invoke fail |
| `codex` | `codex` on PATH | native or prompt-file | Probed (`exec`) | Claimed | — | Claimed | Falls back on invoke fail |
| `gemini` | `gemini` / `antigravity` | native or prompt-file | Probed | — | Claimed | Claimed | Antigravity-compatible |
| `opencode` | `opencode` on PATH | native or prompt-file | Probed (`run`) | Claimed | — | Claimed | |
| `jcode` | `jcode` (+aliases) | prompt-file until probed | Probed only | Probed | Probed | Probed | Ambiguity reported |
| `goose` | `goose` on PATH | native or prompt-file | Probed | Claimed | — | Claimed | |
| `aider` | `aider` on PATH | native or prompt-file | Probed | No | — | — | |
| `openhands` | `openhands`/`opendevin` | prompt-file default | Rarely | — | — | Claimed | Often server-based |
| `agent_zero` | `a0` / Agent Zero aliases | prompt-file | No guessed contract | Runtime-owned | Claimed | Claimed | Conservative compatibility adapter |
| `hermes` | `hermes` on PATH | prompt-file | No guessed contract | Claimed | Claimed | Claimed | Runtime evolves quickly; probe installed CLI |
| `openclaw` | `openclaw` on PATH | prompt-file | No guessed contract | Runtime-owned | Claimed | — | Plugins remain an upstream trust boundary |
| `voltagent` | `LOOP_VOLTAGENT_CMD` configured | subprocess | Yes when configured | App-owned | App-owned | Claimed | Explicit application runner; no fake universal CLI |
| `krater` | Package mode | prompt-package | N/A | Import | — | — | No cookie scraping |
| `acp` | Optional binary | prompt-file scaffold | No | — | — | — | ACP events scaffold |
| `mcp` | Soft-available | prompt-package | No | — | — | Yes | Surface only |

## Intelligence modes

| Mode | External model keys | Provider fallback |
|------|---------------------|-------------------|
| `host_native` (default) | **Not required / not used** | **Disabled** |
| `hybrid` | Explicit opt-in | Disabled unless configured |
| `external` | Explicit opt-in | Disabled unless configured |

## Live probe note

Run `loop agents` or `loop doctor` on a machine to refresh the live matrix. Never trust this static table over probe output.
