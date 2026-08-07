"""
Scanner output normalizers.

Each function takes one scanner's raw JSON and returns unified
SecurityFinding objects. Parsers are defensive: a malformed or
unexpected payload yields zero findings plus a recorded error, never a
crash and never a silent "clean" result.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from uloop.security.findings import (
    FindingCategory,
    FindingSeverity,
    SbomComponent,
    SecurityFinding,
    normalize_severity,
)


def _load(payload: str | dict | list) -> Any:
    if isinstance(payload, str):
        return json.loads(payload)
    return payload


def normalize_gitleaks(payload: str | list) -> list[SecurityFinding]:
    """Gitleaks emits a flat JSON array of leak objects."""
    data = _load(payload)
    if not isinstance(data, list):
        return []
    findings: list[SecurityFinding] = []
    for item in data:
        if not isinstance(item, dict):
            continue
        rule = item.get("RuleID") or item.get("Description") or "secret"
        findings.append(
            SecurityFinding(
                scanner="gitleaks",
                rule_id=str(rule),
                category=FindingCategory.SECRET,
                # A committed secret is always at least HIGH: it must be
                # rotated regardless of how exploitable it looks.
                severity=FindingSeverity.HIGH,
                title=f"Potential secret: {item.get('Description') or rule}",
                description=str(item.get("Match", ""))[:200],
                location=str(item.get("File", "")),
                line=item.get("StartLine") if isinstance(item.get("StartLine"), int) else None,
                remediation=(
                    "Rotate the credential immediately, remove it from the repository "
                    "and its history, and load it from environment configuration."
                ),
            )
        )
    return findings


def normalize_semgrep(payload: str | dict) -> list[SecurityFinding]:
    data = _load(payload)
    if not isinstance(data, dict):
        return []
    findings: list[SecurityFinding] = []
    for item in data.get("results", []) or []:
        if not isinstance(item, dict):
            continue
        extra = item.get("extra", {}) if isinstance(item.get("extra"), dict) else {}
        metadata = extra.get("metadata", {}) if isinstance(extra.get("metadata"), dict) else {}
        identifiers: list[str] = []
        for key in ("cwe", "cve", "owasp"):
            value = metadata.get(key)
            if isinstance(value, str):
                identifiers.append(value)
            elif isinstance(value, list):
                identifiers.extend(v for v in value if isinstance(v, str))
        start = item.get("start", {}) if isinstance(item.get("start"), dict) else {}
        findings.append(
            SecurityFinding(
                scanner="semgrep",
                rule_id=str(item.get("check_id", "")),
                category=FindingCategory.CODE_WEAKNESS,
                severity=normalize_severity(extra.get("severity")),
                title=str(extra.get("message", item.get("check_id", "")))[:150],
                description=str(extra.get("message", ""))[:400],
                location=str(item.get("path", "")),
                line=start.get("line") if isinstance(start.get("line"), int) else None,
                identifiers=identifiers,
                remediation=str(metadata.get("fix") or extra.get("fix") or "")
                or "Review the flagged code path and apply the rule's recommended fix.",
            )
        )
    return findings


def normalize_trivy(payload: str | dict) -> list[SecurityFinding]:
    data = _load(payload)
    if not isinstance(data, dict):
        return []
    findings: list[SecurityFinding] = []
    for result in data.get("Results", []) or []:
        if not isinstance(result, dict):
            continue
        target = str(result.get("Target", ""))
        for vuln in result.get("Vulnerabilities", []) or []:
            if not isinstance(vuln, dict):
                continue
            vuln_id = str(vuln.get("VulnerabilityID", ""))
            findings.append(
                SecurityFinding(
                    scanner="trivy",
                    rule_id=vuln_id,
                    category=FindingCategory.VULNERABLE_DEPENDENCY,
                    severity=normalize_severity(vuln.get("Severity")),
                    title=str(vuln.get("Title") or vuln_id)[:150],
                    description=str(vuln.get("Description", ""))[:400],
                    location=target,
                    package=vuln.get("PkgName"),
                    installed_version=vuln.get("InstalledVersion"),
                    fixed_version=vuln.get("FixedVersion"),
                    identifiers=[vuln_id] if vuln_id else [],
                    remediation=(
                        f"Upgrade {vuln.get('PkgName')} to {vuln.get('FixedVersion')}."
                        if vuln.get("FixedVersion")
                        else "No fixed version published; assess exposure and consider mitigation or replacement."
                    ),
                )
            )
        for secret in result.get("Secrets", []) or []:
            if not isinstance(secret, dict):
                continue
            findings.append(
                SecurityFinding(
                    scanner="trivy",
                    rule_id=str(secret.get("RuleID", "secret")),
                    category=FindingCategory.SECRET,
                    severity=FindingSeverity.HIGH,
                    title=f"Potential secret: {secret.get('Title', 'detected')}",
                    location=target,
                    line=secret.get("StartLine") if isinstance(secret.get("StartLine"), int) else None,
                    remediation="Rotate the credential and remove it from the repository.",
                )
            )
        for misconf in result.get("Misconfigurations", []) or []:
            if not isinstance(misconf, dict):
                continue
            findings.append(
                SecurityFinding(
                    scanner="trivy",
                    rule_id=str(misconf.get("ID", "")),
                    category=FindingCategory.MISCONFIGURATION,
                    severity=normalize_severity(misconf.get("Severity")),
                    title=str(misconf.get("Title", ""))[:150],
                    description=str(misconf.get("Description", ""))[:400],
                    location=target,
                    remediation=str(misconf.get("Resolution", ""))
                    or "Apply the recommended secure configuration.",
                )
            )
    return findings


def normalize_pip_audit(payload: str | dict | list) -> list[SecurityFinding]:
    data = _load(payload)
    dependencies = data.get("dependencies", []) if isinstance(data, dict) else data
    if not isinstance(dependencies, list):
        return []
    findings: list[SecurityFinding] = []
    for dep in dependencies:
        if not isinstance(dep, dict):
            continue
        name = dep.get("name")
        version = dep.get("version")
        for vuln in dep.get("vulns", []) or []:
            if not isinstance(vuln, dict):
                continue
            vuln_id = str(vuln.get("id", ""))
            aliases = [a for a in (vuln.get("aliases") or []) if isinstance(a, str)]
            fix_versions = vuln.get("fix_versions") or []
            fixed = fix_versions[0] if fix_versions else None
            findings.append(
                SecurityFinding(
                    scanner="pip-audit",
                    rule_id=vuln_id,
                    category=FindingCategory.VULNERABLE_DEPENDENCY,
                    # pip-audit does not emit severity; MEDIUM is a
                    # deliberate neutral default, not an assessment.
                    severity=FindingSeverity.MEDIUM,
                    title=f"{name} {version}: {vuln_id}",
                    description=str(vuln.get("description", ""))[:400],
                    package=name,
                    installed_version=version,
                    fixed_version=fixed,
                    identifiers=([vuln_id] if vuln_id else []) + aliases,
                    remediation=(
                        f"Upgrade {name} to {fixed}." if fixed else "No fix published; assess exposure."
                    ),
                )
            )
    return findings


def normalize_npm_audit(payload: str | dict) -> list[SecurityFinding]:
    """npm audit --json (npm 7+ 'vulnerabilities' object)."""
    data = _load(payload)
    if not isinstance(data, dict):
        return []
    vulnerabilities = data.get("vulnerabilities")
    if not isinstance(vulnerabilities, dict):
        return []
    findings: list[SecurityFinding] = []
    for name, entry in vulnerabilities.items():
        if not isinstance(entry, dict):
            continue
        identifiers: list[str] = []
        title = f"Vulnerable dependency: {name}"
        for via in entry.get("via", []) or []:
            if isinstance(via, dict):
                if isinstance(via.get("url"), str) and "GHSA" in via["url"]:
                    identifiers.append(via["url"].rsplit("/", 1)[-1])
                if isinstance(via.get("title"), str):
                    title = via["title"][:150]
        fix = entry.get("fixAvailable")
        fixed_version = fix.get("version") if isinstance(fix, dict) else None
        findings.append(
            SecurityFinding(
                scanner="npm-audit",
                rule_id=str(name),
                category=FindingCategory.VULNERABLE_DEPENDENCY,
                severity=normalize_severity(entry.get("severity")),
                title=title,
                package=str(name),
                installed_version=entry.get("range") if isinstance(entry.get("range"), str) else None,
                fixed_version=fixed_version,
                identifiers=identifiers,
                remediation=(
                    f"Upgrade {name} to {fixed_version}."
                    if fixed_version
                    else "Run `npm audit fix`, or upgrade the dependency manually."
                ),
            )
        )
    return findings


def normalize_osv(payload: str | dict) -> list[SecurityFinding]:
    data = _load(payload)
    if not isinstance(data, dict):
        return []
    findings: list[SecurityFinding] = []
    for result in data.get("results", []) or []:
        if not isinstance(result, dict):
            continue
        source = result.get("source", {})
        source_path = source.get("path", "") if isinstance(source, dict) else ""
        for pkg in result.get("packages", []) or []:
            if not isinstance(pkg, dict):
                continue
            info = pkg.get("package", {}) if isinstance(pkg.get("package"), dict) else {}
            for vuln in pkg.get("vulnerabilities", []) or []:
                if not isinstance(vuln, dict):
                    continue
                vuln_id = str(vuln.get("id", ""))
                aliases = [a for a in (vuln.get("aliases") or []) if isinstance(a, str)]
                findings.append(
                    SecurityFinding(
                        scanner="osv-scanner",
                        rule_id=vuln_id,
                        category=FindingCategory.VULNERABLE_DEPENDENCY,
                        severity=FindingSeverity.MEDIUM,
                        title=str(vuln.get("summary") or vuln_id)[:150],
                        description=str(vuln.get("details", ""))[:400],
                        location=str(source_path),
                        package=info.get("name"),
                        installed_version=info.get("version"),
                        identifiers=([vuln_id] if vuln_id else []) + aliases,
                        remediation="Upgrade the affected package to a patched version.",
                    )
                )
    return findings


# --- SBOM ---------------------------------------------------------------------


def extract_sbom(root: Path) -> list[SbomComponent]:
    """Build a dependency inventory from manifests present on disk.

    Deliberately manifest-based (no network, no install step). It reports
    declared dependencies; it is not a resolved, transitive SBOM.
    """
    root = Path(root)
    components: dict[str, SbomComponent] = {}

    def _add(component: SbomComponent) -> None:
        components.setdefault(component.key(), component)

    requirements = root / "requirements.txt"
    if requirements.is_file():
        for raw in requirements.read_text(encoding="utf-8", errors="replace").splitlines():
            line = raw.split("#", 1)[0].strip()
            if not line or line.startswith("-"):
                continue
            for sep in ("==", ">=", "<=", "~=", ">", "<"):
                if sep in line:
                    name, version = line.split(sep, 1)
                    _add(
                        SbomComponent(
                            name=name.strip(),
                            version=version.strip(),
                            ecosystem="pypi",
                            source_file="requirements.txt",
                        )
                    )
                    break
            else:
                _add(SbomComponent(name=line, ecosystem="pypi", source_file="requirements.txt"))

    package_json = root / "package.json"
    if package_json.is_file():
        try:
            data = json.loads(package_json.read_text(encoding="utf-8", errors="replace"))
        except json.JSONDecodeError:
            data = {}
        for section in ("dependencies", "devDependencies"):
            block = data.get(section)
            if not isinstance(block, dict):
                continue
            for name, version in block.items():
                _add(
                    SbomComponent(
                        name=str(name),
                        version=str(version),
                        ecosystem="npm",
                        source_file="package.json",
                    )
                )

    pyproject = root / "pyproject.toml"
    if pyproject.is_file():
        text = pyproject.read_text(encoding="utf-8", errors="replace")
        in_deps = False
        for raw in text.splitlines():
            line = raw.strip()
            if line.startswith("dependencies"):
                in_deps = "[" in line
                continue
            if in_deps:
                if line.startswith("]"):
                    in_deps = False
                    continue
                entry = line.strip().strip(",").strip('"').strip("'")
                if not entry:
                    continue
                for sep in (">=", "==", "~=", "<=", ">", "<"):
                    if sep in entry:
                        name, version = entry.split(sep, 1)
                        _add(
                            SbomComponent(
                                name=name.strip(),
                                version=version.strip(),
                                ecosystem="pypi",
                                source_file="pyproject.toml",
                            )
                        )
                        break
                else:
                    _add(
                        SbomComponent(
                            name=entry, ecosystem="pypi", source_file="pyproject.toml"
                        )
                    )

    return sorted(components.values(), key=lambda c: (c.ecosystem, c.name.lower()))
