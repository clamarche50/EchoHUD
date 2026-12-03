"""Build the portable runtime on its target OS using uv's managed Python and lockfile."""

import hashlib
import json
import os
import subprocess
import sys
import tarfile
from io import BytesIO
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VENV = ROOT / ".tools" / "desktop-venv"
OUT = ROOT / "frontend" / "src-tauri" / "managed"


def main() -> None:
    subprocess.run(
        [
            "uv",
            "sync",
            "--locked",
            "--no-dev",
            "--no-editable",
            "--managed-python",
            "--python",
            "3.12",
        ],
        cwd=ROOT / "backend",
        env={**os.environ, "UV_PROJECT_ENVIRONMENT": str(VENV)},
        check=True,
    )
    py = VENV / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")
    info = json.loads(
        subprocess.check_output(
            [
                py,
                "-I",
                "-c",
                "import sys,sysconfig,json;print(json.dumps([sys.base_prefix,sysconfig.get_path('purelib')]))",
            ]
        )
    )
    base, site = map(Path, info)
    site_rel = Path(
        "Lib/site-packages" if sys.platform == "win32" else "lib/python3.12/site-packages"
    )
    OUT.mkdir(parents=True, exist_ok=True)
    clients = {}
    for provider in ("google", "outlook"):
        fields = ("client_id", "client_secret") if provider == "google" else ("client_id",)
        clients[provider] = {
            f: os.environ[f"ECHOHUD_{provider.upper()}_{f.upper()}"]
            for f in fields
            if os.environ.get(f"ECHOHUD_{provider.upper()}_{f.upper()}")
        }

    archive = OUT / "backend.tar.gz"

    def keep(info: tarfile.TarInfo) -> tarfile.TarInfo | None:
        parts = Path(info.name).parts
        if "__pycache__" in parts or info.name.endswith(".pyc"):
            return None
        return info

    with tarfile.open(archive.with_suffix(".partial"), "w:gz", compresslevel=1) as tar:
        # python-build-standalone is relocatable. Copy wheel contents into its native site directory.
        for item in base.iterdir():

            def base_filter(info: tarfile.TarInfo) -> tarfile.TarInfo | None:
                if (
                    Path(info.name) == site_rel
                    or info.name.startswith("BUILD/")
                    or info.name == "BUILD"
                ):
                    return None
                return keep(info)

            tar.add(item, item.name, filter=base_filter)
        for item in site.iterdir():
            if item.name != "echo_backend":
                tar.add(item, (site_rel / item.name).as_posix(), filter=keep)
        tar.add(
            ROOT / "backend/src/echo_backend", (site_rel / "echo_backend").as_posix(), filter=keep
        )
        data = json.dumps(clients).encode()
        entry = tarfile.TarInfo((site_rel / "echo_backend/calendar_clients.json").as_posix())
        entry.size = len(data)
        tar.addfile(entry, BytesIO(data))
    archive.with_suffix(".partial").replace(archive)
    with archive.open("rb") as stream:
        (OUT / "runtime-id").write_text(hashlib.file_digest(stream, "sha256").hexdigest())
    print("Prepared desktop runtime:", archive, flush=True)


if __name__ == "__main__":
    main()
