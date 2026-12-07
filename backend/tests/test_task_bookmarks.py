import sqlite3
import subprocess
from contextlib import closing

import pytest

from echo_backend import main
from echo_backend.bookmarks import fingerprint
from echo_backend.config import Config, Project
from echo_backend.protocol import TranscriptEvent
from tests.test_workspace_store import command


async def test_explicit_bookmark_reopens_its_task_and_checks_each_resource(tmp_path, monkeypatch):
    monkeypatch.setattr(main, "DATA_DIR", tmp_path / "data")
    home = tmp_path / "ordinary documents"
    home.mkdir()
    stayed, changed, removed = [home / (name + ".txt") for name in ("design", "agenda", "notes")]
    for path in (stayed, changed, removed):
        path.write_text("fixture")
    rt = main.Runtime(Config(projects={}))
    rt.publish(TranscriptEvent(role="assistant", text="Task A answer"))
    save = command(
        rt,
        "save_bookmark",
        draft={
            "title": "Planning",
            "next_step": "Compare the two design options",
            "notes": "Decision A",
            "resources": list(map(str, (stayed, changed, removed)))
            + ["https://example.org/explicit"],
        },
    )
    assert (await rt.bookmark_control(save)).accepted
    assert (await rt.bookmark_control(save)).accepted
    (info,) = rt.workspace_snapshot().bookmarks
    assert info.revision == 1
    assert rt.workspace_control(command(rt, "create", title="Other")).accepted
    reboot = main.Runtime(Config(projects={}))
    assert reboot.task_id != info.task_id
    assert reboot.workspace_snapshot().bookmarks[0].draft is None
    changed.write_text("another")
    removed.unlink()
    launched = []

    def failing(path):
        launched.append(path)
        raise OSError("fixture viewer unavailable")

    monkeypatch.setattr("echo_backend.tools.file_tasks.open_item", failing)
    review = command(reboot, "resume_bookmark", bookmark_id=info.bookmark_id, revision=1)
    assert (await reboot.bookmark_control(review)).accepted
    assert reboot.task_id == "desktop" and reboot.last_transcript.text == "Task A answer"
    (card,) = reboot.workspace_snapshot().cards
    assert card.transient and "Decision A" in card.body and "Compare the two" in card.body
    assert f"{changed} — Changed" in card.body and f"{removed} — Missing" in card.body
    assert "Open 2" not in card.choices and "Open 3" not in card.choices and not launched
    result = await reboot.workbench.cards.choose(card.card_id, "Open 1", "")
    assert "Launch failed" in result and launched == [stayed]
    assert not await reboot.workbench.cards.choose(card.card_id, "Open 1", "")
    assert not reboot.workspace.restored_cards("desktop")


async def test_changed_after_preview_edit_delete_and_no_old_callback(tmp_path, monkeypatch):
    monkeypatch.setattr(main, "DATA_DIR", tmp_path / "workspace")
    doc = tmp_path / "ordinary.txt"
    doc.write_text("original")
    rt = main.Runtime(Config())
    draft = {
        "title": "Review",
        "next_step": "Read source",
        "resources": [str(doc)],
        "notes": "decision",
    }
    assert (await rt.bookmark_control(command(rt, "save_bookmark", draft=draft))).accepted
    (item,) = rt.workspace_snapshot().bookmarks

    async def review():
        return await rt.bookmark_control(
            command(rt, "resume_bookmark", bookmark_id=item.bookmark_id, revision=1)
        )

    await review()
    cards = rt.workbench.cards
    key = next(iter(cards.events))
    monkeypatch.setattr(
        "echo_backend.tools.file_tasks.open_item", lambda *_: pytest.fail("Launched stale target")
    )
    doc.write_text("replaced")
    assert "Changed since capture" in await cards.choose(key, "Open 1", "")
    doc.write_text("original")
    await review()
    old = next(iter(cards.events))
    edit = command(
        rt,
        "save_bookmark",
        bookmark_id=item.bookmark_id,
        revision=1,
        draft=draft | {"next_step": "Ready for review"},
    )
    assert (await rt.bookmark_control(edit)).accepted
    assert old not in cards.events
    assert not await cards.choose(old, "Open 1", "")
    assert not (await review()).accepted
    assert (
        await rt.bookmark_control(
            command(rt, "delete_bookmark", bookmark_id=item.bookmark_id, revision=2)
        )
    ).accepted
    assert main.Runtime(Config()).workspace_snapshot().bookmarks == []
    assert doc.read_text() == "original"


def test_project_branch_and_dirty_tree_invalidate_bookmark(tmp_path):
    root = tmp_path / "registered"
    root.mkdir()

    def git(*args):
        subprocess.run(["git", "-C", str(root), *args], capture_output=True, check=True)

    git("init", "-b", "main")
    (root / "only.txt").write_text("clean")
    git("add", "only.txt")
    git("-c", "user.name=Test", "-c", "user.email=test@example.invalid", "commit", "-m", "fixture")
    cfg = Config(projects={"work": Project(directory=root)})
    clean = fingerprint("project:work", cfg, tmp_path)
    git("switch", "-c", "new-branch")
    assert fingerprint("project:work", cfg, tmp_path) != clean
    git("switch", "main")
    (root / "only.txt").write_text("dirty")
    assert '"dirty"' in fingerprint("project:work", cfg, tmp_path)
    with pytest.raises(ValueError, match="blocked"):
        fingerprint(str(root / ".env"), cfg, tmp_path)


def test_v1_drafts_survive_upgrade_to_bookmarks(tmp_path):
    from echo_backend.protocol import CardEvent
    from echo_backend.workspace import Workspace

    first = Workspace(tmp_path)
    first.record_card(
        "desktop", CardEvent(card_id="legacy", title="Draft", body="retained", editable=True)
    )
    with first.connection() as db:
        # Construct an actual v1 database with task/card data and no bookmark tables.
        db.execute("DROP TABLE bookmarks")
        db.execute("PRAGMA user_version=1")
    second = Workspace(tmp_path)
    assert second.snapshot([]).bookmarks == []
    assert second.restored_cards("desktop")[0].body == "retained"
    (backup,) = tmp_path.glob("workspace.before-v2.*.db")
    with closing(sqlite3.connect(backup)) as db:
        assert db.execute("PRAGMA user_version").fetchone() == (1,)
        assert db.execute("SELECT id FROM cards").fetchall() == [("legacy",)]
