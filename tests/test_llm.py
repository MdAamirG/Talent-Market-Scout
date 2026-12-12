"""The model chain, the rate limit and the model log. No network."""

import pytest
from langchain_core.exceptions import OutputParserException
from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
from langchain_core.messages import AIMessage
from langchain_core.runnables import RunnableLambda

from scout import llm

CHAIN = [
    "gemini-3.5-flash-lite",
    "gemini-3.1-flash-lite",
    "gemini-3.8-flash",
    "gemini-3.6-flash",
]


@pytest.fixture(autouse=True)
def clean_settings(monkeypatch):
    for name in ("GEMINI_MODEL", "GEMINI_FALLBACK_MODEL", "OPENROUTER_API_KEY", "LLM_RPM"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("GOOGLE_API_KEY", "not-a-real-key")
    llm._gemini_limiter.cache_clear()
    yield
    llm._gemini_limiter.cache_clear()


def names() -> list[str]:
    return [getattr(model, "model", None) or model.model_name for model in llm._models()]


def test_chain_order_with_and_without_openrouter(monkeypatch):
    assert names() == CHAIN
    monkeypatch.setenv("OPENROUTER_API_KEY", "not-a-real-key")
    assert names() == [*CHAIN, "openrouter/free"]


def test_all_gemini_models_share_one_limiter_set_by_llm_rpm(monkeypatch):
    monkeypatch.setenv("LLM_RPM", "30")
    limiters = {id(model.rate_limiter) for model in llm._models()}
    assert len(limiters) == 1
    assert llm._models()[0].rate_limiter.requests_per_second == pytest.approx(0.5)


def test_default_rate_is_twelve_a_minute():
    assert llm._gemini_limiter().requests_per_second == pytest.approx(12 / 60)


class FailingModel:
    """A model whose structured calls raise `error`, counting the attempts."""

    def __init__(self, error: Exception | None = None):
        self.error = error
        self.attempts = 0

    def with_structured_output(self, _schema):
        def answer(_messages):
            self.attempts += 1
            if self.error:
                raise self.error
            return "answer"

        return RunnableLambda(answer)


@pytest.mark.parametrize(
    ("error", "attempts"),
    [(OutputParserException("bad shape"), 2), (TimeoutError("slow"), 1)],
)
def test_only_an_invalid_reply_is_asked_for_again(monkeypatch, error, attempts):
    first, second = FailingModel(error), FailingModel()
    monkeypatch.setattr(llm, "_models", lambda: [first, second])
    assert llm.structured(dict).invoke("question") == "answer"
    assert (first.attempts, second.attempts) == (attempts, 1)


def test_ask_records_which_model_answered():
    reply = AIMessage(content="hi", response_metadata={"model_name": "gemini-3.6-flash"})
    calls: list[dict] = []
    llm.ask(FakeMessagesListChatModel(responses=[reply]), [("human", "hi")], "plan_search", calls)
    assert calls == [{"node": "plan_search", "model": "gemini-3.6-flash"}]


def test_ask_treats_no_reply_as_an_invalid_one():
    with pytest.raises(OutputParserException):
        llm.ask(RunnableLambda(lambda _: None), [], "plan_search", [])
