"""Pydantic models: the shapes that cross a boundary (job APIs, the LLM, the final brief)."""

from typing import Literal

from pydantic import BaseModel, Field


class Posting(BaseModel):
    """One job advert in a source-neutral shape, so a second jobs API only needs a normaliser."""

    source: str = Field(description="Which API it came from, e.g. 'adzuna'")
    id: str
    title: str
    company: str | None = None
    location: str | None = None
    area: list[str] = Field(default_factory=list, description="Country, region, city")
    description: str = Field(default="", description="Adzuna truncates this to 500 characters")
    created: str | None = Field(default=None, description="ISO 8601 posting date")
    salary_min: float | None = None
    salary_max: float | None = None
    salary_is_predicted: bool = Field(
        default=False, description="True when the API estimated the pay, so it is not disclosed pay"
    )
    contract_time: str | None = None
    url: str | None = None
    category: str | None = None
    fetch_round: int = Field(default=1, description="Which fetch round found it")
    search_area: str = Field(default="", description="The place that search covered")
    original_area: bool = Field(
        default=False, description="True if that search was for the place asked for, not wider"
    )


class HiringRequest(BaseModel):
    """What the recruiter is asking for, as far as we understand it."""

    role: str = Field(description="Job title to search for; empty string if unknown")
    location: str = Field(description="City or region; empty string for country-wide or unknown")
    country_code: str = Field(description="Two-letter code such as in, us, gb")
    seniority: str | None = Field(default=None, description="e.g. junior, senior, manager")


class ClarityAssessment(BaseModel):
    """The model's judgement on whether we can search yet."""

    request: HiringRequest
    is_clear: bool = Field(description="True if role and location are specific enough to search")
    questions: list[str] = Field(
        default_factory=list, description="At most 2 short questions; empty when is_clear"
    )
    assumptions: list[str] = Field(
        default_factory=list, description="Anything filled in that the user did not say"
    )


class SearchPlan(BaseModel):
    """How we intend to search; the fetch agent turns this into tool calls."""

    title_variants: list[str] = Field(description="2-4 job titles, most common first")
    where: str = Field(description="City or region; empty string for country-wide")
    country: str = Field(description="Two-letter country code")
    where_is_city: bool = Field(
        default=True, description="False if where is a state or region, such as Texas or Kerala"
    )
    max_days_old: Literal[30, 60, 90] = 30
    target_n: int = Field(default=100, description="Set by the program; leave unchanged")
    state: str = Field(default="", description="Set by the program; leave empty")
    radius_km: int = Field(default=0, description="Set by the program; leave unchanged")


class PostingExtraction(BaseModel):
    """What the model read in one advert. Skills are checked against the text afterwards."""

    id: str
    skills: list[str] = Field(default_factory=list, description="Hard skills and tools named")
    seniority: Literal["junior", "mid", "senior", "unstated"] = "unstated"


class BatchResult(BaseModel):
    """The model's answer for one batch of adverts."""

    postings: list[PostingExtraction]


class Broadening(BaseModel):
    """Names the model supplies when too few postings were found. Python decides how to use them."""

    extra_titles: list[str] = Field(description="Up to 3 close synonyms of the job title")
    containing_state: str = Field(
        default="",
        description="State or region containing the city; empty if the place is not a city",
    )


class TotalCount(BaseModel):
    """How many postings Adzuna said one search matched. Never added together."""

    title: str
    area: str
    max_days_old: int
    count: int
    filtered: bool = Field(description="True if words or a category narrowed the search")


Level = Literal["High", "Medium", "Low"]


class Insight(BaseModel):
    """One finding, with the postings it was computed from."""

    dimension: Literal["demand", "pay", "skills", "employers", "recency"]
    text: str
    area: str = Field(description="The place this finding covers")
    confidence: Level
    n_postings: int
    evidence_ids: list[str] = Field(description="Posting ids; n_postings of them")


class SalaryBand(BaseModel):
    """The recommended pay range, or why there is none."""

    area: str
    p25: float | None
    p75: float | None
    text: str


class Recommendations(BaseModel):
    job_title: str
    salary_band: SalaryBand
    top_skills: list[str]


class HiringOutlook(BaseModel):
    label: Literal["Favourable", "Competitive", "Hard to fill"]
    reason: str
    confidence: Level


class Prose(BaseModel):
    """The only words in the brief that the model writes."""

    summary: str = Field(description="2 or 3 sentences for the recruiter")


class ModelCall(BaseModel):
    """One model call: which node made it and which model in the chain answered."""

    node: str
    model: str


class PlanReview(BaseModel):
    """The search plan the recruiter approved, and how it differs from the model's."""

    titles: list[str]
    area: str
    radius_km: int
    max_days_old: int
    target_n: int
    target_planned: int
    titles_added: list[str]
    titles_removed: list[str]
    edits_rejected: bool  # both replies were unusable, so the original plan was searched


class CurrencyChoice(BaseModel):
    """The currency the reader wants pay in, and how the run knew."""

    code: str
    source: Literal["request", "memory"]
    pay_currency: str | None  # what the adverts are paid in, if there is a rate for it


class PayConversion(BaseModel):
    """Pay in the reader's currency. The insights and recommendations keep the advertised one."""

    from_currency: str
    to_currency: str
    rate: float
    as_of: str
    salary_band: SalaryBand
    pay_text: str


class RunNotes(BaseModel):
    """How the brief was produced, so a reader can judge how far to trust it."""

    questions_asked: list[str]
    answers_given: list[str]
    assumptions: list[str]
    plan_review: PlanReview | None = None  # only in a run that asked for approval
    currency: CurrencyChoice | None = None  # only if one was asked for or remembered
    hiring_request: HiringRequest  # how the request was understood
    search_area: str  # what the first search covered, e.g. "within 30 km of Bangalore"
    postings_analysed: int
    target_n: int
    headline_count: int | None  # matches for the main title in the place asked for
    total_counts: list[TotalCount]
    fetch_attempts: int
    widenings: list[str]  # what each retry changed
    excluded_count: int  # postings dropped by the title rule
    excluded_titles: list[str]  # a few of them, so the rule can be checked
    postings_in_place: int
    postings_outside_place: int  # includes those whose location is unclear
    location_unclear: int
    pay_rules: dict[str, int]  # how each salary's period was decided
    pay_unreadable: int  # pay stated but not usable
    outliers_removed: int
    pay_note: str  # set when too few postings disclose pay
    postings_naming_skill: int
    skills_rejected: int  # claimed by the model but not in the advert
    keyword_fallback_postings: int
    postings_without_extraction: int
    searches: list[str]
    replay_misses: list[str]
    searches_not_run: list[str]  # refused by the live call limit; not failures
    errors: list[str]
    fallbacks: list[str]  # steps done in Python because a model failed
    model_used: list[ModelCall]


class MarketBrief(BaseModel):
    """The deliverable."""

    summary: str
    insights: list[Insight]
    recommendations: Recommendations
    hiring_outlook: HiringOutlook
    pay_conversion: PayConversion | None = None  # only if pay was converted
    run_notes: RunNotes
