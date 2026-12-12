"""Model factory: one place for model choice, rate limiting and fallbacks.

temperature, top_p and top_k are deliberately never set, so each model uses its defaults.
"""

import os

from langchain_core.caches import BaseCache
from langchain_core.globals import set_llm_cache
from langchain_core.language_models import BaseChatModel
from langchain_core.rate_limiters import InMemoryRateLimiter
from langchain_core.runnables import Runnable
from langchain_google_genai import ChatGoogleGenerativeAI
from langchain_openai import ChatOpenAI
from pydantic import BaseModel

# Shared by both Gemini models. About 4 requests a minute keeps us inside the free tier.
_GEMINI_LIMITER = InMemoryRateLimiter(
    requests_per_second=4 / 60, check_every_n_seconds=0.5, max_bucket_size=4
)


def _models() -> list[BaseChatModel]:
    """Primary first, fallbacks after it."""
    names = (
        os.getenv("GEMINI_MODEL") or "gemini-3.8-flash",
        os.getenv("GEMINI_FALLBACK_MODEL") or "gemini-3.5-flash-lite",
    )
    models: list[BaseChatModel] = [
        ChatGoogleGenerativeAI(
            model=name,
            thinking_level="low",
            max_retries=2,  # fail over quickly instead of retrying one model for minutes
            timeout=60,
            rate_limiter=_GEMINI_LIMITER,
        )
        for name in names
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
    """A validated `schema` object. Each model gets two attempts before the next one is tried."""
    primary, *fallbacks = [
        model.with_structured_output(schema).with_retry(stop_after_attempt=2) for model in _models()
    ]
    return primary.with_fallbacks(fallbacks)


def enable_dev_cache() -> None:
    """SCOUT_CACHE=1 reuses identical LLM responses in development. Never committed."""
    if os.getenv("SCOUT_CACHE") != "1":
        return
    from langchain_community.cache import SQLiteCache

    cache: BaseCache = SQLiteCache(".cache.db")
    set_llm_cache(cache)
