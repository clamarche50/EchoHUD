import asyncio
import sqlite3
import sys
from contextlib import closing
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from echo_backend import main
from echo_backend.agent.memory import Notes
from echo_backend.config import Config
from echo_backend.delivery import Outbox
from echo_backend.protocol import ControlCommand, TranscriptEvent
from echo_backend.workspace import Workspace


def command(rt, op, **fields):
    data = dict(
        command_id=str(uuid4()), epoch=rt.workspace.epoch, expected_task=rt.task_id, operation=op
    )
    return ControlCommand(action="workspace", payload=data | fields)


def test_upgrade_preserves_legacy_tables_and_has_recoverable_backup(tmp_path):
    path = tmp_path / "workspace.db"
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("CREATE TABLE legacy(body TEXT)")
        db.execute("INSERT INTO legacy VALUES ('preserved')")
    notes = Notes(tmp_path)
    notes.save_note("existing reference")
    first = Workspace(tmp_path)
    second = Workspace(tmp_path)
    assert first.epoch != second.epoch and second.active == "desktop"
    assert Notes(second.task_directory("desktop")).search_notes("reference") == "existing reference"
    (backup,) = tmp_path.glob("workspace.before-v2.*.db")
    for file in (backup, path):
        with closing(sqlite3.connect(file)) as db:
            assert db.execute("SELECT body FROM legacy").fetchall() == [("preserved",)]
            assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)
    with closing(sqlite3.connect(path)) as db:
        db.execute("PRAGMA user_version=80")
    with pytest.raises(ValueError, match="newer version"):
        Workspace(tmp_path)


async def test_revision_replay_restart_and_task_isolation(tmp_path, monkeypatch):
    monkeypatch.setattr(main, "DATA_DIR", tmp_path)
    rt = main.Runtime(Config())
    effects = []

    async def apply(text):
        effects.append(text)
        return "Done"

    card = rt.workbench.cards.show("Review", "old", {"Replace": apply}, editable=True)
    rt.publish(TranscriptEvent(role="assistant", text="Desktop answer"))
    initial = rt.workspace_snapshot()
    save = command(rt, "save_draft", card_id=card, revision=1, body="draft A")
    assert rt.workspace_control(save).accepted and rt.workspace_control(save).accepted
    revised = rt.workspace_snapshot()
    (draft,) = revised.cards
    assert revised.seq == initial.seq + 1
    assert (draft.artifact_id, draft.revision, draft.body) == (card, 2, "draft A")
    assert draft.card_id != card and draft.choices == ["Close"]
    assert not rt.workspace_control(
        command(rt, "save_draft", card_id=card, revision=1, body="late edit")
    ).accepted
    changed = save.model_copy(update={"payload": save.payload | {"body": "different"}})
    assert not rt.workspace_control(changed).accepted
    assert not await rt.workbench.cards.choose(card, "Replace", "stale")
    assert not await rt.workbench.cards.choose(draft.card_id, "Replace", "stale")
    assert effects == []
    create = command(rt, "create", title="Other")
    assert rt.workspace_control(create).accepted
    second = rt.task_id
    assert rt.workspace_control(create).accepted and len(rt.workspace_snapshot().tasks) == 2
    assert not rt.workspace_snapshot().cards and rt.last_transcript.text == ""
    Notes(rt.workspace.task_directory(second)).save_note("Alex, invoice.pdf, second task")
    Notes(tmp_path).save_note("Alex, invoice.pdf, desktop task")
    assert Notes(tmp_path).search_notes("Alex") == "Alex, invoice.pdf, desktop task"
    reboot = main.Runtime(Config())
    assert reboot.task_id == second
    assert not reboot.workspace_control(create).accepted
    assert reboot.workspace_control(command(reboot, "switch", task_id="desktop")).accepted
    assert reboot.last_transcript.text == "Desktop answer"
    assert reboot.workspace_snapshot().cards == [draft]
    assert not await reboot.workbench.cards.choose(card, "Replace", "stale")
    assert not await reboot.workbench.cards.choose(draft.card_id, "Replace", "stale")
    assert effects == []


def test_snapshot_subscription_orders_mutations_and_keeps_legacy_wire(tmp_path, monkeypatch):
    monkeypatch.setattr(main, "DATA_DIR", tmp_path)

    async def quiet(rt):
        rt.workbench.cards.show("Draft", "original", {}, editable=True)
        await asyncio.Event().wait()

    monkeypatch.setattr(main.Runtime, "capture", quiet)
    header = {"Origin": "tauri://localhost"}
    with (
        TestClient(main.create_app(Config())) as app,
        app.websocket_connect("/ws?workspace=1", headers=header) as new,
        app.websocket_connect("/ws", headers=header) as old,
    ):
        assert new.receive_json()["type"] == old.receive_json()["type"] == "state"
        snap = new.receive_json()
        original = old.receive_json()
        assert original["type"] == "card" and snap["cards"] == [original]
        key = str(uuid4())
        payload = dict(
            command_id=key,
            epoch=snap["epoch"],
            operation="save_draft",
            expected_task="desktop",
            card_id=original["card_id"],
            revision=1,
            body="edited",
        )
        new.send_json({"action": "workspace", "payload": payload})
        next_snap = new.receive_json()
        assert next_snap["seq"] == snap["seq"] + 1
        assert new.receive_json() == {
            "type": "workspace_ack",
            "command_id": key,
            "accepted": True,
            "detail": "",
        }
        assert old.receive_json()["removed"]
        assert old.receive_json() == next_snap["cards"][0]
        old.send_json(
            {
                "action": "card_choice",
                "payload": {"card_id": original["card_id"], "choice": "Close"},
            }
        )
        with app.websocket_connect("/ws?workspace=1", headers=header) as again:
            assert again.receive_json()["type"] == "state"
            assert again.receive_json() == next_snap


@pytest.mark.skipif(sys.platform != "win32", reason="native Win32 Edit control")
def test_native_edit_selection_offsets_change_without_clipboard():
    import win32con
    import win32gui
    import win32process

    from echo_backend.tools.windows_editor import Editor, selection_span

    parent = win32gui.CreateWindowEx(0, "STATIC", "", 0, 0, 0, 100, 20, 0, 0, 0, None)
    try:
        control = win32gui.CreateWindowEx(
            0, "EDIT", "same same", win32con.WS_CHILD, 0, 0, 100, 20, parent, 0, 0, None
        )
        win32gui.SendMessage(control, win32con.EM_SETSEL, 0, 4)
        pid = win32process.GetWindowThreadProcessId(control)[1]
        assert selection_span(control) == (0, 4)
        editor = Editor(parent, control, pid, (0, 4))
        editor.validate()
        win32gui.SendMessage(control, win32con.EM_SETSEL, 5, 9)
        with pytest.raises(ValueError, match="selection changed"):
            editor.replace("new")
        assert win32gui.GetWindowText(control) == "same same"
    finally:
        win32gui.DestroyWindow(parent)


def test_click_or_tray_pin_is_single_use_and_scoped_to_the_connection(tmp_path, monkeypatch):
    from echo_backend.tools.desktop import Desktop, InvocationSource

    monkeypatch.setattr(main, "DATA_DIR", tmp_path)

    async def quiet(rt):
        await asyncio.Event().wait()

    monkeypatch.setattr(main.Runtime, "capture", quiet)
    monkeypatch.setattr(
        Desktop, "sample_source", staticmethod(lambda: InvocationSource(3, "fixture"))
    )
    header = {"Origin": "tauri://localhost"}
    url = "/ws?workspace=1&audio_controls=1"
    pin = str(uuid4())

    def take(ws):
        ws.send_json(
            {
                "action": "take_floor",
                "payload": {"pin_id": pin, "task_id": "desktop", "generation_id": None},
            }
        )
        while (event := ws.receive_json())["type"] != "audio_controls":
            pass
        return event["source_label"]

    with (
        TestClient(main.create_app(Config())) as app,
        app.websocket_connect(url, headers=header) as a,
    ):
        for _ in range(3):
            a.receive_json()
        a.send_json({"action": "pin_source", "payload": {"pin_id": pin}})
        with app.websocket_connect(url, headers=header) as b:
            for _ in range(3):
                b.receive_json()
            assert take(b) == ""
            while a.receive_json()["type"] != "audio_controls":
                pass
            assert take(a) == "fixture"
            assert take(a) == ""


async def test_transient_burst_and_mutation_during_subscription_share_one_cursor(
    tmp_path, monkeypatch
):
    from echo_backend.protocol import AgentStateEvent

    monkeypatch.setattr(main, "DATA_DIR", tmp_path)
    rt = main.Runtime(Config())
    queue = Outbox(phases=True, audio=True, workspace=True)
    rt.clients.add(queue)

    def mutate():
        for i in range(400):
            rt.publish(
                AgentStateEvent(state="tool_progress", label=str(i), tool="fixture", run_id="one")
            )
        rt.workbench.cards.show("Single result", "fixture", {})

    asyncio.get_running_loop().call_soon(mutate)
    queue.put_nowait(rt.workspace_snapshot())
    await asyncio.sleep(0)
    assert len(queue.pending) == 3 and not queue.overflow
    first, progress, final = [await queue.get() for _ in range(3)]
    assert not first.cards and first.epoch == final.epoch and progress.label == "399"
    assert final.seq == first.seq + 1 and len(final.cards) == 1
    assert rt.workspace_snapshot() == final


async def test_two_tasks_same_contact_name_reject_late_page_and_stale_guest_choice(
    tmp_path, monkeypatch
):
    import json

    from echo_backend.calendar_accounts import Account
    from echo_backend.protocol import MeetingContacts

    monkeypatch.setattr(main, "DATA_DIR", tmp_path)
    rt = main.Runtime(Config())
    pending_read, release = asyncio.Event(), asyncio.Event()
    emitted = []
    publish = rt.publish

    def observe(event):
        if isinstance(event, MeetingContacts):
            emitted.append(event)
        publish(event)

    monkeypatch.setattr(rt, "publish", observe)

    async def contacts(account, _payload):
        if account.key == "first":
            pending_read.set()
            await release.wait()
        return json.dumps(
            {
                "contacts": [{"name": "Alex", "email": account.key + "@example.invalid"}],
                "cursor": "",
            }
        )

    monkeypatch.setattr(main.calendar_accounts, "request", contacts)

    def asking(key):
        return rt.gate.ask(
            "calendar_create", {}, organizer=Account("google", key, "Fixture", "oauth"), guests=[]
        )

    def guests(action, identity, **values):
        return rt.control(ControlCommand(action=action, payload={"action_id": identity, **values}))

    first = asyncio.create_task(asking("first"))
    await asyncio.sleep(0)
    old = rt.gate.pending.action_id
    slow = asyncio.create_task(guests("meeting_contacts", old))
    await pending_read.wait()
    rt.gate.resolve(old, False)
    assert not await first
    assert rt.workspace_control(command(rt, "create", title="Second")).accepted
    second = asyncio.create_task(asking("second"))
    await asyncio.sleep(0)
    new = rt.gate.pending.action_id
    await guests("meeting_contacts", new)
    release.set()
    await slow
    await guests("meeting_guests", old, attendees=["first@example.invalid"])
    assert rt.gate.pending.attendees == []
    assert [(p.action_id, p.contacts[0].email) for p in emitted] == [
        (new, "second@example.invalid")
    ]
    rt.gate.resolve(new, False)
    assert not await second
