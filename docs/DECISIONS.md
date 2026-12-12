# Design decisions

## LLM extracts, Python computes
- **Context:** every number in the brief must trace back to real postings.
- **Options:** let the LLM summarise and compute stats, or have the LLM only extract per-posting fields while Python computes.
- **Chosen:** the LLM extracts (skills, seniority) and writes prose. Python computes every count, median, share and confidence tag.
- **Trade-off:** more code in `metrics.py`, but numbers are deterministic, testable and traceable to posting IDs.

## Gemini free tier with a fallback chain
- **Context:** no paid API budget. Gemini's free tier is roughly 5–15 requests/min per project.
- **Chosen:** Gemini Flash → Flash-Lite → OpenRouter free model, behind an `InMemoryRateLimiter`.
- **Trade-off:** runs are slower (about a minute), and fallback models can differ slightly in output quality.

## Adzuna as the jobs API
- **Context:** the assessment recommends it. It has a free key and covers India, US, UK and more.
- **Trade-off:** descriptions are truncated snippets, so skill extraction is weaker than it would be on full JDs. Many salaries are predicted (`salary_is_predicted`) and are excluded from pay stats.

## Replay job responses from fixtures by default
- **Context:** Adzuna use is capped at 25 live calls in total, and the CLI must run end to end with no Adzuna keys.
- **Options:** call the API on every run, or save every live response and replay it.
- **Chosen:** every live response is saved to `tests/fixtures/` and replayed by default. Live calls need `SCOUT_LIVE=1`. Credentials are stripped before a response is saved.
- **Trade-off:** replayed data is a snapshot. Only captured searches can be answered, and "posted in the last 7/30 days" figures will drift unless they are measured from the capture date.

## JSearch as the planned fallback source (not implemented)
- **Context:** Adzuna is currently the only jobs source.
- **Chosen:** JSearch is the planned fallback and is **not implemented yet**. The jobs layer is designed so it can be added as a second `@tool` with its own normaliser into a shared `Posting` schema with a `source` field.
- **Trade-off:** a normalisation step and a `source` field to carry while there is only one source. Until JSearch exists, an Adzuna outage or a used-up call budget leaves only the fixtures.

## Gemini model IDs and sampling settings
- **Context:** the fallback chain above needs exact model IDs.
- **Chosen:** `GEMINI_MODEL=gemini-3.8-flash` and `GEMINI_FALLBACK_MODEL=gemini-3.5-flash-lite`, with a low thinking level. `temperature`, `top_p` and `top_k` are not set, so the model defaults apply.
- **Trade-off:** no sampling controls to tune, and prose may vary between runs. The numbers don't, because Python computes them.

## Replay only the jobs data, not the LLM
- **Context:** graders should be able to run the project with as little setup as possible.
- **Options:** replay both Adzuna and LLM responses (no keys at all), or replay Adzuna only.
- **Chosen:** replay Adzuna only. A `GOOGLE_API_KEY` is required; it is free and quick to get. `SCOUT_CACHE` stays a dev-only LLM cache and is not committed.
- **Trade-off:** one key is needed to run anything. In return, recorded responses don't break every time a prompt changes.

## Replay misses are reported, never approximated
- **Context:** the model writes its own queries, so replay mode will not have every search saved.
- **Options:** serve the closest saved response, or report the miss.
- **Chosen:** no fuzzy matching. The tool says there is no saved response and lists the saved searches; the miss goes in the run notes. With `SCOUT_LIVE=1`, each query is saved under its exact parameters.
- **Trade-off:** a replayed run can find less than a live one. In return, a brief never carries another search's numbers.

## The 25-call budget is enforced in code
- **Context:** there are only 25 live Adzuna calls, and one run can make up to 6 searches.
- **Options:** trust ourselves to count, or count in code. In live mode, refetch a saved search or replay it.
- **Chosen:** every HTTP request, retries and failures included, is written to `tests/fixtures/call_ledger.json` before it is sent. A saved response is always used, even with `SCOUT_LIVE=1`. Saved searches are matched ignoring letter case and repeated spaces, and nothing else.
- **Trade-off:** refreshing a saved search means deleting its file first.

## The tool returns text to the model and postings to the state
- **Context:** `ToolNode` only appends messages, and 50 job descriptions per call would be a lot of tokens to resend to the model.
- **Options:** put the postings in the tool message, or return them as the message's artifact.
- **Chosen:** `response_format="content_and_artifact"`. The model reads a short summary; the `tools` node copies the artifact into `raw_postings`, records misses and errors, and enforces the 6-call cap.
- **Trade-off:** the model picks its next search from counts and titles only, not the descriptions.
