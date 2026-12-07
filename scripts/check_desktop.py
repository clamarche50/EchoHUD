"""Smoke-test the relocated interpreter, models' native libraries, and backend entry points."""

import asyncio
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ARCHIVE = (
    Path(__file__).resolve().parents[1] / "frontend/src-tauri/managed/backend.tar.gz"
)


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="EchoHUD runtime ") as folder:
        subprocess.run(["tar", "-xf", str(ARCHIVE), "-C", folder], check=True)
        python = Path(folder) / (
            "python.exe" if sys.platform == "win32" else "bin/python3.12"
        )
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
    from echo_backend.documents import Document
    from echo_backend.protocol import CardEvent
    from echo_backend.tools.desktop import image_url
    from echo_backend.tools.system_tools import system_readings
    from mss import MSS
    from PIL import Image
    from pypdf import PdfWriter

    assert Path(backend.__file__).is_relative_to(sys.prefix)
    source = Path(__file__).resolve().parents[1] / "backend" / "src" / "echo_backend"
    installed = Path(backend.__file__).parent
    for module in source.rglob("*.py"):
        relative = module.relative_to(source)
        if module.read_bytes() != (installed / relative).read_bytes():
            raise RuntimeError(
                f"Staged source differs at {relative}; stage the runtime again."
            )
    assert callable(MSS) and image_url(Image.new("RGB", (8, 8))).startswith(
        "data:image/png;"
    )
    assert "% utilization" in system_readings("cpu")[0]
    backend.DATA_DIR = Path.cwd() / "smoke-data"
    # Windows runners can launch in an 8.3 alias of the temporary directory.
    pdf_path = Path.cwd().resolve() / "scan.pdf"
    writer = PdfWriter()
    writer.add_blank_page(72, 72)
    writer.write(pdf_path)
    scanned = Document.load(str(pdf_path))
    assert scanned.status == "OCR needed" and scanned.anchors == [("page 1", "")]
    first = backend.Runtime(backend.Config())
    first.workspace.record_card(
        "desktop",
        CardEvent(card_id="fixture", title="Draft", body="retained", editable=True),
    )
    (draft,) = backend.Runtime(backend.Config()).workspace_snapshot().cards
    assert draft.body == "retained" and draft.restored and draft.choices == ["Close"]
    transport = httpx.ASGITransport(app=backend.create_app(backend.Config()))
    async with httpx.AsyncClient(
        transport=transport, base_url="http://localhost"
    ) as client:
        response = await client.get("/health")
        assert response.status_code == 200 and response.json()["state"] == "IDLE"
    print("Relocated backend source, restart and health checks passed")


if __name__ == "__main__":
    if sys.argv[1:] == ["--probe"]:
        asyncio.run(probe())
    else:
        main()
