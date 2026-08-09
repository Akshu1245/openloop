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

    @staticmethod
    def _slugify(value: str) -> str:
        import re
        slug = value.strip().lower().replace(" ", "_").replace("-", "_")
        slug = re.sub(r"[^a-z0-9_]+", "_", slug).strip("_")
        slug = re.sub(r"_+", "_", slug)
        return slug or "feature"

    def _derive_maker_specs(self, brief: ProjectBrief, count: int = 8) -> list[tuple[str, str, list[str], str]]:
        """Derive generic maker specs from any brief.

        Uses required_pages + features + services in that priority; falls back
        to generic slices. Each spec is (title, goal_stub, allowed_paths, agent).
        Paths are slug-disjoint so DependencyScheduler allows 4 parallel makers.
        """
        candidates: list[tuple[str, str]] = []  # (raw, kind)
        for p in (brief.required_pages or []):
            if p and p.strip():
                candidates.append((p.strip(), "page"))
        for f in (brief.features or []):
            if f and f.strip():
                candidates.append((f.strip(), "feature"))
        for s in (brief.services or []):
            if s and s.strip():
                candidates.append((s.strip(), "service"))
        # generic fallback keeps universality when brief is sparse
        generics = [
            ("core app & layout", "page"),
            ("auth & roles", "feature"),
            ("dashboard & overview", "page"),
            ("data model & API", "feature"),
            ("content & copy", "feature"),
            ("search & filtering", "feature"),
            ("notifications & alerts", "feature"),
            ("tests & quality", "feature"),
        ]
        idx = 0
        while len(candidates) < count:
            raw, kind = generics[idx % len(generics)]
            # avoid duping a generic that already appears
            if not any(c[0].lower() == raw.lower() for c in candidates):
                candidates.append((raw, kind))
            idx += 1
            if idx > 32:
                break
        # dedupe by slug, keep first occurrence, remember final slug
        seen: set[str] = set()
        deduped: list[tuple[str, str, str]] = []  # (raw, kind, slug)
        for raw, kind in candidates:
            slug = self._slugify(raw)
            base = slug
            suf = 2
            while slug in seen:
                slug = f"{base}_{suf}"
                suf += 1
            seen.add(slug)
            deduped.append((raw, kind, slug))
            if len(deduped) >= count:
                break

        specs: list[tuple[str, str, list[str], str]] = []
        for raw, kind, slug in deduped[:count]:
            if raw.lower() in {"tests & quality", "tests"} or "test" in slug:
                title = raw if "test" in raw.lower() else f"{raw} — tests & quality"
                agent = "testing_agent"
                paths = [f"tests/{slug}", f"e2e/{slug}", "reports"]
                goal = f"Add functional checks for '{raw}' ({brief.goal[:120]}); ensure build/tests pass and fix failing checks."
            elif kind == "page":
                title = raw
                agent = "frontend_engineer" if slug not in {"dashboard_overview", "dashboard"} else "ui_designer"
                paths = [f"src/pages/{slug}", f"src/app/{slug}", f"app/{slug}", f"src/features/{slug}"]
                goal = f"Implement page/feature '{raw}' for '{brief.goal[:120]}' — scoped to this slice only. Keep within allowed_paths."
            else:
                title = raw
                # data/api-like specs go to architect
                agent = "software_architect" if any(k in slug for k in ["api", "data_model", "model"]) else "frontend_engineer"
                paths = [f"src/features/{slug}", f"src/app/{slug}", f"app/{slug}", f"src/pages/{slug}"]
                goal = f"Implement feature '{raw}' for '{brief.goal[:120]}' — scoped to this slice only. Keep within allowed_paths."
            specs.append((title, goal, paths, agent))
        return specs

    def build_maker_checker_graph(
        self, brief: ProjectBrief, *, num_makers: int = 8, checker_pool: int = 4
    ) -> TaskGraph:
        """Universal 8-task maker + 4 reusable checker pool.

        Works for any project idea: makers are derived from the brief's
        required_pages/features/services (slug-disjoint paths so 4 run in
        parallel), checkers are 1:1 reviewers overlapping the next batch.
        A maker only merges after its checker reports APPROVED; REJECTED
        re-queues the maker with checker notes. Attendance is just one
        example brief — the graph is domain-agnostic.
        Uses Strategy.MAKER_CRITIC so callers can opt in without breaking
        the existing 12-job NATIVE path.
        """
        graph = TaskGraph(goal=brief.goal, brief=brief, questions=self.discovery_questions(brief))
        if graph.questions:
            graph.questions = []

        jobs: list[JobRecord] = []

        def add(
            title: str,
            goal: str,
            agent: str,
            paths: list[str],
            deps: list[str] | None = None,
            checks: list[str] | None = None,
            priority: int = 50,
            risk: str = "low",
            job_kind: str = "maker",
            checker_for: str | None = None,
        ) -> JobRecord:
            self.registry.get(agent)
            job = JobRecord(
                graph_id=graph.graph_id,
                title=title,
                goal=goal,
                assigned_agent=agent,
                allowed_paths=paths,
                dependencies=deps or [],
                required_checks=checks or [],
                priority=priority,
                risk=risk,
                job_kind=job_kind,
                checker_for=checker_for,
            )
            jobs.append(job)
            return job

        specs = self._derive_maker_specs(brief, count=num_makers)
        makers: list[JobRecord] = []
        for idx, (title, goal, paths, agent) in enumerate(specs):
            # first 4 independent, next 4 depend on early makers so they
            # become ready while checkers for batch 1 run
            deps: list[str] | None = None
            if idx >= 4:
                deps = [makers[0].job_id, makers[1].job_id] if len(makers) >= 2 else None
                if idx == 7 and len(makers) >= 5:
                    deps = [makers[1].job_id, makers[4].job_id]
            m = add(title, goal, agent, paths, deps=deps, priority=100 - idx * 5)
            makers.append(m)

        # --- Checker pool: 1:1 reviewers, each bound to its maker ---
        for maker in makers[:4]:
            add(f"Check: {maker.title}", f"Independently review '{maker.title}' — verify acceptance, evidence, and quality; emit APPROVED or REJECTED with reasons in checker_report.json.", "reviewer_agent", ["reports/checks", f"reports/checks/{maker.job_id}"], deps=[maker.job_id], checks=["acceptance", "evidence"], priority=50, job_kind="checker", checker_for=maker.job_id)
        for maker in makers[4:]:
            add(f"Check: {maker.title}", f"Independently review '{maker.title}' — verify acceptance, evidence, and quality; emit APPROVED or REJECTED with reasons in checker_report.json.", "reviewer_agent", ["reports/checks", f"reports/checks/{maker.job_id}"], deps=[maker.job_id], checks=["acceptance", "evidence"], priority=45, job_kind="checker", checker_for=maker.job_id)

        graph.jobs = jobs
        graph.status = "planned"
        return graph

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
