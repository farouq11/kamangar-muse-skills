# Selective audit of awesome-muse-skills — 26–27 December 2026

**English** | [فارسی](AUDIT.fa.md)

Source catalog: [aicodedecode/awesome-muse-skills](https://github.com/aicodedecode/awesome-muse-skills) — a community project, not official Meta.

## Method

Skills were read one by one in full; nothing was bulk-installed or executed. Each audited skill was judged on: what the file actually instructs (not the catalog description), external calls/accounts/telemetry, license, duplication with existing skills, and fit for real work. Candidates listed as unaudited in the README were separated by name, description and category only and are **unaudited**; that label stays until each is read in full. In the second audit (27 December 2026) 25 candidates were read in full and ranked; **none of the 25 was installed or tested**. *adopt* means the text is ready to adapt into an own skill — not installed, not tested.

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

## Second audit — 25 candidates, Top 10 ranked (27 December 2026)

25 candidates were read in full; **none was installed or tested**. *adopt* = text ready to adapt, not installed/tested. *candidate* = read in full before any use.

| Rank | Skill | Verdict | Why | License |
|---|---|---|---|---|
| 1 | [telegram-pro](https://github.com/aicodedecode/awesome-muse-skills/tree/main/skills/telegram-pro) | candidate | Direct fit for a Telegram channel/community workflow | MIT |
| 2 | [thumbnail-maker](https://github.com/aicodedecode/awesome-muse-skills/tree/main/skills/thumbnail-maker) | adopt | Thumbnails for the fitness-cat video series | MIT |
| 3 | [subtitle-pro](https://github.com/aicodedecode/awesome-muse-skills/tree/main/skills/subtitle-pro) | adopt | Subtitles and QC; Persian RTL handling still required | MIT |
| 4 | [short-form-video](https://github.com/aicodedecode/awesome-muse-skills/tree/main/skills-imported/short-form-video) | candidate — internal reference only | Short-form structure reference; do not republish publicly | AGPL-3.0 |
| 5 | [seo-content-writer](https://github.com/aicodedecode/awesome-muse-skills/tree/main/skills/seo-content-writer) | adopt | SEO content writing for the storefront sites | MIT |
| 6 | [ai-video-prompts](https://github.com/aicodedecode/awesome-muse-skills/tree/main/skills/ai-video-prompts) | candidate | 545 worked AI-video prompts | Mixed |
| 7 | [social-media-manager](https://github.com/aicodedecode/awesome-muse-skills/tree/main/skills/social-media-manager) | candidate | Content calendar and social management | MIT |
| 8 | [marketingskills-seo-audit](https://github.com/aicodedecode/awesome-muse-skills/tree/main/skills-imported/marketingskills-seo-audit) | candidate | Marketing-skills SEO audit angle | Unknown |
| 9 | [content-humanizer](https://github.com/aicodedecode/awesome-muse-skills/tree/main/skills-imported/content-humanizer) | candidate — text only | Read the text only; do not run its scripts | MIT |
| 10 | [copywriting](https://github.com/aicodedecode/awesome-muse-skills/tree/main/skills-imported/copywriting) | candidate | Copywriting help; no profit-claim or Persian guardrails built in | Check source |

### Newly rejected, with reasons

| Skill | Verdict | Reason |
|---|---|---|
| [local-seo-specialist](https://github.com/aicodedecode/awesome-muse-skills/tree/main/skills/local-seo-specialist) | Rejected | Local / “near me” SEO does not fit an online Persian audience. |
| [video-editor](https://github.com/aicodedecode/awesome-muse-skills/tree/main/skills/video-editor) | Rejected | Generic editing guidance; duplicates the existing video workflow. |
| [ecommerce-pro](https://github.com/aicodedecode/awesome-muse-skills/tree/main/skills/ecommerce-pro) | Rejected | Store catalog/cart/checkout operations are not a current need. |
| [github-pro](https://github.com/aicodedecode/awesome-muse-skills/tree/main/skills/github-pro) | Rejected | Generic GitHub automation; duplicates existing repo workflow. |
| [social-content](https://github.com/aicodedecode/awesome-muse-skills/tree/main/skills-imported/social-content) | Rejected | Duplicates social-media-manager; one social skill is enough. |
| [youtube-clipper](https://github.com/aicodedecode/awesome-muse-skills/tree/main/skills-imported/youtube-clipper) | Rejected | Clipping workflow does not fit original-content production. |
| [risk-management-specialist](https://github.com/aicodedecode/awesome-muse-skills/tree/main/skills-imported/risk-management-specialist) | Rejected | Medical-device risk management, not trading risk. |
| [risk-assessment](https://github.com/aicodedecode/awesome-muse-skills/tree/main/skills-imported/risk-assessment) | Rejected | Organizational risk assessment, not trading risk. |

### The catalog gap

The source catalog has **no trading skill and no Persian skill** (checked 27 December 2026). That gap is this repo's value: its next skills will be the owner's own — trading risk management / anti-overtrading, and Persian Telegram content templates.

## Unaudited candidates

The 2 candidates in the README "still unaudited" section were separated by name, description and category only and were **not fully audited (unaudited)**; their label is exactly that.

General rule: a skill is instructions, not a harmless program. Read every skill in full before use; bulk installation is forbidden.
