from __future__ import annotations

from uloop.agents.loader import AgentRegistry
from uloop.orchestration.models import DiscoveryQuestion, JobRecord, ProjectBrief, TaskGraph


class LoopBrain:
    """Provider-neutral deterministic planner; a host model may enrich the brief later."""

    def __init__(self, registry: AgentRegistry) -> None:
        self.registry = registry

    def discovery_questions(self, brief: ProjectBrief) -> list[DiscoveryQuestion]:
        checks = [
            ("business_name", brief.business_name, "What is the exact business or brand name?", "Used in content, metadata, and visual identity."),
            ("industry", brief.industry, "What exact industry and sub-speciality is this business in?", "Determines terminology, trust signals, and page structure."),
            ("services", brief.services, "List the services that must appear on the website.", "Each core service needs clear navigation and conversion content."),
            ("target_audience", brief.target_audience, "Who is the primary customer and what action should they take?", "Defines messaging, calls to action, and information hierarchy."),
            ("visual_direction", brief.visual_direction, "Choose the visual direction: royal, premium, modern, minimal, industrial, or tech-forward.", "Guides the design system without copying a reference site."),
            ("required_pages", brief.required_pages, "Which pages are required?", "Bounds the sitemap and implementation work."),
        ]
        return [DiscoveryQuestion(key=key, question=question, reason=reason) for key, value, question, reason in checks if not value]

    def build_graph(self, brief: ProjectBrief) -> TaskGraph:
        graph = TaskGraph(goal=brief.goal, brief=brief, questions=self.discovery_questions(brief))
        if graph.questions:
            graph.status = "awaiting_answers"
            return graph

        jobs: list[JobRecord] = []
        def add(title: str, goal: str, agent: str, paths: list[str], deps: list[str] | None = None, checks: list[str] | None = None, priority: int = 50, risk: str = "low") -> JobRecord:
            self.registry.get(agent)
            job = JobRecord(graph_id=graph.graph_id, title=title, goal=goal, assigned_agent=agent, allowed_paths=paths, dependencies=deps or [], required_checks=checks or [], priority=priority, risk=risk)
            jobs.append(job)
            return job

        requirements = add("Confirm requirements and success criteria", "Turn the client brief into an explicit sitemap, user journeys, content requirements, constraints, and measurable acceptance criteria.", "requirements_analyst", ["docs/brief", ".loop/decisions"], priority=100)
        research = add("Research business and references", "Research the business context, supplied URLs, local market, competitors, and trustworthy design references. Record sources and uncertainty.", "research_agent", ["docs/research"], [requirements.job_id], priority=90)
        architecture = add("Define solution architecture", "Choose the smallest maintainable stack, page architecture, content model, deployment assumptions, and verification plan.", "software_architect", ["docs/architecture", ".loop/decisions"], [requirements.job_id], priority=90)
        design = add("Create original premium design system", f"Create an original {brief.visual_direction} design direction, tokens, responsive components, and page-level UX. Do not copy proprietary layouts.", "ui_designer", ["src", "app", "public", "design"], [research.job_id, architecture.job_id], ["responsive review", "accessibility review"], priority=80)
        content = add("Write client-specific content", "Write concise, accurate business, service, trust, location, FAQ, and conversion content grounded in the supplied brief and research.", "content_agent", ["content", "src/content", "app/content"], [research.job_id, requirements.job_id], ["factual consistency"], priority=75)
        frontend = add("Implement website frontend", "Implement the approved pages and components with responsive behavior, accessibility, and the chosen visual direction.", "frontend_engineer", ["src", "app", "public"], [design.job_id, content.job_id, architecture.job_id], ["lint", "tests", "build", "a11y"], priority=70)
        seo = add("Implement SEO and local discovery", "Implement metadata, structured data, sitemap, robots, canonical URLs, local-business signals, internal links, and technical SEO without ranking guarantees.", "seo_agent", ["src", "app", "public", "content"], [frontend.job_id, content.job_id], ["SEO audit"], priority=60)
        aeo = add("Improve answer-engine readiness", "Add direct answers, entity clarity, FAQs, provenance, dates, authorship where appropriate, and machine-readable schema.", "aeo_agent", ["src", "app", "content"], [content.job_id, seo.job_id], ["factual consistency", "schema validation"], priority=55)
        test = add("Test functionality and quality", "Run functional, responsive, accessibility, performance, link, metadata, and build checks; create bounded repair findings.", "testing_agent", ["tests", "e2e", "reports"], [frontend.job_id, seo.job_id, aeo.job_id], ["tests", "build", "a11y", "performance"], priority=50)
        security = add("Perform defensive security review", "Run relevant defensive scanners, secret checks, dependency checks, and configuration review; normalize findings and verify remediation.", "security_agent", ["reports/security", "src", "app"], [frontend.job_id], ["secret scan", "dependency scan"], priority=50, risk="medium")
        review = add("Independent final review", "Independently verify the implementation against the original brief, acceptance criteria, evidence, security, and quality checks. Reject unsupported completion claims.", "reviewer_agent", ["reports", "docs"], [test.job_id, security.job_id], ["acceptance", "evidence"], priority=40)
        add("Prepare delivery report", "Produce a client-ready summary, deployment checklist, maintenance guidance, known limitations, and exact next actions.", "release_manager", ["reports", "docs"], [review.job_id], ["release package"], priority=30)

        graph.jobs = jobs
        graph.status = "planned"
        return graph
