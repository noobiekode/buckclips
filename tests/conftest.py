"""Shared pytest configuration."""

from __future__ import annotations

from collections.abc import Iterator

import pytest


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption("--run-slow", action="store_true", help="run tests marked slow")


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    if config.getoption("--run-slow"):
        return
    skip_slow = pytest.mark.skip(reason="needs --run-slow")
    for item in items:
        if "slow" in item.keywords:
            item.add_marker(skip_slow)


class _MemoryKeyring:
    """Stand-in for the system keychain so tests never read or write real keys."""

    def __init__(self) -> None:
        self.items: dict[tuple[str, str], str] = {}


@pytest.fixture(autouse=True)
def memory_keychain(monkeypatch: pytest.MonkeyPatch) -> Iterator[_MemoryKeyring]:
    import keyring
    from keyring.backend import KeyringBackend
    from keyring.errors import PasswordDeleteError

    from buckclips import apikeys

    store = _MemoryKeyring()

    class Backend(KeyringBackend):
        priority = 1

        def get_password(self, service: str, username: str) -> str | None:
            return store.items.get((service, username))

        def set_password(self, service: str, username: str, password: str) -> None:
            store.items[(service, username)] = password

        def delete_password(self, service: str, username: str) -> None:
            if store.items.pop((service, username), None) is None:
                raise PasswordDeleteError(username)

    previous = keyring.get_keyring()
    keyring.set_keyring(Backend())  # type: ignore[no-untyped-call]
    monkeypatch.setattr(apikeys, "_from_keychain", set())
    monkeypatch.setattr(apikeys, "_loaded", False)
    yield store
    keyring.set_keyring(previous)
