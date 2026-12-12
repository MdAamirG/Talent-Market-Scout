"""The README's graph diagram is generated, so it must match the code."""

from scripts.update_graph_diagram import README, diagram, updated


def test_readme_diagram_matches_the_graph():
    text = README.read_text()
    assert updated(text) == text, "run: python scripts/update_graph_diagram.py"


def test_diagram_labels_both_routing_decisions_and_has_no_pale_styles():
    mermaid = diagram()
    assert mermaid.startswith("%%{init: {'theme': 'neutral'}}%%\ngraph TD;")
    assert "classDef" not in mermaid and ":::" not in mermaid
    for label in ("clear", "unclear", "too few", "enough or retries used"):
        assert f"&nbsp;{label}&nbsp;" in mermaid
