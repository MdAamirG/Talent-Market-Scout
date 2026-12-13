# Spec: Phases 2 to 4

Deadline: Monday 14 December 2026, 11:30 PM IST.

This spec turns the decisions in [DECISIONS.md](DECISIONS.md) into build instructions. Terms are
defined in [GLOSSARY.md](../GLOSSARY.md). [CLAUDE.md](../CLAUDE.md) holds the graded requirements.
Section 13 lists the risks, section 14 lists what this spec adds beyond the decisions, and section 15
describes what was built after Phase 4.

## 1. Starting point

Phase 1 is built: `search_jobs` with record and replay, the clarify interrupt with `MemorySaver`
(since replaced by SQLite, section 15),
the fetch agent, a counts-only brief and the CLI.

Phase 2 must change these first:

| Where | Problem | Fix |
|---|---|---|
| `nodes/fetch.py` | The opening prompt, round counter and search cap apply to the whole run, so a second round would get no searches | Reset the messages at each round and count searches per round |
| `nodes/fetch.py` | `ToolNode` runs tool calls in parallel threads, and the call ledger is read then rewritten without a lock | Run searches one at a time |
| `nodes/fetch.py` | `total_available` is the largest count of any search | Replace with the headline count (section 3.3) |
| `tools.py` | Searches use `what` | Use `title_only`. The two saved Bangalore responses stop matching: delete them when re-recording. The ledger keeps their calls |

## 2. Graph

```
START → intake → assess_clarity ──clear──────────────→ plan_search → fetch_agent ⇄ tools
                    │  ▲                                                ▲           │
                    ▼  │                                                │           ▼
                   ask_user                                        broaden_plan   dedupe_filter
                                                                        ▲           │
                                          relevant < 30 and round < 3 ──┘───────────┤
                                                              otherwise: Send per 75 postings
                                                                                    ▼
                                             analyse_batch (parallel) → compute_metrics → write_brief → END

plan_search ─(approve_plan)→ review_plan → apply_plan ─(settled)→ fetch_agent
                                  ▲              │
                                  └(edits invalid)┘
```

The second line is the plan-approval pause (section 15.2), off by default.

| Node | Uses the model | Job |
|---|---|---|
| `intake` | no | Start counters, record the run settings, read or save the preferred currency |
| `assess_clarity` | yes | Parse the request and write up to 2 questions |
| `ask_user` | no | `interrupt()` and the state update only |
| `plan_search` | yes | Title variants, place, country |
| `review_plan` | no | `interrupt()` with the plan, only if approval was asked for |
| `apply_plan` | no | Check the edited titles and target |
| `fetch_agent` | yes | Choose the next search |
| `tools` | no | Run searches one at a time, apply limits, tag and count postings |
| `dedupe_filter` | no | Deduplicate, then apply the title rule |
| `broaden_plan` | yes, for names only | New titles or the wider area name |
| `analyse_batch` | yes | Skills and seniority for up to 75 postings |
| `compute_metrics` | no | Every number |
| `write_brief` | yes, prose only | Assemble the brief |

With no relevant postings, route straight to `compute_metrics`: an empty `Send` list would end the run.

## 3. Fetching

### 3.1 The tool

`search_jobs(title, where, country, page, max_days_old, what_exclude, category, location0, location1)`

- Sends `title_only`, `results_per_page=50` and `max_days_old`.
- A city search also sends `distance=30` (km), set by Python. Adzuna's default is 5.
- `location0` and `location1` are used for a state, whether asked for or widened to
  (`location0=India`, `location1=Kerala`), and replace `where` and `distance`. The plan says whether
  the place is a city (`where_is_city`).
- Titles never carry a level word. Python removes senior, sr, junior, jr, a leading "lead",
  mid-level and entry-level from the role, the variants and the model's search calls. The level asked
  for is kept in the request and appears only beside the pay line's level mix.
- `what_exclude` and `category` are optional. Python removes both from the first search of a run.
- `category` comes from a hardcoded list: `it-jobs` (docs page) and the tags in recorded responses.
- Empty optional parameters are left out of the fixture key.

### 3.2 Targets, limits and order

- `target_n` is set in Python from `--target` (default 100, minimum 30) and held in `SearchPlan`.
- A round makes at most 4 searches, or `ceil(target_n / 50) + 1` when `target_n` is above 200.
- `--max-searches` lowers the per-round cap. `--max-calls` caps live HTTP requests for the whole run,
  retries included. Both exist for the recordings.
- Order: page 1 of the main title, then its deeper pages while it has more results, then other
  variants. A tool reply says when there is a next page.
- After each search the `tools` node appends "Relevant so far: N of target T" to the tool message.
- Once the target is reached, remaining calls in that turn are skipped and the round ends.
- Each posting is tagged with `fetch_round` and `search_area`.

### 3.3 Total counts

The **headline count** is Adzuna's `count` for page 1 of the main title, in the original area, with a
30-day window and no `what_exclude` or `category`. Counts for variants and widened areas are listed
separately with labels and are never added together. If any variant count is at least twice the
headline, the brief says demand may be understated under the main title.

### 3.4 Broadening (at most two retries)

1. Same place, extra title variants, `max_days_old` 30 → 90.
2. Wider place: city → state, or state → country. A country-wide search only adds titles.

The first search of a retry is for the broadest title not yet tried (fewest words); Python sets it.
A title whose unfiltered total was 0 is never searched in a later round. With no untried title, a
title that found something is searched again with the wider settings; if none did, the round makes no
call and the run notes say so.

Python picks the lever. The model supplies the new titles and the area name. Earlier postings are
kept. `broaden_plan` clears the fetch messages. On every search the `tools` node sets the place and
age window from the plan, so the model chooses only titles, pages and filters.

### 3.5 Replay

In replay mode the fetch agent's prompt lists the saved searches, to be used only when they match the
role and place. A miss returns the saved list and is recorded. There is no fuzzy matching.

Because Python sets the place on every search, `plan_search` settles its text once: a country name
becomes country-wide, and in replay mode a saved spelling of the same city (city alias map) wins.

`--answers-from <brief.json>` gives a run the questions, answers, assumptions and request reading of
an earlier one. `assess_clarity` then calls no model and does not pause.

## 4. Dedupe, relevance and location

- Dedupe by (`source`, `id`), then (title, company, city). The first occurrence wins.
- **Relevant:** the normalised title contains all words of the role or of one variant. Normalise by
  lowercasing, removing punctuation, treating analyst, analysis and analytics as one stem, and
  dropping senior, sr, junior, jr and lead.
- Targets and thresholds count relevant postings after dedupe.
- Run notes give the excluded count and 3 to 5 excluded titles.
- **Location class**, from `location.area` and `display_name` with a city alias map (Bangalore/
  Bengaluru, Kochi/Cochin, Gurgaon/Gurugram): `city`, `elsewhere`, or `unclear` when only a state or
  country is given. `unclear` counts as outside the city and is reported separately. For a state or
  country request, match that level instead.
- A posting returned by a search for the place asked for is **in the requested place**, whatever its
  location says (a 30 km radius reaches neighbouring towns). The location class decides only for
  postings from a search widened to a state or country.

## 5. Per-posting analysis

`analyse_batch` receives up to 75 relevant postings and returns, per posting ID, the hard skills and
tools its text names and a seniority of `junior`, `mid`, `senior` or `unstated`. IDs that were not in
the batch are dropped; missing ones are counted. If the batch fails on every model, keyword matching
against `skills_aliases.py` is used and recorded.

**Skill checking, in Python:**

- Map aliases to one name (PowerBI → Power BI, MS Excel → Excel, Postgres → PostgreSQL).
- Keep a skill only if it or an alias appears in that posting's title or snippet as a whole word,
  ignoring case.
- One and two letter skills need the exact case and a separator, and are rejected when joined by
  `&`, `-`, an apostrophe, `+` or `#`.
- Count each skill once per posting. Soft skills are left out. Count the rejections.

## 6. Metrics (`metrics.py`, pure functions)

### 6.1 Salary

1. Use only the salary fields, and never predicted values.
2. INR: find a period cue in the title or snippet. A cue counts only in a sentence with a pay word or
   currency sign (salary, CTC, stipend, pay, compensation, ₹, Rs, INR); "LPA" counts alone.
   - Annual: LPA, per annum, p.a., a year, per year, annually, yearly.
   - Monthly: per month, /month, p.m., a month, monthly.
   - "lakh" sets the unit, not the period.
   - Two different periods: exclude.
3. INR without a cue: under 10,000 unusable; 10,000 to 99,999 monthly (×12); 1,00,000 to 1,99,999
   ambiguous, excluded; 2,00,000 and above annual. `salary_min` and `salary_max` in different bands:
   exclude.
4. US and GB: under 200 is hourly (×2080), otherwise annual.
5. Figure = midpoint of min and max, or the single value.
6. With 8 or more figures, remove those outside 1.5×IQR and count them.
7. With 5 or more: median, P25, P75. With 1 to 4: list each figure with its ID, and the recommendation
   reads "not enough disclosed pay to recommend a band". With 0: "no posting disclosed pay".
8. Record the rule used per salary, the unreadable count, the disclosure share and the level mix.
   Say pay is thin when fewer than 10 disclose it.

### 6.2 Area rule

Pay, skills and employers use the postings in the requested place when there are at least 5 of them
(pay: 5 disclosed salaries; skills: 5 postings naming a skill), or when no wider search returned any
other. Otherwise list the local figures and compute over every posting, labelled with the area of the
wider search that returned the rest. A figure is never labelled with an area that was not searched.

### 6.3 Other figures

- **Skills:** share of all relevant postings in the area, worded "named in at least N of M". Top 5
  with at least 2 mentions. Note that snippets are truncated.
- **Employers:** ignore case and spacing and strip Pvt Ltd, Private Limited, Ltd, Inc, LLP and
  Technologies. No alias map. Top 5 with counts.
- **Recency:** share posted in the last 7 days, measured from the capture date. Add the 30-day share
  only when the 90-day window was used, and say that it was.

### 6.4 Confidence

High n ≥ 30, Medium 10 to 29, Low under 10. One constant, 30, is both the High bar and the enough
threshold. Pay counts usable salaries, skills count postings naming a skill, the rest count relevant
postings.

Drop one level for each: still under 30 after round three; wider-area figures; any skill insight.
Downgrades add up and stop at Low. Keyword-fallback skills are always Low.

### 6.5 Hiring outlook

| Signal | Points |
|---|---|
| Headline count | under 100: 0; 100 to 499: 1; 500 or more: 2 |
| Posted in the last 7 days | 40% or more: 1 |
| Top 5 employers' share | under 25%: 1 |
| Senior share of titles stating a level (read in Python), only if at least half do | 40% or more: 1 |

0 to 1 **Favourable**, 2 to 3 **Competitive**, 4 to 5 **Hard to fill**. Always one of the three.
Python writes the reason: the total, then each signal with its value and points, or "not scored"
and why. The model has no part in it.
Under 10 relevant postings: tag Low, and the reason says the data is thin. With none: "Competitive",
Low, "no postings retrieved; outlook not assessable".

## 7. Brief

| Model | Fields |
|---|---|
| `Insight` | `dimension` (demand, pay, skills, employers, recency), `text`, `area`, `confidence`, `n_postings`, `evidence_ids` |
| `Recommendations` | `job_title`, `salary_band` (area, P25, P75, or the "not enough" note with individual figures), `top_skills` |
| `HiringOutlook` | `label`, `reason`, `confidence` |
| `MarketBrief` | `summary`, `insights`, `recommendations`, `hiring_outlook`, `run_notes`, `pay_conversion` (section 15.3) |

`n_postings` equals the number of `evidence_ids`.

- Python writes each insight sentence from a template and picks the recommendations.
- The model writes only `summary` (2 to 3 sentences), through `with_structured_output`. Python
  checks every number in it against preformatted metric strings, and rejects one naming another
  outlook label. On a mismatch, retry once, then use a template sentence. No postings: no model call.
- `render.py` produces Markdown with a confidence tag per insight and the first 5 evidence links, URL
  query strings removed. The JSON keeps every ID.

**Run notes:** questions asked, answers given, assumptions, target, postings analysed, excluded count
and examples, labelled total counts, rounds and widenings (with date window), searches, replay misses,
location-unclear count, pay rules and unreadable count, outliers removed, thin-pay note, postings
naming a skill, rejected skills, `model_used` for every model call (with its node), fallbacks, errors,
the plan review (`plan_review`) and the currency with its source (`currency`).

**State added:** run settings, `headline_count`, `total_counts`, `batch_results` (append reducer),
`metrics`, `models_used` (append reducer, one entry per model call), and the section 15 fields:
`user_id`, `currency`, `currency_source`, `approve_plan`, `pending_plan`, `plan_reply`,
`plan_rounds`, `plan_review`.

## 8. Phase 3: robustness

| Failure | Behaviour |
|---|---|
| Clarity check fails on every model | Python splits at the first comma into role and location; a lookup sets `in`, `us` or `gb`, default `in`; all recorded as assumptions |
| Planning fails | Template plan: the role as the only title, the location as given, 30 days |
| Fetch agent's model fails | Python runs page 1 of the template plan and records that the model did not choose it |
| Broadening names fail | Retry 1 only extends to 90 days; retry 2 uses the parent area from postings, else the country |
| Extraction fails | Keyword matching, tagged Low |
| Summary fails | Template sentence |
| Jobs API down or budget spent | "No data" brief, not a crash |
| No usable role | Stop with a clear message |

- **Model chain,** the same for every call: `gemini-3.5-flash-lite` (`GEMINI_MODEL`) →
  `gemini-3.1-flash-lite` (`GEMINI_FALLBACK_MODEL`) → `gemini-3.8-flash` → `gemini-3.6-flash` →
  OpenRouter (when `OPENROUTER_API_KEY` is set). Low thinking level on every Gemini model.
- `LLM_RPM` sets the rate limit (default 12), one limiter for all Gemini models. It spaces parallel
  batch calls.
- **Model used:** a callback records `response_metadata["model_name"]` for every call, with the node
  that made it. Checked: it works with structured output.
- Edge cases to run: the 250-posting demo, "Rust developer, Kochi", "Manager, India".

## 9. Phase 4: interface and deliverables

**Streamlit (`app.py`):**

- Graph, with `SqliteSaver` and `SqliteStore`, in `st.cache_resource`; `thread_id` in `st.session_state`,
  new per request; `user_id` there too, one per browser session.
- A checkbox to approve the search plan, with a form to edit it at the pause, and a currency select.
- Questions in an `st.form`, resumed with `Command(resume=...)`; progress from `graph.stream`.
- Shows the request box, target, progress, brief, run notes, JSON and Markdown downloads and the
  recorded examples.
- No live switch. Locally, live mode comes only from `SCOUT_LIVE=1` in `.env`. Deployed is replay-only
  with `GOOGLE_API_KEY` in Streamlit secrets.

**Deliverables:** `samples/clear_data-analyst_bangalore/`, `samples/ambiguous_engineer_texas/`,
`samples/send_demo_software-engineer_austin/` and `samples/edge_niche_rust_kochi/`, each with `brief.json`, `brief.md` and `questions.md` (which also gives the command used); README
(Python version, setup, rate limits, trade-offs, state fields, graph diagram, how Send is shown);
one-page WRITEUP.md; deployment on Monday.

## 10. Tests (no network, no real model)

- Salary cues: "Shift: 2 pm to 11 pm" has no cue; "5 lakh records per month" has no cue; "₹1.5 lakh
  per month" is monthly; "6–8 LPA" is annual; two conflicting periods are excluded.
- Bands, band mismatch, ₹1,80,000, predicted values, outliers at 7 and 8 figures, 0 to 5 salaries.
- Skills: "R" and "Go" only standalone; "excellent communication" is not Excel; "Clinical/R&D" is
  not R.
- Title rule, location classes, area rule, confidence stacking, every outlook band and the zero case.
- Graph: enough-or-broaden edge and both retries, Send with more than 200 fake postings, zero
  postings, interrupt and resume, sequential searches and `--max-calls`.
- Prose number check, Markdown render.
- Plan approval: edit, reject and resume. Resume from SQLite after the process is gone. A currency set
  in one run is used by a new graph on the same database.

## 11. Build order

| Step | Done when |
|---|---|
| 2a. `metrics.py` and its tests | All section 10 metric tests pass |
| 2b. Jobs layer changes | Section 1 fixes in place; limits tested |
| 2c. Broaden loop, Send, brief, Markdown | A run on fake data produces a full JSON and Markdown brief |
| 3. Model chain, `LLM_RPM`, per-call model record, fallbacks | Each row of section 8 has a test |
| Recordings (section 12) | Three fixture sets saved, ledger shown after each |
| 4. Streamlit, samples, README, WRITEUP, deploy | Submission checklist ticked |

## 12. Recording plan

23 Adzuna calls remained after Phase 1. The samples used 13, leaving 10 for the interview. Record with
`SCOUT_CACHE=0`. Show the ledger after each recording and stop if a run goes over its share.

| Recording | Command settings | Calls |
|---|---|---|
| Clear: "Data Analyst, Bangalore" | `--target 100` | 2 |
| Edge: "Developer, Kochi" → "Rust" (recorded 13 Dec) | `--max-searches 1 --max-calls 4` | 3 (1, 1, 1) |
| Ambiguous: "Engineer, Texas" | `--max-searches 2 --max-calls 3` | up to 3 |
| Send demo: "Software Engineer, Austin" (reuses the saved pages 1 and 2; recorded 13 Dec) | `--target 250 --max-searches 6 --max-calls 4` | 4 (pages 3 to 6) |

- 15 of 25 calls are used after these recordings, leaving 10 for the interview.
- `location0`/`location1` is not yet confirmed: the Kochi run's state search matched nothing.
- On the first recording, measure and log the `title_only` relevance rate.

## 13. Risks and open items

**Gemini quota (settled 12 December).** Free limits on this key:

| Model | Requests a minute | Requests a day |
|---|---|---|
| `gemini-3.5-flash-lite` | 15 | 500 |
| `gemini-3.1-flash-lite` | 15 | 500 |
| `gemini-3.8-flash` | 5 | 20 |
| `gemini-3.6-flash` | 5 | 20 |

A run takes about 7 to 13 model calls, so the primary's 500 a day covers recordings and rehearsals.
No billing key. Development uses the scripted model in tests and `SCOUT_CACHE=1` for manual reruns.

**Also untested:** `title_only` result counts and relevance; `location0`/`location1`; whether the demo
keeps more than 200 postings after filtering (it needs at least 80% of 250).

**Replay** depends on the model choosing saved searches; the LLM is not replayed.

## 14. Added by this spec

These fill gaps in the decisions. Approved by the owner on 12 December.

- Recency and the outlook's 7-day, employer and senior signals follow the area rule of section 6.2.
- `n_postings` equals the number of evidence IDs, which is the sample that sets confidence.
- With 10 or more postings, outlook confidence follows section 6.4.
- If the headline count is unavailable, it scores 0, the outlook is Low and the reason says so.
- Percentiles use `statistics.quantiles(method="inclusive")`.
- A salary field under 100 with an LPA or lakh cue is read as lakhs.
- Two sentences giving different pay periods also exclude the salary.
- `C` is not matched inside `C++` or `C#`.
- GB follows the US salary rule.
- `--max-searches` and `--max-calls` are new CLI flags.
- Markdown removes query strings from evidence links.

## 15. Built after Phase 4

### 15.1 Saved runs
- The CLI and the web app use `SqliteSaver` on the file named by `SCOUT_DB` (default
  `.scout/checkpoints.db`; a temporary folder if the default cannot be written).
- `python cli.py --resume <thread_id>` continues a paused or interrupted run. The request and settings
  come from the saved state.
- The web app keeps the `thread_id` only in the browser session, so after a restart only the CLI can
  resume. `build_graph()` with no checkpointer still uses `MemorySaver`, for tests.

### 15.2 Plan approval
- Off by default: `--approve-plan`, or a checkbox in the web app.
- `review_plan` pauses with the titles, area, date window and target. Titles and target can be edited.
- `apply_plan` strips level words and needs at least one title and a target of at least 30. Unusable
  edits are asked for once more; then the original plan is searched and recorded as an assumption.
- A removed title is refused if the model searches it and is not added again by broadening. The role
  asked for always counts.

### 15.3 Preferred currency
- `--currency` (INR, USD, GBP, EUR) or the web select; `--user` (default `local`) says whose it is.
- A `SqliteStore` in the same database keeps it under `("preferences", user_id)`. `intake` reads and
  writes it through `runtime.store`. With none given, the saved one is used.
- Fixed rates in `scout/currency.py`, dated 11 December 2026; the brief states the date.
- The summary, `brief.md` and the web cards show converted pay. `brief.json` keeps the advertised
  figures in insights and recommendations, and the converted ones in `pay_conversion`.
- Run notes say whether the currency came from the request or from memory.
