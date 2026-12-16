"""Hindi/Hinglish support: language voting, script-aware checks, VAD helpers, cues."""

from __future__ import annotations

import numpy as np
import pytest

from buckclips.signals.text import _phrase_patterns, fold_text, load_lexicon
from buckclips.transcribe.postprocess import compression_ratio, whisper_compression_threshold
from buckclips.transcribe.stage import VOTE_WINDOWS, pick_language, vote_windows
from buckclips.transcribe.vad import SAMPLE_RATE, SpeechSpan, merge_spans, mute_outside


def test_pick_language_handles_hinglish_and_english_game_audio() -> None:
    # Measured on a GTA VI Hinglish stream: talk windows lean English but carry
    # real Hindi probability; gameplay windows are English NPC dialogue.
    hinglish = [
        {"en": 0.74, "hi": 0.19}, {"en": 0.53, "hi": 0.41}, {"en": 0.99},
        {"en": 0.99}, {"en": 1.0}, {"en": 0.99}, {"en": 0.86, "hi": 0.08},
    ]  # fmt: skip
    assert pick_language(hinglish) == "hi"
    # An English streamer (even with an accent) never gets close.
    english = [{"en": 0.97, "hi": 0.02}] * 6 + [{"en": 0.8, "hi": 0.16}]
    assert pick_language(english) == "en"
    assert pick_language([{"hi": 0.7, "en": 0.2}] * 3) == "hi"
    assert pick_language([{"es": 0.9}]) == "es"
    assert pick_language([{}, {}]) is None


def test_pick_language_is_general_and_configurable() -> None:
    # Spanish streamer, English game: same rule, any language.
    rows = [{"en": 0.8, "es": 0.2}] * 3 + [{"en": 0.99}] * 5
    assert pick_language(rows) == "es"
    # Hindi/Urdu confusion: the language with the larger total wins.
    rows = [{"en": 0.5, "hi": 0.3, "ur": 0.2}] * 4
    assert pick_language(rows) == "hi"
    # Stricter thresholds keep English.
    rows = [{"en": 0.8, "es": 0.2}] * 3 + [{"en": 0.99}] * 5
    assert pick_language(rows, min_prob=0.3) == "en"
    assert pick_language(rows, min_window_fraction=0.5) == "en"


def test_vote_windows_skip_intro_and_outro() -> None:
    starts = vote_windows(9000.0)
    assert len(starts) == VOTE_WINDOWS
    assert min(starts) > 9000 * 0.05 and max(starts) + 30 < 9000 * 0.95
    assert vote_windows(20.0) == [0.0]


def test_whisper_threshold_is_scaled_for_non_latin_scripts() -> None:
    assert whisper_compression_threshold("en") == 2.4
    assert whisper_compression_threshold(None) == 2.4
    assert whisper_compression_threshold("hi") > 3.6  # ordinary Hindi measured up to 3.6
    assert 2.4 < whisper_compression_threshold("ru") < whisper_compression_threshold("hi")


def test_compression_ratio_is_script_neutral() -> None:
    hindi = "नहीं हो रहा है छोड़ो कोई बात नहीं है अपना कंधा रख दो वैसे कायदे से क्यों दिख रहा हूं"
    english = "nothing is happening, leave it, no problem, keep your shoulder there, why am I seen"
    assert abs(compression_ratio(hindi) - compression_ratio(english)) < 0.5
    assert compression_ratio("भाई " * 40) > 5


def test_merge_spans_pads_merges_and_clamps() -> None:
    spans = [SpeechSpan(0.1, 1.0), SpeechSpan(1.5, 2.0), SpeechSpan(5.0, 9.9)]
    merged = merge_spans(spans, pad_s=0.3, merge_gap_s=1.0, total_s=10.0)
    assert merged == [SpeechSpan(0.0, 2.3), SpeechSpan(4.7, 10.0)]


def test_mute_outside_keeps_only_speech_on_the_same_timeline() -> None:
    audio = np.ones(SAMPLE_RATE * 4, dtype=np.float32)
    out = mute_outside(audio, [SpeechSpan(1.0, 2.0)])
    assert len(out) == len(audio)
    assert out[:SAMPLE_RATE].sum() == 0 and out[SAMPLE_RATE : 2 * SAMPLE_RATE].all()
    assert out[2 * SAMPLE_RATE :].sum() == 0


@pytest.mark.parametrize(
    ("text", "category"),
    [
        ("अरे बाप रे ये क्या हो गया", "shock"),
        ("लेट्स गो भाई मज़ा आ गया", "hype"),  # nukta spelling still matches
        ("मैं मर गया यार", "fail"),
        ("okay gg", "hype"),  # Latin English inside a Hindi transcript
    ],
)
def test_hindi_cues_match(text: str, category: str) -> None:
    patterns = _phrase_patterns(load_lexicon("hi")) + _phrase_patterns(load_lexicon("en"))
    assert category in {c for c, _, p in patterns if p.search(fold_text(text))}


@pytest.mark.parametrize("text", ["मर गयाब", "वह मरगया", "आज हम गेम खेलेंगे दोस्तों भाई यार"])
def test_hindi_cues_respect_word_boundaries_and_skip_filler(text: str) -> None:
    patterns = _phrase_patterns(load_lexicon("hi"))
    assert not [c for c, _, p in patterns if p.search(fold_text(text))]


def test_silero_vad_finds_no_speech_in_silence() -> None:
    from buckclips.transcribe.vad import detect_speech, vad_available

    if not vad_available():
        pytest.skip("silero-vad not installed")
    assert detect_speech(np.zeros(SAMPLE_RATE * 3, dtype=np.float32)) == []
