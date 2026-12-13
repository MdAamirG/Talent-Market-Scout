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

from scout import checkpoints, currency, llm, recorder, render
from scout.graph import build_graph, limit_for_reply, recursion_limit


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
    brief_json, brief_md = render.files(result)
    (folder / "brief.json").write_text(brief_json)
    (folder / "brief.md").write_text(brief_md)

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
    parser.add_argument(
        "--resume",
        metavar="THREAD_ID",
        help="continue a saved run; its request and settings come from the saved state",
    )
    parser.add_argument(
        "--user", default="local", help="whose saved preferences to use (default: local)"
    )
    parser.add_argument(
        "--currency",
        type=str.upper,
        choices=currency.CURRENCIES,
        help="show pay in this currency, and remember it for --user",
    )
    parser.add_argument("--target", type=int, default=100, help="relevant postings (min 30)")
    parser.add_argument("--max-searches", type=int, help="searches per round, to save calls")
    parser.add_argument("--max-calls", type=int, help="live Adzuna requests in this run")
    parser.add_argument(
        "--approve-plan",
        action="store_true",
        help="pause after planning so you can edit the titles and target before any search",
    )
    parser.add_argument("--out", type=Path, default=Path("out"), help="folder for the brief files")
    parser.add_argument(
        "--answers-from",
        type=Path,
        metavar="BRIEF_JSON",
        help="reuse the questions and answers of an earlier run instead of asking",
    )
    args = parser.parse_args(argv)
    if args.resume and args.request:
        parser.error("--resume continues a saved run, so it takes no request")
    if args.resume and args.currency:
        parser.error("--currency is chosen when a run starts; a resumed run keeps its own")
    return args


def ask_about_plan(plan: dict) -> dict:
    """Show the plan and collect the edits. Enter at every prompt approves it as it is."""
    if plan["problem"]:
        print(f"\nThose edits could not be used: {plan['problem']}. One more try.")
    print("\nSearch plan (nothing has been searched yet)")
    for number, title in enumerate(plan["titles"], 1):
        print(f"  {number}. {title}")
    radius = f"{plan['radius_km']} km" if plan["radius_km"] else "none"
    print(f"  Area: {plan['area']} (radius: {radius})")
    print(f"  Postings from the last {plan['max_days_old']} days, target {plan['target_n']}")
    print(
        f"'{plan['role']}' always counts, even if removed. Press Enter to keep things as they are."
    )
    removed = {int(n) for n in re.findall(r"\d+", input("Numbers of titles to remove\n> "))}
    titles = [title for number, title in enumerate(plan["titles"], 1) if number not in removed]
    # One per line, because a job title may contain a comma.
    while added := input("Title to add (empty to finish)\n> ").strip():
        titles.append(added)
    target = input(f"Target [{plan['target_n']}]\n> ").strip()
    return {"titles": titles, "target_n": target or plan["target_n"]}


def resume_command(thread_id: str) -> str:
    return f"python cli.py --resume {thread_id}"


def saved_run(graph, config: dict) -> dict:
    """Where an earlier process left this run: at a pause, part way through, or finished."""
    snapshot = graph.get_state(config)
    values = snapshot.values
    if snapshot.created_at is None:  # no checkpoint under this id
        thread_id = config["configurable"]["thread_id"]
        sys.exit(f"No saved run '{thread_id}' in {checkpoints.db_path()}.")
    target, searches = values.get("target_n", 100), values.get("max_searches")
    config["recursion_limit"] = recursion_limit(target, searches)
    if snapshot.interrupts:
        return values | {"__interrupt__": snapshot.interrupts}
    if "brief" in values or values.get("stop_reason"):
        return values
    # Stopped part way: None means carry on from the last checkpoint. `snapshot.next` cannot
    # tell us this: it is empty if the process died after a step's results were saved but
    # before the next checkpoint was written.
    return graph.invoke(None, config)


def answer_pauses(graph, config: dict, result: dict) -> dict:
    """Ask whatever the graph paused on and resume it, until it ends."""
    while "__interrupt__" in result:
        thread_id = config["configurable"]["thread_id"]
        print(f"\nPaused and saved. To continue later: {resume_command(thread_id)}")
        paused = result["__interrupt__"][0].value
        if "plan" in paused:
            reply = ask_about_plan(paused["plan"])
            limit = limit_for_reply(reply, result["target_n"], result.get("max_searches"))
            config = config | {"recursion_limit": limit}
        else:
            reply = [input(f"\n{question}\n> ") for question in paused["questions"]]
        result = graph.invoke(Command(resume=reply), config)
    return result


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

    saver = checkpoints.sqlite_checkpointer()
    graph = build_graph(saver, checkpoints.sqlite_store(saver))
    # The thread_id is how the checkpointer finds the paused run again.
    thread_id = args.resume or str(uuid.uuid4())
    config = {
        "configurable": {"thread_id": thread_id},
        "recursion_limit": recursion_limit(args.target, args.max_searches),
    }
    start = None
    if not args.resume:
        request = " ".join(args.request).strip() or input("Hiring request: ").strip()
        start = {
            "request": request,
            "target_n": args.target,
            "max_searches": args.max_searches,
            "approve_plan": args.approve_plan,
            "user_id": args.user,
            "currency": args.currency,
        }
        if args.answers_from:
            start["recorded_clarification"] = recorded_clarification(args.answers_from)
        print(f"Run {thread_id}")
    try:
        result = graph.invoke(start, config) if start else saved_run(graph, config)
        result = answer_pauses(graph, config, result)
    except (KeyboardInterrupt, EOFError):
        sys.exit(f"\nStopped. The run is saved; continue with: {resume_command(thread_id)}")
    if result.get("stop_reason"):
        sys.exit(result["stop_reason"])
    folder = save_outputs(result, args.out, typed_command(sys.argv[1:]))
    print("\n" + (folder / "brief.md").read_text())
    print(f"Saved brief.json, brief.md and questions.md in {folder}/")


if __name__ == "__main__":
    main()
