# Talent Market Scout Agent — project spec for Claude Code

## What this is
A take-home assessment (deadline: Mon 14 Dec 2026, 11:30 PM IST). A human-in-the-loop agent built with
LangGraph + LangChain that turns a hiring request ("Data Analyst, Bangalore") into an evidence-backed
talent market brief: open-job volume, pay, top skills, hiring outlook.

Phases 2–4 are specified in `docs/SPEC.md`; the reasons are in `docs/DECISIONS.md`.

The author must be able to explain every line in a live interview. Prefer simple, readable code over
clever abstractions. Add short docstrings explaining *why*, not just *what*.

## Hard requirements (graded — never drop these)
- LangGraph `StateGraph` with a typed state schema (every field documented).
- Clarifying pause via `interrupt()`, resumed with `Command(resume=...)`.
- Checkpointer (`SqliteSaver`, file named by `SCOUT_DB`, default `.scout/checkpoints.db`) so a paused run
  resumes on the same `thread_id`, also after a restart (`--resume <thread_id>`). Tests of the graph use
  the in-memory default.
- Conditional edges for: (1) clarify vs skip, (2) enough postings vs broaden-and-refetch (max 2 retries).
- Jobs API exposed as a LangChain `@tool`, bound to the model with `bind_tools`; the model chooses queries.
- Brief produced via Pydantic models + `with_structured_output`, never parsed from free text.
- Brief output as JSON **and** Markdown.
- No secrets in repo. `.env` gitignored; `.env.example` committed. Never commit the assessment PDF.

## Core design principle: LLM extracts, Python computes
"Every number traces back to real postings" is 20% of the grade.
- LLM jobs: assess clarity + write questions, draft search plan, choose tool calls, extract per-posting
  skills/seniority (structured), write the summary in prose.
- Python jobs: ALL counts, medians, IQR, % disclosing pay, top employers, recency, skill frequencies,
  confidence tags, hiring outlook label.
- Every insight carries `n_postings` and `evidence_ids` (`Posting` IDs).
- The brief-writer LLM receives the computed metrics and is instructed to use only those numbers.

## Repo layout
```
scout/
  state.py        # TypedDict/Pydantic state + reducers
  schemas.py      # Pydantic: HiringRequest, ClarityAssessment, SearchPlan, PostingExtraction,
                  #           BatchResult, Insight, Recommendations, HiringOutlook, RunNotes, MarketBrief,
                  #           Posting (source-neutral, has `source`)
  llm.py          # model factory: rate limiter + fallback chain
  tools.py        # @tool search_jobs (Adzuna) with retry/backoff, fixture replay, normaliser to Posting
  nodes/          # one file per node or grouped logically
  relevance.py    # pure functions: dedupe, the title rule, location class
  metrics.py      # pure functions: salary normalisation, skill canonicalisation, stats, confidence, outlook
  skills_aliases.py
  graph.py        # build_graph(checkpointer, store) -> compiled graph
  checkpoints.py  # the SQLite checkpointer and Store (SCOUT_DB)
  currency.py     # fixed, dated exchange rates and money formatting
  insights.py     # pure: insight sentences, recommendations and outlook from the metrics
  render.py       # MarketBrief -> Markdown
cli.py            # run in terminal, handles interrupts
app.py            # Streamlit UI (Day 3)
samples/          # two sample runs (json + md + questions asked)
tests/            # pytest for metrics.py at minimum
README.md, WRITEUP.md, .env.example, requirements.txt
```

## Graph
```
START → intake → assess_clarity ─(clear)→ plan_search → fetch_agent ⇄ tools(ToolNode)
                      │(unclear)                              ↓
                   ask_user [interrupt] ──→ assess_clarity   dedupe_filter
                                                              ↓
                              relevant < 30? ─(yes & retries<2)→ broaden_plan → fetch_agent
                                        │(no, or retries used)
                                     fan out with Send → analyse_batch (parallel)
                                        ↓
                                     compute_metrics (pure Python) → write_brief → END

plan_search ─(approve_plan)→ review_plan [interrupt] → apply_plan ─(settled)→ fetch_agent
                                  ↑                          │
                                  └──────(edits invalid)─────┘
```
The plan-approval pause is off by default; `--approve-plan` or the UI checkbox turns it on.

### Rules
- `ask_user` and `review_plan` contain ONLY the `interrupt()` call and state update. No LLM calls in
  them — the node re-runs from the top on resume.
- Plan approval: the recruiter may edit the job titles and the target. `apply_plan` checks the edits in
  Python, asks once more if they cannot be used, then searches the original plan and records it.
- Preferred currency: `--currency` or the UI select is saved in the LangGraph `SqliteStore` under
  `("preferences", user_id)` (`--user`, default `local`; one id per browser session in the UI). Without
  it, the saved one is used. `intake` reads and writes it through `runtime.store`.
- Clarification loop: at most 2 rounds. After that, proceed with explicit assumptions recorded in
  `assumptions` and shown in run notes. Handle vague answers ("anything", "idk") this way.
- Skip the pause entirely if the request is clear.
- `fetch_agent`: LLM bound to `search_jobs`; at most 4 searches per round, or `ceil(target/50) + 1` when
  the target is above 200. Plan gives title variants; the model decides which to call and how many
  pages. Searches run one at a time (the call ledger is not thread-safe).
- Fetch target: 100 relevant postings by default (`--target`, minimum 30), held as `target_n` in
  `SearchPlan`. A round stops when it is reached.
- Dedupe by (`source`, `id`), then by normalised (title, company, city).
- Relevance filter: a Python title rule. The normalised title must contain all words of the role or of
  a title variant.
- "Enough" threshold: 30 relevant postings, the same constant as the High-confidence bar. Broadening is
  fixed: retry 1 adds titles and allows 90 days; retry 2 widens city → state → country.
- If still too few after 2 retries: continue and say so in the brief + lower confidence.
- If zero postings or the API is down: end gracefully with a brief that says no data, not a crash.

## State (fields to document in README)
request, user_id, currency, currency_source, approve_plan, pending_plan, plan_reply, plan_rounds,
plan_review, clarification_qa (list of {question, answer}), clarify_rounds, assumptions,
search_plan, fetch_attempts, raw_postings (operator.add reducer), postings (deduped),
headline_count and total_counts (Adzuna `count`), batch_results (operator.add reducer, for Send
fan-in), metrics, models_used, brief, errors.

## LLM setup (free tiers only)
- Primary: `GEMINI_MODEL=gemini-3.5-flash-lite` via `langchain-google-genai`.
- Fallbacks via `.with_fallbacks([...])`, the same chain for every call:
  `GEMINI_FALLBACK_MODEL=gemini-3.1-flash-lite` → `gemini-3.8-flash` → `gemini-3.6-flash` → OpenRouter
  free model (OpenAI-compatible via `langchain-openai` with base_url).
- Gemini calls use a low thinking level. Do not set `temperature`, `top_p` or `top_k`.
- `InMemoryRateLimiter` from `langchain_core.rate_limiters`, `LLM_RPM` requests/min (default 12).
- Daily quotas: 500 for each flash-lite model, 20 for each flash model (`docs/SPEC.md` section 13). No
  billing key.
- Structured output retries: on validation error retry once, then fall back to next model.
- Dev-only: `set_llm_cache(SQLiteCache(".cache.db"))` behind an env flag `SCOUT_CACHE=1` (LLM responses
  only; job responses use fixtures).
- Skill extraction last resort: keyword matching against `skills_aliases.py`, tagged Low confidence.
- Keep total LLM calls per run around 8–10; the 250-posting demo takes about 13. Always fan out with
  Send, in batches of 75.
- A model failure degrades the run with a Python fallback; stop only when there is no usable role.

## Jobs data
- Adzuna is the only source for now, capped at 25 live calls in total (not per run). Samples used
  13 of the 23 that remained after Phase 1; 10 are kept for the interview (`docs/SPEC.md` section 12).
- Every live response is saved to `tests/fixtures/` (committed). Replay is the default; live calls
  happen only with `SCOUT_LIVE=1`.
- Record mode: with `SCOUT_LIVE=1`, every query the model makes is saved under its exact parameters,
  so one recorded run is fully replayable afterwards.
- Replay misses: no fuzzy matching. The tool returns a clear "no saved response" message that lists the
  saved searches, and the miss is recorded in run notes.
- Fixtures must never contain `app_id` or `app_key`, including inside URLs in the response. Strip them
  before writing.
- The CLI must run end to end on fixtures with no Adzuna keys. `GOOGLE_API_KEY` is still required:
  LLM responses are not replayed. `SCOUT_CACHE` is a dev-only LLM cache and is never committed.
- README says: "Gemini key required; Adzuna optional (replays recorded responses)."
- Fixture replay sits inside the `@tool`, so the model still chooses the queries.
- Keep room for JSearch: a later source is a second `@tool` with its own normaliser into a shared
  `Posting` schema with a `source` field. Nothing downstream reads source-specific fields.

## Adzuna
- Endpoint: `https://api.adzuna.com/v1/api/jobs/{country}/search/{page}` with `app_id`, `app_key`,
  `title_only`, `where` (or `location0`/`location1` for a widened state), `results_per_page=50`,
  `max_days_old`, optionally `what_exclude` and `category` (never on the first search). Country codes:
  `in`, `us`, `gb`, ...
- VERIFY field names with one real call before building on them (expected: id, title,
  company.display_name, location.display_name, location.area, description (truncated snippet),
  created, salary_min, salary_max, salary_is_predicted, contract_time, redirect_url, category.label,
  and top-level count).
- `salary_is_predicted == "1"` means Adzuna estimated the salary → do NOT count as disclosed pay.
- Retry with exponential backoff on 429/5xx/timeouts (tenacity). Return a clear error string to the
  model on final failure instead of raising.

## Metrics rules (metrics.py, unit-tested)
Full rules are in `docs/SPEC.md` section 6.
- Salary: salary fields only, never predicted. INR period comes from a cue next to pay wording, else
  bands: < 10,000 unusable; 10,000–99,999 monthly; 1,00,000–1,99,999 excluded; ≥ 2,00,000 annual.
  USD/GBP < 200 is hourly. Remove 1.5×IQR outliers only with ≥ 8 figures. A band needs ≥ 5.
- Skills: canonicalise via alias map, keep only if the posting's text says it, count once per posting.
  Share over all relevant postings.
- Demand: headline is the main title's `count` in the original area; other counts are labelled and never
  summed. Top 5 employers with counts.
- Recency: share posted in the last 7 days; 30-day share only when the 90-day window was used.
- Area: pay, skills and employers use the city when it has ≥ 5, else a labelled wider area.
- Confidence (document in README): High if n ≥ 30, Medium 10–29, Low < 10. Salary uses usable
  salaries, skills use postings naming a skill. Drop one level each for retries exhausted, wider area
  and any skill insight.
- Hiring outlook (deterministic points score, a demand-side heuristic since the API can't see supply):
  headline count, 7-day share, top-5 employer share, senior share. Always one of the three labels.
  Python writes the reason too.

## Brief schema (MarketBrief)
summary (2–3 sentences), insights: list[Insight{text, dimension, area, confidence, n_postings,
evidence_ids}], recommendations {job_title, salary_band, top_skills}, hiring_outlook {label:
Favourable|Competitive|Hard to fill, reason, confidence}, run_notes (full list in `docs/SPEC.md`
section 7, including `model_used` for every model call). Python writes the insight sentences and recommendations;
Python also writes the outlook reason; the LLM writes the summary, and Python checks its numbers.
With a preferred currency, pay is converted at fixed rates with their date shown: the summary uses
it, `pay_conversion` holds the figures, insights and recommendations in `brief.json` stay as
advertised, and run notes say whether the currency came from the request or from memory.

## Phases (work in this order; each ends with a working run)
1. Skeleton: state, schemas, graph wiring, clarify interrupt + MemorySaver (since replaced
   by SqliteSaver), Adzuna tool with one real
   fetch, CLI that handles the interrupt. Dumb brief is fine.
2. Analysis: metrics.py + tests, Send batches, structured brief, confidence, broaden/retry loop,
   Markdown render.
3. Robustness: fallback chain, rate limiter, API-failure path, edge cases
   (200+ postings, niche role like "Rust developer, Kochi", vague request "Manager, India").
4. Streamlit UI handling the interrupt (thread_id in session_state), samples/, README, WRITEUP.md.
5. Deploy to Streamlit Cloud on Monday (replay-only, key in Streamlit secrets).

Built after Phase 4: the plan-approval pause, the SQLite checkpointer and the currency Store
(`docs/SPEC.md` section 15).

## Submission form checklist (each item is a checkbox reviewers see)
Minimum bar (all must be true and demonstrable):
- [ ] StateGraph with typed state schema
- [x] interrupt() + Command(resume=...) with checkpointer
- [ ] Conditional edges: clarify vs skip; enough postings vs retry (max 2)
- [ ] Jobs API as @tool bound to the model
- [ ] Pydantic brief, JSON + Markdown
- [ ] samples/clear_<role>_<city>/ and samples/ambiguous_<role>_<place>/, each with brief.json, brief.md,
      questions.md (questions asked + answers given; "none" for the clear run)
Good-to-have (aim for the first four):
- [ ] Web UI that handles the pause (Streamlit)
- [ ] Parallel batch analysis via Send (must actually trigger on >200 postings — show it in a sample or README)
- [ ] Retries / fallback model for malformed LLM output
- [ ] Live deployed app (Streamlit Community Cloud; keys in Streamlit secrets, never in repo)
- [x] Plan-approval second pause
- [x] LangGraph Store for currency preference across runs
Other form fields: write-up = WRITEUP.md in repo (one page: Architecture, Human-in-the-loop, Failure modes,
What's next). README must include Python version, setup, rate-limit notes and trade-offs.
Before submitting: `git log -p | grep -nE "AIza[0-9A-Za-z_-]{20,}|sk-or-[0-9A-Za-z-]{20,}|_KEY[=][^[:space:]#]+"`
returns nothing; no PDF in history. (`[=]` is a plain `=`, written so that this line does not match itself.)

## Living docs Claude Code must maintain
- `docs/DECISIONS.md` (public): after any non-trivial choice, append an entry:
  `## <decision>` / Context / Options considered / Chosen + why / Trade-off accepted.
- `notes/DEV_LOG.md` (private): after each phase, append what was built, what broke, how it was fixed,
  and any limitation discovered. This feeds the "Failure modes" section of WRITEUP.md.
- `notes/` is gitignored (personal interview prep lives there too). Never commit it.
- README embeds the graph diagram generated from code: `graph.get_graph().draw_mermaid()`.

## Conventions
- Python 3.11+, type hints everywhere, `ruff` formatting.
- Small, meaningful commits per step (graders read commit history).
- Log each node's entry/exit at INFO level so the CLI run is easy to narrate in the demo.
- Commits follow Conventional Commits: type(scope): imperative summary, referencing the issue number, e.g. feat(graph): add clarify interrupt (#3).

## Agent skills

### Issue tracker

Issues and specs live in GitHub Issues (`gh` CLI). See `docs/agents/issue-tracker.md`.

### Triage labels

The five default labels, plus `priority:must` for minimum-bar tickets. See `docs/agents/triage-labels.md`.

### Domain docs

Single-context: `GLOSSARY.md` at the root, decisions in `docs/DECISIONS.md`. See `docs/agents/domain.md`.
