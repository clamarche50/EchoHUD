"""First-run preparation and lifecycle for the packaged desktop application."""

import asyncio
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import zipfile
from contextlib import suppress
from pathlib import Path
from urllib.parse import urlsplit

import httpx
from filelock import FileLock

from echo_backend.config import CACHE_DIR, Config, load_config

VERSION = "v0.40.19"
ARCHIVES = {
    "win32": (
        "ollama-windows-amd64.zip",
        "0114b9f103d783b96f14390cf7f11d0fa360040b3ee9941f370fdee503cca308",
        "ollama.exe",
    ),
    "linux": (
        "ollama-linux-amd64.tar.zst",
        "8eb99f9dd91c82f4c51a2c891415bfbdf07bd43f627d82514c47dfd613d2070f",
        "bin/ollama",
    ),
    "darwin": (
        "ollama-darwin.tgz",
        "c335802128e9ac33fc0599fa9da661c3d44fbe0dc0176bb6a2f4134386205942",
        "ollama",
    ),
}


def progress(text: str) -> None:
    print("ECHOHUD: " + text, flush=True)


def runtime_binary() -> Path:
    name, expected, relative = ARCHIVES[sys.platform]
    root = CACHE_DIR / "ollama-runtime"
    target = root / VERSION
    root.mkdir(parents=True, exist_ok=True)
    with FileLock(str(root / "install.lock"), timeout=600):
        if (target / relative).is_file():
            return target / relative
        archive = root / name
        # A verified partial archive can resume on the next launch.
        offset = archive.stat().st_size if archive.exists() else 0
        url = f"https://github.com/ollama/ollama/releases/download/{VERSION}/{name}"
        with httpx.stream(
            "GET",
            url,
            headers={"Range": f"bytes={offset}-"} if offset else {},
            follow_redirects=True,
            timeout=60,
        ) as response:
            if response.status_code != 416:
                response.raise_for_status()
                append = offset > 0 and response.status_code == 206
                size = offset if append else 0
                total = size + int(response.headers.get("content-length", 0))
                last = 0.0
                with archive.open("ab" if append else "wb") as output:
                    for chunk in response.iter_bytes(1024 * 1024):
                        output.write(chunk)
                        size += len(chunk)
                        if time.monotonic() - last > 1:
                            progress(
                                f"Downloading Ollama: {size // 1048576} / {total // 1048576} MiB"
                            )
                            last = time.monotonic()
        with archive.open("rb") as src:
            digest = hashlib.file_digest(src, "sha256").hexdigest()
        if digest != expected:
            archive.unlink()
            raise ValueError("Ollama download failed its checksum. Reopen EchoHUD to retry.")
        progress("Installing the verified Ollama runtime")
        with tempfile.TemporaryDirectory(dir=root) as temp:
            stage = Path(temp) / "runtime"
            stage.mkdir()
            if name.endswith(".zip"):
                with zipfile.ZipFile(archive) as z:
                    z.extractall(stage)
            elif name.endswith(".zst"):
                subprocess.run(["tar", "--zstd", "-xf", str(archive), "-C", str(stage)], check=True)
            else:
                with tarfile.open(archive) as tar:
                    tar.extractall(stage, filter="data")
            if not (stage / relative).is_file():
                raise ValueError("Ollama executable missing from runtime archive.")
            stage.rename(target)
        archive.unlink()
    return target / relative


def reachable(client: httpx.Client, base: str) -> bool:
    try:
        r = client.get(base + "/api/version", timeout=2)
        return r.is_success and isinstance(r.json().get("version"), str)
    except (httpx.RequestError, ValueError):
        return False


def prepare(config: Config, owned: list[subprocess.Popen[bytes]]) -> None:
    from echo_backend.agent.models import endpoint

    base = endpoint(config.agent)
    with httpx.Client(timeout=60, trust_env=False) as client:
        if not reachable(client, base):
            host = urlsplit(base)
            if host.hostname not in ("localhost", "127.0.0.1") or host.scheme != "http":
                raise ValueError("The configured Ollama service is unavailable.")
            binary = shutil.which("ollama") or str(runtime_binary())
            env = {**os.environ, "OLLAMA_HOST": host.netloc}
            creationflags = 0
            if sys.platform == "win32":
                creationflags = subprocess.CREATE_NO_WINDOW
            owned.append(
                subprocess.Popen(
                    [binary, "serve"],
                    env=env,
                    creationflags=creationflags,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
            )
            for _ in range(60):
                if reachable(client, base):
                    break
                if owned[0].poll() is not None:
                    raise ValueError("The local Ollama runtime exited before startup.")
                time.sleep(1)
            else:
                raise ValueError("The local Ollama service did not start.")
        model = config.agent.llm_model
        check = client.post(base + "/api/show", json={"model": model})
        if check.status_code == 404:
            progress(f"Downloading {model}")
            with client.stream("POST", base + "/api/pull", json={"model": model}) as response:
                response.raise_for_status()
                last = 0.0
                for line in response.iter_lines():
                    if line:
                        record = json.loads(line)
                        if record.get("error"):
                            raise ValueError(f"Ollama could not download {model}.")
                        if time.monotonic() - last >= 1:
                            total = record.get("total", 0)
                            sizes = (
                                f" {record.get('completed', 0) // 1048576} / {total // 1048576} MiB"
                                if total
                                else ""
                            )
                            progress(f"{model}: {record['status']}{sizes}")
                            last = time.monotonic()
            client.post(base + "/api/show", json={"model": model}).raise_for_status()
        else:
            check.raise_for_status()
    from echo_backend.assets import cached_asset
    from echo_backend.speech.stt import Transcriber
    from echo_backend.speech.tts import MODEL_RELEASE

    progress("Preparing speech recognition")
    Transcriber(config.speech)._weights()
    progress("Preparing speech playback")
    for name in ("kokoro-v1.0.onnx", "voices-v1.0.bin"):
        cached_asset(MODEL_RELEASE + name, CACHE_DIR / "kokoro")


def main() -> None:
    owned: list[subprocess.Popen[bytes]] = []
    shutdown = threading.Event()

    def watch_parent() -> None:
        if sys.platform == "win32":
            # A blocking pipe read can deadlock Windows native-library initialization.
            import _winapi

            try:
                parent = _winapi.OpenProcess(_winapi.SYNCHRONIZE, False, os.getppid())
            except OSError as exc:
                if exc.winerror != 87:  # Parent already exited.
                    raise
            else:
                try:
                    _winapi.WaitForSingleObject(parent, _winapi.INFINITE)
                finally:
                    _winapi.CloseHandle(parent)
        else:
            # Keep Python's buffered stdin lock available during interpreter shutdown.
            os.read(sys.stdin.fileno(), 1)
        shutdown.set()
        # Interrupt slow model transfers when the HUD closes.
        import _thread

        _thread.interrupt_main()

    threading.Thread(target=watch_parent, daemon=True).start()
    try:
        config = load_config()
        progress("Checking local models and runtime")
        prepare(config, owned)
        from echo_backend.main import create_app, local_server

        progress("Starting the voice backend")
        asyncio.run(local_server(create_app(config), config).serve())
    except KeyboardInterrupt:
        if not shutdown.is_set():
            raise
    except Exception as exc:
        progress(f"Startup failed: {exc}. Reopen EchoHUD to retry.")
        raise
    finally:
        for child in owned:
            child.terminate()
            try:
                child.wait(8)
            except subprocess.TimeoutExpired:
                child.kill()
                with suppress(OSError):
                    child.wait()


if __name__ == "__main__":
    main()
