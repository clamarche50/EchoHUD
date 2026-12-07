import sqlite3
import subprocess
import sys
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path
from time import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from langchain_core.messages import AIMessage

from echo_backend.config import Config, Project
from echo_backend.tools import desktop, file_tasks
from echo_backend.tools.cards import Cards
from echo_backend.tools.registry import build_registry
from echo_backend.tools.reminders import Reminders
from echo_backend.tools.system_tools import Timers
from echo_backend.tools.workbench import Workbench


async def test_project_commands_search_and_git(tmp_path, monkeypatch):
    from echo_backend.tools.projects import command_progress

    repo = tmp_path / "example"
    repo.mkdir()

    def git(*args):
        return subprocess.check_output(["git", "-C", str(repo), *args], text=True).strip()

    git("init")
    git("config", "user.email", "test@example.org")
    git("config", "user.name", "Test")
    (repo / "example.py").write_text("def calculate():\n    return 2\n")
    (repo / "credentials.json").write_text('{"key":"private-example"}')
    (repo / "node_modules").mkdir()
    (repo / "node_modules" / "other.js").write_text("function calculate(){}")
    git("add", "example.py", "credentials.json")
    bench = Workbench(
        Config(
            projects={
                "demo": Project(
                    directory=repo,
                    commands={
                        "test": [
                            sys.executable,
                            "-c",
                            "import pathlib,time\nprint('started', flush=True)\n"
                            "until=time.monotonic()+4\n"
                            "while not pathlib.Path('continue-test').exists():\n"
                            "    assert time.monotonic()<until, 'no live progress'\n"
                            "    time.sleep(.01)\nprint('finished')",
                        ]
                    },
                )
            }
        ),
        tmp_path,
        lambda _: None,
    )
    projects = bench.projects
    lines = []

    def on_progress(line: str) -> None:
        lines.append(line)
        if line == "started":
            (repo / "continue-test").touch()

    ctx = command_progress.set(on_progress)
    try:
        assert "passed" in await projects.run_dev_command("test", "demo")
    finally:
        command_progress.reset(ctx)
    assert lines[0] == "started" and "finished" in list(bench.cards.events.values())[-1].body
    assert "example.py:1 calculate" in await projects.search_codebase("calculate", "symbol", "demo")
    assert "No matches" in await projects.search_codebase("private-example", "regex", "demo")
    assert "node_modules" not in await projects.search_codebase("", "structure", "demo")
    assert "example.py" in await projects.git_status_summary("demo")

    class Draft:
        async def ainvoke(self, messages):
            from langchain_core.messages import AIMessage

            assert "private-example" not in messages[-1].content
            assert "calculate" in messages[-1].content
            return AIMessage(content="Add calculation")

    monkeypatch.setattr("echo_backend.agent.graph.ollama", lambda cfg: Draft())
    assert "Add calculation" in await projects.git_diff_review("demo")
    git("rm", "--cached", "credentials.json")
    await projects.git_commit_staged("Add calculation", "demo")
    assert git("log", "-1", "--format=%s") == "Add calculation"
    assert git("ls-tree", "--name-only", "HEAD") == "example.py"


@pytest.fixture
def bench(tmp_path: Path) -> Workbench:
    return Workbench(Config(), tmp_path, lambda event: None)


async def test_google_maps_place_route_and_phone_handoff(bench: Workbench, monkeypatch):
    from urllib.parse import parse_qs, urlsplit

    from echo_backend.tools import browser

    launch = Mock()
    monkeypatch.setattr(browser, "open_chrome", launch)
    place = "Musée de l'Amérique & jardin, Québec"
    reply = await bench.desktop.open_google_maps(place)
    link = urlsplit(launch.call_args.args[0])
    assert (link.hostname, link.path) == ("www.google.com", "/maps/search/")
    assert parse_qs(link.query) == {"api": ["1"], "query": [place]}
    assert "Send to your devices" in reply
    card = next(iter(bench.cards.events.values()))
    reply = await bench.cards.choose(card.card_id, "Get directions", "")
    link = urlsplit(launch.call_args.args[0])
    assert link.path == "/maps/dir/" and parse_qs(link.query) == {
        "api": ["1"],
        "destination": [place],
    }
    assert "Send to phone" in reply
    route = browser.maps_url(place, True, "Gare du Palais", "walking")
    assert parse_qs(urlsplit(route).query) == {
        "api": ["1"],
        "destination": [place],
        "origin": ["Gare du Palais"],
        "travelmode": ["walking"],
    }
    assert "origin=" not in browser.maps_url(place, True, "my location", None)
    for invalid in (" ", "é" * 1500):
        with pytest.raises(ValueError):
            await bench.desktop.open_google_maps(invalid)
    assert launch.call_count == 2


async def test_system_overview_survives_unavailable_counter(
    bench: Workbench, tmp_path, monkeypatch
):
    from echo_backend.tools import system_tools

    monkeypatch.setattr(system_tools.psutil, "net_io_counters", Mock(side_effect=OSError()))
    registry = await build_registry(
        bench.meetings.notes, Timers(AsyncMock()), tmp_path / "none", bench
    )
    reply = await registry["system_stats"].tool.ainvoke({"section": "all"})
    card = next(iter(bench.cards.events.values()))
    assert "Full system statistics are in the HUD" in reply
    assert "Network: unavailable" in card.body
    for label in ("CPU:", "GPU:", "Memory:", "Disk:", "Battery:", "Uptime:"):
        assert label in card.body


async def test_registered_tools(bench: Workbench, tmp_path: Path) -> None:
    registry = await build_registry(
        bench.meetings.notes, Timers(AsyncMock()), tmp_path / "absent", bench
    )
    assert registry["open_google_maps"].requires_confirmation
    assert not registry["system_stats"].requires_confirmation
    names = {
        "selected_text",
        "find_files",
        "window_layout",
        "set_reminder",
        "list_reminders",
        "prepare_meeting",
        "organize_files",
        "undo_file_organization",
        "project_task",
    }
    assert names <= registry.keys()
    assert all(
        registry[n].requires_confirmation
        for n in (
            "selected_text",
            "window_layout",
            "set_reminder",
            "prepare_meeting",
            "project_task",
        )
    )


async def test_filename_search_prioritizes_exact_then_labels_related(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, bench: Workbench
) -> None:
    monkeypatch.setattr(file_tasks, "folder_path", lambda _: tmp_path)
    for filename in ("Budget-Q4.pdf", "Budget.txt", "unrelated.pdf"):
        (tmp_path / filename).touch()
    related = await bench.files.find_files("budget.PDF")
    assert "No exact filename match" in related and "Budget-Q4.pdf" in related
    assert "Budget.txt" not in related and "unrelated.pdf" not in related
    (tmp_path / "Budget.pdf").touch()
    exact = await bench.files.find_files("budget.PDF")
    assert "Budget.pdf" in exact and "Budget-Q4.pdf" not in exact
    assert "No exact filename match" not in exact


async def test_files_preview_and_undo_after_restart(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, bench: Workbench
) -> None:
    folder = tmp_path / "Downloads"
    folder.mkdir()
    monkeypatch.setattr(file_tasks, "folder_path", lambda f: folder)
    p = folder / "Screenshot invoice.png"
    p.write_bytes(b"first")
    other = folder / "Screenshot copy.png"
    other.write_bytes(b"second")
    today = datetime.now().astimezone().date().isoformat()
    assert str(p) in await bench.files.find_files("invoice", "Downloads", "png", today)
    card = next(iter(bench.cards.events.values()))
    assert card.choices == ["Open", "Show in folder", "Cancel"]
    await bench.files.organize_files("Screenshot*.png", group="extension")
    card = list(bench.cards.events.values())[-1]
    assert p.is_file() and p.name in card.body and other.name in card.body
    assert not await bench.cards.choose(card.card_id, "arbitrary", "")
    # A collision appeared after preview.
    (folder / "png").mkdir()
    collision = folder / "png" / other.name
    collision.write_bytes(b"keep me")
    receipt = await bench.cards.choose(card.card_id, "Approve moves", "")
    assert "Moved 1 of 2" in receipt
    assert not p.exists() and (folder / "png" / p.name).read_bytes() == b"first"
    assert other.exists() and collision.read_bytes() == b"keep me"
    reboot = Workbench(Config(), tmp_path, lambda e: None)
    await reboot.files.undo_file_organization()
    undo = next(iter(reboot.cards.events))
    assert "Restored 1" in await reboot.cards.choose(undo, "Undo", "")
    assert p.read_bytes() == b"first"
    assert not await reboot.cards.choose(undo, "Undo", "")


async def test_reminder_restart_snooze_done(tmp_path: Path, bench: Workbench) -> None:
    when = (datetime.now(UTC) + timedelta(hours=1)).isoformat()
    assert "Reminder saved" in await bench.reminders.set_reminder("Timesheet", when)

    def expire() -> None:
        with closing(sqlite3.connect(bench.reminders.path)) as db, db:
            db.execute("UPDATE reminders SET due=?", (time() - 60,))

    expire()
    cards = Cards(lambda e: None)
    reboot = Reminders(tmp_path, cards)
    reboot.deliver_due()
    reboot.deliver_due()
    assert len(cards.events) == 1
    key = next(iter(cards.events))
    assert "Timesheet" in cards.events[key].body
    await cards.choose(key, "Snooze 10 min", "")
    reboot.deliver_due()
    assert not cards.events and "Timesheet" in await reboot.list_reminders()
    expire()
    reboot.deliver_due()
    assert not await cards.choose(key, "Done", "")
    assert "Timesheet" in await reboot.list_reminders()
    await cards.choose(next(iter(cards.events)), "Done", "")
    assert await reboot.list_reminders() == "No pending reminders."


async def test_selection_preview_and_source_guard(
    bench: Workbench, monkeypatch: pytest.MonkeyPatch
) -> None:
    editor = Mock()
    bench.desktop.editor = editor
    monkeypatch.setattr(desktop, "selection", lambda *args: "original passage")
    result = AIMessage(content="Edited passage.")
    model = SimpleNamespace(ainvoke=AsyncMock(return_value=result))
    monkeypatch.setattr("echo_backend.agent.graph.ollama", lambda cfg: model)
    monkeypatch.setattr(desktop.pyperclip, "copy", Mock())
    assert await bench.desktop.selected_text("read") == "original passage"
    await bench.desktop.selected_text("rewrite", "make it short")
    key = next(iter(bench.cards.events))
    card = bench.cards.events[key]
    assert card.editable and card.body == "Edited passage."
    assert card.choices == ["Replace", "Copy", "Cancel"]
    editor.replace.assert_not_called()
    monkeypatch.setattr(desktop, "selection", lambda *args: "new selection")
    assert "changed" in await bench.cards.choose(key, "Replace", "Edited by user")
    saved = next(iter(bench.cards.events.values()))
    assert saved.body == "Edited by user" and "Copy" in saved.choices
    await bench.cards.choose(saved.card_id, "Cancel", "")
    editor.replace.assert_not_called()
    await bench.desktop.selected_text("translate", "French")
    await bench.cards.choose(next(iter(bench.cards.events)), "Replace", "Bonjour")
    desktop.pyperclip.copy.assert_not_called()
    editor.replace.assert_called_once_with("Bonjour")
    await bench.desktop.selected_text("explain_error")
    assert "diagnostic check" in model.ainvoke.call_args.args[0][0].content
    assert "Replace" not in list(bench.cards.events.values())[-1].choices


async def test_meeting_from_ics(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, bench: Workbench
) -> None:
    from echo_backend.tools.calendar_tools import calendar_create, load_local, local_file

    monkeypatch.setattr("echo_backend.calendar_accounts.accounts", lambda: ())
    monkeypatch.delenv("ECHOHUD_CALDAV_URL", raising=False)
    monkeypatch.setenv("ECHOHUD_ICS_FILE", str(tmp_path / "events.ics"))
    start = datetime.now(UTC) + timedelta(minutes=5)
    await calendar_create(
        "Design review", start.isoformat(), (start + timedelta(hours=1)).isoformat()
    )
    cal = load_local(local_file())
    cal.walk("VEVENT")[0].add("location", "https://meet.google.com/abc-defg-hij")
    local_file().write_bytes(cal.to_ical())
    bench.meetings.notes.save_note("Design review: discuss keyboard navigation.")
    assert "Design review" in await bench.meetings.prepare_meeting()
    card = next(iter(bench.cards.events.values()))
    assert "keyboard navigation" in card.body and "meet.google.com" in card.body
    assert "Open meeting link" in card.choices


async def test_projects_check_and_branch_draft(
    tmp_path: Path, bench: Workbench, monkeypatch: pytest.MonkeyPatch
) -> None:
    tmp_path = tmp_path / "checkout"
    tmp_path.mkdir()

    def git(*args: str) -> None:
        subprocess.run(
            ["git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid", *args],
            cwd=tmp_path,
            check=True,
            capture_output=True,
        )

    git("init", "-b", "main")
    (tmp_path / "module.txt").write_text("before")
    git("add", "module.txt")
    git("commit", "-m", "Initial")
    git("checkout", "-b", "feature")
    (tmp_path / "module.txt").write_text("implemented")
    git("commit", "-am", "Add feature")
    bench.projects.profiles["demo"] = Project(
        directory=tmp_path,
        base_branch="main",
        check=[
            sys.executable,
            "-c",
            "print('FAILED tests/test_review.py');print('E    assert 1 == 2');exit(1)",
        ],
    )
    receipt = await bench.projects.project_task("check", "demo")
    assert "tests/test_review.py" in receipt and "1 == 2" in receipt
    model = SimpleNamespace(
        ainvoke=AsyncMock(return_value=AIMessage(content="Adds feature."))
    )
    monkeypatch.setattr("echo_backend.agent.graph.ollama", lambda cfg: model)
    await bench.projects.project_task("draft_pr", "demo")
    card = list(bench.cards.events.values())[-1]
    assert card.editable and "exited 1" in card.body and "Adds feature." in card.body
    assert "Add feature" in model.ainvoke.call_args.args[0][1].content


def test_arrange_save_restore_and_project_launch(
    bench: Workbench, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from echo_backend.tools import projects

    def window(title: str, app: str, handle: int) -> SimpleNamespace:
        w = SimpleNamespace(
            title=title,
            getAppName=lambda: app,
            getHandle=lambda: handle,
            isMaximized=False,
            box=[5, 10, 100, 90],
        )

        def move(x: int, y: int, wait: bool) -> bool:
            w.box[:2] = [x, y]
            return wait

        def resize(width: int, height: int, wait: bool) -> bool:
            w.box[2:] = [width, height]
            return wait

        w.moveTo, w.resizeTo = move, resize
        return w

    browser, notes = window("News", "chrome", 1), window("Todo", "Notepad", 2)
    monkeypatch.setattr(desktop, "windows", lambda: [browser, notes])
    area = SimpleNamespace(left=20, top=10, right=1020, bottom=710)
    monkeypatch.setitem(
        sys.modules, "pymonctl", SimpleNamespace(getPrimary=lambda: SimpleNamespace(workarea=area))
    )
    bench.desktop.window_layout("arrange", left="browser", right="notes")
    assert browser.box == [20, 10, 500, 700] and notes.box == [520, 10, 500, 700]
    bench.desktop.window_layout("save", "Writing")
    browser.box = [90, 45, 200, 100]
    editor = Mock()
    terminal = Mock()
    docs = Mock(return_value="Opened")
    monkeypatch.setattr(projects, "launch", editor)
    monkeypatch.setattr(projects.subprocess, "Popen", terminal)
    monkeypatch.setattr(projects, "open_item", docs)
    profile = Project(
        directory=tmp_path,
        editor=["myeditor", "."],
        terminal=["myterm"],
        documents=["README.md"],
        layout="Writing",
    )
    reply = bench.projects.restore(tmp_path, profile)
    assert "Restored 2 of 2" in reply and browser.box == [20, 10, 500, 700]
    assert editor.call_args_list[0].args == (["myeditor", "."], tmp_path)
    if sys.platform == "win32":
        assert (
            terminal.call_args.args[0] == ["myterm"]
            and terminal.call_args.kwargs["cwd"] == tmp_path
        )
    else:
        assert editor.call_args_list[1].args == (["myterm"], tmp_path)
    docs.assert_called_once_with((tmp_path / "README.md").resolve())


async def test_previous_google_deployment_shows_meeting_and_notes(
    bench: Workbench, monkeypatch: pytest.MonkeyPatch
) -> None:
    from echo_backend import calendar_accounts

    account = calendar_accounts.Account("google", "key", "Test calendar")
    monkeypatch.setattr(calendar_accounts, "accounts", lambda: (account,))
    future = datetime.now(UTC) + timedelta(hours=2)
    service = AsyncMock(
        side_effect=[ValueError("older deployment"), f"{future.isoformat()} Planning"]
    )
    monkeypatch.setattr(calendar_accounts, "request", service)
    bench.meetings.notes.save_note("Planning agenda")
    assert "Planning" in await bench.meetings.prepare_meeting()
    card = next(iter(bench.cards.events.values()))
    assert "Planning agenda" in card.body and "deployment" in card.body
    assert "Open meeting link" not in card.choices


def test_recurring_meeting_exclusion_override_and_dst() -> None:
    from zoneinfo import ZoneInfo

    from icalendar import Calendar, Event

    from echo_backend.tools import meetings

    zone = ZoneInfo("America/Toronto")
    calendar = Calendar()

    def day(number):
        return datetime(2026, 3, number, 9, tzinfo=zone)

    series = Event()
    for key, value in [
        ("UID", "daily"),
        ("DTSTART", day(5)),
        ("SUMMARY", "Daily"),
        ("RRULE", {"freq": "daily", "count": 8}),
        ("EXDATE", day(7)),
    ]:
        series.add(key, value)
    calendar.add_component(series)
    for number, title in [(8, "Cancelled"), (9, "Moved")]:
        override = Event()
        override.add("uid", "daily")
        override.add("recurrence-id", day(number))
        override.add("dtstart", day(number) + timedelta(hours=1))
        override.add("summary", title)
        if number == 8:
            override.add("status", "CANCELLED")
        calendar.add_component(override)
    result = meetings.next_local_meeting(calendar, datetime(2026, 3, 6, 12, tzinfo=zone))
    assert result and result[1] == "Moved"
    assert result[0].astimezone(zone) == day(9) + timedelta(hours=1)
    assert result[0].astimezone(zone).utcoffset() == timedelta(hours=-4)
