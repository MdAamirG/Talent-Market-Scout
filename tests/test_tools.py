"""Jobs layer: record, replay, misses, budget and secret scrubbing. No network is used."""

import json
from pathlib import Path

import httpx
import pytest

from scout import recorder, tools

FIXTURES = Path(__file__).parent / "fixtures"
ITEM = {
    "id": "1",
    "title": "Data Analyst",
    "company": {"display_name": "Acme"},
    "location": {"display_name": "Bangalore", "area": ["India", "Karnataka", "Bangalore"]},
    "description": "SQL and Excel",
    "created": "2026-12-01T00:00:00Z",
    "salary_is_predicted": "0",
    "salary_min": 800000,
    "redirect_url": "https://example.test/1?utm_source=my-app-id",
    "adref": "tracking-token",
}
SEARCH = {"what": "data analyst", "where": "bangalore"}


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    """Keep tests away from the real fixtures and the real call ledger."""
    monkeypatch.setattr(recorder, "FIXTURE_DIR", tmp_path)
    monkeypatch.setenv("ADZUNA_APP_ID", "my-app-id")
    monkeypatch.setenv("ADZUNA_APP_KEY", "my-app-key")
    monkeypatch.delenv("SCOUT_LIVE", raising=False)
    monkeypatch.setattr(tools._call_adzuna.retry, "sleep", lambda seconds: None)


def fake_http(monkeypatch, *statuses: int) -> list[str]:
    """Serve the given status codes in order and record which URLs were requested."""
    requested: list[str] = []
    remaining = list(statuses)

    def get(url, params=None, timeout=None):
        requested.append(url)
        status = remaining.pop(0)
        body = {"count": 1, "results": [dict(ITEM)]} if status == 200 else {}
        return httpx.Response(status, json=body)

    monkeypatch.setattr(tools.httpx, "get", get)
    return requested


def run(**args) -> tuple[str, dict]:
    message = tools.search_jobs.invoke(
        {"name": "search_jobs", "args": SEARCH | args, "id": "call-1", "type": "tool_call"}
    )
    return message.content, message.artifact


def test_live_call_is_recorded_scrubbed_and_then_replayed(monkeypatch):
    monkeypatch.setenv("SCOUT_LIVE", "1")
    requested = fake_http(monkeypatch, 200)
    _, first = run()
    saved = next(recorder.FIXTURE_DIR.glob("adzuna_*.json")).read_text()
    assert first["status"] == "live"
    assert "my-app-id" not in saved and "my-app-key" not in saved
    assert "tracking-token" not in saved

    monkeypatch.setenv("SCOUT_LIVE", "0")
    _, second = run(what="  Data   Analyst ")  # case and spacing do not matter
    assert second["status"] == "replay"
    assert second["postings"][0]["source"] == "adzuna"
    assert len(requested) == 1


def test_saved_response_is_not_fetched_again_in_live_mode(monkeypatch):
    monkeypatch.setenv("SCOUT_LIVE", "1")
    requested = fake_http(monkeypatch, 200)
    run()
    run()
    assert len(requested) == 1
    assert recorder.calls_used() == 1


def test_replay_miss_lists_saved_searches_and_never_substitutes(monkeypatch):
    monkeypatch.setenv("SCOUT_LIVE", "1")
    fake_http(monkeypatch, 200)
    run()
    monkeypatch.setenv("SCOUT_LIVE", "0")
    text, artifact = run(where="pune")
    assert artifact["status"] == "miss"
    assert artifact["postings"] == []
    assert "No saved response" in text and "where='bangalore'" in text


def test_every_retry_counts_against_the_budget(monkeypatch):
    monkeypatch.setenv("SCOUT_LIVE", "1")
    fake_http(monkeypatch, 429, 503, 200)
    _, artifact = run()
    assert artifact["status"] == "live"
    assert recorder.calls_used() == 3


def test_spent_budget_refuses_without_calling(monkeypatch):
    monkeypatch.setenv("SCOUT_LIVE", "1")
    ledger = [{}] * recorder.CALL_BUDGET
    (recorder.FIXTURE_DIR / "call_ledger.json").write_text(json.dumps(ledger))
    requested = fake_http(monkeypatch)
    text, artifact = run()
    assert artifact["status"] == "error"
    assert "budget" in text
    assert requested == []


def test_errors_never_reveal_keys(monkeypatch):
    monkeypatch.setenv("SCOUT_LIVE", "1")

    def get(url, params=None, timeout=None):
        raise httpx.ConnectError(f"failed for {url}?app_key=my-app-key")

    monkeypatch.setattr(tools.httpx, "get", get)
    text, artifact = run()
    assert artifact["status"] == "error"
    assert "my-app-key" not in text + artifact["error"]


def test_committed_fixtures_hold_no_credentials():
    for path in FIXTURES.glob("*.json"):
        text = path.read_text()
        assert "app_key" not in text, path.name
        assert "app_id=" not in text, path.name
        assert "utm_source=" not in text.replace("utm_source=REDACTED", ""), path.name
