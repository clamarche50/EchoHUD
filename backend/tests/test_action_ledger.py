import os
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from echo_backend.tools.move_ledger import Move, MoveLedger
from echo_backend.tools.move_workflow import advance


@pytest.mark.parametrize("crash", ["before_link", "after_link", "after_unlink"])
def test_replay_from_durable_approval(tmp_path, monkeypatch, crash):
    src = tmp_path / "a.md"
    dst = tmp_path / "sorted" / src.name
    src.write_text("unchanged")
    ledger = MoveLedger(tmp_path / "moves.db")
    digest = ledger.prepare("attempt", [Move.inspect(src, dst)])
    advance(ledger, "attempt", digest, approve=False)
    real_link, real_unlink = os.link, Path.unlink
    with monkeypatch.context() as m:

        def link(a, b):
            if crash == "before_link":
                raise KeyboardInterrupt()
            real_link(a, b)
            if crash == "after_link":
                raise KeyboardInterrupt()

        def unlink(p, *args, **kwargs):
            real_unlink(p, *args, **kwargs)
            if p == src and crash == "after_unlink":
                raise KeyboardInterrupt()

        m.setattr(os, "link", link)
        m.setattr(Path, "unlink", unlink)
        with pytest.raises(KeyboardInterrupt):
            advance(ledger, "attempt", digest, approve=True)
    reopened = MoveLedger(ledger.path)
    assert advance(reopened, "attempt", digest, approve=True) == 1
    ino = dst.stat().st_ino
    assert advance(reopened, "attempt", digest, approve=True) == 1
    assert not src.exists() and dst.read_text() == "unchanged" and dst.stat().st_ino == ino
    assert reopened.reconcile("attempt")[0]["state"] == "moved"


def test_stale_source_and_selective_inverse(tmp_path):
    ledger = MoveLedger(tmp_path / "moves.db")
    moves = []
    for name in ("one", "two", "changed"):
        p = tmp_path / name
        p.write_text("before")
        moves.append(Move.inspect(p, tmp_path / "sorted" / name))
    digest = ledger.prepare("batch", moves)
    with pytest.raises(ValueError):
        ledger.approve("batch", "wrong")
    p = Path(moves[-1].src)
    st = p.stat()
    p.write_text("modify")
    os.utime(p, ns=(st.st_atime_ns, st.st_mtime_ns))
    ledger.approve("batch", digest)
    assert ledger.transfer("batch", False) == 2
    first, second, last = ledger.reconcile("batch")
    assert last["state"] == "blocked"
    assert ledger.transfer("batch", True, first["rowid"]) == 1
    Path(second["dst"]).write_text("intervening edit")
    assert ledger.transfer("batch", True, second["rowid"]) == 0
    assert Path(first["src"]).read_text() == "before"
    assert Path(second["dst"]).read_text() == "intervening edit"


def test_legacy_journal_is_backed_up_and_undo_survives_migration(tmp_path):
    ledger = MoveLedger(tmp_path / "file-moves.db")
    src, dst = tmp_path / "old.txt", tmp_path / "moved.txt"
    dst.write_text("pre-upgrade content")
    st = dst.stat()
    with closing(sqlite3.connect(ledger.path)) as db, db:
        db.execute(
            "CREATE TABLE moves(batch TEXT, src TEXT, dst TEXT, ino TEXT,"
            "size INTEGER,stamp INTEGER)"
        )
        db.execute(
            "INSERT INTO moves VALUES(?,?,?,?,?,?)",
            ("legacy", str(src), str(dst), str(st.st_ino), st.st_size, st.st_mtime_ns),
        )
    assert ledger.reconcile("legacy")[0]["state"] == "moved"
    assert ledger.transfer("legacy", True) == 1 and src.read_text() == "pre-upgrade content"
    (backup,) = tmp_path.glob("file-moves.before-receipts.*.db")
    with closing(sqlite3.connect(backup)) as db:
        assert db.execute("SELECT batch FROM moves").fetchall() == [("legacy",)]
        assert all(row[1] != "state" for row in db.execute("PRAGMA table_info(moves)"))


def test_expired_approval_cannot_start_a_file_move(tmp_path):
    src, dst = tmp_path / "before", tmp_path / "after"
    src.write_text("stay")
    ledger = MoveLedger(tmp_path / "moves.db")
    digest = ledger.prepare("old", [Move.inspect(src, dst)])
    with ledger.connect() as db:
        db.execute("UPDATE move_approvals SET expires=0")
    with pytest.raises(ValueError, match="expired"):
        ledger.approve("old", digest)
    assert src.read_text() == "stay" and not dst.exists()
