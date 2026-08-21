# VC Digest

Local, Streamlit-free rework of [dhruvtre/AI-Venture-Researcher](https://github.com/dhruvtre/AI-Venture-Researcher). Generates VC-style company profiles and macro industry reports: an LLM plans searches, Firecrawl finds and scrapes the sources, and each report section is written directly from the full source corpus with inline numbered citations.

## Setup

```
pip install -r requirements.txt
copy .env.example .env
```

Then edit `.env` and add your keys:

- `FIRECRAWL_API_KEY` — https://firecrawl.dev (used for both search and scraping)
- The API key for whichever LLM provider your models use: `OPENAI_API_KEY` (default),
  `ANTHROPIC_API_KEY`, or `GEMINI_API_KEY`. Provider is selected by the model name in
  `MODEL_PLANNER` / `MODEL_WRITER` (litellm naming, e.g. `gpt-5`, `claude-opus-4-5`,
  `gemini/gemini-pro`) — switching providers is a `.env` edit, no code changes.

## Usage

```
# Company profile
python main.py company "Stripe"

# Macro industry report
python main.py industry "Eldercare in India"

# Custom output file, quieter logs
python main.py company "Stripe" -o stripe.md -q

# Redo research instead of reusing the cached sources
python main.py company "Stripe" --fresh
```

The report is saved as markdown (default: `company_report_<name>.md` / `industry_report_<name>.md`) with a numbered source list; claims in the body cite sources inline as `[N]`.

## How it works

1. **Plan** — one structured-output call (`gpt-5-mini`) produces up to 10 typed search queries covering every report section.
2. **Search** — queries run concurrently against Firecrawl v2 `/search` (top 3 results each).
3. **Scrape** — unique URLs are scraped concurrently via Firecrawl v2 `/scrape`, with capped, jittered exponential backoff on rate limits. Domains Firecrawl blocks outright (LinkedIn, Facebook, Instagram, X, YouTube, TikTok) are skipped before dispatch. A relevance gate then grades each scraped page against the subject and drops off-topic ones (same-named entities, generic news) before they can pollute the report; it fails open if grading errors. Surviving sources are checkpointed to `.cache/`, so reruns skip straight to writing. (Search and scrape stay separate so a URL surfaced by several queries is only scraped — and paid for — once.)
4. **Write** — each section is one `gpt-5` call. All calls share an identical system prompt containing the full numbered-source corpus (so provider prompt caching applies) and must ground every claim in a `[N]` citation or say "Not found in sources".

Models, search breadth, concurrency, and page-size limits are all configurable via env vars — see the configuration block at the top of `pipeline.py` and `.env.example`.

## Files

- `main.py` — CLI entry point (subcommands are generated from `sections.toml`)
- `pipeline.py` — configuration, plan → search → scrape → write pipeline, and the `sections.toml` loader
- `sections.toml` — report types, section definitions, best practices, and markdown templates (pure data; edit this to change or add report types, no code changes needed)

## Design choices (Aug 2026)

- **No vector index.** The per-run corpus (~30 pages) fits in a modern context window; retrieval hops through a RAG stack only lose citations and numbers. Prompt caching makes sharing the whole corpus across section calls cheap.
- **Structured outputs, no regex.** The planner returns a typed Pydantic object; there is no XML plan or second model parsing it.
- **Checkpointed research.** `.cache/<type>_<slug>/sources.json` stores scraped sources; a crashed or repeated run resumes at the writing step. `--fresh` forces re-research.
- **Backoff, not sleeps.** Transient statuses (408/429/5xx — Firecrawl's documented retryable set) are retried with capped exponential backoff plus jitter, honoring `Retry-After`; all other 4xx fail fast instead of burning rate limit on permanent errors. Individual search/scrape failures are logged and skipped, never fatal.
- **Corpus gate before writing.** Web search ranks by popularity, not entity identity, so a thin-presence subject attracts same-named companies and generic news. One cheap planner-model call grades source previews against the subject and drops the off-topic ones — filtering at ingestion (per CRAG practice) rather than asking the writer to ignore bad context.
- **Freshness-aware research.** The planner is told today's date and sets a per-query recency window (mapped to Firecrawl's `tbs` time filter) — tight for news/funding queries, open for timeless facts. Reused cached research reports its age and warns past `CACHE_WARN_DAYS` (default 7).
- **Provider-portable LLM calls (litellm), with two accepted trade-offs.** The model name in `MODEL_PLANNER`/`MODEL_WRITER` selects the provider (OpenAI/Anthropic/Gemini); switching is a `.env` edit. (1) litellm speaks Chat Completions format, so the OpenAI Responses API was given up — acceptable since none of its exclusive features were used, and `store=False` is moot because nothing is stored in this flow. (2) Prompt caching of the shared corpus prefix is implicit on OpenAI/Gemini but Anthropic needs explicit `cache_control` markers that are not wired — on Claude models, each section call re-pays for the corpus. Wire `cache_control` if Anthropic becomes the primary provider.