"""Role-based LLM calls through LiteLLM with validation, repair and cost control.

Why JSON-in-prompt rather than provider "structured output" modes: those modes
differ per provider, and some (forced tool use) are rejected by recent Claude
models. Asking for a single JSON object, extracting it, and validating it with
Pydantic works with every LiteLLM provider. Invalid output gets up to
``max_repairs`` retries that quote the validation error, never the bad output.
"""

from __future__ import annotations

import base64
import json
import logging
import os
import re
import time
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, TypeVar

from pydantic import BaseModel, ValidationError

from buckclips.config import Settings
from buckclips.providers.cost import BudgetExceededError, CallRecord, CostMeter
from buckclips.redact import redact

log = logging.getLogger(__name__)

Role = Literal["bulk", "rank", "vision", "package"]
M = TypeVar("M", bound=BaseModel)

# Rough per-image token cost used for budgeting (Claude bills ~w·h/750 tokens; a
# 1568×882 contact sheet is ~1 850 tokens). Over-estimating is the safe direction.
IMAGE_TOKENS = 2000


class ProviderError(RuntimeError):
    """Base class for LLM failures the pipeline can degrade around."""


class ProviderUnavailableError(ProviderError):
    """No API key (or no usable model) for this role."""


class ProviderRefusalError(ProviderError):
    """The model declined (content policy). Deterministic: retrying won't help."""


class InvalidOutputError(ProviderError):
    """The model never produced output matching the schema."""


@dataclass(frozen=True)
class Image:
    """An image to send with a prompt."""

    path: Path
    media_type: str = "image/jpeg"

    def data_url(self) -> str:
        return f"data:{self.media_type};base64,{base64.b64encode(self.path.read_bytes()).decode()}"


def provider_ready(model: str, settings: Settings | None = None) -> tuple[bool, list[str]]:
    """Whether ``model`` can be called. Returns ``(ok, missing)``.

    Hosted models need their key (``missing`` names the variables); local models
    (Ollama, LM Studio, …) need their server to answer (``missing`` says which).
    """
    from buckclips.providers import local

    kind = local.kind_of(model)
    if kind is not None:
        trouble = local.problem(kind, local.base_url(kind, settings))
        return trouble is None, [trouble] if trouble else []
    # LiteLLM counts a variable that exists but is empty as a key. Every new user's
    # .env starts with `ANTHROPIC_API_KEY=` from .env.example, so empty values are
    # hidden while checking; otherwise a keyless run tries (and fails) real calls.
    empty = {k: v for k, v in os.environ.items() if not v.strip() and _looks_like_secret(k)}
    for k in empty:
        del os.environ[k]
    try:
        import litellm

        info = litellm.validate_environment(model=model)
    except Exception as exc:  # unknown provider string, etc.
        return False, [redact(f"cannot validate model '{model}': {exc}")]
    finally:
        os.environ.update(empty)
    return bool(info.get("keys_in_environment")), list(info.get("missing_keys") or [])


def provider_configured(model: str, settings: Settings | None = None) -> bool:
    """Whether ``model`` is set up, for cache keys: not whether it answers right now.

    A hosted model is set up when its key is present. A local model always is: its
    server being stopped must not invalidate finished work (plans, titles, renders).
    A stage that had to do without it asks to be retried (``ctx.retry_next_run()``).
    """
    from buckclips.providers import local

    return True if local.is_local(model) else provider_ready(model, settings)[0]


def _looks_like_secret(name: str) -> bool:
    return name.endswith(("_API_KEY", "_KEY", "_TOKEN", "_SECRET")) or name.endswith("_API_BASE")


def extract_json(text: str) -> Any:
    """Pull the first JSON object out of a model reply.

    Handles bare JSON, ```json fences, and prose around the object. Thinking-style
    ``<think>…</think>`` blocks (some local models emit them) are stripped first.
    """
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.S)
    fenced = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, flags=re.S)
    if fenced:
        return json.loads(fenced.group(1))
    start = text.find("{")
    if start < 0:
        raise ValueError("no JSON object in reply")
    obj, _ = json.JSONDecoder().raw_decode(text[start:])
    return obj


class LLM:
    """Call models by role. One instance per run, sharing the run's :class:`CostMeter`."""

    def __init__(self, settings: Settings, meter: CostMeter, *, max_repairs: int = 2) -> None:
        self.settings = settings
        self.meter = meter
        self.max_repairs = max_repairs

    def model_for(self, role: Role) -> str:
        return str(getattr(self.settings.models, role))

    def available(self, role: Role) -> tuple[bool, str]:
        """``(usable, reason)`` for a role: checks credentials, never makes a call."""
        model = self.model_for(role)
        ok, missing = provider_ready(model, self.settings)
        if ok:
            return True, "ok"
        # Say where it looked: a .env is only read from the folder buckclips starts in,
        # so a key in another folder's .env silently doesn't count.
        return False, (
            f"{model}: missing {', '.join(missing)} (looked in the environment, the system "
            f"keychain and {Path.cwd() / '.env'})"
        )

    def may_return(self, role: Role) -> bool:
        """Whether an unavailable role can come back without a settings change: a local
        model whose server just isn't running. Worth another try on the next run."""
        from buckclips.providers import local

        return local.is_local(self.model_for(role))

    def _estimate_input(self, model: str, messages: list[dict[str, Any]], images: int) -> int:
        text_only = [
            {
                "role": m["role"],
                "content": m["content"]
                if isinstance(m["content"], str)
                else " ".join(p.get("text", "") for p in m["content"] if p.get("type") == "text"),
            }
            for m in messages
        ]
        try:
            import litellm

            tokens = int(litellm.token_counter(model=model, messages=text_only))
        except Exception:
            tokens = sum(len(str(m["content"])) for m in text_only) // 3  # ~3 chars/token
        return tokens + images * IMAGE_TOKENS

    def complete_json(
        self,
        role: Role,
        *,
        stage: str,
        system: str,
        user: str,
        schema: type[M],
        images: Sequence[Image] = (),
        max_tokens: int = 4096,
    ) -> M:
        """Ask ``role``'s model for JSON matching ``schema``.

        Raises:
            ProviderUnavailableError: No credentials for the role's model.
            BudgetExceededError: The call would exceed the run's cost cap.
            ProviderRefusalError: The model refused.
            InvalidOutputError: Still invalid after ``max_repairs`` repairs.
            ProviderError: Any other provider failure (after LiteLLM's retries).
        """
        import litellm

        from buckclips.providers import local

        # Keeps LiteLLM from printing its own debug banners (which can include request
        # details) on errors; our redacted error is what the user sees.
        litellm.suppress_debug_info = True
        model = self.model_for(role)
        ok, reason = self.available(role)
        if not ok:
            raise ProviderUnavailableError(reason)

        schema_json = schema.model_json_schema()
        schema_text = json.dumps(schema_json, separators=(",", ":"))
        system_full = (
            f"{system}\n\nReply with ONE JSON object only, no prose, matching this JSON "
            f"Schema:\n{schema_text}"
        )
        content: list[dict[str, Any]] = [{"type": "text", "text": user}]
        content += [{"type": "image_url", "image_url": {"url": img.data_url()}} for img in images]
        messages: list[dict[str, Any]] = [
            {"role": "system", "content": system_full},
            {"role": "user", "content": content if images else user},
        ]

        last_error = ""
        for attempt in range(1, self.max_repairs + 2):
            est_in = self._estimate_input(model, messages, len(images))
            try:
                self.meter.reserve(model, est_in, max_tokens)
            except BudgetExceededError:
                self.meter.record(
                    CallRecord(
                        stage=stage,
                        role=role,
                        model=model,
                        status="skipped_budget",
                        attempt=attempt,
                    )
                )
                raise
            t0 = time.monotonic()
            try:
                # No temperature/top_p: newer models reject sampling parameters, and
                # drop_params strips anything else a provider doesn't accept.
                resp = litellm.completion(
                    model=model,
                    messages=messages,
                    max_tokens=max_tokens,
                    num_retries=2,
                    drop_params=True,
                    **{"timeout": 600, **local.call_options(model, self.settings, schema_json)},
                )
            except Exception as exc:
                # Provider errors can quote the key back; redact before truncating so a
                # key cut at the limit can't slip under the pattern length.
                message = redact(str(exc))
                self.meter.record(
                    CallRecord(
                        stage=stage,
                        role=role,
                        model=model,
                        status="error",
                        attempt=attempt,
                        error=message[:300],
                        duration_s=round(time.monotonic() - t0, 2),
                    )
                )
                raise ProviderError(f"{model}: {message}") from exc

            usage = getattr(resp, "usage", None)
            in_tok = int(getattr(usage, "prompt_tokens", 0) or est_in)
            out_tok = int(getattr(usage, "completion_tokens", 0) or 0)
            choice = resp.choices[0]
            finish = str(getattr(choice, "finish_reason", "") or "")
            text = getattr(choice.message, "content", None) or ""
            rec = CallRecord(
                stage=stage,
                role=role,
                model=model,
                status="ok",
                attempt=attempt,
                input_tokens=in_tok,
                output_tokens=out_tok,
                cost_usd=round(self.meter.cost(model, in_tok, out_tok), 6),
                duration_s=round(time.monotonic() - t0, 2),
            )

            if finish in ("content_filter", "refusal"):
                rec.status = "refused"
                self.meter.record(rec)
                raise ProviderRefusalError(f"{model} declined the request ({finish})")
            try:
                parsed = schema.model_validate(extract_json(text))
            except (ValueError, ValidationError) as exc:
                rec.status, rec.error = "invalid_output", str(exc)[:300]
                self.meter.record(rec)
                if finish == "length":
                    # Truncated output: repeating the same request would truncate again.
                    raise InvalidOutputError(f"{model} hit max_tokens={max_tokens}") from exc
                last_error = str(exc)[:1500]
                messages.append(
                    {
                        "role": "user",
                        "content": "Your previous reply was not valid. Problem:\n"
                        f"{last_error}\nReply again with ONE JSON object matching the schema.",
                    }
                )
                continue
            self.meter.record(rec)
            return parsed
        raise InvalidOutputError(f"{model} output invalid after repairs: {last_error[:300]}")
