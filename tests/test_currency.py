"""The preferred currency: converted pay, and a memory that lasts across runs."""

import copy

import pytest
from langchain_core.messages import AIMessage

import cli
from scout import checkpoints, currency, insights, recorder, render, web_view
from scout.graph import build_graph
from tests.test_graph import (  # noqa: F401
    ITEM,
    SEARCH,
    assessment,
    done,
    saved_search,
    search_call,
    use_script,
)

PAY = [1_000_000, 1_100_000, 1_200_000, 1_300_000, 1_400_000]  # rupees a year


@pytest.fixture(autouse=True)
def paid_postings(saved_search):  # noqa: F811
    """Five postings that disclose pay, so there is a median and a band."""
    adverts = [
        ITEM
        | {
            "id": str(n),
            "company": {"display_name": f"Acme {n}"},
            "salary_min": pay,
            "salary_max": pay,
        }
        for n, pay in enumerate(PAY)
    ]
    recorder.save("adzuna", SEARCH, {"count": 7, "results": adverts}, [])


def a_new_process(path):
    saver = checkpoints.sqlite_checkpointer(path)
    return build_graph(saver, checkpoints.sqlite_store(saver))


def run(graph, monkeypatch, thread: str, **given) -> dict:
    turns = [AIMessage(content="", tool_calls=[search_call(1)]), done()]
    use_script(monkeypatch, [assessment(clear=True)], turns)
    config = {"configurable": {"thread_id": thread}, "recursion_limit": 40}
    return graph.invoke({"request": "Data Analyst, Bangalore"} | given, config)


def test_a_saved_currency_is_used_by_a_later_run(tmp_path, monkeypatch):
    path = tmp_path / "memory.db"
    first = a_new_process(path)
    result = run(first, monkeypatch, "one", user_id="ana", currency="USD")
    assert result["brief"]["run_notes"]["currency"]["source"] == "request"
    first.checkpointer.conn.close()
    first.store.conn.close()

    second = a_new_process(path)  # a new graph on the same database
    brief = run(second, monkeypatch, "two", user_id="ana")["brief"]
    assert brief["run_notes"]["currency"] == {
        "code": "USD",
        "source": "memory",
        "pay_currency": "INR",
    }
    assert brief["pay_conversion"]["to_currency"] == "USD"

    other = run(second, monkeypatch, "three", user_id="ben")["brief"]  # another user's memory
    assert "currency" not in other["run_notes"] and "pay_conversion" not in other

    changed = run(second, monkeypatch, "four", user_id="ana", currency="GBP")["brief"]
    assert changed["pay_conversion"]["to_currency"] == "GBP"
    after = run(second, monkeypatch, "five", user_id="ana")["brief"]
    assert after["run_notes"]["currency"]["code"] == "GBP"


def test_brief_json_keeps_the_advertised_figures(tmp_path, monkeypatch):
    graph = a_new_process(tmp_path / "memory.db")
    plain = run(graph, monkeypatch, "one", user_id="ana")["brief"]
    result = run(graph, monkeypatch, "two", user_id="ana", currency="USD")
    brief = result["brief"]
    assert brief["insights"] == plain["insights"]
    assert brief["recommendations"] == plain["recommendations"]
    assert brief["recommendations"]["salary_band"]["p25"] == 1_100_000

    conversion = brief["pay_conversion"]
    assert conversion["rate"] == pytest.approx(1 / 92.42)
    assert conversion["salary_band"]["p25"] == pytest.approx(1_100_000 / 92.42)
    assert conversion["salary_band"]["text"] == "$11,902 to $14,066 a year"
    assert "median $12,984 a year" in conversion["pay_text"]

    markdown = render.files(result)[1]
    assert (
        "$11,902 to $14,066 a year (converted at fixed rates as of 11 Dec 2026; "
        "as advertised: ₹11.0 lakh to ₹13.0 lakh a year)" in markdown
    )
    assert "Currency: USD (from the request); adverts pay in INR" in markdown
    page = web_view.dashboard(result)
    assert "$12,984" in page and "$12k–$14k" in page
    assert "converted at fixed rates as of 11 Dec 2026" in page and "₹" not in page


def test_the_advertised_currency_needs_no_conversion(tmp_path, monkeypatch):
    graph = a_new_process(tmp_path / "memory.db")
    brief = run(graph, monkeypatch, "one", currency="INR")["brief"]
    assert "pay_conversion" not in brief
    assert brief["run_notes"]["currency"]["pay_currency"] == "INR"


def test_the_summary_is_written_from_the_converted_pay(tmp_path, monkeypatch):
    from scout.nodes.brief import _facts

    graph = a_new_process(tmp_path / "memory.db")
    result = run(graph, monkeypatch, "one", currency="EUR")
    facts = _facts(result, result["metrics"])
    assert "€" in facts and "₹" not in facts


def test_without_a_store_nothing_is_remembered(monkeypatch):
    graph = build_graph()
    assert run(graph, monkeypatch, "one", currency="USD")["currency"] == "USD"
    assert run(graph, monkeypatch, "two")["currency"] is None


def test_a_user_id_may_contain_a_dot(tmp_path, monkeypatch):
    graph = a_new_process(tmp_path / "memory.db")
    run(graph, monkeypatch, "one", user_id="ana.k", currency="USD")
    assert run(graph, monkeypatch, "two", user_id="ana.k")["currency_source"] == "memory"


def test_converting_leaves_the_figures_given_to_it_alone():
    figures = {"1": 100.0}
    before = copy.deepcopy(figures)
    areas = insights.Areas([], "Pune", {"country": "in", "radius_km": 30})
    insights.convert_pay(areas, figures, {}, "INR", "USD", 0, None)
    assert figures == before


@pytest.mark.parametrize(
    ("value", "code", "text"),
    [(1_250_000, "INR", "₹12.5 lakh"), (126_000, "USD", "$126,000"), (9_500, "EUR", "€9,500")],
)
def test_money_is_written_by_currency(value, code, text):
    assert currency.money(value, code) == text


def test_the_cli_flags():
    args = cli.parse_args(["Data Analyst, Pune", "--currency", "usd", "--user", "ana"])
    assert (args.currency, args.user) == ("USD", "ana")
    assert cli.parse_args([]).user == "local"
    for bad in (["--currency", "XYZ"], ["--resume", "abc", "--currency", "USD"]):
        with pytest.raises(SystemExit):
            cli.parse_args(bad)
