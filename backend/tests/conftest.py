from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from echo_backend import recall
from echo_backend.audio import speaker_id
from echo_backend.companion import Companion


class MemoryKeyring:
    """Stands in for the OS keyring so no test reads or deletes the user's real secrets."""

    def __init__(self) -> None:
        self.values: dict[tuple[str, str], str] = {}

    def get_password(self, service: str, account: str) -> str | None:
        return self.values.get((service, account))

    def set_password(self, service: str, account: str, value: str) -> None:
        self.values[(service, account)] = value

    def delete_password(self, service: str, account: str) -> None:
        self.values.pop((service, account), None)


@pytest.fixture(autouse=True)
def hermetic_companion(
    monkeypatch: pytest.MonkeyPatch, tmp_path_factory: pytest.TempPathFactory
) -> Iterator[None]:
    """Keep runtime tests away from the user's routines and the desktop probes.

    The background loop samples the real foreground window, calendars and Wi-Fi; tests that
    need it drive `Companion` directly with their own event bus.
    """
    config_dir = tmp_path_factory.mktemp("companion-config")
    original = Companion.__init__

    def init(self: Companion, *args: Any, **kwargs: Any) -> None:
        kwargs["config_dir"] = Path(config_dir)
        original(self, *args, **kwargs)

    async def idle(self: Companion) -> None:
        self.apply()

    secrets = MemoryKeyring()
    monkeypatch.setattr(recall, "keyring", secrets)
    monkeypatch.setattr(speaker_id, "keyring", secrets)
    monkeypatch.setattr(Companion, "__init__", init)
    monkeypatch.setattr(Companion, "run", idle)
    yield
