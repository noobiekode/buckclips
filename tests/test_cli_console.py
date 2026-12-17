"""The CLI writes UTF-8 on Windows consoles (cp1252 can't print "→" or Hindi)."""

from __future__ import annotations

import io
import sys

import pytest

from buckclips_cli import main as cli


def test_windows_console_is_switched_to_utf8(monkeypatch: pytest.MonkeyPatch) -> None:
    out = io.TextIOWrapper(io.BytesIO(), encoding="cp1252")
    err = io.TextIOWrapper(io.BytesIO(), encoding="cp1252")
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(sys, "stdout", out)
    monkeypatch.setattr(sys, "stderr", err)
    cli._utf8_console()
    assert out.encoding == "utf-8" and err.encoding == "utf-8"
    print("Settings → API keys, भाई")  # would raise UnicodeEncodeError on cp1252


def test_other_systems_are_left_alone(monkeypatch: pytest.MonkeyPatch) -> None:
    out = io.TextIOWrapper(io.BytesIO(), encoding="latin-1")
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(sys, "stdout", out)
    cli._utf8_console()
    assert out.encoding == "latin-1"
