# Evals Implementation Plan (Aug 2026)

Plan for adding an evaluation suite to vc-digest, following Aug 2026 best
practices: a three-tier evaluator stack, a golden dataset grown from real
failures, component-wise metrics (RAG triad), and CI gates. Not yet implemented.

This document is self-contained: an agent with no prior context should be able
to implement it after reading §0.

## 0. Repo context (read first)

**What vc-digest is:** a CLI that generates VC-style research reports
(company profiles, industry reports) as markdown with inline numbered
citations. Pipeline: an LLM plans search queries → Firecrawl web search →
Firecrawl scraping → an LLM writes each report section grounded in the scraped
corpus. Repo root: this file's parent directory's parent.

**Source files (only three):**
- `main.py` — argparse CLI. Subcommands (`company`, `industry`) are generated
  at runtime from `sections.toml`. Flags: `name` (positional subject),
  `-o/--output`, `-q/--quiet`, `--fresh`.
- `pipeline.py` — everything else: env-overridable config block at top,
  `sections.toml` loader/validator, `plan_research` (litellm `acompletion` with
  `response_format` → `ResearchPlan` of `SearchQuery{query, location, recency}`),
  `run_searches` (Firecrawl `/v2/search`), `scrape_pages` (Firecrawl
  `/v2/scrape`), `write_sections` (litellm `acompletion`, one call per section),
  `format_corpus`, `format_references`, checkpoint load/save,
  `generate_report` orchestrator. LLM provider is selected by the model name
  in `MODEL_PLANNER`/`MODEL_WRITER` (litellm naming: `gpt-*` → OpenAI,
  `claude-*` → Anthropic, `gemini/*` → Google).
- `sections.toml` — pure data. Per report type: `[type]` table with `title`,
  plus `[[type.sections]]` entries each having `name`, `key`, `description`,
  `best_practices` (list of strings), `template` (markdown with exact headings
  and field labels the writer must preserve).

**Data shapes the evals consume:**
- A *source*: `{"id": int (1-based), "title": str, "url": str, "content": str}`.
- A *corpus checkpoint*: `.cache/<type>_<slug>/sources.json` = JSON array of
  sources. `slug` = subject lowercased, non-alphanumerics → `_`, e.g.
  `company_stripe`.
- A *report*: markdown file. Body = sections in `sections.toml` order, each
  section following its `template`. Factual claims carry inline citations
  `[N]` (possibly stacked: `[1][4]`); missing facts use the literal string
  `Not found in sources`. Report ends with `## Sources` and lines
  `N. [title](url)` (see `format_references` in `pipeline.py`).
- A *plan* (for planner evals): JSON list of
  `{"query": str, "location": str, "recency": "any"|"day"|"week"|"month"|"year"}`.

**How to run things:**
- Python 3.14 via the `py` launcher on Windows (`py main.py ...`,
  `py -m py_compile pipeline.py`); plain `python` on POSIX. Deps:
  `pip install -r requirements.txt`.
- `pipeline.py` calls `sys.exit` at import time unless `FIRECRAWL_API_KEY` and
  the API key matching each configured model's provider are set (default
  models are OpenAI's, so `OPENAI_API_KEY` by default). For offline work set
  them to any dummy value (e.g. `x`) — no network call happens until the
  pipeline actually runs.
- A live run (`py main.py company "Stripe"`) needs real keys in `.env` (see
  `.env.example`), writes `company_report_stripe.md` and the corpus checkpoint
  under `.cache/company_stripe/`. Reruns reuse the checkpoint unless `--fresh`.

**Repo conventions (follow them):**
- Minimal files, minimal dependencies: prefer stdlib (`json`, `re`,
  `pathlib`, `argparse`) over adding an eval framework; the suite is
  `evals.py` + fixtures, nothing more. Do not add pytest unless asked.
- Config values live in the marked block at the top of `pipeline.py`,
  env-overridable with defaults; eval thresholds should follow that pattern
  (in `evals.py`).
- LLM calls go through litellm's `acompletion` (provider-portable); the judge
  in Tier 3 must do the same, with `response_format=<PydanticModel>` and
  `model_validate_json` on the returned content — mirror `plan_research`.
- `.gitignore` excludes `.cache/` and generated `*_report_*.md` — fixture
  copies must live under `evals/fixtures/` (tracked), not `.cache/`.

## 1. Goals

- Catch breakage (format, citations, schema) on every commit, offline and free.
- Measure groundedness — the share of cited claims actually supported by their
  cited source — the highest-risk failure mode for a citations product.
- Detect regressions when prompts, models, or pipeline code change.

## 2. What this repo already provides

| Existing feature | Eval use |
|---|---|
| `.cache/<type>_<slug>/sources.json` checkpoints | Frozen corpus fixtures: writer evals run offline and deterministically |
| Inline `[N]` citations + numbered source list | Machine-checkable citation validity; judge-checkable claim support |
| Templates with exact headings (`sections.toml`) | Deterministic format assertions |
| Structured planner output (Pydantic schema) | Recorded plans validate by code |

## 3. Architecture

```
evals/
  fixtures/
    company_stripe/sources.json       # frozen corpus (from a real run)
    company_stripe/report.md          # report generated against that corpus
    industry_eldercare_in_india/...
  golden.jsonl                        # subject, type, expected invariants
evals.py                              # runner: offline tiers by default, --judge for tier 3
```

### Tier 1 — deterministic assertions (offline, every commit)

Report checks, per fixture:
- Every template heading for the report type appears in the report.
- Every citation `[N]` satisfies `1 <= N <= len(sources)`.
- No factual field is filled without at least one citation ("Not found in
  sources" is the accepted uncited value).
- The references section lists exactly the corpus source ids.

Planner checks, per recorded plan:
- Query count `<= MAX_SEARCHES`; queries non-empty and distinct.
- `recency` values within the allowed enum; `location` non-empty.

### Tier 2 — heuristics (offline, every commit)

- Citation density floor per section (uncited-prose detector).
- "Not found in sources" share below threshold (retrieval-quality signal).
- Report length within bounds (truncation / runaway detector).

### Tier 3 — LLM-as-judge groundedness (on demand: `python evals.py --judge`)

- Sample K cited claims per report (start K=20).
- Judge model (default `gpt-5-mini`, env-overridable `MODEL_JUDGE`, any
  litellm-supported provider) with a strict rubric per claim: "Does Source N
  support this exact claim? Answer yes or no." Structured output via
  `response_format`.
- Score = supported fraction. Gate: >= 0.85 (2026 threshold for critical
  domains).
- Persist scores to `evals/results/<date>.json`; compare against the last
  baseline; flag regressions.
- Calibration step before trusting the judge: hand-label ~30 claims once,
  require >= 85% judge-human agreement.

## 4. Golden dataset policy

- Seed: 3-5 subjects covering the variation axes — US company, India industry,
  non-US company with ambiguous name.
- Every observed bad report adds its subject + frozen corpus to the set (grown
  from real failures, not synthetic cases).
- Targets: 30 examples = directionally useful; 100 = statistically reliable.

## 5. CI gates

- GitHub Actions: Tiers 1-2 on every push (no secrets, seconds, free).
- Tier 3 on demand or pre-release, using `OPENAI_API_KEY` secret; a score
  below baseline fails the job.

## 6. Execution order (with done-criteria)

1. **Tier 1 + runner.** Create `evals.py` (repo root) with Tier 1 report and
   planner checks and a CLI: `py evals.py` runs offline tiers over every
   fixture directory, prints per-check pass/fail, exits non-zero on any
   failure. Create the first fixture by running the pipeline live once
   (requires real keys; if unavailable, hand-craft a small corpus of 3 sources
   and a matching report that exercises every check, and label it synthetic).
   *Done when:* `py evals.py` passes on the good fixture, and deliberately
   corrupting the fixture report (remove a heading; cite `[99]`) makes it fail.
2. **Tier 2 heuristics.** Add citation density, "Not found in sources" share,
   and length-bound checks; thresholds as env-overridable constants tuned so
   the existing fixtures pass with margin.
   *Done when:* same corruption test discipline — each heuristic can be made
   to fail by a targeted fixture edit.
3. **CI.** `.github/workflows/evals.yml`: on push, install deps, set dummy
   `OPENAI_API_KEY`/`FIRECRAWL_API_KEY`, run `py -m py_compile main.py
   pipeline.py` (use `python` on ubuntu runners) then `python evals.py`.
   *Done when:* the workflow passes on GitHub for the current main branch.
4. **Tier 3 judge.** `python evals.py --judge` samples K cited claims per
   fixture report, scores support with the judge model, writes
   `evals/results/<ISO-date>.json`, compares to `evals/baseline.json`
   (create on first run), exits non-zero below 0.85 or below baseline.
   Requires a real `OPENAI_API_KEY`; must refuse to run (clear message) with
   a dummy key. Include the one-time calibration procedure from §3 as a
   `--calibrate` mode that prints sampled claims for hand-labeling.
   *Done when:* a judge run on the good fixture scores >= 0.85 and a fixture
   with a deliberately unsupported claim scores lower.
5. **Grow golden set** per policy in §4 — ongoing, no done state.

## 7. Acting on eval results (failure → lever)

Evals do not prescribe the fix; they localize the fault. The component split
(planner / retrieval / writer) exists so a failing score points at one lever.

| Eval signal | Diagnosis | Lever |
|---|---|---|
| Template headings missing, citations malformed | Instruction-following failure | Writer prompt (tighten wording); if prompt changes plateau, stronger `MODEL_WRITER` |
| Groundedness < 0.85: claims not supported by their cited source | Hallucination / drift | Writer prompt (strengthen grounding rules) first, then `MODEL_WRITER` |
| High "Not found in sources" share but the info exists online | Retrieval failure, not writing failure | Pipeline knobs: `MAX_SEARCHES`, `RESULTS_PER_SEARCH`, recency windows, `PAGE_CHAR_LIMIT`; or planner query quality (planner prompt / `MODEL_PLANNER`) |
| Sources fetched but content is boilerplate/junk | Extraction failure | Firecrawl knobs: `onlyMainContent`, proxy mode, `SCRAPE_MAX_AGE_HOURS` — no LLM lever involved |
| Planner queries miss whole sections | Planning failure | Planner prompt or stronger `MODEL_PLANNER` |
| Golden set passes but real runs are bad | Unrepresentative golden set | Fix the eval: add the failing real cases as fixtures (§4 policy) |
| Score wobbles run-to-run with no code change | Judge noise | Recalibrate the judge: tighter rubric, larger K — before touching the system |

Working discipline:

1. **Cheapest lever first:** prompt edit < knob change < model swap <
   architecture change. A model swap re-baselines everything; a prompt edit
   costs one eval run.
2. **One change per eval run** — two simultaneous changes make a moved score
   uninterpretable.
3. **Evals gate the fix itself:** every intervention re-runs the full suite to
   catch collateral regressions, not just the targeted metric. Provider/model
   swaps (e.g. `MODEL_WRITER` OpenAI → Anthropic) are validated the same way:
   side-by-side runs on the same fixtures before switching.
4. **Sometimes the actionable is fixing the eval:** thresholds too strict,
   judge miscalibrated, stale fixture. If a flagged output looks fine to a
   human, suspect the eval before the system.

## Sources

Retrieved Aug 21, 2026.

- [Galtea — complete guide for LLM evaluations in 2026](https://galtea.ai/blog/llm-evaluation-complete-guide) (three-tier stack, CI gates)
- [DeepEval — LLM-as-a-judge in 2026](https://deepeval.com/blog/llm-as-a-judge) (judge rubrics, calibration)
- [Maxim — building a golden dataset](https://www.getmaxim.ai/articles/building-a-golden-dataset-for-ai-evaluation-a-step-by-step-guide/) (dataset from real failures, size targets)
- [Openlayer — RAG groundedness evaluation guide](https://www.openlayer.com/blog/measuring-rag-groundedness-complete-evaluation-guide) (groundedness definition)
- [Openlayer — RAG evaluation in production](https://www.openlayer.com/blog/rag-pipeline-evaluation-groundedness-faithfulness) (RAG triad, component-wise evals)
- [FutureAGI — RAG evaluation metrics](https://futureagi.com/blog/rag-evaluation-metrics-2025/) (faithfulness-first ordering, thresholds)
- [Label Your Data — LLM as a judge](https://labelyourdata.com/articles/llm-as-a-judge) (85-90% human agreement target)
