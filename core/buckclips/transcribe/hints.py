"""Clues about the spoken language from outside the audio.

Whisper's language detection is unreliable on gaming streams in Hindi: game sound
and English loanwords push it to "English" (a Hindi BGMI stream scored en 0.64-0.99
and hi at most 0.14 in every window), and transcribing Hindi as English produces
invented English captions. Two clues from the stream itself help:

* **The platform's language tag** (YouTube's ``language`` field), when present.
* **The chat.** An Indian audience writes in Devanagari or in romanized Hindi
  ("bhai mera name padho", "kya hua"). When enough of the chat does, Hindi is the
  likely spoken language too.

A clue never decides alone: the language vote still needs the clued language in the
audio, just at a much lower bar (``HINT_MIN_PROB``).
"""

from __future__ import annotations

import re
from collections.abc import Sequence

from buckclips.models import ChatMessage

#: A clued language counts as present in a window at this Whisper probability
#: (against 0.15 without a clue). A genuinely English speaker scores ~0.00 for
#: other languages, so this still doesn't pick Hindi for an English stream.
HINT_MIN_PROB = 0.03
MIN_CHAT_MESSAGES = 20
_HINDI_SHARE = 0.2  # of messages with a romanized-Hindi word, or Devanagari
_DEVANAGARI = re.compile("[ऀ-ॿ]")
_WORD = re.compile(r"[a-z]+")
# Common romanized-Hindi words that are not English words, so English chat with the
# odd "bro" or "gg" doesn't count.
_HINGLISH = frozenset(
    [
        "bhai", "bhaiya", "kya", "kyu", "kyun", "hai", "hain", "hoga", "hogaya", "hogya",
        "gaya", "gya", "raha", "rha", "rahe", "rhe", "tha", "thi", "nahi", "nhi", "nahin",
        "mera", "meri", "tera", "teri", "apna", "apni", "yaar", "haan", "acha", "accha",
        "achha", "bahut", "bohot", "bhot", "kaise", "kaisa", "kaun", "kab", "kuch", "abhi",
        "bol", "bolo", "dekho", "chal", "chalo", "aaja", "karo", "krlo", "krolo", "karlo",
        "kardo", "khelo", "khel", "mat", "matlab", "sahi", "bilkul", "theek", "thik", "ekdum",
        "jaldi", "wala", "wali", "vala", "vali", "hum", "tum", "aap", "aapka", "tumhara",
        "hamara", "humara", "padho", "dikha", "dikhao",
    ]
)  # fmt: skip


def chat_language(messages: Sequence[ChatMessage]) -> str | None:
    """``"hi"`` when the chat is clearly written by Hindi speakers, else None."""
    texts = [m.text.lower() for m in messages if m.text.strip()]
    if len(texts) < MIN_CHAT_MESSAGES:
        return None
    hindi = sum(
        1 for t in texts if _DEVANAGARI.search(t) or any(w in _HINGLISH for w in _WORD.findall(t))
    )
    return "hi" if hindi / len(texts) >= _HINDI_SHARE else None


def language_hint(platform_language: str | None, messages: Sequence[ChatMessage]) -> str | None:
    """The spoken language the stream itself suggests, or None.

    The platform's tag wins (its two-letter code, so ``en-US`` gives ``en``); the
    chat is the fallback.
    """
    if platform_language:
        code = platform_language.strip().lower().split("-")[0].split("_")[0]
        if re.fullmatch(r"[a-z]{2}", code):
            return code
    return chat_language(messages)
