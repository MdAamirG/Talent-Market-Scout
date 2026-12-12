# Write-up

## Failure modes
- **Title drift.** The model chooses the title variants, and every posting with one of them is counted
  as the role asked for. For a broad title it can add neighbouring jobs ("General Manager" picked up
  "Branch Manager"), which widens the figures. The prompt forbids this but does not prevent it; the
  searches in the run notes show which titles were used. Not fixed.
- **Partial coverage.** Adzuna covers only part of the Indian job market, so absolute counts (e.g. 65
  Data Analyst postings in Bangalore) understate real demand, and the outlook's count thresholds are
  relative to Adzuna's coverage, not the whole market.

## What's next
- Extract salaries stated only in the description snippet. Today only Adzuna's salary fields count as disclosed pay.
