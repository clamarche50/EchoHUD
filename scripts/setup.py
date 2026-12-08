"""Shared installer steps. Run from the backend with uv-managed Python 3.12."""

import hashlib
import os
import platform
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT / ".tools"
WINDOWS = sys.platform == "win32"


def node24() -> bool:
    node = shutil.which("node")
    return (
        node is not None
        and shutil.which("npm.cmd" if WINDOWS else "npm") is not None
        and (
            subprocess.check_output([node, "--version"], text=True)
            .strip()
            .startswith("v24.")
        )
    )


def node_path() -> tuple[Path, Path]:
    directory = TOOLS / "node"
    binary = directory if WINDOWS else directory / "bin"
    if binary.is_dir():
        os.environ["PATH"] = str(binary) + os.pathsep + os.environ["PATH"]
    return directory, binary


def install_node() -> None:
    directory, binary = node_path()
    if node24():
        return
    arch = {"amd64": "x64", "x86_64": "x64", "arm64": "arm64", "aarch64": "arm64"}[
        platform.machine().lower()
    ]
    target = {"win32": "win", "darwin": "darwin", "linux": "linux"}[sys.platform]
    suffix = f"-{target}-{arch}." + ("zip" if WINDOWS else "tar.gz")
    base = "https://nodejs.org/dist/latest-v24.x/"
    with urllib.request.urlopen(base + "SHASUMS256.txt", timeout=60) as response:
        entries = [line.split() for line in response.read().decode().splitlines()]
    digest, name = next((h, n) for h, n in entries if n.endswith(suffix))
    TOOLS.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=TOOLS) as temp:
        archive = Path(temp) / name
        with (
            urllib.request.urlopen(base + name, timeout=90) as src,
            archive.open("wb") as dst,
        ):
            shutil.copyfileobj(src, dst)
        with archive.open("rb") as src:
            if hashlib.file_digest(src, "sha256").hexdigest() != digest:
                raise RuntimeError("Node.js archive checksum mismatch")
        if WINDOWS:
            with zipfile.ZipFile(archive) as bundle:
                bundle.extractall(temp)
        else:
            with tarfile.open(archive) as bundle:
                bundle.extractall(temp, filter="data")
        extracted = next(p for p in Path(temp).iterdir() if p.is_dir())
        if directory.exists():
            raise RuntimeError(
                f"Invalid portable Node installation at {directory}. Move it and retry."
            )
        extracted.rename(directory)
    os.environ["PATH"] = str(binary) + os.pathsep + os.environ["PATH"]


def cuda_candidate() -> bool:
    smi = shutil.which("nvidia-smi")
    if (
        not smi
        or sys.platform == "darwin"
        or platform.machine().lower() not in {"amd64", "x86_64"}
    ):
        return False
    info = subprocess.run([smi], check=False, capture_output=True, text=True)
    match = re.search(r"CUDA(?: UMD)? Version:\s*(\d+)\.(\d+)", info.stdout)
    return bool(
        info.returncode == 0 and match and tuple(map(int, match.groups())) >= (12, 8)
    )


def probe_cuda() -> None:
    import ctypes

    import ctranslate2
    import torch

    if torch.ones(1, device="cuda").item() != 1 or (
        "float16" not in ctranslate2.get_supported_compute_types("cuda")
    ):
        raise RuntimeError("CUDA float16 transcription is unavailable")
    if WINDOWS:
        libs = Path(torch.__file__).parent / "lib"
        for name in ("cublas64_12.dll", "cudnn64_9.dll"):
            ctypes.WinDLL(str(libs / name))
    else:
        for name in ("libcublas.so.12", "libcudnn.so.9"):
            ctypes.CDLL(name)


def sync_backend() -> None:
    command = ["uv", "sync", "--locked", "--dev", "--python", "3.12"]
    if cuda_candidate():
        gpu = [*command, "--no-group", "cpu", "--extra", "cuda"]
        if (
            subprocess.run(gpu, check=False).returncode == 0
            and subprocess.run(
                [
                    "uv",
                    "run",
                    "--no-sync",
                    "python",
                    str(Path(__file__).resolve()),
                    "probe-cuda",
                ],
                check=False,
            ).returncode
            == 0
        ):
            print("CUDA transcription available.")
            return
        print(
            "CUDA setup or device check failed. Installing the standard profile.",
            flush=True,
        )
    subprocess.run(command, check=True)


def main() -> None:
    os.chdir(ROOT / "backend")
    if sys.argv[1:] == ["probe-cuda"]:
        probe_cuda()
        return
    if sys.argv[1:] == ["hud"]:
        node_path()
        os.environ["PATH"] += os.pathsep + str(Path.home() / ".cargo" / "bin")
        if shutil.which("rustup"):
            os.environ["RUSTUP_TOOLCHAIN"] = "stable"
        subprocess.run(
            ["npm.cmd" if WINDOWS else "npm", "run", "tauri", "dev"],
            cwd=ROOT / "frontend",
            check=True,
        )
        return
    install_node()
    sync_backend()
    config = Path(
        subprocess.check_output(
            [
                "uv",
                "run",
                "--no-sync",
                "python",
                "-c",
                "from echo_backend.config import CONFIG_DIR; print(CONFIG_DIR)",
            ],
            text=True,
        ).strip()
    )
    config.mkdir(parents=True, exist_ok=True)
    for example, dest in [
        ("config.example.yaml", "config.yaml"),
        ("mcp_servers.example.json", "mcp_servers.json"),
    ]:
        if not (config / dest).exists():
            shutil.copyfile(ROOT / example, config / dest)
    subprocess.run(
        ["npm.cmd" if WINDOWS else "npm", "ci"], cwd=ROOT / "frontend", check=True
    )
    if subprocess.run(["ollama", "list"], check=False, capture_output=True).returncode:
        options = (
            {"creationflags": subprocess.CREATE_NO_WINDOW}
            if WINDOWS
            else {"start_new_session": True}
        )
        with (config / "ollama.log").open("ab") as log:
            subprocess.Popen(
                ["ollama", "serve"],
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=log,
                **options,
            )
        for _ in range(60):
            if (
                subprocess.run(
                    ["ollama", "list"], check=False, capture_output=True
                ).returncode
                == 0
            ):
                break
            time.sleep(1)
        else:
            raise RuntimeError(f"Ollama did not start. See {config / 'ollama.log'}")
    model, embedding = subprocess.check_output(
        ["uv", "run", "--no-sync", "python", "-c",
         "from echo_backend.config import load_config; a = load_config().agent; "
         "print(a.llm_model); print(a.embedding_model)"],
        cwd=ROOT / "backend",
        text=True,
    ).strip("
").split("
")
    subprocess.run(["ollama", "pull", model], check=True)
    # Embeddings improve tool routing, memory and Recall search; keyword matching still
    # works without them, so a failed pull does not stop setup.
    if embedding.strip() and subprocess.run(
        ["ollama", "pull", embedding.strip()], check=False
    ).returncode:
        print(f"Could not pull {embedding}. EchoHUD will use keyword matching instead.")
    print(f"EchoHUD is ready. Configuration: {config}")


if __name__ == "__main__":
    main()
