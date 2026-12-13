"""Entry and exit logging, so a CLI run can be narrated node by node."""

import functools
import logging
from collections.abc import Callable

logger = logging.getLogger("scout.graph")


def logged(node: Callable[[dict], dict]) -> Callable[[dict], dict]:
    """Wrap a node without changing its signature, which LangGraph inspects."""

    @functools.wraps(node)
    def wrapper(state: dict, **kwargs) -> dict:  # LangGraph passes e.g. runtime by name
        logger.info("-> %s", node.__name__)
        update = node(state, **kwargs)
        logger.info("<- %s", node.__name__)
        return update

    return wrapper
