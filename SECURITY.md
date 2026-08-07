# Security Policy

## Supported versions

| Version | Supported |
|---------|-----------|
| 0.1.x   | Yes       |

## Reporting a vulnerability

Please open a **private** security advisory on GitHub (preferred) or email the maintainers if contact details are listed on the repository.

Do **not** file public issues for secrets exposure, RCE, path traversal in import/export, or worktree data-loss bugs until a fix is available.

## Design assumptions

- Universal Loop is a **local control plane**. It runs subprocess host CLIs with the privileges of the invoking user.
- Default mode is `host_native`: no second LLM API key is required or recommended.
- Run export/import applies path-traversal and zip-bomb defenses and **best-effort** secret redaction. Pattern redaction is not a complete secret scanner.
- `loop clean` will not delete worktrees with uncommitted user work or active runs unless `--force` is passed (active runs remain protected even with `--force`).

## Supply chain

- Prefer pinning transitive deps in production images.
- Optional scanners (Semgrep, Gitleaks, Trivy) run only when present on `PATH`; missing tools are reported honestly as unavailable.
