![Kamangar Muse Skills](assets/banner.svg)

# Kamangar Muse Skills

**An honest, hand-audited selection of Muse agent skills — what actually helps, what is only a good idea, and what to reject.**

[![License: MIT](https://img.shields.io/github/license/farouq11/kamangar-muse-skills)](LICENSE)
[![Last commit](https://img.shields.io/github/last-commit/farouq11/kamangar-muse-skills)](https://github.com/farouq11/kamangar-muse-skills/commits/main)

**English** | [فارسی](README.fa.md)

## Quick start

- **Direct download:** [this repo as ZIP](https://github.com/farouq11/kamangar-muse-skills/archive/refs/heads/main.zip)
- **Audit details:** [docs/AUDIT.md](docs/AUDIT.md) · [ممیزی فارسی](docs/AUDIT.fa.md)
- **Source catalog:** [aicodedecode/awesome-muse-skills](https://github.com/aicodedecode/awesome-muse-skills) (MIT) — a community project, not official Meta.

> A skill is a text file (`SKILL.md`) that tells an agent how to do a task. It is instructions, not a harmless program. Read every skill in full before using it. Never bulk-install; one at a time, only what you need.

## What this is and why

I found a large catalog of agent skills for Muse; its own numbers disagreed with each other and I could not verify its "everything is safety-checked" claim. So I did not install everything. I separated them: which ones actually help, which are only good ideas, and which to reject.

This repo is **not a copy** of that catalog. It is my own selection and audit, linking back to the original source.

## Start by task

| Your task | Start here |
|---|---|
| Run a Persian Telegram channel | [telegram-pro](https://github.com/aicodedecode/awesome-muse-skills/tree/main/skills/telegram-pro) (candidate) + the adopted scheduled-approval-gate method below |
| Make video thumbnails / subtitles | [thumbnail-maker](https://github.com/aicodedecode/awesome-muse-skills/tree/main/skills/thumbnail-maker) and [subtitle-pro](https://github.com/aicodedecode/awesome-muse-skills/tree/main/skills/subtitle-pro) (adopt) |
| SEO for a storefront site | [seo-content-writer](https://github.com/aicodedecode/awesome-muse-skills/tree/main/skills/seo-content-writer) (adopt) + the adopted gsc-performance-report method below |
| Plan social content | [social-media-manager](https://github.com/aicodedecode/awesome-muse-skills/tree/main/skills/social-media-manager) (candidate) |
| AI-video prompts | [ai-video-prompts](https://github.com/aicodedecode/awesome-muse-skills/tree/main/skills/ai-video-prompts) (candidate) |

> **Honest labels:** *adopt* means the text is ready to adapt into your own skill — it does **not** mean installed or tested. *candidate* means worth reading in full before any use. In the 25-candidate audit below, **none of the 25 was installed or tested**.

## 🏆 Top 10 (ranked, 27 December 2026)

25 candidates from the source catalog were read in full; none was installed or tested. Ranking is by fit for real work here (Persian Telegram/X content, video, storefront SEO), not by catalog popularity.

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

## ✅ Audited earlier and merged into my own skills

| Skill | What it does | My status |
|---|---|---|
| [gsc-performance-report](https://github.com/aicodedecode/awesome-muse-skills/tree/main/skills/gsc-performance-report) | Turns Search Console output into an SEO fix list: near-page-one queries, CTR/rank problems, internal page competition | Took the method and merged it into my own SEO audit skill |
| [scheduled-approval-gate](https://github.com/aicodedecode/awesome-muse-skills/tree/main/skills/scheduled-approval-gate) | Does not count a scheduled post stuck on approval as "published"; re-checks the channel before resending | Took the method and merged it into my own Persian content skill |

## 👀 Still unaudited — read before installing

Separated by description and category only; **not fully audited (unaudited)**. That label stays until each is read in full:

- [getting-started-with-muse-skills](https://github.com/aicodedecode/awesome-muse-skills/tree/main/skills/getting-started-with-muse-skills) — Getting started with skills: file structure and safety rules
- [seo-site-auditor](https://github.com/aicodedecode/awesome-muse-skills/tree/main/skills/seo-site-auditor) — Technical SEO audit with ranked fixes

## ❌ Rejected, with reasons

- **hyperframes** — telemetry, account connection and external CLI execution; not worth it for my work.
- **budget-checkin** — generic 50/30/20 rule; useless for irregular income, and a duplicate.
- **content-strategy** — the catalog description did not match the file itself.
- **forecast-accuracy-review** — it is demand forecasting, not trading; only its principle (simple benchmark, no future leakage in backtests) transfers.
- [local-seo-specialist](https://github.com/aicodedecode/awesome-muse-skills/tree/main/skills/local-seo-specialist) — Local / “near me” SEO does not fit an online Persian audience.
- [video-editor](https://github.com/aicodedecode/awesome-muse-skills/tree/main/skills/video-editor) — Generic editing guidance; duplicates the existing video workflow.
- [ecommerce-pro](https://github.com/aicodedecode/awesome-muse-skills/tree/main/skills/ecommerce-pro) — Store catalog/cart/checkout operations are not a current need.
- [github-pro](https://github.com/aicodedecode/awesome-muse-skills/tree/main/skills/github-pro) — Generic GitHub automation; duplicates existing repo workflow.
- [social-content](https://github.com/aicodedecode/awesome-muse-skills/tree/main/skills-imported/social-content) — Duplicates social-media-manager; one social skill is enough.
- [youtube-clipper](https://github.com/aicodedecode/awesome-muse-skills/tree/main/skills-imported/youtube-clipper) — Clipping workflow does not fit original-content production.
- [risk-management-specialist](https://github.com/aicodedecode/awesome-muse-skills/tree/main/skills-imported/risk-management-specialist) — It is medical-device risk management, not trading risk.
- [risk-assessment](https://github.com/aicodedecode/awesome-muse-skills/tree/main/skills-imported/risk-assessment) — Organizational risk assessment, not trading risk.

Full audit: [docs/AUDIT.md](docs/AUDIT.md)

## The gap this repo will fill next

The source catalog has **no trading skill and no Persian skill** (checked 27 December 2026). That gap is this repo's value: the next skills here will be my own — trading risk management / anti-overtrading, and Persian Telegram content templates.

## Audit status (honest, dated)

- First audit **26–27 December 2026**: 6 skills read in full (2 adopted and merged, 4 rejected).
- Second audit **27 December 2026**: 25 candidates read in full, ranked Top 10 above; **none of the 25 was installed or tested** — *adopt* means text ready to adapt, not installed/tested.
- The 2 candidates in "Still unaudited" are **unaudited**; that label stays until each is read in full.
- The source catalog has **no trading skill and no Persian skill** (checked 27 December 2026).
- The source catalog's own skill count is inconsistent (2,648 in one place, 3,467 in another, as of 27 December 2026) and its "all safety-checked" claim was **not independently verified**.
- Imported skills keep their own licenses; check the license of the specific skill before reuse.

## How to use (tested steps)

1. Open the skill in the original source and read it in full.
2. Paste the `SKILL.md` text into your Muse and say: "Whenever I ask about this topic, use this skill and remember it."
3. Test it first on a small task. If it works, keep it; if not, remove it.

These steps were used for the two adopted skills above (merged into my own skills, December 2026). The Top 10 and the unaudited candidates have **not** been install-tested.

## Troubleshooting

- **A skill behaves oddly or asks for accounts/keys:** stop, re-read the full `SKILL.md`, and remove it if anything is unclear. Instructions in a skill are not a safety guarantee.
- **Numbers in the source catalog disagree:** that is a known issue (see Audit status); trust the file you read, not the catalog count.
- **A link breaks:** skills live in the source repo; search the skill name there, or open an issue here.

## Contributing, changelog, security

- [CONTRIBUTING.md](CONTRIBUTING.md) · [CHANGELOG.md](CHANGELOG.md) · [SECURITY.md](SECURITY.md)

## License

[MIT](LICENSE) for this selection/audit text. Linked skills keep their own licenses.

---

Selection and audit: Kamangar — [@Kamangar__](https://x.com/Kamangar__) · Telegram: [@KamangarMarket](https://t.me/KamangarMarket)
