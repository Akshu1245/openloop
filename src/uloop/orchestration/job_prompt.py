"""
Compile a job + its agent role definition + the project brief into a
bounded goal and acceptance criteria that the existing, already-tested
LoopEngine can execute.

Design note: this deliberately produces a *goal string plus acceptance
criteria* rather than a bespoke prompt format, so that job execution
reuses the single-run engine's tested path (worktree isolation, host
dispatch, evidence collection, deterministic verification, repair loop)
instead of duplicating it. The agent role supplies the persona, scope
limits, and required evidence; the job supplies the concrete task.
"""

from __future__ import annotations

from uloop.agents.models import AgentDefinition
from uloop.orchestration.models import JobRecord, ProjectBrief


def compile_job_goal(job: JobRecord, agent: AgentDefinition, brief: ProjectBrief) -> str:
    """Build the bounded goal text handed to the host for this job."""
    lines: list[str] = []
    lines.append(f"# Role: {agent.name}")
    lines.append("")
    lines.append(agent.system_prompt.strip())
    lines.append("")
    lines.append("## Assigned job")
    lines.append(f"**{job.title}**")
    lines.append("")
    lines.append(job.goal.strip())
    lines.append("")

    lines.append("## Project brief")
    if brief.business_name:
        lines.append(f"- Business: {brief.business_name}")
    if brief.industry:
        lines.append(f"- Industry: {brief.industry}")
    if brief.services:
        lines.append(f"- Services: {', '.join(brief.services)}")
    if brief.location:
        lines.append(f"- Location: {brief.location}")
    if brief.target_audience:
        lines.append(f"- Primary audience: {brief.target_audience}")
    if brief.visual_direction:
        lines.append(f"- Visual direction: {brief.visual_direction}")
    if brief.required_pages:
        lines.append(f"- Required pages: {', '.join(brief.required_pages)}")
    if brief.features:
        lines.append(f"- Requested features: {', '.join(brief.features)}")
    if brief.reference_urls:
        lines.append(f"- Reference URLs (for context only, never copy): {', '.join(brief.reference_urls)}")
    lines.append("")

    scope = job.allowed_paths or agent.allowed_paths
    if scope:
        lines.append("## Write scope (stay inside these paths)")
        lines.extend(f"- `{path}`" for path in scope)
        lines.append("")

    forbidden = list(agent.forbidden_actions) + list(job.prohibited_actions)
    if forbidden:
        lines.append("## Forbidden")
        lines.extend(f"- {item}" for item in forbidden)
        lines.append("")

    lines.append("## Ground rules")
    lines.append("- Do only this job. Other jobs in the plan belong to other agents.")
    lines.append("- Produce original work. Never copy proprietary layouts, text, or trademarks.")
    lines.append("- Do not invent client facts that were not supplied in the brief.")
    lines.append("- Do not claim completion without the required evidence below.")

    # Checker-specific handoff: reviewers are read-only and must emit a
    # structured verdict. Borrowed from athena-loops orchestrator→worker→reviewer
    # harness: checker never edits maker paths, only writes reports/checks/.
    if job.job_kind == "checker" and job.checker_for:
        lines.append("")
        lines.append("## Checker handoff (read-only reviewer, athena-loops pattern)")
        lines.append(f"- You are reviewing maker job `{job.checker_for}` — do NOT edit its allowed_paths.")
        lines.append("- Read-only: only write to `reports/checks/<maker_id>/checker_report.json` and `reports/checks/<maker_id>/verdict.md`.")
        lines.append("- Verdict must be exactly `APPROVED` or `REJECTED` with reasons; REJECTED blocks merge and re-queues maker via brain.")
        lines.append("- Evidence: cite files, test output, or acceptance criteria — never approve on assertion alone.")

    return "\n".join(lines)


def compile_job_acceptance(job: JobRecord, agent: AgentDefinition) -> list[str]:
    """Build the acceptance criteria list for this job.

    Combines the job's required checks with the agent role's required
    evidence and verification signals. Deduplicated, order preserved.
    """
    criteria: list[str] = []
    seen: set[str] = set()

    def _add(item: str) -> None:
        text = item.strip()
        if not text:
            return
        key = text.lower()
        if key in seen:
            return
        seen.add(key)
        criteria.append(text)

    for check in job.required_checks:
        _add(check)
    for evidence in agent.required_evidence:
        _add(f"evidence: {evidence}")
    for check in agent.verification:
        _add(f"verify: {check}")

    if not criteria:
        # Never leave a job with an empty acceptance list — an empty list
        # would let the engine's administrative milestones alone satisfy
        # completion, which is exactly the anti-pattern the verification
        # work in this project exists to prevent.
        _add("meaningful implementation change within the assigned write scope")
    return criteria
