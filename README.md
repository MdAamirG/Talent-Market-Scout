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
python cli.py "Data Analyst, Bangalore"
```
By default job data is replayed from `tests/fixtures/`, so no Adzuna keys are needed. Only saved searches
can be answered; anything else is reported as a miss. `SCOUT_LIVE=1` makes real Adzuna calls and records
them (25 in total, counted in `tests/fixtures/call_ledger.json`).

The brief is saved as `brief.json`, `brief.md` and `questions.md` under `out/<request>/`. Options:
`--target` (relevant postings to aim for, default 100), `--max-searches` (per round), `--max-calls`
(live Adzuna requests in this run) and `--out`.

The two responses saved so far were recorded with an older search parameter, so the example above
currently reports "no data". Recording it again is tracked in issue #11.

## Graph
Generated with `build_graph().get_graph().draw_mermaid()`.

```mermaid
---
config:
  flowchart:
    curve: linear
---
graph TD;
	__start__([<p>__start__</p>]):::first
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
	__end__([<p>__end__</p>]):::last
	__start__ --> intake;
	analyse_batch --> compute_metrics;
	ask_user --> assess_clarity;
	assess_clarity -.-> ask_user;
	assess_clarity -.-> plan_search;
	broaden_plan --> fetch_agent;
	compute_metrics --> write_brief;
	dedupe_filter -.-> analyse_batch;
	dedupe_filter -.-> broaden_plan;
	dedupe_filter -.-> compute_metrics;
	fetch_agent -.-> dedupe_filter;
	fetch_agent -.-> tools;
	intake --> assess_clarity;
	plan_search --> fetch_agent;
	tools -.-> dedupe_filter;
	tools -.-> fetch_agent;
	write_brief --> __end__;
	classDef default fill:#f2f0ff,line-height:1.2
	classDef first fill-opacity:0
	classDef last fill:#bfb6fc
```
