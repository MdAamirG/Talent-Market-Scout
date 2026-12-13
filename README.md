# Talent Market Scout Agent

A human-in-the-loop LangGraph agent that turns a hiring request (e.g. "Data Analyst, Bangalore") into an
evidence-backed talent market brief: demand, pay, top skills and hiring outlook, built from real job postings.

Live demo (replay mode): https://talent-market-scout-build.streamlit.app

## Setup
Python 3.12 (3.11+ works; use `python3 -m venv .venv` if `python3.12` isn't on your PATH). Gemini key
required; Adzuna optional (replays recorded responses).

```bash
git clone https://github.com/MdAamirG/Talent-Market-Scout.git && cd Talent-Market-Scout
python3.12 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env   # add GOOGLE_API_KEY
```

## Tests
Tests use a scripted model and saved job responses, so they need no keys: `pytest`.

## Run
```bash
python cli.py "Data Analyst, Bangalore" --max-searches 2
```
By default job data is replayed from `tests/fixtures/`, so no Adzuna keys are needed. Only saved searches
can be answered; anything else is reported as a miss. `SCOUT_LIVE=1` makes real Adzuna calls and records
them (25 in total, counted in `tests/fixtures/call_ledger.json`).

The brief is saved as `brief.json`, `brief.md` and `questions.md` under `out/<request>/`. Options:
`--target` (relevant postings to aim for, default 100), `--currency` and `--user` (see below), `--max-searches` (per round), `--max-calls`
(live Adzuna requests in this run), `--approve-plan`, `--out` and `--answers-from <brief.json>` (reuse the questions and
answers of an earlier run instead of asking again, when regenerating its brief from saved responses).

The example replays the two searches recorded for
[samples/clear_data-analyst_bangalore/](samples/clear_data-analyst_bangalore/); `--max-searches 2` keeps
the model to that many. The model still chooses them, so a run can ask for one that was not saved.

The web interface pauses for the same questions, shown as a form:

```bash
streamlit run app.py
```

### Approving the search plan
Off by default. With `--approve-plan`, or the "Approve the search plan first" checkbox in the web
app, the run pauses a second time after planning, before anything is searched:

```bash
python cli.py "Engineer, Texas" --max-searches 2 --approve-plan
```

It shows the title variants, area, radius, date window and target. You can approve them as they are,
remove or add titles, or change the target; area, radius and date window are shown only.

- Python checks the edits: level words such as "Senior" are stripped, at least one title must remain
  and the target must be at least 30. Unusable edits are asked about once more; after that the
  original plan is searched and the brief records an assumption.
- A removed title is not searched again, even when the agent broadens. The role asked for always
  counts, so removing it does not exclude its postings.
- The approved plan and the edits are written to the run notes.
- Saved data only answers recorded searches, so in replay mode an added title may have no results.

### Preferred currency
`--currency` (INR, USD, GBP or EUR) shows pay in that currency and remembers the choice for `--user`
(default `local`). A later run without it uses the saved one. The web app has the same choice as a
select, where "Saved preference" is the default.

```bash
python cli.py "Data Analyst, Bangalore" --max-searches 2 --currency USD --user ana
python cli.py "Data Analyst, Bangalore" --max-searches 2 --user ana
```

The memory is a LangGraph `SqliteStore` in the same file as the saved runs, under the namespace
`("preferences", user_id)`. `intake` reads and writes it through `runtime.store`.

- Rates are a fixed table in [scout/currency.py](scout/currency.py): European Central Bank reference
  rates of 11 December 2026. A note with their date appears beside converted figures in the cards and
  recommendations; the summary paragraph may show converted pay without it.
- The summary, `brief.md` and the web cards use your currency. In `brief.json` the insights and
  recommendations keep the advertised figures, and `pay_conversion` holds the converted ones.
- Run notes say whether the currency came from the request or from memory.
- A saved currency applies to every later run for that user, including one that regenerates samples.
  There is no "as advertised" choice: pick the market's own currency to see its figures.
- The web app gives each browser session its own id, so visitors do not share a choice. A reload
  starts a new session, which has nothing saved.

### Resuming a run
Runs are saved by a LangGraph SQLite checkpointer in `.scout/checkpoints.db` (set `SCOUT_DB` to use
another file). The terminal prints a run's id when it starts and at each pause. If the program is
closed or killed, a new one carries on from the last checkpoint:

```bash
python cli.py --resume <thread_id>
```

The request, answers and settings come from the saved run; `--out` and `--max-calls` apply to the new
command, so give them again. A finished run is only written out again.

The web app keeps the run's id in the browser session, so a restarted server or a reloaded page
cannot reopen a paused run there. The saved file still holds it, but the page does not show the id.

## Deploy
Live demo (replay mode): https://talent-market-scout-build.streamlit.app

The deployed app runs in replay mode: only the Gemini key is set in Streamlit secrets, no Adzuna keys.
It needs no database setting: it writes `.scout/checkpoints.db` in the app's folder, or a temporary
folder if that cannot be written. Streamlit Cloud erases the file when the app restarts or redeploys.

## Samples
Each folder holds `brief.json`, `brief.md` and `questions.md` (the questions asked and the answers).

- [Clear](samples/clear_data-analyst_bangalore/), "Data Analyst, Bangalore": no pause, straight to a brief with a salary band.
- [Ambiguous](samples/ambiguous_engineer_texas/), "Engineer, Texas": pauses to ask which kind of engineer and which city (regenerated from saved responses with `--answers-from`).
- [Send demo](samples/send_demo_software-engineer_austin/), "Software Engineer, Austin" with `--target 250`: 233 relevant postings analysed in 4 parallel `Send` batches.
- [Edge niche](samples/edge_niche_rust_kochi/), "Developer, Kochi" (Rust): both retries, widening to Kerala and a "no data" brief (recorded before two search fixes, so it shows those bugs and does not replay).

## Graph
Generated from the compiled graph; after changing the graph, run
`python scripts/update_graph_diagram.py`. Solid arrows always run; dotted arrows are conditional.

<!-- graph:start -->
```mermaid
%%{init: {'theme': 'neutral'}}%%
graph TD;
	__start__([<p>__start__</p>])
	intake(intake)
	assess_clarity(assess_clarity)
	ask_user(ask_user)
	plan_search(plan_search)
	review_plan(review_plan)
	apply_plan(apply_plan)
	fetch_agent(fetch_agent)
	tools(tools)
	dedupe_filter(dedupe_filter)
	broaden_plan(broaden_plan)
	analyse_batch(analyse_batch)
	compute_metrics(compute_metrics)
	write_brief(write_brief)
	__end__([<p>__end__</p>])
	__start__ --> intake;
	analyse_batch --> compute_metrics;
	apply_plan -. &nbsp;plan settled&nbsp; .-> fetch_agent;
	apply_plan -. &nbsp;edits invalid&nbsp; .-> review_plan;
	ask_user --> assess_clarity;
	assess_clarity -. &nbsp;no role&nbsp; .-> __end__;
	assess_clarity -. &nbsp;unclear&nbsp; .-> ask_user;
	assess_clarity -. &nbsp;clear&nbsp; .-> plan_search;
	broaden_plan --> fetch_agent;
	compute_metrics --> write_brief;
	dedupe_filter -. &nbsp;enough or retries used&nbsp; .-> analyse_batch;
	dedupe_filter -. &nbsp;too few&nbsp; .-> broaden_plan;
	dedupe_filter -. &nbsp;no postings&nbsp; .-> compute_metrics;
	fetch_agent -.-> dedupe_filter;
	fetch_agent -.-> tools;
	intake --> assess_clarity;
	plan_search -. &nbsp;no approval&nbsp; .-> fetch_agent;
	plan_search -. &nbsp;approve first&nbsp; .-> review_plan;
	review_plan --> apply_plan;
	tools -.-> dedupe_filter;
	tools -.-> fetch_agent;
	write_brief --> __end__;
```
<!-- graph:end -->

## State schema
`ScoutState` in [scout/state.py](scout/state.py). Values are plain dicts and lists, so the
checkpointer can save them. **Append** fields have a reducer, so each write adds to the list; all
others are overwritten. "Input" means the CLI or web app sets it when the run starts.

| Field | Written by | Update | Why it exists |
|---|---|---|---|
| `request` | input | overwrite | The hiring request as typed |
| `recorded_clarification` | input (`--answers-from`) | overwrite | An earlier run's questions and answers, so a regenerated brief does not ask again |
| `target_n` | input, `intake`, `apply_plan` | overwrite | Relevant postings to aim for, at least 30 |
| `max_searches` | input | overwrite | Lowers the searches allowed per round |
| `approve_plan` | input | overwrite | Turns on the plan pause |
| `user_id` | input | overwrite | Whose saved preferences to read and write |
| `currency` | input, `intake` | overwrite | Currency to show pay in: asked for, or recalled from the Store |
| `currency_source` | `intake` | overwrite | "request" or "memory", for the run notes |
| `hiring_request` | `assess_clarity` | overwrite | Role, place, country and level as understood |
| `pending_questions` | `assess_clarity` | overwrite | What `ask_user` will show; empty once clear |
| `clarification_qa` | `intake`, `ask_user`, `assess_clarity`* | overwrite | Questions and answers from all rounds |
| `clarify_rounds` | `intake`, `ask_user`, `assess_clarity`* | overwrite | Enforces the limit of 2 pauses |
| `assumptions` | `intake`, `assess_clarity`, `apply_plan` | overwrite | What was filled in without being told |
| `stop_reason` | `intake`, `assess_clarity` | overwrite | Ends the run when there is no job role |
| `search_plan` | `plan_search`, `apply_plan`, `broaden_plan` | overwrite | Titles, place and age window for every search |
| `pending_plan` | `intake`, `plan_search`, `apply_plan` | overwrite | What `review_plan` will show; empty once settled |
| `plan_reply` | `review_plan` | overwrite | The titles and target the recruiter sent back |
| `plan_rounds` | `intake`, `review_plan` | overwrite | Allows one more try after unusable edits |
| `plan_review` | `intake`, `apply_plan` | overwrite | The approved plan and edits, for the run notes and so removed titles stay out |
| `fetch_attempts` | `intake`, `fetch_agent` | overwrite | Fetch rounds started; caps the retries at 2 |
| `messages` | `fetch_agent`, `tools`, `broaden_plan` | `add_messages` | The fetch agent's tool conversation, emptied before a retry |
| `round_searches` | `intake`, `fetch_agent`, `tools` | overwrite | Searches made this round, for the per-round cap |
| `idle_turns` | `fetch_agent`, `tools` | overwrite | Turns in a row that ran no search; two end the round |
| `searched` | `tools` | append | Exact requests made, so none is sent twice |
| `search_failures` | `intake`, `tools` | overwrite | At 2, searching stops |
| `raw_postings` | `tools` | append | Every posting returned, duplicates included |
| `postings` | `dedupe_filter` | overwrite | Relevant postings, each once; all figures come from these |
| `relevant_count` | `intake`, `tools`, `dedupe_filter` | overwrite | Stops a round at the target |
| `excluded_count` | `dedupe_filter` | overwrite | Postings dropped by the title rule |
| `excluded_titles` | `dedupe_filter` | overwrite | Examples of them, to check the rule |
| `widenings` | `broaden_plan`, `fetch_agent` | append | What each retry changed |
| `headline_count` | `intake`, `tools` | overwrite | Adzuna's total for the main title in the place asked for |
| `total_counts` | `tools` | append | Each search's total, labelled and never summed |
| `captured_at` | `tools` | overwrite | When the newest data was captured; recency is measured from it |
| `searches` | `tools` | append | Searches that returned data |
| `replay_misses` | `tools` | append | Searches with no saved response |
| `not_run` | `tools` | append | Searches refused by the call limit |
| `errors` | `tools` | append | Failed searches |
| `batch_results` | `analyse_batch` | append | Skills and seniority per posting, joined from the parallel batches |
| `models_used` | every node that calls a model | append | Which model answered each call |
| `fallbacks` | every node that calls a model | append | Steps Python did because a model failed |
| `metrics` | `compute_metrics` | overwrite | Every computed number and insight |
| `brief` | `write_brief` | overwrite | The finished `MarketBrief` |

\* only when replaying `recorded_clarification`. Each `Send` also carries a `batch` of postings to
`analyse_batch`; that is the branch's input, not a state field.

## Key design decisions
The full log, with the options considered, is in [docs/DECISIONS.md](docs/DECISIONS.md).

### LLM extracts, Python computes
| The model | Python |
|---|---|
| Judges clarity and writes the questions | Enforces the 2-question, 2-round limit |
| Plans titles and place, chooses each search | Sets place and age window, enforces the search limits, checks plan edits |
| Reads skills and seniority from each advert | Keeps a skill only if the advert's text says it |
| Writes the 2–3 sentence summary | Computes every number, writes the insights, recommendations and outlook |

The summary is rejected if it has a number that is not in the metrics or names another outlook label;
after one retry a template is used. Every insight carries `n_postings` and `evidence_ids`.
**Trade-off:** more code, and the insight sentences read as templated.

Batches of up to 75 postings are always analysed in parallel with `Send`; the
[Austin demo](samples/send_demo_software-engineer_austin/) ran 4.

### Confidence

| Sample size | Level |
|---|---|
| 30 or more | High |
| 10 to 29 | Medium |
| under 10 | Low |

- Pay counts usable salaries, skills count postings naming a skill, the rest count postings.
- Down one level, cumulatively, for each of: still under 30 after both retries; figures from a
  wider area than asked; any skill insight (snippets are truncated).
- Skills found by keyword matching are always Low.
- Also the bar for broadening: under 30 relevant postings, the agent searches again (at most twice).
- **Trade-off:** niche roles come out mostly Low, which is accurate but looks weak.

### Hiring outlook
A demand-side score out of 5; higher means harder to hire.

| Signal | Points |
|---|---|
| Adzuna's count for the main title | 100–499: 1; 500 or more: 2 |
| Posted in the last 7 days | 40% or more: 1 |
| Share held by the top 5 employers | under 25%: 1 |
| Senior share of titles stating a level (scored only if at least half do) | 40% or more: 1 |

0–1 is **Favourable**, 2–3 **Competitive**, 4–5 **Hard to fill**. With no postings the label is a
placeholder, "Competitive" at Low confidence, and the reason says it is not assessable.
**Trade-off:** the API shows demand, not supply, so a rare role with few adverts can read as Favourable.

### Fixture replay and the 25-call Adzuna budget
- Adzuna is capped at **25 live calls in total**; 15 are used, leaving 10.
- Every live response is saved in `tests/fixtures/`, with keys blanked, and replayed by default.
- Each request, retries included, is written to `tests/fixtures/call_ledger.json` before it is sent.
- A saved response always wins, even with `SCOUT_LIVE=1`.
- Matching is exact (ignoring case and spacing). A miss is reported, never approximated.
- **Trade-off:** replayed data is a snapshot, and only recorded searches can be answered.

### Model fallback chain
`gemini-3.5-flash-lite` → `gemini-3.1-flash-lite` → `gemini-3.8-flash` → `gemini-3.6-flash` →
OpenRouter free model (only if `OPENROUTER_API_KEY` is set).

- The same chain serves every call, and run notes record which model answered each one.
- An invalid structured reply is asked for once more; then, as for any other error, the next model.
- If every model fails, Python takes over the step (split the request, template plan, keyword
  matching, template summary) and says so in the run notes.
- **Trade-off:** the lite models do most of the work, chosen for their much larger free quota.

## Rate limits

| Limit | Value |
|---|---|
| Gemini requests a minute | 15 for each flash-lite model, 5 for each flash model |
| Gemini requests a day | 500 for each flash-lite model, 20 for each flash model |
| This app's limiter | `LLM_RPM`, default 12, shared by all Gemini models |
| Adzuna | 25 calls in total for this project; 4 per run from the web app in live mode |

- Free-tier figures are those seen on this project's key in December 2026.
- The limiter allows no burst, so calls are about 5 s apart, parallel batches included. The clear
  sample made 6 model calls and the Send demo 13, so expect to wait.
- The plan pause adds no model calls: resuming does not plan again.
- A rate-limited model passes the call to the next in the chain.
- Adzuna 429s, 5xx and timeouts are tried up to 3 times with exponential backoff. After 2 failed
  searches the run stops searching and writes the brief from what it has.

## Limitations
- **Title drift.** The model picks the title variants, and every match counts as the role asked for.
  Approving the plan lets you remove a drifted title first, but it is off by default.
- **Partial coverage.** Adzuna has only part of the market, especially in India.
- **Truncated adverts.** Descriptions stop at 500 characters, so skill shares are lower bounds.
- **Thin pay data.** Only Adzuna's salary fields count, predicted ones excluded, and few adverts
  fill them in.
- **All levels mixed.** Asking for senior roles does not filter the pay band.
- **Fixed exchange rates.** Converted pay uses the rates of 11 December 2026 and does not update; it
  is not adjusted for cost of living. Pay in a currency outside the four is not converted.
- **Replay is narrow.** The model is not replayed, so it can ask for a search that was never saved.
- **Statewide search untested.** It has never returned a posting from the live API.
- **Only the terminal can reopen a run** after a restart; the web app forgets the run's id.
- **The checkpoint file only grows.** The 233-posting run added about 9 MB. It holds the requests,
  answers and adverts; delete `.scout/` to clear it.
