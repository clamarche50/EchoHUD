import asyncio
import subprocess
import sys

import psutil
import pytest

from echo_backend.config import Config, Project
from echo_backend.foreground import action_id
from echo_backend.tools.workbench import Workbench


async def wait_file(p):
    async with asyncio.timeout(12):
        while not p.is_file() or not p.stat().st_size:
            await asyncio.sleep(0.05)
    return p.read_text()


async def test_per_project_cancel_descendants_pid_reuse_and_duplicate_delivery(tmp_path):
    roots = [tmp_path / "A", tmp_path / "B"]
    for root in roots:
        root.mkdir()
    wait = "import time;time.sleep(45)"
    parent = (
        "import subprocess,sys,time,pathlib\n"
        f"p=subprocess.Popen([sys.executable,'-c',{wait!r}])\n"
        "pathlib.Path('child').write_text(str(p.pid));time.sleep(45)"
    )
    config = Config(
        projects={r.name: Project(directory=r, check=[sys.executable, "-c", parent]) for r in roots}
    )
    bench = Workbench(config, tmp_path, lambda _: None)
    projects = bench.projects
    keys = []
    try:
        for root in roots:
            token = action_id.set("job-" + root.name)
            try:
                reply = await projects.project_job("start", root.name)
                assert await projects.project_job("start", root.name) == reply
            finally:
                action_id.reset(token)
            keys.append("job-" + root.name)
        pids = [int(await wait_file(r / "child")) for r in roots]
        with pytest.raises(ValueError, match="already running"):
            await projects.project_job("start", "A")
        assert "cancelled" in await projects.project_job("cancel", job_id=keys[0])
        await asyncio.sleep(0.15)
        assert (
            not psutil.pid_exists(pids[0])
            or psutil.Process(pids[0]).status() == psutil.STATUS_ZOMBIE
        )
        assert psutil.pid_exists(pids[1])
        reboot = Workbench(config, tmp_path, lambda _: None).projects
        with reboot.jobs.connection() as db:
            # Persisted identity deliberately refers to an unrelated live process.
            db.execute(
                "UPDATE processes SET pid=?,created=0,boot=0 WHERE attempt=?", (pids[1], keys[1])
            )
        assert "outcome unknown" in await reboot.project_job("cancel", job_id=keys[1])
        assert psutil.pid_exists(pids[1]) and keys[1] in projects.jobs.live
    finally:
        for key in keys:
            await projects.jobs.cancel(key)


async def test_verified_check_survives_restart_and_invalidates_on_dirty_or_env_change(
    tmp_path, monkeypatch
):
    repo = tmp_path / "repo"
    repo.mkdir()

    def git(*args):
        subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True)

    git("init")
    git("config", "user.name", "Fixture")
    git("config", "user.email", "fixture@example.test")
    src = repo / "a.txt"
    src.write_text("base")
    git("add", ".")
    git("commit", "-m", "initial")
    src.write_text("dirty A")
    argv = [sys.executable, "-c", "print('fixture')"]
    cfg = Config(projects={"demo": Project(directory=repo, check=argv)})
    first = Workbench(cfg, tmp_path, lambda _: None)
    assert "passed" in await first.projects.run_dev_command("check", "demo")
    jobs = Workbench(cfg, tmp_path, lambda _: None).projects.jobs
    assert "exited 0" in await jobs.verified(repo, argv)
    src.write_text("dirty B")
    assert "No verified" in await jobs.verified(repo, argv)
    src.write_text("dirty A")
    monkeypatch.setenv("ECHOHUD_FIXTURE_INPUT", "changed")
    assert "No verified" in await jobs.verified(repo, argv)


async def test_staged_approval_changes_when_only_head_moves(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()

    def git(*args):
        return subprocess.check_output(["git", *args], cwd=repo).strip()

    git("init")
    git("config", "user.name", "Fixture")
    git("config", "user.email", "fixture@example.test")
    git("commit", "--allow-empty", "-m", "initial")
    (repo / "selected.md").write_text("fixture")
    git("add", "selected.md")
    projects = Workbench(
        Config(projects={"demo": Project(directory=repo)}), tmp_path, lambda _: None
    ).projects
    args = {"project": "demo", "message": "reviewed"}
    initial = await projects.commit_preview(args)
    tree = git("write-tree")
    git("commit", "--only", "--allow-empty", "-m", "advance parent")
    assert git("write-tree") == tree
    assert initial != await projects.commit_preview(args)
