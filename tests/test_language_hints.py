"""Clues about the spoken language from the chat and the platform (transcribe/hints.py)."""

from __future__ import annotations

from buckclips.models import ChatMessage
from buckclips.transcribe.hints import chat_language, language_hint
from buckclips.transcribe.stage import pick_language

# Real chat from a Hindi BGMI stream, and an English one.
HINGLISH = [
    "giveaway krolo na ho ka ho gaya hai kya hua.", "Lolz bhai mera name padho",
    "bhai mere ko bol rhe ho kya mere ghr se thoda dur", "scout", "Lolzzz to OP hai",
    "jonny kab live aayega bro", "pc games khelo bhaut din hogyee", "night vala kheloooo plzzz",
    "classic 50 kill", "@LoLzZzGaming bhai mera name padho",
]  # fmt: skip
ENGLISH = [
    "gg", "that was insane", "bro what", "LETS GO", "no way he hit that", "clip it",
    "first", "W streamer", "lol", "nice shot bro",
]  # fmt: skip


def msgs(texts: list[str]) -> list[ChatMessage]:
    return [ChatMessage(t=i, author="a", text=t) for i, t in enumerate(texts * 3)]


def test_hinglish_chat_suggests_hindi() -> None:
    assert chat_language(msgs(HINGLISH)) == "hi"
    assert chat_language(msgs(["क्या बात है भाई", "gg"] * 6)) == "hi"  # Devanagari
    assert chat_language(msgs(ENGLISH)) is None
    assert chat_language(msgs(HINGLISH[:3])[:5]) is None  # too few messages to tell


def test_the_platform_tag_wins_over_the_chat() -> None:
    assert language_hint("en-US", msgs(HINGLISH)) == "en"
    assert language_hint("hi", []) == "hi"
    assert language_hint(None, msgs(HINGLISH)) == "hi"
    assert language_hint("not a code", msgs(ENGLISH)) is None


# Whisper's per-window language probabilities on that Hindi BGMI stream (measured).
BGMI = [
    {"en": 0.8, "hi": 0.13}, {"en": 0.99}, {"en": 0.95, "hi": 0.01}, {"en": 0.97},
    {"en": 0.91}, {"en": 0.97}, {"en": 0.99}, {"en": 0.93}, {"en": 0.64, "ta": 0.13},
    {"en": 0.96, "hi": 0.01}, {"en": 0.98}, {"en": 0.99}, {"en": 0.9, "hi": 0.04},
    {"en": 0.9, "hi": 0.05}, {"en": 0.76, "hi": 0.14},
]  # fmt: skip


def test_a_hindi_clue_lets_the_vote_hear_hindi_under_game_noise() -> None:
    assert pick_language(BGMI) == "en"  # without a clue: the old, wrong answer
    assert pick_language(BGMI, hint="hi") == "hi"


def test_a_clue_never_overrides_an_english_speaker() -> None:
    english = [{"en": 0.98, "hi": 0.0}, {"en": 0.97, "hi": 0.01}] * 6
    assert pick_language(english, hint="hi") == "en"
