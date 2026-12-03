import asyncio
from collections.abc import Awaitable, Callable
from contextlib import suppress

import pyperclip


def read_clipboard() -> str:
    """Read up to 8000 characters from the current desktop clipboard."""
    return str(pyperclip.paste())[:8000]


def write_clipboard(text: str) -> str:
    """Replace the desktop clipboard with text."""
    pyperclip.copy(text)
    return "Clipboard updated."


def gpu_telemetry() -> str:
    """Describe available compute hardware and NVIDIA VRAM usage."""
    import pynvml
    import torch

    with suppress(pynvml.NVMLError):
        pynvml.nvmlInit()
        try:
            rows = []
            for index in range(pynvml.nvmlDeviceGetCount()):
                handle = pynvml.nvmlDeviceGetHandleByIndex(index)
                mem = pynvml.nvmlDeviceGetMemoryInfo(handle)
                name = pynvml.nvmlDeviceGetName(handle)
                rows.append(f"{name}: {mem.used // 1048576}/{mem.total // 1048576} MiB")
            if rows:
                return "\n".join(rows)
        finally:
            pynvml.nvmlShutdown()
    if torch.backends.mps.is_available():
        return "Apple Metal (MPS), shared system memory."
    return "CPU. NVIDIA VRAM telemetry unavailable."


def active_window_title() -> str:
    """Get the focused desktop window's title when the compositor exposes it."""
    try:
        import pywinctl

        return str(pywinctl.getActiveWindowTitle() or "No focused window")
    except (ImportError, KeyError, OSError, RuntimeError):
        return "Active window information is unavailable in this desktop session."


class Timers:
    def __init__(self, alert: Callable[[str], Awaitable[None]]) -> None:
        self.alert = alert
        self.tasks: set[asyncio.Task[None]] = set()

    async def set_timer(self, seconds: int, label: str) -> str:
        """Schedule a local countdown and speak its label when the time expires."""
        if not 1 <= seconds <= 86400:
            raise ValueError("Choose a countdown between one second and one day")

        async def ring() -> None:
            await asyncio.sleep(seconds)
            await self.alert(f"Timer finished. {label}")

        task = asyncio.create_task(ring())
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)
        return f"Timer set for {seconds} seconds."

    async def close(self) -> None:
        tasks = list(self.tasks)
        for task in tasks:
            task.cancel()
        for task in tasks:
            with suppress(asyncio.CancelledError):
                await task
