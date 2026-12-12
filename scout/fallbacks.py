"""What Python does when a model step fails, so a run degrades instead of stopping.

Each function is a plain rule standing in for one model call. The nodes record every use in the
run notes.
"""

import logging
from collections import Counter

from scout import relevance
from scout.schemas import HiringRequest, SearchPlan

logger = logging.getLogger("scout.graph")
DEFAULT_COUNTRY = "in"
# Enough to place a request when no model can. Anything else is assumed to be in India.
MAJOR_CITIES = {
    "us": {"new york", "san francisco", "seattle", "boston", "chicago", "austin"},
    "gb": {"london", "manchester", "birmingham", "edinburgh"},
}


def note(step: str, error: Exception, action: str) -> str:
    """One run-notes line. Only the error's type: its message could carry a URL or a key."""
    line = f"{step} failed ({type(error).__name__}), so {action}."
    logger.warning(line)
    return line


def usable_role(role: str) -> bool:
    """A job title needs at least one letter; anything else cannot be searched."""
    return any(character.isalpha() for character in role)


def split_request(text: str) -> HiringRequest:
    """Read "role, place" without a model: split at the first comma and look up the country."""
    role, _, place = text.partition(",")
    parts = [part.strip() for part in place.split(",") if part.strip()]
    code = DEFAULT_COUNTRY
    for part in parts:
        for country, names in relevance.WHOLE_COUNTRY.items():
            if part.lower() in names | MAJOR_CITIES.get(country, set()):
                code = country
    # The place to search is the first part that is not a country's name.
    every_country = set().union(*relevance.WHOLE_COUNTRY.values())
    location = next((part for part in parts if part.lower() not in every_country), "")
    return HiringRequest(role=role.strip(), location=location, country_code=code)


def template_plan(request: dict) -> SearchPlan:
    """The role and place exactly as asked: no title variants, the last 30 days."""
    return SearchPlan(
        title_variants=[request["role"]],
        where=request["location"],
        country=request["country_code"],
    )


def parent_area(postings: list[dict], place: str) -> str:
    """The state or region of the postings found in the city, or "" if they do not say."""
    states = Counter(
        posting["area"][1]  # Adzuna's area is [country, state, city, ...]
        for posting in postings
        if len(posting["area"]) >= 3 and relevance.location_class(posting, place) == "city"
    )
    return states.most_common(1)[0][0] if states else ""
