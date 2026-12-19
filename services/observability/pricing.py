"""USD per 1M tokens from config/llm_pricing.json. A null price means "not set": cost stays None, never a guess."""
import json
import logging
import os
from typing import Optional

logger = logging.getLogger(__name__)

_PATH = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..', 'config', 'llm_pricing.json'))


def _load() -> dict:
    path = os.getenv("LLM_PRICING_FILE", _PATH)
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f).get("prices", {})
    except Exception as e:
        logger.warning("could not load pricing file: %s", type(e).__name__)
        return {}


def price_for(provider: str, model: Optional[str]) -> Optional[dict]:
    """{'input_per_1m', 'output_per_1m'} with both numbers, or None when no price is set."""
    prices = _load().get(provider) or {}
    entry = prices.get(model) if model in prices else prices.get("*")
    if not entry or entry.get("input_per_1m") is None or entry.get("output_per_1m") is None:
        return None
    return entry


def estimate_cost(provider: str, model: Optional[str], prompt_tokens: Optional[int],
                  completion_tokens: Optional[int]) -> Optional[float]:
    """USD for one call, or None when the price is unset or the call has no token counts."""
    price = price_for(provider, model)
    if price is None:
        return None
    return ((prompt_tokens or 0) * price["input_per_1m"] + (completion_tokens or 0) * price["output_per_1m"]) / 1_000_000
