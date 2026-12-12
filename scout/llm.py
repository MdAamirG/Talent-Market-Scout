"""Model factory: one place for model choice, rate limiting, fallbacks and the model log.

Every call uses the same chain. temperature, top_p and top_k are deliberately never set, so each
model uses its defaults.
"""

import functools
import os
from typing import Any

from langchain_core.caches import BaseCache
from langchain_core.callbacks import BaseCallbackHandler
from langchain_core.exceptions import OutputParserException
from langchain_core.globals import set_llm_cache
from langchain_core.language_models import BaseChatModel
from langchain_core.outputs import LLMResult
from langchain_core.rate_limiters import InMemoryRateLimiter
from langchain_core.runnables import Runnable
from langchain_google_genai import ChatGoogleGenerativeAI
from langchain_openai import ChatOpenAI
from pydantic import BaseModel, ValidationError

DEFAULT_RPM = 12  # the primary model allows 15 requests a minute
# A reply in the wrong shape is worth asking for again. A rate limit or outage is not: move on.
INVALID_REPLY = (OutputParserException, ValidationError)


def gemini_names() -> list[str]:
    """Primary first. Each has its own free quota, so a spent one passes the call to the next."""
    names = (
        os.getenv("GEMINI_MODEL") or "gemini-3.5-flash-lite",
        os.getenv("GEMINI_FALLBACK_MODEL") or "gemini-3.1-flash-lite",
        "gemini-3.8-flash",
        "gemini-3.6-flash",
    )
    return list(dict.fromkeys(names))


@functools.cache
def _gemini_limiter() -> InMemoryRateLimiter:
    """One limiter for all Gemini models.

    Built on first use, not on import, so that LLM_RPM from .env has been loaded by then.
    A bucket of one spaces the calls evenly, including the parallel batches.
    """
    rpm = float(os.getenv("LLM_RPM") or DEFAULT_RPM)
    return InMemoryRateLimiter(
        requests_per_second=rpm / 60, check_every_n_seconds=0.5, max_bucket_size=1
    )


def _models() -> list[BaseChatModel]:
    """The Gemini models in order, then OpenRouter if a key is set."""
    models: list[BaseChatModel] = [
        ChatGoogleGenerativeAI(
            model=name,
            thinking_level="low",
            max_retries=2,  # fail over quickly instead of retrying one model for minutes
            timeout=60,
            rate_limiter=_gemini_limiter(),
        )
        for name in gemini_names()
    ]
    if os.getenv("OPENROUTER_API_KEY"):
        models.append(
            ChatOpenAI(
                model=os.getenv("OPENROUTER_MODEL") or "openrouter/free",
                base_url="https://openrouter.ai/api/v1",
                api_key=os.environ["OPENROUTER_API_KEY"],
                max_retries=1,
                timeout=60,
            )
        )
    return models


def chat_with_tools(tools: list) -> Runnable:
    """Tools are bound to each model first, because a fallback chain cannot bind them itself."""
    primary, *fallbacks = [model.bind_tools(tools) for model in _models()]
    return primary.with_fallbacks(fallbacks)


def structured(schema: type[BaseModel]) -> Runnable:
    """A validated `schema` object. An invalid reply is asked for once more, then the next model."""
    primary, *fallbacks = [
        model.with_structured_output(schema).with_retry(
            retry_if_exception_type=INVALID_REPLY, stop_after_attempt=2
        )
        for model in _models()
    ]
    return primary.with_fallbacks(fallbacks)


class _ModelLog(BaseCallbackHandler):
    """Notes which model answered, because any call can be answered by a fallback."""

    def __init__(self, node: str, calls: list[dict]):
        self.node = node
        self.calls = calls

    def on_llm_end(self, response: LLMResult, **kwargs: Any) -> None:
        metadata = response.generations[0][0].message.response_metadata
        self.calls.append({"node": self.node, "model": metadata.get("model_name") or "unknown"})


def ask(runnable: Runnable, messages: list, node: str, calls: list[dict]) -> Any:
    """Invoke a model and append {node, model} to `calls`. The list is filled even on failure."""
    reply = runnable.invoke(messages, config={"callbacks": [_ModelLog(node, calls)]})
    if reply is None:
        raise OutputParserException("the model returned nothing usable")
    return reply


def enable_dev_cache() -> None:
    """SCOUT_CACHE=1 reuses identical LLM responses in development. Never committed."""
    if os.getenv("SCOUT_CACHE") != "1":
        return
    from langchain_community.cache import SQLiteCache

    cache: BaseCache = SQLiteCache(".cache.db")
    set_llm_cache(cache)
