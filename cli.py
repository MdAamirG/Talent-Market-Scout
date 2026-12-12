"""Run the agent in a terminal: python cli.py "Data Analyst, Bangalore"."""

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


def main() -> None:
    load_dotenv(Path(__file__).parent / ".env")
    setup_logging()
    if not os.getenv("GOOGLE_API_KEY"):
        sys.exit("Gemini key required: set GOOGLE_API_KEY in .env (see .env.example).")
    llm.enable_dev_cache()
    mode = "live (recording)" if recorder.live_mode() else "replay"
    used = f"{recorder.calls_used()}/{recorder.CALL_BUDGET}"
    print(f"Jobs data: {mode}. Live Adzuna calls used: {used}.")

    request = " ".join(sys.argv[1:]).strip() or input("Hiring request: ").strip()
    graph = build_graph()
    # The thread_id is how the checkpointer finds the paused run again.
    config = {"configurable": {"thread_id": str(uuid.uuid4())}, "recursion_limit": 40}
    result = graph.invoke({"request": request}, config)
    while "__interrupt__" in result:
        questions = result["__interrupt__"][0].value["questions"]
        answers = [input(f"\n{question}\n> ") for question in questions]
        result = graph.invoke(Command(resume=answers), config)
    print(json.dumps(result["brief"], indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
