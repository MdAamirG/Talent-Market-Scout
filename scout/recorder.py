"""Record and replay job-API responses.

Why this exists: we may only make 25 live Adzuna calls in total, and graders should not need
Adzuna keys. Every live response is saved under its exact search parameters and replayed later.
Nothing here is Adzuna-specific, so a second source can reuse it.
"""

import hashlib
import json
import os
import re
from datetime import UTC, datetime
from pathlib import Path

FIXTURE_DIR = Path(__file__).resolve().parent.parent / "tests" / "fixtures"
CALL_BUDGET = 25
_run_ceiling = CALL_BUDGET  # lowered by cap_this_run


def cap_this_run(max_calls: int | None) -> None:
    """Let one run send at most `max_calls` of the remaining requests, retries included."""
    global _run_ceiling
    _run_ceiling = CALL_BUDGET if max_calls is None else min(CALL_BUDGET, calls_used() + max_calls)


def live_mode() -> bool:
    """Live calls are opt-in, so a stray run can never spend the budget."""
    return os.getenv("SCOUT_LIVE") == "1"


def canonical(params: dict) -> dict:
    """Ignore letter case and repeated spaces. Nothing else: there is no fuzzy matching."""
    return {
        key: " ".join(value.lower().split()) if isinstance(value, str) else value
        for key, value in sorted(params.items())
    }


def fixture_path(source: str, params: dict) -> Path:
    """Readable name for humans, plus a hash because "C++" and "C#" share the same slug."""
    clean = canonical(params)
    digest = hashlib.sha256(json.dumps(clean).encode()).hexdigest()[:8]
    words = "-".join(
        str(clean.get(key, "")) for key in ("country", "title_only", "where", "location1", "page")
    )
    slug = re.sub(r"[^a-z0-9]+", "-", words).strip("-")
    return FIXTURE_DIR / f"{source}_{slug}_{digest}.json"


def load(source: str, params: dict) -> dict | None:
    """Return the saved record for exactly these parameters, or None."""
    path = fixture_path(source, params)
    return json.loads(path.read_text()) if path.exists() else None


def save(source: str, params: dict, response: dict, secrets: list[str]) -> dict:
    """Save a live response. Secrets are blanked first because Adzuna puts the app id in URLs."""
    record = {
        "source": source,
        "captured_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "params": canonical(params),
        "response": response,
    }
    text = json.dumps(record, indent=1, ensure_ascii=False)
    for secret in filter(None, secrets):
        text = text.replace(secret, "REDACTED")
    FIXTURE_DIR.mkdir(parents=True, exist_ok=True)
    fixture_path(source, params).write_text(text)
    return json.loads(text)


def saved_searches(source: str) -> list[dict]:
    """Parameters of every saved response, so a replay miss can say what is available."""
    return [
        json.loads(path.read_text())["params"]
        for path in sorted(FIXTURE_DIR.glob(f"{source}_*.json"))
    ]


def _ledger_path() -> Path:
    return FIXTURE_DIR / "call_ledger.json"


def _ledger() -> list[dict]:
    path = _ledger_path()
    return json.loads(path.read_text()) if path.exists() else []


def calls_used() -> int:
    """How many live HTTP requests have been sent, retries and failures included."""
    return len(_ledger())


def calls_left() -> int:
    """Requests this run may still send."""
    return max(0, _run_ceiling - calls_used())


def spend_call(source: str, params: dict) -> bool:
    """Count one request against the budget before sending it. False means no calls are left."""
    entries = _ledger()
    if len(entries) >= _run_ceiling:
        return False
    entries.append(
        {
            "at": datetime.now(UTC).isoformat(timespec="seconds"),
            "source": source,
            "params": canonical(params),
        }
    )
    FIXTURE_DIR.mkdir(parents=True, exist_ok=True)
    _ledger_path().write_text(json.dumps(entries, indent=1))
    return True
