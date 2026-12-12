"""Rewrite the graph diagram in README.md from the compiled graph, so it cannot drift from the code.

Run: python scripts/update_graph_diagram.py
"""

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))  # so that `scout` imports when this is run as a script

from scout.graph import build_graph  # noqa: E402

README = ROOT / "README.md"
START, END = "<!-- graph:start -->", "<!-- graph:end -->"
# Readable on both GitHub's light and dark backgrounds.
THEME = "%%{init: {'theme': 'neutral'}}%%"


def diagram() -> str:
    """LangGraph's Mermaid without its pale styling, which is unreadable in dark mode."""
    mermaid = build_graph().get_graph().draw_mermaid()
    # The config block must be the first thing in a diagram, so it cannot follow the theme line.
    mermaid = re.sub(r"\A---\n.*?\n---\n", "", mermaid, flags=re.DOTALL)
    lines = [
        re.sub(r":::\w+", "", line)  # references to the styles removed here
        for line in mermaid.splitlines()
        if not line.lstrip().startswith(("classDef", "style ", "linkStyle"))
    ]
    return "\n".join([THEME, *lines])


def updated(readme: str) -> str:
    """The README with the diagram between the two markers replaced."""
    block = f"{START}\n```mermaid\n{diagram()}\n```\n{END}"
    text, found = re.subn(
        f"{re.escape(START)}.*?{re.escape(END)}", lambda _: block, readme, flags=re.DOTALL
    )
    if not found:
        raise ValueError(f"README.md needs the markers {START} and {END}")
    return text


if __name__ == "__main__":
    README.write_text(updated(README.read_text()))
    print(f"Updated the graph diagram in {README.name}")
