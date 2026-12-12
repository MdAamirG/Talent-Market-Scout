# Talent Market Scout Agent

A human-in-the-loop LangGraph agent that turns a hiring request (e.g. "Data Analyst, Bangalore") into an
evidence-backed talent market brief: demand, pay, top skills and hiring outlook, built from real job postings.

> Work in progress. Setup, graph diagram, state schema and limitations will be documented here.

## Setup
Gemini key required; Adzuna optional (replays recorded responses).

```bash
python3.12 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env   # add GOOGLE_API_KEY
```

## Run
```bash
python cli.py "Data Analyst, Bangalore" --max-searches 2
```
By default job data is replayed from `tests/fixtures/`, so no Adzuna keys are needed. Only saved searches
can be answered; anything else is reported as a miss. `SCOUT_LIVE=1` makes real Adzuna calls and records
them (25 in total, counted in `tests/fixtures/call_ledger.json`).

The brief is saved as `brief.json`, `brief.md` and `questions.md` under `out/<request>/`. Options:
`--target` (relevant postings to aim for, default 100), `--max-searches` (per round), `--max-calls`
(live Adzuna requests in this run), `--out` and `--answers-from <brief.json>` (reuse the questions and
answers of an earlier run instead of asking again, when regenerating its brief from saved responses).

The example replays the two searches recorded for
[samples/clear_data-analyst_bangalore/](samples/clear_data-analyst_bangalore/); `--max-searches 2` keeps
the model to that many. The model still chooses them, so a run can ask for one that was not saved.

## Deploy
The deployed app runs in replay mode: only the Gemini key is set in Streamlit secrets, no Adzuna keys.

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
	plan_search --> fetch_agent;
	tools -.-> dedupe_filter;
	tools -.-> fetch_agent;
	write_brief --> __end__;
```
<!-- graph:end -->
