# Firecrawl vs Exa — Decision Matrix (Aug 2026)

Pricing and plans change; re-check sources before acting.

## 1. Capabilities

| Capability | Firecrawl | Exa |
|---|---|---|
| Search | `/v2/search` — SERP-style keyword results; `location` localization; web/news/images verticals; no owned index (self-hosted build routes through SearXNG) | `/search` — proprietary neural index (~500B URLs); semantic and keyword modes |
| Single-page fetch | `/v2/scrape` — JS rendering, anti-bot, PDFs, markdown/JSON output | `/contents` — arbitrary URLs, cache-first with livecrawl fallback (`maxAgeHours`, `livecrawlTimeout`); no JS rendering, no anti-bot |
| Multi-page crawl | `/crawl` — whole-domain traversal | `/contents` subpage crawling — bounded (`subpages`, `subpageTarget`, `fallbackToSitemap`); no whole-site crawls |
| Structured extraction | `/extract` | Summaries + highlights per result |
| Page interaction | `/agent` — click, scroll, input actions | None |
| Self-hosting | Yes (AGPL open source) | No |

## 2. Pricing model

| | Firecrawl | Exa |
|---|---|---|
| Unit | Flat: 1 credit ≈ 1 page | Variable: credits per search scale with query depth/complexity |

## 3. Company

| | Firecrawl | Exa |
|---|---|---|
| Funding | ~$16M total; $14.5M round Aug 2025 | $361M total; $250M Series C May 2026 at $2.2B valuation |
| Backers | Y Combinator, Nexus Venture Partners | a16z (lead), Benchmark, Lightspeed, YC, NVIDIA |
| Scale signals | ~50 employees; 48k+ GitHub stars; 350k+ developers; customers incl. Zapier, Shopify, Replit | 400k+ developers; 5,000+ companies |

## 4. Decision rules

Choose by which primitive dominates the workload:

- **Firecrawl only** — URLs are known or findable via keyword queries; extraction quality is the bottleneck (JS-heavy sites, PDFs, site crawls, structured output); self-hosting or flat costs required.
- **Exa only** — URLs are unknown and queries lack keyword overlap with target pages (similarity search, entity discovery); index-served text/highlights suffice.
- **Both** — discovery and extraction quality both matter: Exa `/search` → dedupe → Firecrawl `/scrape`.

## 5. This repo

- Current stack: Firecrawl `/v2/search` + `/v2/scrape`; OpenAI for plan/write. Exa not used.
- Search is isolated in `run_searches` (`pipeline.py`), returning `{title, url, snippet}`; provider swap touches only that function.
- Symptom → provider mapping: missing relevant pages = search/ranking issue (candidate: Exa or a Google SERP API); bad page content = extraction issue (stays Firecrawl).

## Sources

- [Firecrawl vs Exa (Firecrawl)](https://www.firecrawl.dev/alternatives/firecrawl-vs-exa)
- [Gumloop — Firecrawl vs Exa 2026](https://www.gumloop.com/blog/firecrawl-vs-exa)
- [costbench — Exa vs Firecrawl pricing](https://costbench.com/compare/exa-vs-firecrawl/)
- [eesel — Firecrawl pricing 2026](https://www.eesel.ai/blog/firecrawl-pricing)
- [Exa Series C announcement](https://exa.ai/blog/announcing-series-c)
- [SiliconANGLE — Exa $2.2B valuation](https://siliconangle.com/2026/05/20/exa-labs-raises-250m-2-2b-valuation-ai-search-tools/)
- [Sacra — Exa profile](https://sacra.com/c/exa/)
- [PitchBook — Firecrawl](https://pitchbook.com/profiles/company/497458-54)
- [Exa docs — contents/livecrawl](https://exa.ai/docs/reference/get-contents)
- [Firecrawl docs — search](https://docs.firecrawl.dev/api-reference/endpoint/search)
