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
