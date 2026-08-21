# Prompt Engineering Proof (Aug 2026)

Evidence that the 9 audited best practices are present in this repo's prompts.
Every claim cites `pipeline.py` line numbers and quotes the prompt text verbatim,
so each one can be checked by opening the file. The 10th audit point (prompt
injection guard) was implemented and then reverted by choice; it is not claimed here.

There are exactly two prompts in the system: the **planner** (`plan_research`,
`pipeline.py:128-154`) and the **writer** (`write_sections`, `pipeline.py:287-324`).

---

## 1. Lean, outcome-first prompts (OpenAI)

**Practice:** short prompts that define the outcome, not multi-page rulebooks.
OpenAI's internal coding-agent tests showed lean system prompts improved eval
scores ~10-15%. Source: [Decrypt on OpenAI's GPT-5.6 guidelines][decrypt],
[Simon Willison's notes on the GPT-5.5 prompting guide][willison].

**Evidence:** The planner's entire prompt is 11 lines (`pipeline.py:130-140`).
The writer's rules are 5 lines (`pipeline.py:292-296`); everything after them is
data (the corpus). Neither prompt contains persona filler, repeated rules, or
examples of what not to do.

## 2. Schema-enforced output, not prose-requested (OpenAI "evaluability")

**Practice:** output format guaranteed by the API (constrained decoding), not
requested in prose — "focus on evaluability: use strict output formats (JSON
schemas)". Source: [MindwiredAI on the GPT-5.5 guide][mindwired],
[OpenAI's practical guide to building with GPT-5][openai-guide].

**Evidence:** The planner never asks for JSON in the prompt text. The schema is
enforced by `responses.parse(..., text_format=ResearchPlan)` (`pipeline.py:143-149`)
against typed Pydantic models (`pipeline.py:114-125`), with per-field guidance in
`Field(description=...)` — e.g. `recency`:

> "Restrict results to this time window. Use a tight window for time-sensitive
> facts (news, funding, prices) and 'any' for timeless ones." (`pipeline.py:118-121`)

## 3. Absolutes only for true invariants; decision rules for judgment (OpenAI)

**Practice:** MUST/ONLY reserved for non-negotiables; "if X then Y" for judgment
calls. OpenAI's guide: "avoid unnecessary absolute rules… use ALWAYS/NEVER/MUST
only for true invariants". Source: [Simon Willison][willison], [MindwiredAI][mindwired].

**Evidence:** The only absolutes in either prompt are the writer's grounding
invariant — "You must base every factual claim ONLY on the numbered sources below"
(`pipeline.py:294`). Judgment calls are decision rules instead:

> "Set the location to match the geography of the subject, and set recency per
> query: a tight window for time-sensitive facts, 'any' for timeless ones."
> (`pipeline.py:138-140`)

## 4. CTCO structure: Context → Task → Constraints → Output (OpenAI)

**Practice:** the CTCO pattern (Context, Task, Constraints, Output) as the
reliable prompt skeleton. Source: [Atlabs GPT-5.2 prompting playbook][atlabs].

**Evidence, planner** (`pipeline.py:130-140`): Context ("You are an experienced VC
analyst… Today's date is…", 130-131, + section briefs 133-134) → Task ("Produce a
research plan", 136) → Constraints ("at most {MAX_SEARCHES}… Prefer specific,
fact-seeking queries", 136-137) → Output (the enforced schema, point 2).

**Evidence, writer**: Context (role + report subject, 292) → Constraints (grounding
rules, 294-296) → source data (298-300); then per-section Task ("Write the …
section", 304) → Output ("Fill in this markdown template", 311-314).

## 5. Hallucination escape hatch (Anthropic)

**Practice:** give the model an explicit alternative to guessing ("give Claude
an out"). Source: [Anthropic — prompt engineering best practices][anthropic].

**Evidence:**

> "If the sources do not contain the information for a field, write 'Not found in
> sources' rather than guessing." (`pipeline.py:295-296`)

## 6. Query after long context (Anthropic long-context ordering)

**Practice:** with large documents in context, place the question/task after them
for better recall ("when using very long inputs, place instructions after large
context"). Source: [Anthropic — prompt engineering best practices][anthropic].

**Evidence:** The corpus ends the `instructions` block (`###SOURCES` at
`pipeline.py:298-300`); the per-section task arrives after it, in the separate
`input` message (`pipeline.py:304-314`, passed at 318). Order seen by the model:
rules → corpus → task.

## 7. Caching-friendly prompt layout (OpenAI, 2026)

**Practice:** identical static prefix across calls so provider prompt caching
hits — called the biggest 2026 shift ("caching-friendly prompt layouts").
Source: [Decrypt][decrypt], [Atlabs][atlabs].

**Evidence:** `system_prompt` is built once per run (`pipeline.py:292-300`) outside
the per-section function, and every section call passes the same object as
`instructions` (`pipeline.py:317`). All per-section variation is confined to
`input`. Stated in the code itself:

> "Identical instructions across all section calls -> provider prompt caching
> makes the corpus nearly free after the first call." (`pipeline.py:290-291`)

## 8. Explicit, literal requirements (Anthropic)

**Practice:** modern models do exactly what is asked, nothing more — so ask
exactly ("Claude 4.x and newer models take you literally"). Source:
[Anthropic — prompt engineering best practices][anthropic].

**Evidence:**

> "Fill in this markdown template, keeping the heading and field labels exactly as
> given. Every filled-in fact must carry an inline [N] citation" (`pipeline.py:311-312`)

Citation format is likewise specified by example, not left to interpretation:
"in square brackets, e.g. [3] or [1][4]" (`pipeline.py:294-295`).

## 9. Grounding in dated context (both labs)

**Practice:** the model has no clock; state the current date when recency
matters. Source: [Anthropic][anthropic], [OpenAI's practical guide][openai-guide].

**Evidence:**

> "Today's date is {date.today():%B %d, %Y}; interpret 'recent' and 'latest'
> relative to it." (`pipeline.py:131`)

Generated at run time, so it is always the actual run date, never a hardcoded one.

---

## How to re-verify after edits

Each quote above is exact text: `grep -n "<any quoted fragment>" pipeline.py`
must return a match on or near the cited line. If a grep comes up empty, the
practice has been edited out and this document is stale.

## References

Retrieved Aug 21, 2026.

[anthropic]: https://claude.com/blog/best-practices-for-prompt-engineering "Anthropic — Prompt engineering best practices for 2026"
[openai-guide]: https://openai.com/business/guides-and-resources/a-practical-guide-to-building-with-ai/ "OpenAI — A practical guide to building with GPT-5"
[willison]: https://simonwillison.net/2026/apr/25/gpt-5-5-prompting-guide/ "Simon Willison — GPT-5.5 prompting guide notes"
[decrypt]: https://decrypt.co/373439/openai-new-gpt-5-6-prompt-guide-chatgpt "Decrypt — OpenAI's GPT-5.6 prompting guidelines"
[mindwired]: https://mindwiredai.com/2026/05/07/gpt-5-5-prompting-guide/ "MindwiredAI — GPT-5.5 prompting guide: what works now"
[atlabs]: https://www.atlabs.ai/blog/gpt-5.2-prompting-guide-the-2026-playbook-for-developers-agents "Atlabs — GPT-5.2 prompting playbook for developers & agents"

- [Anthropic — Prompt engineering best practices for 2026][anthropic] (official; points 5, 6, 8, 9)
- [OpenAI — A practical guide to building with GPT-5][openai-guide] (official; points 2, 9)
- [Simon Willison — GPT-5.5 prompting guide notes][willison] (points 1, 3)
- [Decrypt — OpenAI GPT-5.6 guidelines coverage][decrypt] (points 1, 7)
- [MindwiredAI — GPT-5.5 prompting guide][mindwired] (points 2, 3)
- [Atlabs — GPT-5.2 prompting playbook][atlabs] (points 4, 7)
