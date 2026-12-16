"""Keep API keys out of logs, artifacts and terminal output.

Keys only ever live in the environment (``.env`` is loaded into it), never in
:class:`~buckclips.config.Settings`. The risk is indirect: a provider error message
can echo a key or part of one (``Incorrect API key provided: sk-…abcd``), and that
text would otherwise flow into ``manifest.json``, ``llm_calls.jsonl``,
``selection.json`` notes or the console. So every sink that persists or prints
free text passes it through :func:`redact` first:

* :func:`buckclips.pipeline.io.write_text_atomic` (every artifact and HTML file),
* the cost meter's ``llm_calls.jsonl`` writer,
* every log record (:func:`install_log_redaction`), and the CLI's error output.
"""

from __future__ import annotations

import logging
import os
import re
from collections.abc import Iterable, Mapping
from typing import Any

REDACTED = "[REDACTED]"

# Env var names whose values are treated as secrets.
_SECRET_NAME = re.compile(
    r"(API_KEY|_TOKEN|_SECRET|PASSWORD|ACCESS_KEY|PROXY|_WEBHOOK_URL)$|^HF_TOKEN$"
)

# Shapes of well-known keys, for values not (or no longer) in the environment,
# such as a key pasted into a config file or quoted back by a provider.
_KEY_SHAPES = re.compile(
    r"sk-ant-[A-Za-z0-9_\-]{10,}"  # Anthropic
    r"|sk-(?:proj-|or-v1-)?[A-Za-z0-9_\-]{20,}"  # OpenAI, OpenRouter
    r"|gsk_[A-Za-z0-9]{20,}"  # Groq
    r"|AIza[0-9A-Za-z_\-]{30,}"  # Google
    r"|xai-[A-Za-z0-9]{20,}"  # xAI
    r"|hf_[A-Za-z0-9]{20,}"  # Hugging Face
    r"|(?i:bearer)\s+[A-Za-z0-9._\-]{16,}"
    r"|discord(?:app)?\.com/api/webhooks/\d+/[A-Za-z0-9_\-]{20,}"  # Discord webhook
    r"|(?<![0-9])\d{6,12}:[A-Za-z0-9_\-]{30,}"  # Telegram bot token (also after "bot")
)

# Shorter values are too likely to collide with ordinary text to replace blindly.
_MIN_SECRET_LEN = 8


def secret_values(environ: Mapping[str, str] | None = None) -> list[str]:
    """Values of secret-looking environment variables, longest first."""
    env = os.environ if environ is None else environ
    values = {v for k, v in env.items() if _SECRET_NAME.search(k) and len(v) >= _MIN_SECRET_LEN}
    # Longest first so a key that contains another is replaced whole.
    return sorted(values, key=len, reverse=True)


def redact(text: str, extra: Iterable[str] = ()) -> str:
    """Replace secrets in ``text`` with ``[REDACTED]``.

    Args:
        text: Any text about to be written or printed.
        extra: Additional literal secrets to remove.

    Returns:
        ``text`` with environment secrets, ``extra`` values and key-shaped tokens removed.
    """
    for value in [*secret_values(), *extra]:
        if len(value) >= _MIN_SECRET_LEN and value in text:
            text = text.replace(value, REDACTED)
    return _KEY_SHAPES.sub(REDACTED, text)


def redact_obj(value: Any) -> Any:
    """:func:`redact` every string inside nested dicts, lists and tuples.

    For structured messages leaving the process, such as the local server's job events.
    """
    if isinstance(value, str):
        return redact(value)
    if isinstance(value, dict):
        return {k: redact_obj(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [redact_obj(v) for v in value]
    return value


def _redact_record(record: logging.LogRecord) -> None:
    try:
        message = record.getMessage()
    except Exception:  # bad format args: leave it for the handler to report
        return
    cleaned = redact(message)
    if cleaned != message:
        record.msg, record.args = cleaned, None
    if record.exc_info and record.exc_info[1] is not None:
        # Tracebacks are formatted later from exc_info; pre-format and redact them now.
        record.exc_text = redact(logging.Formatter().formatException(record.exc_info))
        record.exc_info = None


_installed = False


def install_log_redaction() -> None:
    """Redact every log record from every logger, for the rest of the process.

    This wraps the log-record factory rather than adding handler filters, because
    libraries such as LiteLLM attach their own handlers after import, and a filter
    on one handler never sees records sent to another. Calling it twice is harmless.
    """
    global _installed
    if _installed:
        return
    base = logging.getLogRecordFactory()

    def factory(*args: object, **kwargs: object) -> logging.LogRecord:
        record = base(*args, **kwargs)
        _redact_record(record)
        return record

    logging.setLogRecordFactory(factory)
    _installed = True
