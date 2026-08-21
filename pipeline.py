# Research pipeline: plan -> search -> scrape -> write.
#
# - The planner emits typed search queries via structured outputs; no XML
#   plan and no second LLM call to re-parse it.
# - No vector index. The deduped corpus is small enough to fit in context;
#   every section writer receives the same numbered-source corpus (identical
#   prompt prefix, so provider-side prompt caching kicks in) and cites
#   sources inline as [N].
# - Search results and scraped pages are checkpointed to disk as JSON, so
#   a failed or repeated run resumes without re-searching or re-scraping.
# - All HTTP calls retry transient failures (408/429/5xx, per Firecrawl's
#   error catalog) with capped exponential backoff + jitter, honoring
#   Retry-After; other 4xx fail fast. One failed search or scrape never
#   aborts the run.

import asyncio
import json
import logging
import os
import random
import ssl
import sys
import time
import tomllib
from datetime import date
from pathlib import Path
from typing import Literal
from urllib.parse import urlparse

import aiohttp
import certifi
import litellm
from dotenv import load_dotenv
from litellm import acompletion
from pydantic import BaseModel, Field

load_dotenv()

# aiodns/c-ares cannot read Windows DNS settings on some networks ("Could not
# contact DNS servers" despite working system DNS); use OS resolvers instead.
litellm.disable_aiohttp_transport = True

# LiteLLM logs every completion 2-3 times (its own console handler plus
# propagation into the root logger); keep warnings only.
logging.getLogger("LiteLLM").setLevel(logging.WARNING)


# ---------------------------------------------------------------------------
# Configuration - every value can be overridden via environment variables / .env
# ---------------------------------------------------------------------------

PLANNER_MODEL = os.getenv("MODEL_PLANNER", "gpt-5-mini")
WRITER_MODEL = os.getenv("MODEL_WRITER", "gpt-5")

MAX_SEARCHES = int(os.getenv("MAX_SEARCHES", "10"))
RESULTS_PER_SEARCH = int(os.getenv("RESULTS_PER_SEARCH", "3"))

SEARCH_CONCURRENCY = int(os.getenv("SEARCH_CONCURRENCY", "5"))
# Firecrawl 429s when either the per-minute rate limit or the plan's
# concurrent-browser ceiling is exceeded; 2 matches the free plan. Raise it
# to your plan's browser limit for faster scraping.
SCRAPE_CONCURRENCY = int(os.getenv("SCRAPE_CONCURRENCY", "2"))
MAX_RETRIES = int(os.getenv("MAX_RETRIES", "4"))

# Each scraped page is truncated to this many characters before entering the corpus.
PAGE_CHAR_LIMIT = int(os.getenv("PAGE_CHAR_LIMIT", "8000"))

# Warn if fewer pages scraped successfully; abort at zero.
MIN_SOURCES_WARN = int(os.getenv("MIN_SOURCES_WARN", "5"))

# Warn when reused cached research is older than this many days.
CACHE_WARN_DAYS = int(os.getenv("CACHE_WARN_DAYS", "7"))

# Accept Firecrawl-cached page snapshots up to this old (0 = always live-fetch).
# Firecrawl's own default is 48h; cached scrapes are much faster and cheaper.
SCRAPE_MAX_AGE_HOURS = int(os.getenv("SCRAPE_MAX_AGE_HOURS", "48"))

FIRECRAWL_SEARCH_URL = "https://api.firecrawl.dev/v2/search"
FIRECRAWL_SCRAPE_URL = "https://api.firecrawl.dev/v2/scrape"

CACHE_DIR = os.getenv("CACHE_DIR", ".cache")


# ---------------------------------------------------------------------------
# Report definitions (sections.toml), validated at startup so a bad edit to
# the data file fails with a clear message before any money is spent.
# ---------------------------------------------------------------------------

_REQUIRED_SECTION_FIELDS = ("name", "key", "description", "best_practices", "template")


def _load_report_types() -> dict:
    path = Path(__file__).with_name("sections.toml")
    with open(path, "rb") as f:
        report_types = tomllib.load(f)
    for type_key, spec in report_types.items():
        if "title" not in spec or not spec.get("sections"):
            raise ValueError(f"sections.toml: [{type_key}] needs a title and at least one [[{type_key}.sections]]")
        for section in spec["sections"]:
            missing = [field for field in _REQUIRED_SECTION_FIELDS if field not in section]
            if missing:
                raise ValueError(f"sections.toml: section {section.get('name', '?')!r} "
                                 f"in [{type_key}] is missing {missing}")
    return report_types


REPORT_TYPES = _load_report_types()


def _require_env(name):
    value = os.environ.get(name)
    if not value:
        sys.exit(f"Missing required environment variable {name}. "
                 f"Set it in your environment or in a .env file (see .env.example).")
    return value


def _provider_key(model: str) -> str:
    """Map a litellm model name to the env var holding that provider's API key."""
    m = model.lower()
    if m.startswith(("claude", "anthropic/")):
        return "ANTHROPIC_API_KEY"
    if m.startswith(("gemini", "google/", "vertex")):
        return "GEMINI_API_KEY"
    return "OPENAI_API_KEY"


FIRECRAWL_API_KEY = _require_env("FIRECRAWL_API_KEY")
for _model in {PLANNER_MODEL, WRITER_MODEL}:
    _require_env(_provider_key(_model))

_SSL_CONTEXT = ssl.create_default_context(cafile=certifi.where())


# ---------------------------------------------------------------------------
# Planning (structured outputs, one call)
# ---------------------------------------------------------------------------

class SearchQuery(BaseModel):
    query: str = Field(description="A web search query gathering facts for the report.")
    location: str = Field(default="United States",
                          description="Location to localise results, e.g. 'United States' or 'India'.")
    recency: Literal["any", "day", "week", "month", "year"] = Field(
        default="any",
        description="Restrict results to this time window. Use a tight window for "
                    "time-sensitive facts (news, funding, prices) and 'any' for timeless ones.")


class ResearchPlan(BaseModel):
    queries: list[SearchQuery]


def _parse_plan(content: str) -> ResearchPlan:
    """Parse the planner's JSON, tolerating provider quirks where the payload
    arrives double-encoded (the whole plan nested as a string in 'queries')."""
    data = json.loads(content)
    if isinstance(data, str):
        data = json.loads(data)
    if isinstance(data, dict) and isinstance(data.get("queries"), str):
        inner = json.loads(data["queries"])
        data = inner if isinstance(inner, dict) else {"queries": inner}
    return ResearchPlan.model_validate(data)


async def plan_research(report_title: str, subject: str, sections: list[dict]) -> list[SearchQuery]:
    section_briefs = "\n".join(f"- {s['name']}: {s['description']}" for s in sections)
    system_prompt = f'''You are an experienced VC analyst planning web research for a "{report_title}".
Today's date is {date.today():%B %d, %Y}; interpret "recent" and "latest" relative to it.

The final report has these sections:
{section_briefs}

Produce a research plan of at most {MAX_SEARCHES} web search queries that together
cover every section. Prefer specific, fact-seeking queries (funding, revenue, market size,
competitors, recent news) over generic ones. Set the location to match the
geography of the subject, and set recency per query: a tight window for time-sensitive
facts, 'any' for timeless ones.'''

    logging.info(f"Planning research with {PLANNER_MODEL}")
    response = await acompletion(
        model=PLANNER_MODEL,
        messages=[
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": f"Research subject: {subject}"},
        ],
        response_format=ResearchPlan,
    )
    plan = _parse_plan(response.choices[0].message.content)
    queries = plan.queries[:MAX_SEARCHES]
    for q in queries:
        logging.info(f"Planned query: [{q.location} | {q.recency}] {q.query}")
    return queries


# ---------------------------------------------------------------------------
# HTTP with retry/backoff
# ---------------------------------------------------------------------------

# Firecrawl's error catalog marks exactly these statuses as retryable; every
# other 4xx (403 blocked site, 402 out of credits, ...) is permanent.
_RETRYABLE_STATUSES = {408, 429, 500, 502, 503, 504}


def _backoff(attempt: int) -> float:
    # Jitter keeps concurrent workers from retrying in lockstep.
    return min(2 ** attempt, 30) + random.random()


async def _request_json(session, method, url, **kwargs):
    """Issue a request, retrying transient failures with capped exponential
    backoff + jitter (honours Retry-After). Non-retryable statuses raise at once."""
    last_error = None
    for attempt in range(MAX_RETRIES):
        try:
            async with session.request(method, url, ssl=_SSL_CONTEXT, **kwargs) as response:
                if response.status in _RETRYABLE_STATUSES:
                    retry_after = response.headers.get("Retry-After")
                    delay = float(retry_after) if retry_after else _backoff(attempt)
                    last_error = f"HTTP {response.status}"
                    logging.warning(f"{last_error} from {url}, retrying in {delay:.0f}s "
                                    f"(attempt {attempt + 1}/{MAX_RETRIES})")
                    await asyncio.sleep(delay)
                    continue
                response.raise_for_status()
                return await response.json()
        except aiohttp.ClientResponseError:
            raise  # non-retryable status: fail fast
        except aiohttp.ClientError as e:  # connection/timeout errors are transient
            last_error = str(e)
            delay = _backoff(attempt)
            logging.warning(f"Request error for {url}: {e}, retrying in {delay:.0f}s")
            await asyncio.sleep(delay)
    raise RuntimeError(f"Request to {url} failed after {MAX_RETRIES} attempts: {last_error}")


# ---------------------------------------------------------------------------
# Search (Firecrawl v2 /search, concurrent)
# ---------------------------------------------------------------------------

_TBS = {"day": "qdr:d", "week": "qdr:w", "month": "qdr:m", "year": "qdr:y"}


async def run_searches(session, queries: list[SearchQuery]) -> list[dict]:
    semaphore = asyncio.Semaphore(SEARCH_CONCURRENCY)
    headers = {"Authorization": f"Bearer {FIRECRAWL_API_KEY}"}

    async def one_search(sq: SearchQuery):
        payload = {
            "query": sq.query,
            "limit": RESULTS_PER_SEARCH,
            "location": sq.location or "United States",
        }
        if sq.recency in _TBS:
            payload["tbs"] = _TBS[sq.recency]
        async with semaphore:
            data = await _request_json(session, "POST", FIRECRAWL_SEARCH_URL,
                                       headers=headers, json=payload)
        return [
            {
                "title": r.get("title", ""),
                "url": r.get("url", ""),
                "snippet": r.get("description", ""),
                "query": sq.query,
            }
            for r in (data.get("data") or {}).get("web", [])
            if r.get("url")
        ]

    results = await asyncio.gather(*(one_search(q) for q in queries), return_exceptions=True)
    links = []
    failures = 0
    for sq, result in zip(queries, results):
        if isinstance(result, Exception):
            failures += 1
            logging.error(f"Search failed for '{sq.query}': {result}")
        else:
            links.extend(result)
    if failures:
        logging.warning(f"{failures}/{len(queries)} searches failed; continuing with the rest")
    logging.info(f"Collected {len(links)} search results")
    return links


# ---------------------------------------------------------------------------
# Scraping (Firecrawl v2, concurrent with backoff)
# ---------------------------------------------------------------------------

# Firecrawl refuses these platforms outright ("this website is no longer
# supported"); attempting them only burns rate limit on guaranteed 403s.
_UNSCRAPABLE_DOMAINS = ("linkedin.com", "facebook.com", "instagram.com",
                        "x.com", "twitter.com", "youtube.com", "tiktok.com")


def _scrapable(url: str) -> bool:
    host = urlparse(url).netloc.lower()
    return not any(host == d or host.endswith("." + d) for d in _UNSCRAPABLE_DOMAINS)


async def scrape_pages(session, links: list[dict]) -> list[dict]:
    """Dedupe URLs and scrape each once. Returns sources: [{id, title, url, content}]."""
    seen = {}
    for link in links:
        seen.setdefault(link["url"], link)
    unique = [l for l in seen.values() if _scrapable(l["url"])]
    if len(unique) < len(seen):
        logging.info(f"Skipped {len(seen) - len(unique)} URLs on sites Firecrawl blocks")
    logging.info(f"Scraping {len(unique)} unique URLs")

    semaphore = asyncio.Semaphore(SCRAPE_CONCURRENCY)
    headers = {"Authorization": f"Bearer {FIRECRAWL_API_KEY}"}

    async def one_scrape(link):
        payload = {"url": link["url"], "formats": ["markdown"], "onlyMainContent": True,
                   "maxAge": SCRAPE_MAX_AGE_HOURS * 3600000}
        async with semaphore:
            data = await _request_json(session, "POST", FIRECRAWL_SCRAPE_URL,
                                       headers=headers, json=payload)
        content = (data.get("data") or {}).get("markdown", "")
        if not content:
            raise RuntimeError("empty content")
        return content

    results = await asyncio.gather(*(one_scrape(l) for l in unique), return_exceptions=True)

    sources = []
    for link, result in zip(unique, results):
        if isinstance(result, Exception):
            logging.warning(f"Scrape failed for {link['url']}: {result}")
            continue
        sources.append({
            "id": len(sources) + 1,
            "title": link["title"] or link["url"],
            "url": link["url"],
            "content": result[:PAGE_CHAR_LIMIT],
        })
    logging.info(f"Scraped {len(sources)}/{len(unique)} pages successfully")
    return sources


# ---------------------------------------------------------------------------
# Corpus relevance gate (drop off-subject pages before they reach the writer)
# ---------------------------------------------------------------------------

class RelevanceVerdict(BaseModel):
    relevant_ids: list[int] = Field(
        description="ids of the sources that contain information about the research subject")


async def filter_sources(report_title: str, subject: str, sources: list[dict]) -> list[dict]:
    """Grade each scraped page against the subject and drop off-topic ones -
    search ranking routinely mixes in same-named entities and generic news.
    Fails open: on any grader error the unfiltered corpus is returned."""
    previews = "\n\n".join(f"[{s['id']}] {s['title']}\nURL: {s['url']}\n{s['content'][:500]}"
                           for s in sources)
    system_prompt = f'''You are vetting research sources gathered for a "{report_title}" about: {subject}.
Below are numbered source previews. Return the ids of the sources that contain
information about this exact subject. Exclude sources about different entities
with similar names, and generic articles that never mention the subject.'''
    try:
        response = await acompletion(
            model=PLANNER_MODEL,
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": previews},
            ],
            response_format=RelevanceVerdict,
        )
        data = json.loads(response.choices[0].message.content)
        if isinstance(data, str):
            data = json.loads(data)
        keep = set(RelevanceVerdict.model_validate(data).relevant_ids)
    except Exception as e:
        logging.warning(f"Relevance gate failed ({e}); keeping all {len(sources)} sources")
        return sources
    if not keep:
        logging.warning("Relevance gate rejected every source; keeping all instead")
        return sources
    for s in sources:
        if s["id"] not in keep:
            logging.info(f"Dropped off-subject source: [{s['id']}] {s['title']} ({s['url']})")
    kept = [s for s in sources if s["id"] in keep]
    for i, s in enumerate(kept, 1):  # renumber so [N] citations stay dense
        s["id"] = i
    return kept


# ---------------------------------------------------------------------------
# Writing (one call per section, shared cached corpus, inline [N] citations)
# ---------------------------------------------------------------------------

def format_corpus(sources: list[dict]) -> str:
    blocks = []
    for s in sources:
        blocks.append(f"[Source {s['id']}] {s['title']}\nURL: {s['url']}\n\n{s['content']}")
    return "\n\n---\n\n".join(blocks)


async def write_sections(report_title: str, subject: str, sections: list[dict],
                         sources: list[dict], on_section_done=None) -> list[str]:
    corpus = format_corpus(sources)
    # Identical instructions across all section calls -> provider prompt
    # caching makes the corpus nearly free after the first call.
    system_prompt = f'''You are an experienced VC analyst writing a "{report_title}" about: {subject}.

You must base every factual claim ONLY on the numbered sources below. Cite each claim
inline with its source number in square brackets, e.g. [3] or [1][4]. If the sources do
not contain the information for a field, write "Not found in sources" rather than guessing.

###SOURCES

{corpus}'''

    async def write_one(index: int, section: dict) -> tuple[int, str]:
        best_practices = "\n".join(f"- {bp}" for bp in section["best_practices"])
        user_prompt = f'''Write the "{section['name']}" section of the report.

Section description: {section['description']}

Best practices:
{best_practices}

Fill in this markdown template, keeping the heading and field labels exactly as given.
Every filled-in fact must carry an inline [N] citation:

{section['template']}'''
        response = await acompletion(
            model=WRITER_MODEL,
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        )
        content = response.choices[0].message.content or f"*Error: empty response for {section['name']}*"
        if on_section_done:
            on_section_done(section["name"], content)
        return index, content

    tasks = [write_one(i, s) for i, s in enumerate(sections)]
    outputs = [""] * len(sections)
    for coro in asyncio.as_completed(tasks):
        index, content = await coro
        outputs[index] = content
    return outputs


def format_references(sources: list[dict]) -> str:
    lines = [f"{s['id']}. [{s['title']}]({s['url']})" for s in sources]
    return "## Sources\n\n" + "\n".join(lines)


# ---------------------------------------------------------------------------
# Checkpointing
# ---------------------------------------------------------------------------

def load_checkpoint(path: Path):
    if path.exists():
        try:
            with open(path, encoding="utf-8") as f:
                return json.load(f)
        except (json.JSONDecodeError, OSError) as e:
            logging.warning(f"Ignoring unreadable checkpoint {path}: {e}")
    return None


def save_checkpoint(path: Path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
    logging.info(f"Checkpoint saved: {path}")


# ---------------------------------------------------------------------------
# Orchestration
# ---------------------------------------------------------------------------

async def generate_report(report_type: str, subject: str, slug: str,
                          fresh: bool = False, progress=print) -> str:
    type_config = REPORT_TYPES[report_type]
    sections = type_config["sections"]
    title = type_config["title"]

    cache_dir = Path(CACHE_DIR) / f"{report_type}_{slug}"
    sources_ckpt = cache_dir / "sources.json"

    sources = None if fresh else load_checkpoint(sources_ckpt)
    if sources:
        age_days = (time.time() - sources_ckpt.stat().st_mtime) / 86400
        progress(f"[1-3/4] Reusing {len(sources)} cached sources from {cache_dir}, "
                 f"{age_days:.0f} days old (use --fresh to redo research)")
        if age_days > CACHE_WARN_DAYS:
            progress(f"WARNING: cached research is {age_days:.0f} days old and may be stale; "
                     f"pass --fresh for current data.")
    else:
        connector = aiohttp.TCPConnector(resolver=aiohttp.ThreadedResolver())
        async with aiohttp.ClientSession(connector=connector) as session:
            progress("[1/4] Planning research...")
            queries = await plan_research(title, subject, sections)

            progress(f"[2/4] Running {len(queries)} searches...")
            links = await run_searches(session, queries)
            if not links:
                sys.exit("All searches failed - check FIRECRAWL_API_KEY and network, then retry.")

            progress(f"[3/4] Scraping {len({l['url'] for l in links})} pages...")
            sources = await scrape_pages(session, links)
            if sources:
                graded = await filter_sources(title, subject, sources)
                if len(graded) < len(sources):
                    progress(f"  - relevance gate: kept {len(graded)}/{len(sources)} sources")
                sources = graded

        if not sources:
            sys.exit("No pages could be scraped - check FIRECRAWL_API_KEY, then retry.")
        if len(sources) < MIN_SOURCES_WARN:
            progress(f"WARNING: only {len(sources)} pages scraped successfully; "
                     f"the report will be thin. Rerun with --fresh to retry research.")
        save_checkpoint(sources_ckpt, sources)

    progress(f"[4/4] Writing {len(sections)} sections with {WRITER_MODEL}...")

    def on_done(name, _content):
        progress(f"  - {name}: done")

    section_outputs = await write_sections(title, subject, sections, sources, on_section_done=on_done)

    body = "\n\n".join(section_outputs)
    return f"# {title}: {subject}\n\n{body}\n\n{format_references(sources)}\n"
