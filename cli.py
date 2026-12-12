"""Run the agent in a terminal: python cli.py "Data Analyst, Bangalore"."""

import argparse
import json
import logging
import os
import sys
import uuid
from pathlib import Path

from dotenv import load_dotenv
from langgraph.types import Command

from scout import llm, recorder
from scout.graph import build_graph


def setup_logging() -> None:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    # httpx logs full request URLs at INFO, and Adzuna URLs contain the keys.
    for noisy in ("httpx", "httpx2", "httpcore", "google_genai", "openai"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Talent market brief for a hiring request.")
    parser.add_argument("request", nargs="*", help='e.g. "Data Analyst, Bangalore"')
    parser.add_argument("--target", type=int, default=100, help="relevant postings (min 30)")
    parser.add_argument("--max-searches", type=int, help="searches per round, to save calls")
    parser.add_argument("--max-calls", type=int, help="live Adzuna requests in this run")
    return parser.parse_args(argv)


def main() -> None:
    args = parse_args()
    load_dotenv(Path(__file__).parent / ".env")
    setup_logging()
    if not os.getenv("GOOGLE_API_KEY"):
        sys.exit("Gemini key required: set GOOGLE_API_KEY in .env (see .env.example).")
    llm.enable_dev_cache()
    recorder.cap_this_run(args.max_calls)
    mode = "live (recording)" if recorder.live_mode() else "replay"
    used = f"{recorder.calls_used()}/{recorder.CALL_BUDGET}"
    print(f"Jobs data: {mode}. Live Adzuna calls used: {used}.")

    request = " ".join(args.request).strip() or input("Hiring request: ").strip()
    graph = build_graph()
    # The thread_id is how the checkpointer finds the paused run again.
    config = {"configurable": {"thread_id": str(uuid.uuid4())}, "recursion_limit": 80}
    start = {"request": request, "target_n": args.target, "max_searches": args.max_searches}
    result = graph.invoke(start, config)
    while "__interrupt__" in result:
        questions = result["__interrupt__"][0].value["questions"]
        answers = [input(f"\n{question}\n> ") for question in questions]
        result = graph.invoke(Command(resume=answers), config)
    print(json.dumps(result["brief"], indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
