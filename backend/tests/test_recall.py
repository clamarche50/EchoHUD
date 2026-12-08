import sqlite3
from datetime import datetime, timedelta
from pathlib import Path
from time import time

import pytest

from echo_backend import recall as recall_module
from echo_backend.recall import Recall, RecallTools, file_in_title, private_window, time_range
from echo_backend.tools.cards import Cards
from echo_backend.watchers import FocusChanged


class MemoryKeyring:
    def __init__(self) -> None:
        self.values: dict[tuple[str, str], str] = {}

    def get_password(self, service: str, account: str) -> str | None:
        return self.values.get((service, account))

    def set_password(self, service: str, account: str, value: str) -> None:
        self.values[(service, account)] = value

    def delete_password(self, service: str, account: str) -> None:
        self.values.pop((service, account), None)


@pytest.fixture
def keys(monkeypatch: pytest.MonkeyPatch) -> MemoryKeyring:
    store = MemoryKeyring()
    monkeypatch.setattr(recall_module, "keyring", store)
    return store


@pytest.mark.parametrize(
    ("app", "title", "private"),
    [
        ("1Password.exe", "Vault", True),
        ("chrome.exe", "New InPrivate tab - Microsoft Edge", True),
        ("firefox", "Private Browsing - Mozilla Firefox", True),
        ("chrome.exe", "Sign in - Google Accounts", True),
        ("chrome.exe", "Desjardins - AccèsD", True),
        ("Code.exe", "graph.py - echo-hud - Visual Studio Code", False),
    ],
)
def test_private_windows_are_never_recorded(app: str, title: str, private: bool) -> None:
    assert private_window(app, title) is private


def test_file_names_in_titles() -> None:
    assert file_in_title("Q3 report.pdf - Adobe Acrobat Reader") == "Q3 report.pdf"
    assert file_in_title("graph.py - echo-hud - Visual Studio Code") == "graph.py"
    assert file_in_title("Inbox - Outlook") == ""


def test_time_phrases() -> None:
    now = datetime(2026, 12, 10, 15, 30).astimezone()  # A Thursday.
    start, end = time_range("Tuesday afternoon", now)
    assert (start.day, start.hour, end.hour) == (8, 12, 18)
    start, end = time_range("before lunch", now)
    assert (start.day, start.hour, end.hour, end.minute) == (10, 5, 12, 30)
    start, end = time_range("last 3 hours", now)
    assert end - start == timedelta(hours=3)
    start, end = time_range("hier soir", now)
    assert (start.day, start.hour) == (9, 17)
    start, end = time_range("the Jira ticket", now)
    assert end - start == timedelta(days=7)


async def test_timeline_is_encrypted_merged_and_searchable(
    tmp_path: Path, keys: MemoryKeyring
) -> None:
    recall = Recall(tmp_path / "recall.db")
    base = time() - 3600
    events = [
        FocusChanged(app="Code.exe", title="graph.py - echo-hud", at=base),
        FocusChanged(app="Code.exe", title="graph.py - echo-hud", at=base + 5),  # Duplicate.
        FocusChanged(app="1Password.exe", title="Vault", at=base + 60),  # Never stored.
        FocusChanged(app="chrome.exe", title="PROJ-142 Login fails - Jira", at=base + 120),
        FocusChanged(app="Acrobat.exe", title="Q3 report.pdf - Adobe Acrobat", at=base + 600),
    ]
    stored = [recall.record(e) for e in events]
    assert stored == [True, False, False, True, True]
    raw = sqlite3.connect(tmp_path / "recall.db").execute("SELECT data FROM timeline").fetchall()
    assert all(b"Jira" not in row[0] and b"graph.py" not in row[0] for row in raw)

    moments = recall.moments(base - 10, time())
    assert [m.app for m in moments] == ["Code.exe", "chrome.exe", "Acrobat.exe"]
    assert moments[0].end - moments[0].start == pytest.approx(120)

    found = await recall.search("Jira ticket login", base - 10, time())
    assert found[0].title == "PROJ-142 Login fails - Jira"

    shown: list[str] = []
    cards = Cards(lambda event: shown.append(event.title))

    async def find(name: str) -> str:
        return f"Looking for {name}"

    tools = RecallTools(lambda: recall, cards, find)
    answer = await tools.recall_search("report pdf", "last 2 hours")
    assert "Q3 report.pdf" in answer and shown[0] == "Q3 report.pdf - Adobe Acrobat"
    card = next(iter(cards.events))
    assert cards.events[card].choices[:2] == ["Find this file", "Focus window"]
    assert await cards.choose(card, "Find this file", "") == "Looking for Q3 report.pdf"


async def test_disabled_recall_and_delete_all(tmp_path: Path, keys: MemoryKeyring) -> None:
    tools = RecallTools(lambda: None, Cards(lambda _: None))
    assert "Recall is off" in await tools.recall_search("anything")
    recall = Recall(tmp_path / "recall.db")
    recall.record(FocusChanged(app="Code.exe", title="a.py", at=time() - 30))
    recall.forget_all()
    assert recall.moments(0, time()) == [] and keys.values == {}


def test_retention_expires_old_rows(tmp_path: Path, keys: MemoryKeyring) -> None:
    recall = Recall(tmp_path / "recall.db", retention_days=7)
    recall.record(FocusChanged(app="Code.exe", title="old.py", at=time() - 8 * 86400))
    recall.record(FocusChanged(app="Code.exe", title="new.py", at=time() - 60))
    assert [m.title for m in recall.moments(0, time())] == ["new.py"]
