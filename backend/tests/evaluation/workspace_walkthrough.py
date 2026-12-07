"""Exercise the built HUD against an isolated real backend and temporary ordinary documents."""

import argparse
import asyncio
import os
import socket
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from fastapi.staticfiles import StaticFiles

from echo_backend import main
from echo_backend.config import Config


async def run(driver: Path) -> None:
    root = Path(__file__).resolve().parents[3]
    dist = root / "frontend" / "dist"
    if not (dist / "index.html").is_file():
        raise ValueError("Build the frontend first.")
    with TemporaryDirectory(prefix="EchoHUD work sample ") as folder, socket.socket() as listener:
        temp = Path(folder)
        doc = temp / "Meeting notes.txt"
        doc.write_text("Synthetic work sample.", encoding="utf8")
        signal = temp / "opened.txt"
        # A separately launched fixture viewer reads only the named sample. The app's
        # production registered-app adapter dispatches it; no file associations are changed.
        viewer = temp / "viewer.py"
        viewer.write_text(
            "import sys\nfrom pathlib import Path\n"
            "from tkinter import Tk, Text\n"
            "window = Tk()\nwindow.withdraw()\nwidget = Text(window)\n"
            "widget.insert('1.0', Path(sys.argv[1]).read_text(encoding='utf8'))\n"
            "window.update_idletasks()\n"
            "Path(sys.argv[2]).write_text(widget.get('1.0','end-1c'), encoding='utf8')\n"
            "window.destroy()\n",
            encoding="utf8",
        )
        # Prefer the platform's pythonw on Windows for a console-free fixture.
        exe = Path(sys.executable)
        pythonw = exe.with_name("pythonw.exe")
        cfg = Config(
            applications={
                "Fixture viewer": [
                    str(pythonw if pythonw.exists() else exe),
                    str(viewer),
                    str(doc),
                    str(signal),
                ]
            }
        )
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        port = listener.getsockname()[1]
        origin = f"http://127.0.0.1:{port}"

        async def quiet(_: main.Runtime) -> None:
            await asyncio.Event().wait()

        with (
            patch.object(main, "DATA_DIR", temp / "assistant"),
            patch.object(main.Runtime, "capture", quiet),
            patch.object(main, "ORIGINS", {origin}),
        ):
            app = main.create_app(cfg)
            app.mount("/", StaticFiles(directory=dist, html=True), name="hud")
            server = main.local_server(app, cfg)
            service = asyncio.create_task(server.serve(sockets=[listener]))
            try:
                async with asyncio.timeout(10):
                    while not server.started:
                        if service.done():
                            await service
                        await asyncio.sleep(0.02)
                script = Path(__file__).with_name("workspace_walkthrough.mjs")
                probe = await asyncio.create_subprocess_exec(
                    "node",
                    str(script),
                    str(driver.resolve()),
                    origin,
                    str(doc),
                    str(signal),
                    env={**os.environ, "NO_PROXY": "127.0.0.1,localhost"},
                )
                try:
                    async with asyncio.timeout(75):
                        if await probe.wait():
                            raise RuntimeError("HUD walkthrough failed.")
                finally:
                    if probe.returncode is None:
                        probe.kill()
                        await probe.wait()
            finally:
                server.should_exit = True
                await service


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument(
        "--playwright",
        type=Path,
        required=True,
        help="Path to an installed Playwright package or its package.json",
    )
    asyncio.run(run(cli.parse_args().playwright))
