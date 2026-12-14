"""Evidence links must open the advert: Adzuna's ad redirects 404 without their query string."""

import json
import re
from pathlib import Path

import pytest

from scout.render import to_markdown
from scout.tools import job_page, to_posting

ROOT = Path(__file__).resolve().parents[1]
JOB_PAGE = re.compile(r"https://www\.adzuna\.(in|com|co\.uk)/details/\d+")


@pytest.mark.parametrize(("country", "domain"), [("in", "in"), ("us", "com"), ("GB", "co.uk")])
def test_the_link_is_built_from_the_id_and_country(country, domain):
    redirect = "https://www.adzuna.com/land/ad/42?se=abc&v=def"
    posting = to_posting({"id": 42, "redirect_url": redirect}, country)
    assert posting.url == f"https://www.adzuna.{domain}/details/42"


def test_an_unknown_country_gets_no_link_rather_than_a_guessed_one():
    assert job_page("42", "zz") is None


def test_no_recorded_posting_links_to_an_ad_redirect():
    redirects = 0
    for path in sorted((ROOT / "tests" / "fixtures").glob("adzuna_*.json")):
        record = json.loads(path.read_text())
        for item in record["response"]["results"]:
            redirects += "/land/ad/" in item["redirect_url"]
            url = to_posting(item, record["params"]["country"]).url
            assert JOB_PAGE.fullmatch(url), url
    assert redirects > 0  # the recordings do hold the case that broke


def test_no_sample_links_to_an_ad_redirect():
    briefs = sorted((ROOT / "samples").glob("*/brief.*"))
    assert briefs
    for path in briefs:
        assert "/land/ad/" not in path.read_text(), path


def test_the_markdown_keeps_the_built_link():
    record = next((ROOT / "tests" / "fixtures").glob("adzuna_us-software-engineer-austin-1_*.json"))
    items = json.loads(record.read_text())["response"]["results"]
    postings = [to_posting(item, "us").model_dump() for item in items]
    sample = ROOT / "samples" / "send_demo_software-engineer_austin" / "brief.json"
    brief = json.loads(sample.read_text())
    brief["insights"][0]["evidence_ids"] = [p["id"] for p in postings]
    text = to_markdown(brief, postings, "Software Engineer, Austin")
    assert f"]({postings[0]['url']})" in text and "/land/ad/" not in text
