"""Which postings count: duplicates, the title rule and where a job is.

Adzuna matches loosely, so Python decides what is relevant before anything is counted.
"""

import re

# "Data Analyst", "Data Analytics" and "Data Analysis" are the same work to a recruiter.
STEMS = dict.fromkeys(["analyst", "analysts", "analysis", "analytics", "analytic"], "analy")
SENIORITY_WORDS = {"senior", "sr", "junior", "jr", "lead"}
CITY_RADIUS_KM = 30  # sent with every city search; Adzuna's default is only 5 km
CITY_ALIASES = {"bangalore": "bengaluru", "cochin": "kochi", "gurugram": "gurgaon"}
COUNTRY_NAMES = {"in": "India", "us": "US", "gb": "UK"}  # as Adzuna's areas spell them
# What a model or a person may write as the place when they mean the whole country.
WHOLE_COUNTRY = {
    "in": {"india"},
    "us": {"us", "usa", "united states"},
    "gb": {"uk", "united kingdom"},
}


def _norm(text: str | None) -> str:
    return " ".join((text or "").lower().split())


def in_area(area: str) -> str:
    """An area as part of a sentence: "in Karnataka", but "within 30 km of Bangalore"."""
    return area if area.startswith("within ") else f"in {area}"


def title_words(title: str) -> set[str]:
    """The words that identify a job, without punctuation or seniority."""
    words = re.sub(r"[^a-z0-9+#]+", " ", title.lower()).split()
    return {STEMS.get(word, word) for word in words if word not in SENIORITY_WORDS}


# Level words, wherever they are. "Lead" only as the first word: "Team Lead" is a job, not a level.
LEVEL_WORDS = re.compile(
    r"\b(senior|sr|junior|jr|mid[- ]level|entry[- ]level)\b\.?|^lead\b(?! gen)", re.IGNORECASE
)
LEVELS = {"senior": "senior", "sr": "senior", "lead": "senior", "junior": "junior", "jr": "junior"}


def split_seniority(title: str) -> tuple[str, str]:
    """("Rust Developer", "senior") for "Senior Rust Developer"; the level is "" if none.

    Searching a title matches every word of it, so a level word would hide most of the adverts.
    """
    title = title.strip()
    found = LEVEL_WORDS.search(title)
    rest = re.sub(r"\(\s*\)", "", LEVEL_WORDS.sub(" ", title))
    rest = " ".join(rest.split()).strip(" -,/|")
    if not found or not rest:
        return title, ""
    word = found.group(0).lower().rstrip(".").replace("-", " ")
    return rest, LEVELS.get(word, "mid" if word.startswith("mid") else "junior")


def title_seniority(title: str) -> str:
    """'senior', 'junior' or 'unstated', read from the title alone.

    The outlook scores this and not the model's tags, which vary between runs on the same adverts.
    """
    senior = bool(re.search(r"\b(senior|sr|lead(?! gen))\b", title, re.IGNORECASE))
    junior = bool(re.search(r"\b(junior|jr)\b", title, re.IGNORECASE))
    if senior == junior:  # neither, or both ("Junior/Senior Analyst")
        return "unstated"
    return "senior" if senior else "junior"


def is_relevant(title: str, wanted: list[str]) -> bool:
    """True if the title has every word of the role or of one title variant."""
    words = title_words(title)
    return any(needed and needed <= words for needed in map(title_words, wanted))


def dedupe(postings: list[dict]) -> list[dict]:
    """The same advert turns up across searches and reposts, which would inflate every count."""
    seen_ids: set[tuple] = set()
    seen_adverts: set[tuple] = set()
    unique = []
    for posting in postings:
        by_id = (posting["source"], posting["id"])
        city = posting["area"][-1] if posting["area"] else posting["location"]
        advert = (_norm(posting["title"]), _norm(posting["company"]), _norm(city))
        if by_id in seen_ids or advert in seen_adverts:
            continue
        seen_ids.add(by_id)
        seen_adverts.add(advert)
        unique.append(posting)
    return unique


def split_relevant(postings: list[dict], wanted: list[str]) -> tuple[list[dict], list[dict]]:
    """(relevant, excluded). The excluded ones are kept so the run notes can show examples."""
    relevant, excluded = [], []
    for posting in postings:
        (relevant if is_relevant(posting["title"], wanted) else excluded).append(posting)
    return relevant, excluded


def _place(name: str) -> str:
    name = _norm(name)
    return CITY_ALIASES.get(name, name)


def same_place(left: str, right: str) -> bool:
    """True for "Bangalore, Karnataka" and "Bengaluru": compare the city, allowing aliases."""
    return _place(left.split(",")[0]) == _place(right.split(",")[0])


def location_class(posting: dict, place: str) -> str:
    """'city', 'elsewhere' or 'unclear', judged by the job's own location, not the search."""
    wanted = _place(place.split(",")[0])
    if not wanted:
        return "city"  # a country-wide request: everything returned is inside it
    names = posting["area"] + (posting["location"] or "").split(",")
    if wanted in {_place(name) for name in names}:
        return "city"
    # Adzuna's area is [country, state, city, ...]; anything shorter does not name a city.
    return "unclear" if len(posting["area"]) < 3 else "elsewhere"
