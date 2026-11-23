"""Romanized (Hinglish-style) captions for Indic-script transcripts (ADR 0022).

The good path asks the cheap ``package`` model to romanize a clip's words one for
one (it knows "सब्सक्राइब" is "subscribe"). This module also holds the fallback for
when there's no key or budget: a small rule-based Devanagari romanizer that writes
the way people type Hinglish ("bhai", "kya", "nahin", "kamra"), not scholarly
transliteration ("bhāī", "kyā", "kamarā").

Rules worth knowing:

- Long vowels are written short (आ → a, ई → i, ऊ → u), as in everyday Hinglish.
- **Schwa deletion:** Hindi drops the inherent "a" at the end of a word and in the
  middle of many words (कमरा is "kamra", not "kamara"). We apply the standard
  right-to-left heuristic: drop a consonant's inherent "a" when the previous
  syllable has a vowel and the next one keeps its vowel.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass

from pydantic import BaseModel, Field, create_model

from buckclips.models import Word

_VIRAMA = "्"
_NUKTA = "़"
_ANUSVARA = "ं"
_CHANDRABINDU = "ँ"
_VISARGA = "ः"

_CONSONANTS = {
    "क": "k", "ख": "kh", "ग": "g", "घ": "gh", "ङ": "n",
    "च": "ch", "छ": "chh", "ज": "j", "झ": "jh", "ञ": "n",
    "ट": "t", "ठ": "th", "ड": "d", "ढ": "dh", "ण": "n",
    "त": "t", "थ": "th", "द": "d", "ध": "dh", "न": "n",
    "प": "p", "फ": "ph", "ब": "b", "भ": "bh", "म": "m",
    "य": "y", "र": "r", "ल": "l", "व": "v", "श": "sh",
    "ष": "sh", "स": "s", "ह": "h", "ळ": "l",
    # precomposed nukta letters (Urdu/English sounds)
    "क़": "k", "ख़": "kh", "ग़": "g", "ज़": "z", "ड़": "d", "ढ़": "rh", "फ़": "f", "य़": "y",
}  # fmt: skip
# Base consonant + combining nukta → the sound it marks.
_NUKTA_FORMS = {"क": "k", "ख": "kh", "ग": "g", "ज": "z", "ड": "d", "ढ": "rh", "फ": "f",
                "य": "y"}  # fmt: skip
_VOWELS = {"अ": "a", "आ": "a", "इ": "i", "ई": "i", "उ": "u", "ऊ": "u", "ऋ": "ri", "ए": "e",
           "ऐ": "ai", "ओ": "o", "औ": "au", "ऍ": "e", "ऑ": "o"}  # fmt: skip
_MATRAS = {"ा": "a", "ि": "i", "ी": "i", "ु": "u", "ू": "u", "ृ": "ri", "े": "e", "ै": "ai",
           "ो": "o", "ौ": "au", "ॅ": "e", "ॉ": "o"}  # fmt: skip
_DIGITS = {chr(0x0966 + i): str(i) for i in range(10)}
_PUNCT = {"।": ".", "॥": "."}

# Indic script blocks: Devanagari through Malayalam.
_INDIC = re.compile(r"[ऀ-ൿ]")


@dataclass
class _Syllable:
    onset: str  # romanized consonant cluster ("" for a bare vowel)
    vowel: str  # "a" when inherent, the matra/vowel otherwise, "" after a final virama
    inherent: bool
    coda: str = ""  # nasal or visarga


def indic_share(words: Sequence[Word]) -> float:
    """Fraction of letters in the words that are in an Indic script."""
    # Letters *and* combining marks: Devanagari vowel signs are marks, and leaving them
    # out of the total while counting them as Indic would overstate the share.
    chars = [c for w in words for c in w.text if unicodedata.category(c)[0] in "LM"]
    indic = sum(1 for c in chars if _INDIC.match(c))
    return indic / len(chars) if chars else 0.0


def _syllables(word: str) -> list[_Syllable] | None:
    """Split a Devanagari word into syllables; None if it has other characters."""
    out: list[_Syllable] = []
    i = 0
    cluster = ""  # consonants joined by virama, waiting for their vowel
    while i < len(word):
        ch = word[i]
        nxt = word[i + 1] if i + 1 < len(word) else ""
        if ch in _CONSONANTS:
            sound = _NUKTA_FORMS.get(ch, _CONSONANTS[ch]) if nxt == _NUKTA else _CONSONANTS[ch]
            i += 2 if nxt == _NUKTA else 1
            after = word[i] if i < len(word) else ""
            if after == _VIRAMA:
                cluster += sound
                i += 1
                continue
            if after in _MATRAS:
                out.append(_Syllable(cluster + sound, _MATRAS[after], False))
                i += 1
            else:
                out.append(_Syllable(cluster + sound, "a", True))
            cluster = ""
        elif ch in _VOWELS:
            out.append(_Syllable(cluster, _VOWELS[ch], False))
            cluster = ""
            i += 1
        elif ch in (_ANUSVARA, _CHANDRABINDU, _VISARGA) and out:
            out[-1].coda += "h" if ch == _VISARGA else "n"
            i += 1
        else:
            return None
    if cluster:  # word ends in a virama (e.g. a deliberate half letter)
        out.append(_Syllable(cluster, "", False))
    return out


def _delete_schwas(syls: list[_Syllable]) -> None:
    # Word-final inherent "a" is silent in Hindi (except in one-syllable words).
    if len(syls) > 1 and syls[-1].inherent and not syls[-1].coda:
        syls[-1].vowel = ""
    # Medial: right to left, VC(a)CV → VCCV. The first syllable always keeps its vowel.
    for i in range(len(syls) - 2, 0, -1):
        s, prev, nxt = syls[i], syls[i - 1], syls[i + 1]
        if s.inherent and not s.coda and prev.vowel and nxt.vowel and s.onset and nxt.onset:
            s.vowel = ""


def _is_edge_punct(ch: str) -> bool:
    return unicodedata.category(ch)[0] in "PSZ" or ch in _PUNCT


def romanize_word(word: str) -> str:
    """Romanize one word; non-Devanagari text is returned unchanged."""
    core = word.strip()
    lead = word[: len(word) - len(word.lstrip())]
    # Split off punctuation at the edges. Not with \W: Python counts Devanagari vowel
    # signs (combining marks) as non-word characters, which would cut "क्या" to "क्य".
    start, end = 0, len(core)
    while start < end and _is_edge_punct(core[start]):
        start += 1
    while end > start and _is_edge_punct(core[end - 1]):
        end -= 1
    pre, body, post = core[:start], core[start:end], core[end:]
    post = "".join(_PUNCT.get(c, c) for c in post)
    body = "".join(_DIGITS.get(c, c) for c in body)
    syls = _syllables(body)
    if syls is None or not syls:
        return lead + pre + body + post
    _delete_schwas(syls)
    text = "".join(s.onset + s.vowel + s.coda for s in syls)
    return lead + pre + text + post


def romanize_words(words: Sequence[Word]) -> list[str]:
    """Rule-based romanization, one output string per input word."""
    return [romanize_word(w.text).strip() for w in words]


# --- LLM path -------------------------------------------------------------------------

SYSTEM = (
    "You write captions for gaming streams. You romanize Hindi/Hinglish speech the way "
    "Indian viewers type it on YouTube and Instagram."
)

TASK = """Romanize each numbered word of this transcript excerpt, one for one.

Rules:
- Hindi words: common Hinglish spelling, e.g. "भाई" -> "bhai", "क्या" -> "kya",
  "नहीं" -> "nahi", "ये" -> "ye", "हो गया" -> "ho" "gaya".
- English words written in Devanagari: normal English spelling, e.g.
  "सब्सक्राइब" -> "subscribe", "लेट्स" -> "let's", "गेम" -> "game".
- Words already in Latin script: keep them as they are.
- Keep punctuation attached to its word; "।" becomes ".".
- Return exactly {n} strings, in the same order, one per numbered word. Never merge,
  split, add or drop words. Use "" only for a pure filler sound.

Words:
{words}
"""

# Words per call. At 150 the cheap model miscounted (148) on a real stream even
# after repairs; 60 keeps the one-for-one count reliable.
BATCH = 60
TOKENS_PER_WORD = 28  # output budget; replies measured ~14 tokens per word


def romanized_schema(n: int) -> type[BaseModel]:
    """A response model requiring exactly ``n`` strings (count mismatches get repaired)."""
    model: type[BaseModel] = create_model(
        "Romanized",
        words=(list[str], Field(min_length=n, max_length=n, description="One per input word.")),
    )
    return model


def numbered(words: Sequence[Word]) -> str:
    return "\n".join(f"{i + 1}. {w.text.strip()}" for i, w in enumerate(words))
