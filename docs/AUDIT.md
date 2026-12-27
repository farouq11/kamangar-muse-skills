# Selective audit of awesome-muse-skills — 26–27 December 2026

**English** | [فارسی](AUDIT.fa.md)

Source catalog: [aicodedecode/awesome-muse-skills](https://github.com/aicodedecode/awesome-muse-skills) — a community project, not official Meta.

## Method

Skills were read one by one in full; nothing was bulk-installed or executed. Each audited skill was judged on: what the file actually instructs (not the catalog description), external calls/accounts/telemetry, license, duplication with existing skills, and fit for real work. Candidates listed in the README were separated by name, description and category only and are **unaudited**; that label stays until each is read in full.

## Numbers, with date and source

As of 27 December 2026 the source repo's own count is inconsistent: the badge says 2,648 skills, the text says 907 original + 2,560 imported = 3,467. The claim that everything was safety-checked was **not independently verified**.

| Skill | Verdict | Reason |
|---|---|---|
| gsc-performance-report | Sound, useful | Text only, MIT; for a site after indexing and impressions. Method merged into my own SEO audit skill, not installed separately. |
| scheduled-approval-gate | Sound, useful now | Text only, MIT; prevents false "sent" and duplicate resends of scheduled posts. Method merged into my own Persian content skill. |
| forecast-accuracy-review | Principle useful, itself not | Demand forecasting, not trading; the simple-benchmark + rolling-origin + no-future-leakage principle transfers to backtesting. |
| hyperframes | Rejected | Telemetry beacon with opt-out and account connection, external CLI execution via npx, required scripts/references not included, memory inside its own CLI. |
| budget-checkin | Rejected | Duplicate of existing financial-planning skill; generic 50/30/20 rule and rupee examples, unfit for irregular income and debt. |
| content-strategy | Rejected | Index description does not match the file (marketing vs UX); generic and duplicate. |

## Unaudited candidates

The 10 candidates in the README "read before installing" section were separated by name, description and category only and were **not fully audited (unaudited)**; their label is exactly that.

General rule: a skill is instructions, not a harmless program. Read every skill in full before use; bulk installation is forbidden.
