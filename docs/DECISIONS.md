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
