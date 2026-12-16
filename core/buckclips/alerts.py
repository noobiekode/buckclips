"""Alerts: tell the user when clips are ready (ADR 0035).

Three channels, each optional and set up from Settings or the environment:

- **Discord**: a message posted to a channel webhook (``BUCKCLIPS_DISCORD_WEBHOOK_URL``).
- **Telegram**: a message from the user's own bot (``BUCKCLIPS_TELEGRAM_BOT_TOKEN`` and
  ``BUCKCLIPS_TELEGRAM_CHAT_ID``).
- **Webhook**: a JSON POST to any URL, for n8n, Zapier or a script
  (``BUCKCLIPS_WEBHOOK_URL``), signed with HMAC-SHA256 when ``BUCKCLIPS_WEBHOOK_SECRET``
  is set.

These values are secrets (a Discord webhook URL or a bot token lets anyone post), so
the server keeps the ones saved from the UI in the OS keychain (``buckclips.apikeys``),
like AI keys, and they are redacted from logs. Sending is best-effort: a failed alert
is reported, never raised into the job that triggered it.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping
from dataclasses import asdict, dataclass, field
from typing import Any, Literal

from buckclips.redact import redact

Event = Literal["clips_ready", "run_failed", "live_ended"]
Channel = Literal["discord", "telegram", "webhook"]

#: Environment variables per channel: (name, required, secret).
CHANNEL_VARS: dict[Channel, tuple[tuple[str, bool], ...]] = {
    "discord": (("BUCKCLIPS_DISCORD_WEBHOOK_URL", True),),
    "telegram": (("BUCKCLIPS_TELEGRAM_BOT_TOKEN", True), ("BUCKCLIPS_TELEGRAM_CHAT_ID", True)),
    "webhook": (("BUCKCLIPS_WEBHOOK_URL", True), ("BUCKCLIPS_WEBHOOK_SECRET", False)),
}
CHANNEL_NAMES: dict[Channel, str] = {
    "discord": "Discord",
    "telegram": "Telegram",
    "webhook": "Webhook",
}
ALL_VARS: tuple[str, ...] = tuple(v for vs in CHANNEL_VARS.values() for v, _ in vs)
TIMEOUT_S = 10.0
_DISCORD_PREFIXES = ("https://discord.com/api/webhooks/", "https://discordapp.com/api/webhooks/",
                     "https://ptb.discord.com/api/webhooks/",
                     "https://canary.discord.com/api/webhooks/")  # fmt: skip


@dataclass(frozen=True)
class ClipLine:
    """One clip mentioned in an alert."""

    title: str
    score: float | None = None
    url: str | None = None


@dataclass(frozen=True)
class Alert:
    """What happened, in a form every channel can render."""

    event: Event
    title: str  # the video's or stream's title
    project: str | None = None
    clip_count: int = 0
    clips: list[ClipLine] = field(default_factory=list)  # the best few
    url: str | None = None  # where to watch them in the app
    error: str | None = None
    hint: str | None = None

    def headline(self) -> str:
        if self.event == "run_failed":
            return f"Clipping failed: {self.title}"
        what = "Live session ended" if self.event == "live_ended" else "Clips ready"
        n = self.clip_count
        return f"{what}: {n} clip{'' if n == 1 else 's'} from {self.title}"

    def lines(self) -> list[str]:
        """The body as plain lines (no markup), shared by Discord and Telegram."""
        out: list[str] = []
        for c in self.clips:
            score = f" ({round(c.score * 100)})" if c.score is not None else ""
            out.append(f"• {c.title}{score}")
        if self.error:
            out.append(self.error)
        if self.hint:
            out.append(f"Fix: {self.hint}")
        if self.url:
            out.append(self.url)
        return out


# --- configuration -------------------------------------------------------------------------


def channel_values(channel: Channel, environ: Mapping[str, str] | None = None) -> dict[str, str]:
    env = os.environ if environ is None else environ
    return {name: env.get(name, "").strip() for name, _ in CHANNEL_VARS[channel]}


def configured(channel: Channel, environ: Mapping[str, str] | None = None) -> bool:
    values = channel_values(channel, environ)
    return all(values[name] for name, required in CHANNEL_VARS[channel] if required)


def enabled_channels(environ: Mapping[str, str] | None = None) -> list[Channel]:
    return [c for c in CHANNEL_VARS if configured(c, environ)]


def validate(channel: Channel, values: Mapping[str, str]) -> str | None:
    """Why ``values`` can't work for ``channel``, or None when they look right."""
    if channel == "discord":
        url = values.get("BUCKCLIPS_DISCORD_WEBHOOK_URL", "")
        if not url.startswith(_DISCORD_PREFIXES):
            return "Paste the webhook URL from Discord: Server Settings → Integrations → Webhooks."
    elif channel == "telegram":
        token = values.get("BUCKCLIPS_TELEGRAM_BOT_TOKEN", "")
        chat = values.get("BUCKCLIPS_TELEGRAM_CHAT_ID", "")
        if ":" not in token or not token.split(":", 1)[0].isdigit():
            return "Paste the bot token BotFather gave you (it looks like 123456:ABC…)."
        if not chat.lstrip("-").isdigit() and not chat.startswith("@"):
            return "The chat ID is a number (or @channelname); see docs/alerts.md to find it."
    elif channel == "webhook":
        url = values.get("BUCKCLIPS_WEBHOOK_URL", "")
        if not url.startswith(("https://", "http://")):
            return "The webhook URL must start with https:// (or http:// on your own network)."
    return None


# --- payloads ------------------------------------------------------------------------------


def discord_payload(alert: Alert) -> dict[str, Any]:
    colour = 0xD12A1F if alert.event == "run_failed" else 0xF8D33A
    embed: dict[str, Any] = {
        "title": alert.headline()[:256],
        "description": "\n".join(alert.lines())[:4000],
        "color": colour,
    }
    if alert.url:
        embed["url"] = alert.url
    return {"username": "buckclips", "embeds": [embed], "allowed_mentions": {"parse": []}}


def telegram_payload(alert: Alert, chat_id: str) -> dict[str, Any]:
    text = "\n".join([alert.headline(), "", *alert.lines()]).strip()
    return {"chat_id": chat_id, "text": text[:4000], "disable_web_page_preview": True}


def webhook_payload(alert: Alert) -> dict[str, Any]:
    data = asdict(alert)
    data["headline"] = alert.headline()
    data["sent_at"] = int(time.time())
    return data


def sign(body: bytes, secret: str) -> str:
    """``sha256=<hex>`` HMAC of the raw body, sent as ``X-Buckclips-Signature``."""
    return "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


# --- sending -------------------------------------------------------------------------------

Post = Callable[[str, bytes, dict[str, str]], int]


def _post(url: str, body: bytes, headers: dict[str, str]) -> int:
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")
    with urllib.request.urlopen(req, timeout=TIMEOUT_S) as resp:  # a URL the user set up
        return int(resp.status)


@dataclass(frozen=True)
class Delivery:
    channel: Channel
    ok: bool
    error: str | None = None


def send(
    alert: Alert,
    channels: list[Channel] | None = None,
    environ: Mapping[str, str] | None = None,
    post: Post = _post,
) -> list[Delivery]:
    """Send ``alert`` to every configured channel (or just ``channels``).

    Never raises: each channel's outcome is returned, with a redacted error.
    """
    out: list[Delivery] = []
    for channel in channels if channels is not None else enabled_channels(environ):
        values = channel_values(channel, environ)
        if not configured(channel, environ):
            out.append(Delivery(channel, False, f"{CHANNEL_NAMES[channel]} isn't set up"))
            continue
        headers = {"Content-Type": "application/json", "User-Agent": "buckclips"}
        if channel == "discord":
            url = values["BUCKCLIPS_DISCORD_WEBHOOK_URL"]
            payload = discord_payload(alert)
        elif channel == "telegram":
            url = (
                f"https://api.telegram.org/bot{values['BUCKCLIPS_TELEGRAM_BOT_TOKEN']}/sendMessage"
            )
            payload = telegram_payload(alert, values["BUCKCLIPS_TELEGRAM_CHAT_ID"])
        else:
            url = values["BUCKCLIPS_WEBHOOK_URL"]
            payload = webhook_payload(alert)
            headers["X-Buckclips-Event"] = alert.event
        body = json.dumps(payload).encode()
        if channel == "webhook" and values.get("BUCKCLIPS_WEBHOOK_SECRET"):
            headers["X-Buckclips-Signature"] = sign(body, values["BUCKCLIPS_WEBHOOK_SECRET"])
        try:
            status = post(url, body, headers)
            ok = 200 <= status < 300
            out.append(Delivery(channel, ok, None if ok else f"the server answered {status}"))
        except urllib.error.HTTPError as exc:
            out.append(Delivery(channel, False, f"the server answered {exc.code}"))
        except Exception as exc:  # network trouble, bad URL, …
            secrets = [v for v in values.values() if v]
            out.append(Delivery(channel, False, redact(f"{type(exc).__name__}: {exc}", secrets)))
    return out


def test_alert(app_url: str | None = None) -> Alert:
    """A harmless alert for the Settings page's Test button."""
    return Alert(
        event="clips_ready",
        title="Test from buckclips",
        clip_count=2,
        clips=[
            ClipLine("This is how your alerts will look", 0.86),
            ClipLine("Real ones list the best clips of each video", 0.71),
        ],
        url=app_url,
    )
