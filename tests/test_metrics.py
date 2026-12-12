"""The rules behind every number. No model and no network."""

import pytest

from scout import metrics, relevance


def posting(number: int = 1, **fields) -> dict:
    base = {
        "source": "adzuna",
        "id": str(number),
        "title": "Data Analyst",
        "company": "Acme",
        "location": "Bangalore, Karnataka",
        "area": ["India", "Karnataka", "Bangalore"],
        "description": "",
        "created": "2026-12-10T00:00:00Z",
        "salary_min": None,
        "salary_max": None,
        "salary_is_predicted": False,
    }
    return base | fields


def paid(low: float | None, high: float | None = None, description: str = "") -> dict:
    return posting(salary_min=low, salary_max=high, description=description)


# --- title rule, duplicates and location -----------------------------------------------------


@pytest.mark.parametrize(
    ("title", "relevant"),
    [
        ("Senior Data Analyst", True),
        ("Sr. Data Analytics - Finance", True),
        ("Data & Analytics Engineer", True),  # an accepted near miss
        ("Business Analyst", False),
        ("Data Engineer", False),
    ],
)
def test_title_rule(title, relevant):
    assert relevance.is_relevant(title, ["Data Analyst"]) is relevant


def test_manager_is_part_of_the_job():
    assert not relevance.is_relevant("Sales Executive", ["Sales Manager"])


def test_variants_count_and_excluded_postings_are_kept_for_the_notes():
    postings = [posting(1, title="MIS Executive"), posting(2, title="Chef")]
    relevant, excluded = relevance.split_relevant(postings, ["Data Analyst", "MIS Executive"])
    assert [p["id"] for p in relevant] == ["1"]
    assert [p["id"] for p in excluded] == ["2"]


def test_duplicates_by_id_and_by_advert():
    postings = [posting(1), posting(1, title="Other"), posting(2), posting(3, company="Beta")]
    assert [p["id"] for p in relevance.dedupe(postings)] == ["1", "3"]


@pytest.mark.parametrize(
    ("area", "location", "expected"),
    [
        (["India", "Karnataka", "Bangalore"], "Bangalore, Karnataka", "city"),
        (["India", "Karnataka", "Bangalore", "Indiranagar"], "Indiranagar, Bangalore", "city"),
        (["India", "Karnataka"], "Karnataka", "unclear"),
        (["India", "Karnataka", "Mysore"], "Mysore, Karnataka", "elsewhere"),
    ],
)
def test_location_class_uses_city_aliases(area, location, expected):
    job = posting(area=area, location=location)
    assert relevance.location_class(job, "Bengaluru") == expected


def test_country_wide_request_has_no_outside():
    assert relevance.location_class(posting(area=["India"]), "") == "city"


# --- pay --------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "periods"),
    [
        ("Shift: 2 pm to 11 pm", set()),
        ("You will process 5 lakh records per month", set()),
        ("Salary ₹1.5 lakh per month", {"monthly"}),
        ("6–8 LPA", {"annual"}),
        ("CTC 6 LPA. Great team.", {"annual"}),
        ("Salary 50,000 per month or 6,00,000 per annum", {"annual", "monthly"}),
        ("Stipend Rs. 20,000 p.m. for six months", {"monthly"}),
        ("Pay: ₹12,00,000 - ₹18,00,000 a year", {"annual"}),
    ],
)
def test_pay_cues(text, periods):
    assert metrics.pay_cues(text)[0] == periods


def test_conflicting_periods_exclude_the_salary():
    job = paid(50_000, description="Salary 50,000 per month or 6,00,000 per annum")
    assert metrics.annual_pay(job, "in") == (None, "conflicting periods")


@pytest.mark.parametrize(
    ("low", "high", "expected"),
    [
        (5_000, None, (None, "unusable")),
        (30_000, 50_000, (480_000, "band: monthly")),
        (180_000, None, (None, "ambiguous")),
        (600_000, 800_000, (700_000, "band: annual")),
        (90_000, 150_000, (None, "min and max disagree")),
        (None, None, (None, "no salary")),
    ],
)
def test_indian_bands(low, high, expected):
    assert metrics.annual_pay(paid(low, high), "in") == expected


def test_cue_overrides_band_and_small_figures_are_lakhs():
    monthly = paid(150_000, description="Salary ₹1.5 lakh per month")
    assert metrics.annual_pay(monthly, "in") == (1_800_000, "cue: monthly")
    lakhs = paid(6, 8, description="CTC 6-8 LPA")
    assert metrics.annual_pay(lakhs, "in") == (700_000, "cue: annual")


def test_predicted_pay_is_not_disclosed_pay():
    job = posting(salary_min=900_000, salary_is_predicted=True)
    assert metrics.annual_pay(job, "in") == (None, "predicted by the API")


def test_us_hourly_and_annual():
    assert metrics.annual_pay(paid(50), "us") == (104_000, "hourly")
    assert metrics.annual_pay(paid(90_000, 110_000), "gb") == (100_000, "annual")


@pytest.mark.parametrize("count", [0, 1, 4])
def test_too_few_salaries_give_no_band(count):
    summary = metrics.pay_summary([(str(i), 500_000.0 + i) for i in range(count)])
    assert summary["n"] == count and summary["median"] is None


def test_band_from_five_salaries():
    summary = metrics.pay_summary([(str(i), 100.0 * i) for i in range(1, 6)])
    assert (summary["p25"], summary["median"], summary["p75"]) == (200.0, 300.0, 400.0)


def test_outliers_are_removed_only_with_eight_figures():
    seven = [(str(i), 100.0) for i in range(6)] + [("big", 10_000.0)]
    assert metrics.pay_summary(seven)["outliers_removed"] == 0
    eight = seven + [("six", 100.0)]
    summary = metrics.pay_summary(eight)
    assert summary["outliers_removed"] == 1 and summary["n"] == 7


# --- skills -----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("skill", "text", "found"),
    [
        ("R", "Python, R and SQL", True),
        ("R", "Tools (R)", True),
        ("R", "Clinical/R&D Analytics", False),
        ("R", "R & D team", False),
        ("R", "Q & R sessions", False),
        ("R", "SQL & R", True),
        ("R", "R & SQL", True),
        ("R", "R-squared values", False),
        ("R", "R.K. Puram office", False),
        ("Go", "Go, Rust", True),
        ("Go", "a go-to-market role", False),
        ("Go", "Go-getter", False),
        ("C", "C++ and C#", False),
        ("C++", "C++ and C#", True),
        ("Excel", "excellent communication", False),
        ("Excel", "MS Excel reports", True),
        ("Java", "JavaScript only", False),
        ("SQL", "MySQL only", False),
    ],
)
def test_skill_must_stand_alone(skill, text, found):
    assert metrics.mentions(skill, text) is found


def test_claimed_skills_must_be_in_the_advert():
    job = posting(description="Build PowerBI dashboards from SQL data. Excellent communication.")
    claimed = ["Power BI", "powerbi", "SQL", "Excel", "Communication"]
    assert metrics.verify_skills(claimed, job) == (["Power BI", "SQL"], ["Excel"])


def test_keyword_fallback_finds_known_skills():
    assert metrics.keyword_skills(posting(description="Python and Postgres")) == [
        "Python",
        "PostgreSQL",
    ]


def test_top_skills_need_two_postings_and_ignore_case():
    skills = {"1": ["SQL", "dbt"], "2": ["SQL", "DBT"], "3": ["Python"]}
    assert metrics.top_skills(skills) == [("dbt", ["1", "2"]), ("SQL", ["1", "2"])]


# --- employers, recency, confidence and outlook -----------------------------------------------


def test_employer_spellings_are_merged():
    postings = [
        posting(1, company="Acme Technologies Pvt. Ltd."),
        posting(2, company="ACME"),
        posting(3, company="Beta Inc"),
        posting(4, company=None),
    ]
    assert metrics.top_employers(postings)[0][1] == ["1", "2"]


def test_recency_is_measured_from_the_capture_date():
    postings = [
        posting(1, created="2026-12-05T01:00:00Z"),  # seven days before, whatever the hour
        posting(2, created="2026-12-04T23:00:00Z"),
        posting(3, created=None),
    ]
    assert metrics.recent_ids(postings, "2026-12-12T10:00:00+00:00", 7) == ["1"]


@pytest.mark.parametrize(
    ("n", "drops", "level"),
    [
        (30, 0, "High"),
        (29, 0, "Medium"),
        (10, 0, "Medium"),
        (9, 0, "Low"),
        (10, 1, "Low"),
        (40, 2, "Low"),
        (5, 3, "Low"),
    ],
)
def test_confidence_levels_stack_down_to_low(n, drops, level):
    assert metrics.confidence(n, drops) == level


def test_area_rule():
    assert metrics.area_scope(5, 20) == "city"
    assert metrics.area_scope(4, 5) == "wider"
    assert metrics.area_scope(4, 4) == "thin"


@pytest.mark.parametrize(
    ("headline", "recent", "top5", "senior", "label"),
    [
        (50, 0.1, 0.5, None, "Favourable"),  # 0 points
        (100, 0.1, 0.5, None, "Favourable"),  # 1
        (500, 0.1, 0.5, None, "Competitive"),  # 2
        (500, 0.4, 0.5, None, "Competitive"),  # 3
        (500, 0.4, 0.2, None, "Hard to fill"),  # 4
        (500, 0.4, 0.2, 0.4, "Hard to fill"),  # 5
    ],
)
def test_outlook_bands(headline, recent, top5, senior, label):
    assert metrics.hiring_outlook(headline, 40, recent, top5, senior)["label"] == label


def test_outlook_with_thin_or_no_data():
    thin = metrics.hiring_outlook(600, 9, 0.9, 0.9, None)
    assert (thin["confidence"], thin["note"]) == ("Low", "the data is thin")
    none = metrics.hiring_outlook(None, 0, 0.0, None, None)
    assert (none["label"], none["confidence"]) == ("Competitive", "Low")


def test_senior_share_needs_half_to_state_a_level():
    assert metrics.senior_share(["senior", "unstated", "unstated"]) is None
    assert metrics.senior_share(["senior", "junior", "unstated"]) == 0.5
