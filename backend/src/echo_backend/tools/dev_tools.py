import asyncio
import re
from contextlib import suppress
from uuid import uuid4

from echo_backend.config import CONFIG_DIR
from echo_backend.tools.arxiv import arxiv_search as arxiv_search
from echo_backend.tools.policy import GIT_EXCLUSIONS


async def output(*args: str, timeout: int = 20) -> str:
    proc = await asyncio.create_subprocess_exec(
        *args, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT
    )
    assert proc.stdout is not None
    chunks = bytearray()
    try:
        async with asyncio.timeout(timeout):
            while chunk := await proc.stdout.read(8192):
                chunks.extend(chunk[: max(0, 12000 - len(chunks))])
            await proc.wait()
    finally:
        if proc.returncode is None:
            with suppress(ProcessLookupError):
                proc.kill()
            await proc.wait()
    message = chunks.decode(errors="replace").strip()
    return f"Exit {proc.returncode}\n{message}"


async def git_inspect(diff: bool = False) -> str:
    """Inspect repository status or working-tree diff in the backend's working directory."""
    args = (
        ["diff", "--no-ext-diff", "--no-textconv", "--", ".", *GIT_EXCLUSIONS]
        if diff
        else ["status", "--short", "--branch"]
    )
    return await output(
        "git", "--no-pager", "--no-optional-locks", "-c", "core.fsmonitor=false", *args
    )


async def run_script(script: str) -> str:
    """Run a named operator-installed script in a disposable, offline Docker sandbox."""
    root = (CONFIG_DIR / "scripts").resolve()
    if not re.fullmatch(r"[\w.-]+\.(?:ps1|py|sh)", script):
        raise ValueError("Use a script filename from the configured scripts directory")
    path = (root / script).resolve(strict=True)
    if path.parent != root or not path.is_file():
        raise ValueError("Script is outside the configured directory")
    image, interpreter = {
        ".py": ("python:3.12-alpine", ["python", "-I"]),
        ".sh": ("alpine:3.22", ["sh"]),
        ".ps1": ("mcr.microsoft.com/powershell:7.4-debian-12", ["pwsh", "-NoProfile", "-File"]),
    }[path.suffix]
    name = "echohud-" + uuid4().hex
    try:
        return await output(
            "docker",
            "run",
            "--rm",
            "--pull=never",
            "--name",
            name,
            "--network=none",
            "--read-only",
            "--user",
            "65534:65534",
            "--cap-drop=ALL",
            "--security-opt=no-new-privileges",
            "--pids-limit=48",
            "--memory=256m",
            "--cpus=1",
            "--tmpfs",
            "/tmp:rw,nosuid,nodev,size=32m",
            "--workdir=/tmp",
            "--mount",
            f"type=bind,source={path},target=/script{path.suffix},readonly",
            image,
            *interpreter,
            f"/script{path.suffix}",
            timeout=60,
        )
    finally:
        # Also stop a detached container when the client times out or a turn is interrupted.
        with suppress(OSError, TimeoutError):
            await output("docker", "rm", "--force", name, timeout=10)
