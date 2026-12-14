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

## Relevant postings are decided by a title rule in Python
- **Context:** search results include other jobs. On the recorded Data Analyst, Bangalore results, page 1 was all relevant and page 2 mostly was not.
- **Options:** a title rule in Python, or an LLM relevance label on each posting.
- **Chosen:** a posting is relevant if its normalised title contains all the words of the requested role, or of one of the search plan's title variants. Normalising means lowercase, punctuation removed, "analyst", "analysis" and "analytics" treated as one stem, and seniority words (senior, sr, junior, jr, lead) ignored. The filter runs before the enough-postings check. Run notes show how many postings were excluded and 3 to 5 example titles.
- **Trade-off:** real matches under unlisted titles are dropped. The shared stem also lets a few near misses in, such as "Data & Analytics Engineer". Ignoring seniority means a request for senior roles counts junior ones too.

## "Enough" means 30 relevant postings
- **Context:** below a threshold the agent broadens the search and fetches again, and every extra round spends live calls. CLAUDE.md suggested 40.
- **Options:** 40, or 30 to match the High-confidence bar.
- **Chosen:** 30 relevant postings after deduplication. The threshold and the High-confidence bar are one constant, so they cannot drift apart.
- **Trade-off:** less headroom than 40. Reaching 30 postings does not make pay insights High, because those count only the postings that disclose pay; run notes say so explicitly when few do.

## Broadening follows a fixed order, and every posting is tagged
- **Context:** with fewer than 30 relevant postings there are two retries. Location is the change that distorts the brief most.
- **Options:** let the model choose what to widen, or fix the order in Python.
- **Chosen:** retry 1 keeps the place, adds title variants and raises the posting age limit from 30 to 90 days. Retry 2 widens the place (city to state, or state to country); if the search is already country-wide it only adds titles. The model supplies the new titles and the area name. Each retry gets its own search limit and sees the new plan. Postings from earlier rounds are kept, and each is tagged with the fetch round and search area it came from. The brief states every widening, reports original-area against widened-area counts, and notes in the recency figures when the 90-day window was used.
- **Trade-off:** less adaptive than a model-chosen order, but predictable, testable and easy to explain.

## Original and widened areas are counted by the job's own location
- **Context:** a widened search also returns jobs in the original city, so counting by which search found a posting would understate the city.
- **Options:** count by the search that found the posting, or by the posting's own location.
- **Chosen:** by the posting's location (`location.area` and `display_name`), with a small hand-written city alias map (Bangalore/Bengaluru, Kochi/Cochin, Gurgaon/Gurugram). A posting with only a state-level location counts as outside the city, and run notes count these separately as "location unclear". The round-and-area tag is kept for traceability.
- **Trade-off:** the city count is a lower bound, since some state-level postings may be in the city. The alias map has to be maintained by hand.

## Fetch target of 100, with a call limit per round
- **Context:** the enough threshold (30) decides whether to broaden. How many postings to collect is a separate question, and every page costs a live call. On the first recorded search, page 2 added about 15 relevant postings and no disclosed salaries.
- **Options:** stop each round at 30, or collect up to a larger target.
- **Chosen:** a default target of 100 relevant postings, set with a `--target` CLI flag and held as `target_n` in the `SearchPlan`, so it appears in state and run notes. Each round stops when the target is reached. A round makes at most 4 searches, or `ceil(target/50) + 1` when the target is above 200. Search order: page 1 of the main title, then other title variants, then deeper pages. Each tool result reports the running relevant count.
- **Trade-off:** larger samples than stopping at 30, for more live calls: up to 12 for a default request that broadens twice.

## Narrow each search at the API
- **Context:** broad keyword search returned many other jobs, which wastes live calls.
- **Options:** filter only after fetching, or also narrow the query.
- **Chosen:** 50 results per page, `title_only` for the job title, `what_exclude` for obvious noise, and `category` when the role is ambiguous. The Python title rule still applies afterwards. Measure the relevance rate on the next recorded run and log it. Parameter names were checked against Adzuna's published API spec, not with a live call.
- **Trade-off:** searches saved with the old `what` parameter no longer match, so Data Analyst, Bangalore has to be recorded again.

## INR pay period: text cues first, then bands, never a guess
- **Context:** postings give numbers without a period. The spec's rule (under ₹2,00,000 is monthly) would read a real ₹1,80,000 annual salary as ₹21.6 lakh.
- **Options:** one cut-off, or bands with an ambiguous range that is excluded.
- **Chosen:** if the title or snippet states the period ("per month", "/month", "p.m.", "LPA", "per annum", "p.a.", "lakh"), use that. Otherwise: under ₹10,000 is unusable; ₹10,000 to ₹99,999 is monthly (×12); ₹1,00,000 to ₹1,99,999 is ambiguous and excluded; ₹2,00,000 and above is annual. If `salary_min` and `salary_max` fall in different bands, exclude the salary. Each salary records which rule read it, and run notes count the excluded ones. US and GB figures keep the simple hourly-or-annual rule.
- **Trade-off:** some real salaries are dropped from an already small sample.

## A period word counts only when it is about pay
- **Context:** in the recorded postings, the only "pm" wording is shift times. Text such as "5 lakh records per month" would also read as a pay period.
- **Options:** match the cue words anywhere, or only next to pay wording.
- **Chosen:** a cue counts only in the same sentence as a pay word or currency sign (salary, CTC, stipend, pay, compensation, ₹, Rs, INR); "LPA" counts on its own. "lakh" sets the unit, not the period. A sentence with two different periods excludes the salary. With no cue that passes, the bands apply.
- **Required tests** (written with `metrics.py` in Phase 2): "Shift: 2 pm to 11 pm" has no cue; "5 lakh records per month" has no cue; "₹1.5 lakh per month" is monthly; "6–8 LPA" is annual; a sentence with two conflicting periods is excluded.
- **Trade-off:** a cue written far from any pay word is missed, and that salary falls back to the bands.

## Only pay in the salary fields counts as disclosed
- **Context:** 7 of the 100 recorded postings have pay in Adzuna's salary fields. One more states it only in the snippet.
- **Options:** salary fields only, or also pull amounts out of snippet text.
- **Chosen:** salary fields only, excluding predicted ones, and the brief says so. Snippet text is read only for the pay period of those figures. The annual cues also include "a year", "per year", "annually" and "yearly", and the monthly cues "a month" and "monthly", all still only next to pay wording. Extracting salaries from snippets goes in the write-up's "What's next".
- **Trade-off:** a slight undercount of who discloses pay.

## A pay band needs at least 5 disclosed salaries
- **Context:** only 6 relevant postings in the recorded search disclose pay, and a niche role may have one or two. A median of two numbers looks like a statistic but is not one.
- **Options:** always show a band marked Low, or require a minimum number of salaries.
- **Chosen:** with 5 or more, show the median and 25th to 75th percentile, marked Low until there are 10. With 1 to 4, show no median or band: the recommended salary band reads "not enough disclosed pay to recommend a band" and lists the individual figures with their posting IDs. With none, say no posting disclosed pay. Run notes say pay is thin whenever fewer than 10 postings disclose it.
- **Trade-off:** some niche searches get no headline pay figure.

## City first, then a labelled wider area, for pay, skills and employers
- **Context:** after widening, pooled figures can be mostly about somewhere else.
- **Options:** pool everything, never use wider-area postings, or fall back to the wider area with a label.
- **Chosen:** pay, skill and top-employer insights use original-city postings when there are at least 5 of them (for pay, 5 disclosed salaries). With fewer, the city figures are listed individually and the insight is computed over the widened area (city postings included) if that has at least 5, labelled with the area. If neither has 5, say so and list the figures. Every insight names the area it covers. A wider-area insight gets one confidence level lower than the same n would get for the city.
- **Trade-off:** more logic in `metrics.py`, and niche briefs carry visibly weaker insights.

## Skills are extracted openly, then checked against the posting's text
- **Context:** snippets are cut at 500 characters, and a model reading one can add skills it expects rather than skills it sees.
- **Options:** open extraction by the model, or a fixed skill list.
- **Chosen:** the model lists the hard skills and tools each posting names. Python merges spellings with the alias map and keeps a skill only if it, or an alias, appears in that posting's title or snippet as a whole word, ignoring case. One and two letter skills need the exact case or a separator around them ("R,", "R/", "(R)"). Rejected skills are counted in run notes. Soft skills are left out.
- **Required tests** (written with `metrics.py` in Phase 2): "R" and "Go" match only as standalone skills; "excellent communication" does not match Excel.
- **Trade-off:** implied skills are lost, and two spellings the alias map does not know are counted separately.

## Short skill names reject joined punctuation
- **Context:** every standalone "R" in the recorded postings was "Clinical/R&D".
- **Options:** exact case or any separator, or exact case and a separator other than "&", "-" and apostrophes.
- **Chosen:** for one and two letter skills, require the exact case and a separator, and reject a match joined by "&", "-" or an apostrophe ("R&D", "C-suite", "Go-to-market").
- **Required test:** "Clinical/R&D" does not match R.
- **Trade-off:** "R-based" is missed.

## Skill shares are over all relevant postings
- **Context:** only 10 of 64 relevant recorded postings name a common skill, because snippets are truncated.
- **Options:** share over all relevant postings, or only over those that name a skill.
- **Chosen:** over all relevant postings, worded "named in at least N of M". Skill confidence counts the postings that name a skill. Report the top 5 skills that appear at least twice. The brief notes that snippets are truncated.
- **Trade-off:** percentages look low and are lower bounds.

## Seniority is read by the model and does not filter pay
- **Context:** titles alone leave most postings unstated (45 of 64).
- **Options:** titles only, or the model reads title and snippet; filter pay by requested seniority or not.
- **Chosen:** the model labels each posting junior, mid, senior or unstated. Pay is not filtered; the level mix is shown beside the figures.
- **Trade-off:** a request for senior roles gets a band that includes other levels.

## Salary outliers are removed only with 8 or more figures
- **Context:** with 5 or 6 salaries, the 1.5×IQR rule can discard real senior pay.
- **Options:** always apply it, or only above a minimum sample.
- **Chosen:** apply it only with 8 or more salaries, and count what it removes.
- **Trade-off:** a bad figure can stay in a small sample.

## Confidence levels and how downgrades combine
- **Context:** several things weaken an insight at once.
- **Options:** take the single worst downgrade, or add them up.
- **Chosen:** High is n ≥ 30, Medium 10 to 29, Low under 10. Pay counts disclosed salaries, skills count postings naming a skill, the rest count relevant postings. Retries are used up when there are still under 30 after the third round. Downgrades add up and never go below Low. A skill result from keyword fallback is always Low.
- **Trade-off:** niche briefs are mostly Low, which is accurate but looks weak.

## Recency reports the 7-day share
- **Context:** with a 30-day search, the 30-day share is always 100%.
- **Options:** report both shares, or the 30-day share only when it means something.
- **Chosen:** the 7-day share, measured from the capture date. The 30-day share appears only when the 90-day window was used.
- **Trade-off:** a single recency figure for most briefs.

## Employer names are matched without an alias map
- **Context:** the same employer can be written with different legal suffixes.
- **Options:** exact names, suffix stripping, or a hand-written alias map.
- **Chosen:** ignore case and spacing and strip common suffixes (Pvt Ltd, Private Limited, Ltd, Inc, LLP, Technologies). No alias map. Staffing agencies stay in.
- **Trade-off:** differently named parts of one company count separately, and agencies can inflate the employer spread.

## Hiring outlook is a points score
- **Context:** the assessment requires exactly one of Favourable, Competitive or Hard to fill. The API shows demand, not supply.
- **Options:** let the model judge, or score fixed signals in Python; add an "insufficient data" label or not.
- **Chosen:** from the hirer's side. Total count for the main title in the original area: under 100 scores 0, 100 to 499 scores 1, 500 or more scores 2. One point each for: 40% or more posted in the last 7 days; top 5 employers holding under 25%; senior share 40% or more, used only when at least half the postings state a level. 0 to 1 is Favourable, 2 to 3 Competitive, 4 to 5 Hard to fill. No fourth label: under 10 relevant postings the label still comes from the table, is tagged Low confidence, and the reason says the data is thin.
- **Trade-off:** a rare role with few openings can read as Favourable although it is hard to hire for.

## Python writes the insights and checks the model's prose
- **Context:** every number must trace to postings.
- **Options:** the model writes all prose, or Python writes the numeric sentences.
- **Chosen:** five insights (demand, pay, skills, employers, recency), each written by Python from a template, with its area, confidence, `n_postings` and all evidence IDs in JSON; Markdown links the first 5. The model writes only the summary and the outlook reason. Python checks every number in that prose against the metrics; on a mismatch it retries once, then uses a template sentence. Recommended job title (most common normalised title), salary band (P25 to P75) and top 5 skills are computed in Python.
- **Trade-off:** the insight sentences read as templated.

## Batch analysis always uses Send
- **Context:** parallel batches must trigger above 200 postings, and the free tier limits requests per minute.
- **Options:** fan out only above 200, or always.
- **Chosen:** always, in batches of 75. The rate limit is a setting (`LLM_RPM`, default 4). The README says the limiter spaces the calls.
- **Trade-off:** no faster on the free tier, and a 250-posting run takes about 13 model calls, above the 8 to 10 target.

## A model failure degrades the run instead of stopping it
- **Context:** free-tier models can fail at any step.
- **Options:** stop with a message, or continue with a Python fallback.
- **Chosen:** a failed clarity check treats the request as clear and records the assumption. A failed plan uses a template plan (the role as the only title, the location as given, 30 days). Failed extraction uses keyword matching and a failed summary uses a template. With no postings, Python writes the "no data" brief without a model call. Stop only when there is no usable role.
- **Trade-off:** a degraded run can look more complete than it is, so run notes must say what fell back.

## Later searches may narrow, the first search does not
- **Context:** `what_exclude` and `category` change Adzuna's total count.
- **Options:** allow them everywhere, or keep the first search clean; fetch the category list or hardcode it.
- **Chosen:** the first search uses only title, place and age. Later searches may add exclusions or a category. Category tags are hardcoded from the docs page (`it-jobs`) and from recorded responses; no category-list call.
- **Trade-off:** roles in an unlisted category are not narrowed.

## Replay shows the saved searches up front
- **Context:** the model's queries vary between runs, so replay can miss.
- **Options:** list saved searches only after a miss, or from the start.
- **Chosen:** in replay mode the agent sees them from the start and may use only those matching the role and place.
- **Trade-off:** replayed query choice is steered more than a live one.

## Live-call budget keeps calls for the interview
- **Context:** 23 calls remain and the interview needs live ones.
- **Chosen:** at least 10 are kept for the interview and samples take at most 12. Clear sample: "Data Analyst, Bangalore", `--target 100`, about 2 calls. Ambiguous sample: "Developer, Kochi" answered "Rust developer", at most 2 searches per round, at most 6 calls; `location0`/`location1` widening is checked on this run. Send demo: "Data Analyst, India", `--target 250`. The ledger is shown after each recording, and a run over its share stops.
- **Trade-off:** fewer recorded searches.

## Streamlit keeps the paused run in a cached resource
- **Context:** Streamlit reruns the script on every interaction, which would lose an in-memory checkpointer.
- **Options:** build the graph on each run, or cache it.
- **Chosen:** graph and `MemorySaver` in `st.cache_resource`, `thread_id` in `session_state`, questions in a form, resumed with `Command(resume=...)`. The screen has the request, target, node progress, brief, run notes, JSON and Markdown downloads and the recorded examples. No live switch: locally, live mode comes only from `SCOUT_LIVE=1` in `.env`; the deployed app is replay-only.
- **Trade-off:** paused runs are lost when the server restarts.

## Scope: no plan approval or Store
- **Context:** the deadline is Monday 14 December.
- **Chosen:** skip the plan-approval pause and the LangGraph Store. Deploy on Monday, replay-only, with keys in Streamlit secrets.
- **Trade-off:** two optional items are left out.

## Skill insights drop one confidence level
- **Context:** snippets are truncated, so skill counts rest on partial text.
- **Options:** the same levels as other insights, or one level lower.
- **Chosen:** one level lower. 10 postings naming a skill is Low, and Medium is the best a skill insight can be. Other downgrades still add to this.
- **Trade-off:** a skill insight never reads High, even over a large sample.

## Sample recordings get 12 calls
- **Context:** the earlier per-sample shares added to 14, and the demo cannot reuse the clear run's pages because it searches all of India.
- **Chosen:** clear 2, ambiguous 5 (2, 2, 1 across rounds), Send demo 5, leaving 11 for the interview. The demo is "Data Analyst, India": dedupe removed 1 of 100 postings in the recorded searches, while a generic title such as "Software Engineer" is likely to repeat per company and city. A sixth demo call needs the owner's approval first.
- **Trade-off:** five pages give at most 250 postings, so the demo passes 200 only if at least 80% survive filtering. Untested with `title_only`.

## Fallbacks when the model is completely down
- **Context:** without the clarity check nothing splits the request, and the fetch agent needs the model to choose queries.
- **Options:** stop, or parse and search in Python.
- **Chosen:** Python splits the request at the first comma into role and location. A small lookup sets the country (Indian cities and states to `in`, US states and cities to `us`, UK cities to `gb`), defaulting to India when nothing matches. If the fetch agent's model fails, Python runs page 1 of the template plan. All of this is recorded as assumptions, including that the model did not choose the query.
- **Trade-off:** in this failure case only, the query is not model-chosen, and the lookup covers few places.

## Outlook with no postings
- **Context:** the points table gives 0, which would read as Favourable.
- **Options:** follow the table, or report the middle label.
- **Chosen:** "Competitive", tagged Low, with the reason "no postings retrieved; outlook not assessable".
- **Trade-off:** the label is a placeholder, and only the reason and confidence say so.

## The city needs 5 postings that name a skill
- **Context:** a city can have many postings of which very few name a skill.
- **Options:** count 5 city postings, or 5 city postings that name a skill.
- **Chosen:** for skills, the 5 that decide city against wider area are postings naming a verified skill, the same way pay counts disclosed salaries.
- **Trade-off:** skill insights fall back to the wider area more often.

## The demo stops after one call if the count is too small
- **Context:** the India-wide `title_only` count for Data Analyst is unknown, and the demo needs more than 200 postings.
- **Chosen:** after the first demo call, if Adzuna's total count is under 250, stop and ask before making the other four.
- **Trade-off:** the demo recording takes two steps.

## Model chain: flash-lite first, then the rest
- **Context:** the free limits on this key are 15 requests a minute and 500 a day each for `gemini-3.5-flash-lite` and `gemini-3.1-flash-lite`, against 5 a minute and 20 a day each for `gemini-3.8-flash` and `gemini-3.6-flash`. With 3.8-flash as primary, the three recordings did not fit in a day. This replaces the model IDs in "Gemini model IDs and sampling settings".
- **Options:** flash-lite for extraction only; flash-lite while developing and 3.8-flash to record; spread recordings over two days; a billing key; a new chain for every call.
- **Chosen:** `gemini-3.5-flash-lite` → `gemini-3.1-flash-lite` → `gemini-3.8-flash` → `gemini-3.6-flash` → OpenRouter, the same for every call, with no routing by task. Each model has its own quota. Thinking level and sampling settings are unchanged.
- **Trade-off:** extraction and prose come from a lite model. One chain is easier to explain than routing.

## One rate limiter at 12 requests a minute
- **Context:** the primary allows 15 a minute. This replaces the default of 4.
- **Options:** one shared limiter; a limiter per model.
- **Chosen:** `LLM_RPM`, default 12, shared by all Gemini models.
- **Trade-off:** 12 is above the flash models' 5 a minute. They are reached only after both lite models fail, and a 429 there passes the call to the next model.

## The answering model is recorded for every call
- **Context:** any call in a run can be answered by a different model.
- **Options:** one model name per run; one per node; one per call.
- **Chosen:** run notes list `model_used` for every model call, with the node that made it.
- **Trade-off:** longer run notes.

## No billing key
- **Context:** development, recordings and the interview all draw on free quotas.
- **Options:** a billing key; a scripted model and a cache.
- **Chosen:** tests use a scripted model, manual reruns use `SCOUT_CACHE=1`, recordings use `SCOUT_CACHE=0`. No billing key.
- **Trade-off:** if every quota runs out, a run falls back to the Python templates until the quotas reset.

## The pure rules live in two modules
- **Context:** which postings count is a different question from what the numbers are.
- **Options:** everything in `metrics.py`; a module per topic; two modules.
- **Chosen:** `relevance.py` (duplicates, title rule, location) and `metrics.py` (pay, skills, employers, recency, confidence, outlook). Neither calls a model or the network.
- **Trade-off:** `metrics.py` is long.

## Choices made while writing the rules
- **Context:** the spec left these open.
- **Chosen:**
  - Recency counts calendar days from the capture date, not 24-hour periods.
  - Senior share is measured among the postings that state a level.
  - With a pay cue, a figure still under ₹1,000 is unusable.
  - `Limited` and `Pvt` are stripped from employer names, like `Ltd`.
  - A short skill name joined to another single capital ("Q & R") is rejected.
  - A fixed list drops soft skills the model returns.
- **Trade-off:** two single capitals joined by "&" are always rejected, even where one of them is R the language.

## Search limits are enforced in Python, around the tool
- **Context:** the model chooses each search, but the target, the per-round limit and the call budget must hold whatever it asks for.
- **Options:** state the limits in the prompt only; enforce them inside the tool; enforce them in the `tools` node.
- **Chosen:** the `tools` node runs one search at a time through `ToolNode`, skips the rest once the target or limit is reached, and strips `what_exclude` and `category` from the first search. `--max-calls` is a ceiling on the call ledger, so retries count.
- **Trade-off:** searches no longer run in parallel. The call ceiling is held in the process, which suits the CLI and not a shared server.

## The headline count comes only from the first round
- **Context:** later rounds widen the place or the age window, so their totals answer a different question.
- **Chosen:** the headline is the total of a first-round search for the main title, in the requested place, 30 days, unfiltered. If no such search returns data, the headline is unavailable rather than borrowed from another search.
- **Trade-off:** a replay miss on that one search leaves the brief without a headline figure.

## Python sets the place and age window on every search
- **Context:** broadening changes the plan, but a model could still search the old place, and the brief would then claim a widening that never happened.
- **Options:** tell the model in the prompt; override the place and age in the `tools` node.
- **Chosen:** the `tools` node writes `where`, `country`, `max_days_old` and the state fields from the plan into every call. The model chooses titles, pages and filters.
- **Trade-off:** the model cannot try a different place or age on its own, even if that would help.

## Insights are built in their own pure module
- **Context:** turning metrics into sentences is long, and it should be testable without the graph.
- **Options:** inside the brief node; in `metrics.py`; a module of its own.
- **Chosen:** `insights.py` builds every insight, recommendation and the outlook. The `compute_metrics` node only calls it, and `write_brief` adds the model's two pieces of prose.
- **Trade-off:** one more module.

## A title variant must be the same job
- **Context:** in a test run the planner listed "Business Analyst" as a variant of "Data Analyst", and the title rule then counted business analysts as relevant.
- **Options:** filter the planner's variants in Python; tighten the instruction.
- **Chosen:** the planner is told to give only other names for the same job, with that example.
- **Trade-off:** it relies on the model following the instruction. The excluded titles in the run notes and the searches made are the check.

## Replay uses the saved spelling of the same city
- **Context:** Python now sets the place on every search, taken from the planner. Replay matches exact text, so a plan saying "Bengaluru" or "India" would miss searches saved as "Bangalore" or country-wide.
- **Options:** let the model set the place again; match places loosely in the recorder; settle the text once in `plan_search`.
- **Chosen:** a country name becomes an empty place, and in replay mode a saved search's spelling is adopted when the city alias map says it is the same city. Live mode keeps the planner's spelling. The recorder still matches exactly.
- **Trade-off:** only the listed aliases are recognised. Any other spelling is still reported as a miss.

## Only an invalid reply is retried on the same model
- **Context:** each structured call used to be retried on any error, so a spent quota was asked for twice before the chain moved on.
- **Options:** retry every error; retry only replies that fail validation.
- **Chosen:** one retry for `OutputParserException` and `ValidationError`. Any other error goes to the next model.
- **Trade-off:** a one-off server error moves to the next model at once, beyond the client's own single retry.

## The rate limiter is built on first use and allows no burst
- **Context:** `LLM_RPM` comes from `.env`, which the CLI loads after importing the model factory. The primary allows 15 requests a minute.
- **Options:** read `LLM_RPM` on import; build the limiter when the first model is made.
- **Chosen:** built on first use, with a bucket of one, so calls are spaced evenly, parallel batches included.
- **Trade-off:** at 12 a minute, each call after the first can wait up to 5 seconds.

## The model log is a callback that writes into state
- **Context:** run notes must say which model answered every call, and the batch calls run in parallel.
- **Options:** one global list; a graph-wide callback in the CLI; a callback per call whose result the node returns.
- **Chosen:** nodes call `llm.ask`, which records `{node, model}`; the entries are appended to `models_used` by a reducer. It works the same from the CLI and a web app.
- **Trade-off:** only answered calls are listed. A model that failed shows up as the fallback that answered in its place.

## An identical search never runs twice in a run
- **Context:** a model sometimes asks for a search it has already made, which costs a live call and returns postings we have.
- **Options:** tell the model in the prompt; cache inside the tool; check in the `tools` node.
- **Chosen:** the `tools` node builds the exact request the tool would send and replies "Already searched: see earlier result." to a repeat, whether the first one succeeded, missed or failed. A repeat does not count against the search limit. Two turns in a row that run nothing end the round, so a model cannot loop.
- **Trade-off:** a search that failed is not tried again in the same run, beyond the retries inside the call.

## A widened search lowers demand and outlook confidence
- **Context:** after broadening, the demand insight was labelled with the city although its evidence included postings from outside it, and the outlook ignored the wider-area drop.
- **Options:** drop a level whenever any posting is outside the place; only when broadening widened the area; count only city postings as evidence.
- **Chosen:** when the search was widened and postings lie outside the place, the demand insight names the wider area and drops one level. The outlook drops one level when its signals come from the wider area.
- **Trade-off:** nearby postings that Adzuna returns for an ordinary city search stay under the city's name; the insight text says how many are in the city itself.

## Python fallbacks live in one module and are listed in the run notes
- **Context:** any model step can fail on every model in the chain.
- **Options:** let the run fail; a fallback written inside each node; one module of plain rules.
- **Chosen:** `fallbacks.py` holds the rules and each node records their use under "Fallback" in the run notes. If the search model fails, Python searches page 1 of the first planned title not yet searched and ends the round, so the model that just failed is not asked again. Only an error's type is recorded.
- **Trade-off:** a fallback brief is cruder: no title variants, and a place outside a short list of US and UK cities is assumed to be in India.

## Searching stops after two failed searches
- **Context:** a search that fails has already been retried, so it can cost three of the 25 live calls. Three rounds during an outage could spend the whole budget.
- **Options:** keep trying each search; stop at the first failure; stop at the second.
- **Chosen:** after two failed searches Python makes no more, skips broadening and writes the brief from what it has, or a "no data" brief.
- **Trade-off:** a brief can be cut short by two one-off errors.

## A request with no job role ends the run on its own edge
- **Context:** an empty or numbers-only request cannot be searched, and there is no model to ask when the clarity check fails.
- **Options:** search the request text anyway; raise an exception; route to `END` with a message.
- **Chosen:** `assess_clarity` sets `stop_reason` and a conditional edge goes to `END`. The CLI prints the message and exits with an error.
- **Trade-off:** every interface has to check `stop_reason` before reading the brief.

## A technology in the job title must be in every variant
- **Context:** a real planner listed "Systems Engineer" for "Rust developer", which would count every systems engineer as a Rust developer.
- **Options:** a Python check on the variants; a tighter instruction.
- **Chosen:** the planning and broadening prompts say so, with examples. A Python check would also throw out true variants such as "MIS Executive".
- **Trade-off:** it relies on the model. For a broad title such as "General Manager" it still lists neighbouring jobs like "Branch Manager"; the searches in the run notes show this.

## The README diagram is generated, restyled and labelled
- **Context:** LangGraph's default Mermaid styling is pale fill with faint text, unreadable on GitHub's dark background, and the pasted diagram could drift from the code.
- **Options:** hand-written Mermaid; the raw output; a script that cleans the raw output.
- **Chosen:** `scripts/update_graph_diagram.py` removes LangGraph's config block and styles, adds the `neutral` theme and writes the README between two markers. A test fails when the README is out of date. The two routing edges are mapped from labels in `graph.py`, so the diagram shows them.
- **Trade-off:** the script depends on the shape of `draw_mermaid()`'s output, and the routing functions return labels instead of node names.

## A search refused by the call limit is not a failure
- **Context:** a search refused by `--max-calls` or the call ledger counted towards the two failed searches, so a capped run said searching had stopped although Adzuna was fine.
- **Options:** count it as a failure; give it its own status.
- **Chosen:** the tool returns the status `budget`. It never counts towards the stop, and the run notes list it under "Not run, call limit reached".
- **Trade-off:** after the limit is reached the model may still ask for searches, up to the round's cap, because a saved one can still answer.

## The outlook reads seniority from job titles only
- **Context:** on the recorded Data Analyst, Bangalore postings the model tagged 22 to 25 of 50 with a level. The senior share is scored only when at least half state one, so identical data came out Favourable in one run and Competitive in the next.
- **Options:** keep the model's tags and document the instability; change the threshold; read seniority from the title in Python.
- **Chosen:** the outlook scores only what the title says (senior, sr, lead; junior, jr), so the same postings always get the same label. The model still extracts seniority, which is reported beside pay as the level mix and is not scored.
- **Trade-off:** a level stated only in the description is ignored, and few titles state one (16 of 50 here), so the senior signal will rarely score. It narrows "the LLM extracts seniority" to reporting.

## City searches state a 30 km radius
- **Context:** Adzuna documents a default `distance` of 5 km, and 65 titled Data Analyst postings in 30 days looked low for Bangalore, so the search was suspected of covering only its centre.
- **Options:** keep the default; `distance`; the `location0`/`location1`/`location2` hierarchy.
- **Chosen:** every search with a city sends `distance=30`, set by Python like the age window, and the brief and run notes say "within 30 km of" the city. `distance` is documented and needs no spelling of Adzuna's areas. State and country searches send none.
- **Result:** the radius was not the cause. At 30 km Adzuna reports the same 65 and the same first page, and some postings returned both times lie beyond 5 km. For Bangalore it appears to match its own area tag. The parameter is kept so the request says what it covers, and in case a smaller city behaves differently.
- **Trade-off:** "within 30 km" describes what was asked for, not a boundary Adzuna has been seen to apply. A state named in the request is also searched as a circle around its centre.

## Deeper pages of the main title come before other titles
- **Context:** in the first recording the second call went to a title variant that returned one posting, leaving 15 main-title postings unfetched.
- **Options:** keep variants second; fetch the pages in Python; tell the model.
- **Chosen:** the search instructions put the main title's next pages first, and a tool reply says when there is one. The model still chooses each search.
- **Trade-off:** variants are searched less, and only the instruction holds the order.

## Seniority is stored, never searched
- **Context:** an answer of "Senior" put the word into the role, and all three searches asked Adzuna for "Senior Rust Developer" in the title, which hides adverts that do not state a level.
- **Options:** ask the model not to; strip level words in Python; search both forms.
- **Chosen:** Python strips them from the role, the planned and added titles and each search call. The level stays in the request and is shown beside the pay line's level mix. Searching ignores it, as the relevance rule already did.
- **Trade-off:** the figures cover all levels of the job. "Lead" is removed only as a first word, so "Team Lead" survives and "Data Lead" is searched as written.

## A retry starts with a title not yet tried
- **Context:** in the niche run, with one search per round, all three rounds searched the same title, which had found nothing. A wider window or place made each request differ, so the repeat guard let them through.
- **Options:** tell the model; refuse the call and let it choose again; set the title in Python.
- **Chosen:** Python sets the title of a retry's first search: the untried title with the fewest words. Later searches are the model's, except titles that found nothing. A refusal would cost a model turn, and two refusals end a round with nothing searched.
- **Trade-off:** the model does not choose that one title, only the list it comes from. A title with no posting in the city is not tried statewide, although one might exist there.

## A named state is searched as an area
- **Context:** the 30 km radius went to every search with a place, so "Texas" would have been a circle around the middle of the state.
- **Options:** the radius everywhere; `where` without a radius (Adzuna still defaults to 5 km); `location0`/`location1`.
- **Chosen:** the planner says whether the place is a city. A state is sent as `location0`/`location1`, as a widened state already is.
- **Trade-off:** this relies on the planner's answer. The statewide `location0`/`location1` form is **untested live**: the one such search recorded so far (Kerala, for a niche title) returned nothing, so it has never been seen to return a posting.

## The search that found a posting says where it is
- **Context:** the Texas run searched within 30 km of Austin, but only 28 of 90 postings named Austin. Pay, skills and employers used those 28 and were labelled "Austin", an area never searched by itself.
- **Options:** judge every posting by its location; count everything the search for the place returned; keep a list of towns within the radius.
- **Chosen:** postings from a search for the place asked for are in the requested place. The job's own location decides only for postings from a search widened to a state or country. A wider figure is named after the search that returned the postings, so a widening that never ran names nothing.
- **Trade-off:** this trusts Adzuna's radius. A posting it returns from further away counts as local.

## The outlook reason is the score written out
- **Context:** a reason saying demand "remains strong" sat beside a Favourable label, which means hiring looks easy. Only its numbers were checked.
- **Options:** template only; check the model's label; also check its numbers against the score.
- **Chosen:** Python writes each signal with its value and points, and the total. The model may reword it, but it is kept only if it names that label and no other and has the same numbers in the same order.
- **Trade-off:** the wording stays close to the template, and a harmless reordering is rejected.

## A regenerated sample reuses the live run's questions
- **Context:** regenerating the Texas brief from saved responses asked the model to clarify again, and it worded the questions differently from those the recruiter saw.
- **Options:** keep the new wording; edit `questions.md` by hand; cache the model's answers; give the replay the recorded clarification.
- **Chosen:** `--answers-from <brief.json>` seeds the questions, answers, assumptions and request reading. The run notes now record that reading (`hiring_request`). `assess_clarity` calls no model, and `questions.md` says the brief was regenerated.
- **Trade-off:** a seeded run does not pause, so it shows the recorded exchange and does not exercise the interrupt.

## Python writes the outlook reason
- **Context:** this replaces "The outlook reason is the score written out". The check could verify the model's label and numbers, not whether the sentence read well: the Send demo passed with "The 459 matching postings add (1 pt)".
- **Options:** tighten the prompt again; template only.
- **Chosen:** template only, worded to be read: "Score 3 of 5 (higher = harder to hire): 459 postings in 30 days (+1), ...". The model writes just the summary.
- **Trade-off:** every reason has the same shape.

## The web app keeps only the run's thread_id between reruns
- **Context:** Streamlit runs the whole script again after every click.
- **Options:** run the graph on each rerun; keep the graph's state in the session; keep the graph and `MemorySaver` cached and only the `thread_id` in the session.
- **Chosen:** the last. The graph runs only when a form is submitted, and a pause is read from the checkpointer. Recorded requests carry the settings they were recorded with, or replay would miss. A live run from the page may send at most 4 requests.
- **Trade-off:** restarting the server forgets paused runs, and the live cap is shared by everyone using one server.

## The web page is built from HTML cards around ordinary Streamlit widgets
- **Context:** the page should look like the mockups in `docs/design/`, which Streamlit's own components cannot reproduce, and several figures on it (median, per-skill and per-employer counts, adverts in the last week) exist only inside sentences in the brief.
- **Options considered:** restyle `st.markdown` of `brief.md`; a custom front end; static parts as escaped HTML with `st.html`, widgets kept for anything a user clicks. For the figures: add them to `MarketBrief`; recompute them in the page; keep them beside the other metrics in the graph's state.
- **Chosen:** HTML cards (`scout/web_view.py`) and one stylesheet (`scout/web_style.css`). `insights.display_figures` computes the card figures with the same functions and area choice as the insights, into `metrics` only, so `brief.json` and `brief.md` are unchanged.
- **Trade-off:** the stylesheet leans on Streamlit's internal `data-testid` names, so a Streamlit upgrade can shift the layout; the version is pinned.

## Optional plan approval, as a second interrupt
- **Context:** this replaces "Scope: no plan approval or Store" for the plan pause; the Store stays cut. The model picks the title variants and every match counts as the role, so a drifted title widens every figure.
- **Options:** tighten the planner prompt again; always pause after planning; pause only when asked.
- **Chosen:** pause only when asked (`--approve-plan`, or a checkbox), so existing runs, samples and `brief.json` are unchanged. `review_plan` holds only the `interrupt()` and the state update, and `apply_plan` checks the edits in Python: level words stripped, at least one title, target at least 30, one more try, then the original plan with an assumption. A removed title is refused if the model searches it and is not re-added by broadening. The resume raises the step limit when the target is raised.
- **Trade-off:** off by default, so drift is only caught by someone who asks. The role asked for still counts if it is removed from the plan. Area, radius and date window cannot be edited, and an added title has no results in replay unless its search was recorded.

## Runs are saved in SQLite
- **Context:** `MemorySaver` lost a paused run when the program stopped. This replaces `MemorySaver` in "The web app keeps only the run's thread_id between reruns" and the earlier Streamlit entry.
- **Options:** stay in memory; `SqliteSaver`; a database server.
- **Chosen:** `SqliteSaver` in the file named by `SCOUT_DB` (default `.scout/checkpoints.db`), with `python cli.py --resume <thread_id>`. Tests of the graph keep the in-memory default. A run is finished if it has a brief or a stop reason: LangGraph writes checkpoints in the background, so after a killed process `snapshot.next` can be empty with work still to do.
- **Version (superseded, see "The SQLite package is 3.2.0"):** `langgraph-checkpoint-sqlite` is pinned to 3.1.3, not the newest 3.2.0. 3.2.0 adds a new dependency, `meteorjson`, first published the day before that release. It is listed in LangGraph's own repository, but a library that new is not worth taking on before a deadline.
- **Trade-off:** the file is never pruned (about 9 MB for the 233-posting run). The web app keeps the `thread_id` only in the browser session, so only the terminal can resume after a restart, and Streamlit Cloud's disk is erased when the app restarts.

## The SQLite package is 3.2.0
- **Context:** this corrects the version choice in "Runs are saved in SQLite". The `SqliteStore` in 3.1.3 imports `orjson` without declaring it, and `orjson` is not installed here, so the Store could not load. The reason for holding back 3.2.0 was also wrong: `meteorjson` was already installed, because `langsmith` and `langgraph-sdk`, which LangGraph depends on, require it.
- **Options:** keep 3.1.3 and also pin `orjson`; move to 3.2.0, which imports and declares `meteorjson`.
- **Chosen:** 3.2.0. It adds no library the project did not already have.
- **Trade-off:** `meteorjson` is a young library, but the project depends on it either way.

## Preferred currency in a LangGraph Store
- **Context:** the spec's stretch goal; this replaces "no ... Store" in "Scope: no plan approval or Store". The preference must outlast a run, which a checkpoint does not: it belongs to one thread.
- **Options:** a settings file; a column of our own in SQLite; a LangGraph `SqliteStore`. For rates: a live exchange-rate API; a fixed table.
- **Chosen:** `SqliteStore` in the same database, on its own connection, under `("preferences", user_id)`, read and written by `intake` through `runtime.store`. Rates are a fixed, dated table (ECB, 11 December 2026), so a replayed run gives the same figures and needs no network. Conversion happens after the figures are read, so the salary rules still see the advertised amounts. The converted pay sentence is what the summary writer is given; insights, recommendations and `salary_band` in `brief.json` stay as advertised.
- **Trade-off:** the rates go stale. `brief.json` then mixes a summary in the reader's currency with advertised figures elsewhere. The web app's id lasts one browser session, so its memory does too.


## Evidence links are built from the posting ID
- **Context:** sponsored adverts come from Adzuna as `/land/ad/<id>?se=...` redirects. Evidence links dropped the query string, so those links returned 404 (43 of the first 50 Austin postings).
- **Options:** keep the query string; build the job page from the ID.
- **Chosen:** `https://www.adzuna.<domain>/details/<id>`, built in the Adzuna normaliser for `in`, `us` and `gb`, checked by the owner for `us`. The query string is tracking data and can carry the app id, so it stays out. The two samples with redirect links had only their URLs rewritten by a script, with no model calls.
- **Trade-off:** it relies on Adzuna's address pattern. Other countries get the posting ID with no link rather than a guessed address.
