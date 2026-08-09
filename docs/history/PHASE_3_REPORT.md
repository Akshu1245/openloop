# Phase 3 — Open SEO (complete)

## What was built

`src/uloop/seo/` — a technical and on-page SEO auditor that runs over
static build output using **stdlib only** (`html.parser`). No Lighthouse,
no headless browser, no third-party service required.

- **models.py** — Finding (severity + location + message + remediation),
  CheckResult, PageAudit, SeoReport
- **parser.py** — extracts title, meta description, canonical, robots
  meta, headings, images/alt, links, JSON-LD, Open Graph, word count
- **engine.py** — 11 concrete checks

## Checks implemented

| Check | Catches |
|---|---|
| titles | missing, duplicate, too long/short |
| meta_descriptions | missing, duplicate, length |
| headings | no h1, multiple h1, skipped levels |
| images | missing alt attribute (empty alt allowed for decorative) |
| canonical | missing canonical URL |
| indexability | **noindex** (critical), nofollow |
| structured_data | invalid JSON-LD, missing LocalBusiness when expected |
| open_graph | missing og:title / og:description |
| internal_links | broken internal links, orphan pages |
| thin_content | pages under the word threshold |
| sitemap_robots | missing sitemap/robots, **site-wide Disallow: /** (critical), sitemap coverage |

## The property that matters most

**A check that cannot run is SKIPPED, never PASS.** Core Web Vitals,
index status, and redirect chains genuinely require a live URL and a real
browser. They are reported as `SKIPPED` with an explicit reason rather
than estimated from static files and presented as measurement. Estimating
a performance score offline and printing it as a result would be
fabrication — exactly what the seo_agent role prompt forbids.

The same applies to a missing build directory or a directory with no HTML:
`site_discovery` is SKIPPED, not a clean pass.

**Every finding carries a remediation.** Enforced by a test — a finding
without a fix is a complaint, not an audit result.

**No ranking claims anywhere.** The data model has no place to put a
ranking score or traffic projection, by design.

## CLI (from the handwritten note)
```
loop seo audit <build-dir> [--local-business] [--fail-on-blocking]
loop seo report <report-id>
```

`--fail-on-blocking` exits 1 when critical/high findings exist, so an SEO
audit can serve as a real verification gate inside a job rather than an
advisory printout.

## Verified by running it
Against a site with planted defects, the auditor correctly found:
noindex (critical), missing title (critical), duplicate title, missing
meta description, image without alt, broken internal link, two h1s,
missing canonical, thin content, missing sitemap/robots, skipped heading
level — correctly severity-ordered, with the three live-only checks
honestly marked SKIPPED.

## Results
- **230 passed**, 0 failed (was 199) — 31 new SEO tests
- Coverage 75.33% (gate 70%)
- `ruff check src tests scripts`: clean
- `python -m build`: succeeds

## Honest limits
- **Static analysis only.** Nothing here proves how Google actually
  crawls or renders the site.
- **No Lighthouse / Playwright integration yet.** Core Web Vitals,
  render-blocking analysis, and mobile-usability testing need a real
  browser run; the SKIPPED entries mark exactly where that plugs in.
- **JavaScript-rendered content is invisible** to this auditor. A SPA
  that renders its content client-side will look thin and h1-less. Audit
  the *rendered* output (SSG/SSR build), not the shell.
- **Structured data is type-checked, not schema-validated.** It confirms
  JSON-LD parses and reports @type values; it does not validate required
  properties against schema.org, and it cannot confirm the marked-up
  content is visible on the page (a human/agent check).
- **Link checking is filesystem-based.** External links are recorded but
  never fetched.
