"""LLM cost estimation, the per-run cap, and the call log (ADR 0009)."""

from __future__ import annotations

import json
import logging
import threading
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from buckclips.config import ModelPrice, Settings
from buckclips.redact import redact

log = logging.getLogger(__name__)


class BudgetExceededError(RuntimeError):
    """The next call would push this run past ``cost.max_usd_per_run``."""


@dataclass
class CallRecord:
    """One LLM call, as logged to ``llm_calls.jsonl`` (never includes content)."""

    stage: str
    role: str
    model: str
    status: str  # ok | invalid_output | refused | error | skipped_budget
    attempt: int
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0
    duration_s: float = 0.0
    error: str | None = None
    at: str = field(default_factory=lambda: datetime.now(UTC).isoformat(timespec="seconds"))


class CostMeter:
    """Tracks spend for one run and refuses calls that would exceed the cap.

    One meter is shared by every stage of a run (through ``StageContext.resources``)
    so the cap applies to the run as a whole, not per stage.
    """

    def __init__(self, settings: Settings, log_path: Path | None = None) -> None:
        self._settings = settings
        self._log_path = log_path
        self._lock = threading.Lock()
        self.spent_usd = 0.0
        self.records: list[CallRecord] = []
        self.unpriced_models: set[str] = set()

    @property
    def cap_usd(self) -> float | None:
        cap = self._settings.cost.max_usd_per_run
        return None if cap <= 0 else cap

    def price(self, model: str) -> ModelPrice:
        """Config pricing first, then LiteLLM's cost map, then the conservative fallback.

        Local models (Ollama, LM Studio, …) run on the user's own hardware: free.
        """
        from buckclips.providers.local import is_local

        if model in self._settings.pricing:
            return self._settings.pricing[model]
        if is_local(model):
            return ModelPrice(input_per_mtok=0.0, output_per_mtok=0.0)
        try:
            import litellm

            info: dict[str, Any] = (
                litellm.model_cost.get(model)
                or litellm.model_cost.get(model.split("/", 1)[-1])
                or {}
            )
            if info.get("input_cost_per_token") is not None:
                return ModelPrice(
                    input_per_mtok=float(info["input_cost_per_token"]) * 1e6,
                    output_per_mtok=float(info.get("output_cost_per_token") or 0) * 1e6,
                )
        except Exception:  # pricing lookup must never break a run
            log.debug("litellm cost lookup failed for %s", model, exc_info=True)
        self.unpriced_models.add(model)
        cost = self._settings.cost
        return ModelPrice(
            input_per_mtok=cost.unpriced_input_per_mtok,
            output_per_mtok=cost.unpriced_output_per_mtok,
        )

    def cost(self, model: str, input_tokens: int, output_tokens: int) -> float:
        p = self.price(model)
        if p.tier_threshold_tokens and input_tokens > p.tier_threshold_tokens:
            in_rate = p.tier_input_per_mtok or p.input_per_mtok
            out_rate = p.tier_output_per_mtok or p.output_per_mtok
        else:
            in_rate, out_rate = p.input_per_mtok, p.output_per_mtok
        return (input_tokens * in_rate + output_tokens * out_rate) / 1e6

    def remaining(self) -> float | None:
        cap = self.cap_usd
        return None if cap is None else max(0.0, cap - self.spent_usd)

    def reserve(self, model: str, input_tokens: int, max_output_tokens: int) -> float:
        """Check a planned call against the cap *before* making it.

        The estimate assumes the full ``max_output_tokens`` are used (thinking tokens
        count as output), so the cap is never exceeded by more than rounding.

        Returns:
            The worst-case cost of the call.

        Raises:
            BudgetExceededError: The call could push spend past the cap.
        """
        worst = self.cost(model, input_tokens, max_output_tokens)
        cap = self.cap_usd
        with self._lock:
            if cap is not None and self.spent_usd + worst > cap:
                raise BudgetExceededError(
                    f"LLM budget reached (${self.spent_usd:.3f} spent, next call up to "
                    f"${worst:.3f}, cap ${cap:.2f}); raise cost.max_usd_per_run or pass --max-cost"
                )
        return worst

    def record(self, rec: CallRecord) -> None:
        with self._lock:
            self.spent_usd += rec.cost_usd
            self.records.append(rec)
            if self._log_path is not None:
                self._log_path.parent.mkdir(parents=True, exist_ok=True)
                with self._log_path.open("a", encoding="utf-8") as fh:
                    fh.write(redact(json.dumps(rec.__dict__)) + "\n")

    def summary(self) -> dict[str, Any]:
        """Totals per role and model, for ``run_summary.json`` and the CLI."""
        by_model: dict[str, dict[str, float]] = {}
        by_role: dict[str, float] = {}
        for r in self.records:
            m = by_model.setdefault(
                r.model, {"calls": 0, "input_tokens": 0, "output_tokens": 0, "cost_usd": 0.0}
            )
            m["calls"] += 1
            m["input_tokens"] += r.input_tokens
            m["output_tokens"] += r.output_tokens
            m["cost_usd"] = round(m["cost_usd"] + r.cost_usd, 6)
            by_role[r.role] = round(by_role.get(r.role, 0.0) + r.cost_usd, 6)
        return {
            "total_usd": round(self.spent_usd, 6),
            "cap_usd": self.cap_usd,
            "by_model": by_model,
            "by_role": by_role,
            "unpriced_models": sorted(self.unpriced_models),
        }


def meter_from(resources: dict[str, Any], settings: Settings, log_path: Path) -> CostMeter:
    """The run's shared meter, creating (and registering) one if the caller didn't."""
    meter = resources.get("cost_meter")
    if not isinstance(meter, CostMeter):
        meter = CostMeter(settings, log_path)
        resources["cost_meter"] = meter
    return meter
