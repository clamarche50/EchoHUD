"""Smoke-test the relocated interpreter, models' native libraries, and backend entry points."""

import asyncio
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ARCHIVE = Path(__file__).resolve().parents[1] / "frontend/src-tauri/managed/backend.tar.gz"


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="EchoHUD runtime ") as folder:
        subprocess.run(["tar", "-xf", str(ARCHIVE), "-C", folder], check=True)
        python = Path(folder) / ("python.exe" if sys.platform == "win32" else "bin/python3.12")
        subprocess.run(
            [
                python,
                "-I",
                str(Path(__file__).resolve()),
                "--probe",
            ],
            env={**os.environ, "PYTHONNOUSERSITE": "1"},
            cwd=folder,
            check=True,
        )


async def probe() -> None:
    # Run via the relocated interpreter; exercise the actual FastAPI routes without
    # starting microphone capture or accessing the operator's data.
    import httpx
    from echo_backend import main as backend
    from echo_backend.tools.desktop import image_url
    from echo_backend.tools.system_tools import system_readings
    from mss import MSS
    from PIL import Image

    assert Path(backend.__file__).is_relative_to(sys.prefix)
    assert callable(MSS) and image_url(Image.new("RGB", (8, 8))).startswith("data:image/png;")
    assert "% utilization" in system_readings("cpu")[0]
    backend.DATA_DIR = Path.cwd() / "smoke-data"
    transport = httpx.ASGITransport(app=backend.create_app(backend.Config()))
    async with httpx.AsyncClient(transport=transport, base_url="http://localhost") as client:
        response = await client.get("/health")
        assert response.status_code == 200 and response.json()["state"] == "IDLE"
    print("Relocated backend health check passed")


if __name__ == "__main__":
    if sys.argv[1:] == ["--probe"]:
        asyncio.run(probe())
    else:
        main()
