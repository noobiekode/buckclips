"""LLM access by role through LiteLLM, with validation and cost control (ADRs 0002, 0009).

Public interface::

    from buckclips.providers import LLM, CostMeter, Image, BudgetExceededError, ProviderError
"""

from buckclips.providers.cost import BudgetExceededError, CallRecord, CostMeter, meter_from
from buckclips.providers.llm import (
    LLM,
    Image,
    InvalidOutputError,
    ProviderError,
    ProviderRefusalError,
    ProviderUnavailableError,
    extract_json,
    provider_configured,
    provider_ready,
)

__all__ = [
    "LLM",
    "BudgetExceededError",
    "CallRecord",
    "CostMeter",
    "Image",
    "InvalidOutputError",
    "ProviderError",
    "ProviderRefusalError",
    "ProviderUnavailableError",
    "extract_json",
    "meter_from",
    "provider_configured",
    "provider_ready",
]
