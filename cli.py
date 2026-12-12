"""Run the agent in a terminal: python cli.py "Data Analyst, Bangalore"."""

import argparse
import json
import logging
import os
import re
import shlex
import sys
import uuid
from pathlib import Path

from dotenv import load_dotenv
from langgraph.types import Command

from scout import llm, recorder, render
from scout.graph import build_graph, recursion_limit


def setup_logging() -> None:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    # httpx logs full request URLs at INFO, and Adzuna URLs contain the keys.
    for noisy in ("httpx", "httpx2", "httpcore", "google_genai", "openai"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


def save_outputs(result: dict, out: Path, command: str) -> Path:
    """Write brief.json, brief.md and questions.md into one folder per request."""
    slug = re.sub(r"[^a-z0-9]+", "-", result["request"].lower()).strip("-") or "request"
    folder = out / slug
    folder.mkdir(parents=True, exist_ok=True)
    brief = result["brief"]
    heading = f"{result['hiring_request']['role']}, {result['metrics']['place']}"
    (folder / "brief.json").write_text(json.dumps(brief, indent=2, ensure_ascii=False) + "\n")
    (folder / "brief.md").write_text(render.to_markdown(brief, result["postings"], heading))

    asked = [
        f"- **Q:** {qa['question']}\n  **A:** {qa['answer']}" for qa in result["clarification_qa"]
    ]
    header = f"# Questions asked\n\nRequest: {result['request']}\n\nCommand: `{command}`\n\n"
    if result.get("recorded_clarification"):
        header += (
            "Regenerated from saved job responses; the questions and answers are those of the "
            "live run.\n\n"
        )
    (folder / "questions.md").write_text(header + "\n".join(asked or ["none"]) + "\n")
    return folder


def recorded_clarification(brief: Path) -> dict:
    """What an earlier run asked and was told, read from its brief.json."""
    notes = json.loads(brief.read_text())["run_notes"]
    pairs = zip(notes["questions_asked"], notes["answers_given"], strict=True)
    return {
        "hiring_request": notes["hiring_request"],
        "assumptions": notes["assumptions"],
        "clarification_qa": [{"question": q, "answer": a} for q, a in pairs],
        "clarify_rounds": 1,
    }


def typed_command(argv: list[str]) -> str:
    """The command as first run: without --answers-from, which only a regeneration adds."""
    kept = list(argv)
    if "--answers-from" in kept:
        at = kept.index("--answers-from")
        del kept[at : at + 2]
    return f"python cli.py {shlex.join(kept)}"


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Talent market brief for a hiring request.")
    parser.add_argument("request", nargs="*", help='e.g. "Data Analyst, Bangalore"')
    parser.add_argument("--target", type=int, default=100, help="relevant postings (min 30)")
    parser.add_argument("--max-searches", type=int, help="searches per round, to save calls")
    parser.add_argument("--max-calls", type=int, help="live Adzuna requests in this run")
    parser.add_argument("--out", type=Path, default=Path("out"), help="folder for the brief files")
    parser.add_argument(
        "--answers-from",
        type=Path,
        metavar="BRIEF_JSON",
        help="reuse the questions and answers of an earlier run instead of asking",
    )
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
    config = {
        "configurable": {"thread_id": str(uuid.uuid4())},
        "recursion_limit": recursion_limit(args.target, args.max_searches),
    }
    start = {"request": request, "target_n": args.target, "max_searches": args.max_searches}
    if args.answers_from:
        start["recorded_clarification"] = recorded_clarification(args.answers_from)
    result = graph.invoke(start, config)
    while "__interrupt__" in result:
        questions = result["__interrupt__"][0].value["questions"]
        answers = [input(f"\n{question}\n> ") for question in questions]
        result = graph.invoke(Command(resume=answers), config)
    if result.get("stop_reason"):
        sys.exit(result["stop_reason"])
    folder = save_outputs(result, args.out, typed_command(sys.argv[1:]))
    print("\n" + (folder / "brief.md").read_text())
    print(f"Saved brief.json, brief.md and questions.md in {folder}/")


if __name__ == "__main__":
    main()
