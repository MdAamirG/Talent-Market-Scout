# Write-up

## Architecture
A LangGraph `StateGraph` turns a hiring request into a brief: clarify, plan, fetch, filter, analyse,
compute, write. The model chooses each search through a bound `search_jobs` tool; Python enforces the
target, the per-round search limit and the live-call budget around it. After filtering, fewer than 30
relevant postings triggers at most two retries: first more titles and a 90-day window, then a wider
place. Batches of up to 75 postings are then analysed in parallel with `Send`.

The central rule is that the model extracts and Python computes. The model reads skills and seniority
and writes a short summary. Python computes every figure, confidence tag and the hiring outlook, and
each insight lists the postings behind it. The prose is plainer, but the numbers are testable. A
LangGraph Store remembers each user's preferred currency; Python converts pay at fixed, dated rates.

Job responses are replayed from recordings, because Adzuna was capped at 25 live calls. Model calls go
down a chain of free models; if all fail, Python rules take over and the run notes say so.

## Human-in-the-loop
The clarifying pause happens only when a request is unclear: "Manager, India" gets questions.
`ask_user` contains only the `interrupt()` call and the state update, because the node runs again
from the top on resume. A SQLite checkpointer saves the run, and `Command(resume=...)` continues it
on the same `thread_id`, from a Streamlit form or, even after a restart, from the terminal.

There are at most two rounds of up to two questions. After that the agent chooses for itself, as it
also does with an answer such as "idk", and records each assumption in the brief. A request with no
job role stops with a message instead.

An optional second pause (`--approve-plan`, or a checkbox) lets the recruiter approve the search plan
and edit its titles or target. Python checks the edits.

## Failure modes
- **Title drift.** The model chooses the title variants, and every posting with one of them is counted
  as the role asked for. For a broad title it can add neighbouring jobs ("General Manager" picked up
  "Branch Manager"), which widens the figures. The prompt forbids this but does not prevent it; the
  searches in the run notes show which titles were used. Plan approval mitigates this: the
  recruiter can remove such a title first. It is off by default.
- **Partial coverage.** Adzuna covers only part of the Indian job market, so absolute counts (e.g. 65
  Data Analyst postings in Bangalore) understate real demand, and the outlook's count thresholds are
  relative to Adzuna's coverage, not the whole market.
- **Unstable outlook (fixed).** The same Bangalore data could score Favourable in one run and
  Competitive in the next, because the model's seniority tags varied. The outlook now reads seniority
  from job titles only.
- **Wasted retries (fixed).** A niche search put "Senior" into the job title and repeated a title that
  had found nothing in all three rounds. Python now strips level words and starts each retry with an
  untried title where there is one.
- **Replay gaps.** The model is not replayed, so it can ask for a search that was never saved.
- **Not yet proven.** The statewide search has never returned a posting from the live API, and a
  switch of model in the middle of the tool conversation is untested with real models.

## What's next
- Extract salaries stated only in the description snippet. Today only Adzuna's salary fields count as
  disclosed pay.
- Add JSearch as a second source, to improve coverage and cover an Adzuna outage.
