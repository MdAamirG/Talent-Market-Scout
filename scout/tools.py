"""The jobs search tool the model calls.

A second source (JSearch) would be another @tool here with its own to_posting function.
"""

import logging
import os

import httpx
from langchain_core.tools import tool
from tenacity import (
    RetryCallState,
    retry,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential,
)

from scout import recorder
from scout.schemas import Posting

logger = logging.getLogger(__name__)

SOURCE = "adzuna"
SITE_DOMAINS = {"in": "in", "us": "com", "gb": "co.uk"}  # www.adzuna.<domain>
RESULTS_PER_PAGE = 50  # the maximum, so each of our few live calls returns as much as possible
BASE_URL = "https://api.adzuna.com/v1/api/jobs"
# From Adzuna's docs page and from recorded responses, so no live call is spent listing them.
CATEGORIES = (
    "it-jobs",
    "accounting-finance-jobs",
    "engineering-jobs",
    "scientific-qa-jobs",
    "customer-services-jobs",
    "teaching-jobs",
    "consultancy-jobs",
    "hospitality-catering-jobs",
    "energy-oil-gas-jobs",
    "pr-advertising-marketing-jobs",
    "hr-jobs",
)
# Order in which a search is shown in tool messages and run notes.
SHOWN = (
    "title_only",
    "where",
    "location0",
    "location1",
    "distance",
    "country",
    "page",
    "max_days_old",
    "what_exclude",
    "category",
)


class SearchFailed(Exception):
    """A search that cannot be answered; the message is safe to show the model and the user."""


class BudgetSpent(SearchFailed):
    """Refused by our own call limit before anything was sent, so it says nothing about Adzuna."""


class _Retryable(SearchFailed):
    """Rate limits, server errors and timeouts are worth another try."""


def job_page(posting_id: str, country: str) -> str | None:
    """The advert's page on Adzuna, built from its ID.

    redirect_url is not used: sponsored adverts come as /land/ad/ redirects, which return 404
    once their tracking query string is removed. A country with no known site gets no link.
    """
    domain = SITE_DOMAINS.get(country.lower())
    return f"https://www.adzuna.{domain}/details/{posting_id}" if domain else None


def to_posting(item: dict, country: str) -> Posting:
    """Normalise one raw Adzuna result (field names checked against a real response)."""
    location = item.get("location") or {}
    return Posting(
        source=SOURCE,
        id=str(item["id"]),
        title=item.get("title") or "",
        company=(item.get("company") or {}).get("display_name"),
        location=location.get("display_name"),
        area=location.get("area") or [],
        description=item.get("description") or "",
        created=item.get("created"),
        salary_min=item.get("salary_min"),
        salary_max=item.get("salary_max"),
        salary_is_predicted=str(item.get("salary_is_predicted")) == "1",
        contract_time=item.get("contract_time"),
        url=job_page(str(item["id"]), country),
        category=(item.get("category") or {}).get("label"),
    )


def _no_calls_left(_state: RetryCallState) -> bool:
    """Never retry into a spent limit, so that the failure which did happen is the one reported."""
    return recorder.calls_left() == 0


@retry(
    retry=retry_if_exception_type(_Retryable),
    stop=stop_after_attempt(3) | _no_calls_left,
    wait=wait_exponential(min=1, max=8),
    reraise=True,
)
def _call_adzuna(params: dict, app_id: str, app_key: str) -> dict:
    """One live request. Every attempt, including retries, is counted against the budget.

    Error messages never include the URL or the underlying exception, which contain the keys.
    """
    if not recorder.spend_call(SOURCE, params):
        raise BudgetSpent("the live call budget or this run's call limit is used up")
    filters = {k: v for k, v in params.items() if k not in ("country", "page") and v != ""}
    query = {"app_id": app_id, "app_key": app_key} | filters
    url = f"{BASE_URL}/{params['country']}/search/{params['page']}"
    try:
        response = httpx.get(url, params=query, timeout=30)
    except httpx.TransportError as error:
        raise _Retryable(f"network error ({type(error).__name__})") from None
    if response.status_code == 429 or response.status_code >= 500:
        raise _Retryable(f"Adzuna returned HTTP {response.status_code}")
    if response.status_code != 200:
        raise SearchFailed(f"Adzuna returned HTTP {response.status_code}")
    try:
        body = response.json()
    except ValueError:
        raise SearchFailed("Adzuna returned something that is not JSON") from None
    for item in body.get("results", []):
        item.pop("adref", None)  # per-search tracking token; we have no use for it
    return body


def _fetch(params: dict) -> tuple[str, dict]:
    """Return (status, record). A saved response always wins, even in live mode."""
    record = recorder.load(SOURCE, params)
    if record:
        return "replay", record
    if not recorder.live_mode():
        raise LookupError
    app_id, app_key = os.getenv("ADZUNA_APP_ID", ""), os.getenv("ADZUNA_APP_KEY", "")
    if not (app_id and app_key):
        raise SearchFailed("SCOUT_LIVE=1 needs ADZUNA_APP_ID and ADZUNA_APP_KEY")
    body = _call_adzuna(params, app_id, app_key)
    return "live", recorder.save(SOURCE, params, body, [app_id, app_key])


def describe(params: dict) -> str:
    """One line per search, used in tool messages and run notes."""
    return ", ".join(f"{key}={params[key]!r}" for key in SHOWN if key in params)


def saved_search_lines() -> str:
    """The searches replay mode can answer. Records made with older parameters are left out."""
    saved = [p for p in recorder.saved_searches(SOURCE) if "title_only" in p]
    return "\n".join(f"- {describe(p)}" for p in saved) or "- none"


def _miss_message(params: dict) -> str:
    """Say what is saved so the model can choose again. We never substitute a similar search."""
    return (
        f"No saved response for {describe(params)}. Saved searches:\n{saved_search_lines()}\n"
        "Only use a saved search if it matches the requested role and place."
    )


def search_params(
    title: str,
    where: str = "",
    country: str = "in",
    page: int = 1,
    max_days_old: int = 30,
    what_exclude: str = "",
    category: str = "",
    location0: str = "",
    location1: str = "",
    distance: int = 0,
) -> dict:
    """The exact request these arguments make. It names the fixture and spots repeated searches."""
    params = {
        "title_only": title,
        "where": "" if location0 else where,  # location0 and location1 replace where
        "country": country.lower(),
        "page": page,
        "max_days_old": max_days_old,
        "results_per_page": RESULTS_PER_PAGE,
    }
    optional = {
        "what_exclude": what_exclude,
        "category": category if category in CATEGORIES else "",
        "location0": location0,
        "location1": location1,
        "distance": distance if params["where"] else 0,  # a radius needs a place to centre on
    }
    # Unused options stay out, so they never change which saved response matches.
    return params | {key: value for key, value in optional.items() if value}


@tool(response_format="content_and_artifact")
def search_jobs(
    title: str,
    where: str = "",
    country: str = "in",
    page: int = 1,
    max_days_old: int = 30,
    what_exclude: str = "",
    category: str = "",
    location0: str = "",
    location1: str = "",
    distance: int = 0,
) -> tuple[str, dict]:
    """Search current job postings by job title.

    Args:
        title: words that must be in the job title, e.g. "data analyst"
        where: city or region, e.g. "bangalore"; empty string searches the whole country
        country: two-letter country code, e.g. in, us, gb
        page: results page, 50 postings per page, starting at 1
        max_days_old: only postings newer than this many days
        what_exclude: space-separated words to exclude, only to remove obvious noise
        category: category tag to narrow an ambiguous title, e.g. "it-jobs"
        location0: country name, only when searching a whole state, e.g. "India"
        location1: state name, only when searching a whole state, e.g. "Kerala"
        distance: kilometres around where; set by the program
    """
    # The model reads the text; the artifact carries the postings into state without
    # spending tokens on 50 descriptions.
    params = search_params(
        title,
        where,
        country,
        page,
        max_days_old,
        what_exclude,
        category,
        location0,
        location1,
        distance,
    )
    artifact = {
        "search": describe(params),
        "params": params,
        "status": "error",
        "total": None,
        "postings": [],
    }
    try:
        status, record = _fetch(params)
    except LookupError:
        logger.info("search_jobs miss: %s", describe(params))
        return _miss_message(params), artifact | {"status": "miss"}
    except BudgetSpent as error:
        logger.info("search_jobs not run: %s: %s", describe(params), error)
        return f"Search not run: {error}.", artifact | {"status": "budget"}
    except SearchFailed as error:
        logger.warning("search_jobs failed: %s", error)
        return f"Search failed: {error}.", artifact | {"error": str(error)}

    body = record["response"]
    postings = [to_posting(item, country) for item in body.get("results", []) if item.get("id")]
    logger.info("search_jobs %s: %s -> %d postings", status, describe(params), len(postings))
    titles = "; ".join(sorted({p.title for p in postings})[:10])
    text = (
        f"{body.get('count', 0)} postings match {describe(params)}. "
        f"This page returned {len(postings)}. Example titles: {titles or 'none'}."
    )
    return text, artifact | {
        "status": status,
        "total": body.get("count"),
        "captured_at": record["captured_at"],
        "postings": [p.model_dump() for p in postings],
    }
