# Phase 5 — Security orchestration + SBOM (complete)

## The problem this fixed

Before: `security/scanners.py` wrapped Gitleaks/Semgrep/Trivy and
returned a **count** per tool. Three tools finding the same CVE looked
like three problems. There was no severity comparability (Semgrep says
"ERROR", Trivy says "HIGH", npm says "moderate"), no triage, no
remediation verification, and no SBOM.

## What was built

- **findings.py** — one normalized `SecurityFinding` shape, a shared
  severity scale with a visible alias table, a deterministic `dedup_key()`,
  `TriageState`, `deduplicate()`, and `record_remediation()`
- **normalizers.py** — parsers for Gitleaks, Semgrep, Trivy (vulns +
  secrets + misconfigurations), pip-audit, npm audit, OSV-Scanner, plus
  manifest-based SBOM extraction
- **orchestrator.py** — runs whichever scanners are installed, normalizes,
  deduplicates, records per-scanner coverage

## The three properties that matter

**1. Cross-scanner deduplication by shared identifier.** Trivy reporting
`CVE-2024-1234` and OSV reporting `GHSA-xxxx` (alias `CVE-2024-1234`) in
the same package collapse to **one** finding that credits both scanners
and keeps the highest severity. Cross-tool agreement becomes visible
instead of inflating the count. Verified by running it.

**2. A finding cannot be marked fixed without re-verification.**
`record_remediation()` is the only path to `REMEDIATED`, it requires
evidence (empty evidence raises), and if the re-scan **still reports the
issue the finding stays OPEN** with a note saying so. Scanner parsers can
never emit a remediated finding — enforced by test.

**3. Zero findings is never reported as "secure".** `coverage_statement()`
lists which scanners ran, which did not and why, and ends with an
explicit disclaimer. Running `loop security scan` with no scanners
installed prints:

> Scanners run: none. Not run (unavailable or skipped): gitleaks, semgrep,
> trivy, pip-audit, osv-scanner. This reports what these scanners found;
> it is not a statement that the codebase is secure.

This directly implements the security_agent role prompt's refusal to
"claim the codebase is secure".

Supporting details: an unrecognized severity word maps to MEDIUM (surfaces
for triage) rather than being dropped; committed secrets are always at
least HIGH regardless of apparent exploitability; triaged findings
(false-positive / accepted-risk / remediated) are excluded from blocking
counts; every normalizer tolerates malformed payloads without crashing.

## CLI
```
loop security scan <target> [--fail-on-blocking] [--no-sbom]
loop security report <report-id>
loop security sbom <target>
```
`--fail-on-blocking` exits 1 on open critical/high findings, so security
becomes a real verification gate.

## Results
- **309 passed**, 0 failed (was 267) — 42 new security tests
- Coverage 75.90% (gate 70%)
- `ruff check src tests scripts`: clean
- `python -m build`: succeeds

## Honest limits
- **No scanner is bundled or required.** All are opt-in by installation;
  none were available in this build environment, so **normalizers were
  tested against realistic recorded JSON payloads, not live scanner
  runs.** Verify against real scanner output locally before relying on it.
- **Exploitability is not scored.** Severity comes from the scanner (or a
  neutral default). There is no reachability or reachable-call analysis,
  so a vulnerable dependency that is never actually invoked looks the
  same as one on the hot path.
- **SBOM is manifest-derived, not resolved.** It reads
  requirements.txt / package.json / pyproject.toml declared dependencies.
  It does not resolve transitive dependencies, read lockfiles, or emit
  CycloneDX/SPDX format.
- **pip-audit and OSV severities default to MEDIUM** because those tools
  do not emit a severity field — that is a placeholder, not an assessment.
- **Automatic remediation job generation is not built.** Findings carry
  remediation text; nothing yet turns a finding into a repair job in the
  task graph.
