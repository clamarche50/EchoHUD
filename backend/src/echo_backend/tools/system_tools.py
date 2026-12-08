import asyncio
import re
from collections.abc import Awaitable, Callable
from contextlib import suppress
from contextvars import copy_context
from datetime import timedelta
from pathlib import Path
from time import time
from typing import Literal

import psutil
import pyperclip

from echo_backend.foreground import action_id, check_effect, foreground


def read_clipboard() -> str:
    """Read up to 8000 characters from the current desktop clipboard."""
    return str(pyperclip.paste())[:8000]


def write_clipboard(text: str) -> str:
    """Replace the desktop clipboard with text."""
    check_effect()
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
                utilization = "utilization unavailable"
                with suppress(pynvml.NVMLError):
                    utilization = f"{pynvml.nvmlDeviceGetUtilizationRates(handle).gpu}% utilization"
                rows.append(
                    f"{name}: {utilization}, {mem.used // 1048576}/{mem.total // 1048576} MiB VRAM"
                )
            if rows:
                return "\n".join(rows)
        finally:
            pynvml.nvmlShutdown()
    if torch.backends.mps.is_available():
        return "Apple Metal (MPS), shared system memory."
    return "CPU. NVIDIA VRAM telemetry unavailable."


StatSection = Literal["all", "cpu", "gpu", "memory", "disk", "network", "battery", "uptime"]


def requested_stats(prompt: str) -> StatSection | None:
    """Recognize standalone readings; leave diagnostic and compound requests to the agent."""
    words = re.sub(r"[^\w%]+", " ", prompt.casefold()).split()
    filler = (
        "hey jarvis echohud what s is are how much of the a my this your on in at for to me i "
        "you can could please tell show give get check read report current currently right now "
        "computer pc laptop machine system systems all overall total live usage use utilization "
        "used using load percent percentage stats statistics metrics performance resources and % "
        "quel quelle est le la les mon ma du de d l pourcentage utilisation taux actuel actuelle "
        "charge en ce moment lis travaille à combien pour cent utilisé sur donne moi busy"
    )
    sections: dict[str, StatSection] = {
        "cpu": "cpu",
        "processor": "cpu",
        "processeur": "cpu",
        "gpu": "gpu",
        "vram": "gpu",
        "graphics": "gpu",
        "ram": "memory",
        "memory": "memory",
        "disk": "disk",
        "storage": "disk",
        "network": "network",
        "battery": "battery",
        "uptime": "uptime",
    }
    if set(words).difference(filler.split(), sections):
        return None
    found = {sections[w] for w in words if w in sections}
    if len(found) == 1:
        return found.pop()
    if found or (
        set(words) & {"system", "systems", "pc", "computer", "laptop", "machine"}
        and set(words) & {"stats", "statistics", "metrics", "performance", "resources", "usage"}
    ):
        return "all"
    return None


def system_readings(section: StatSection) -> list[str]:
    def cpu() -> str:
        return f"{psutil.cpu_percent(interval=0.35):.1f}% utilization"

    def memory() -> str:
        m = psutil.virtual_memory()
        return (
            f"{m.percent:.1f}% used, {m.available / 2**30:.1f} GiB available "
            f"of {m.total / 2**30:.1f} GiB"
        )

    def disk() -> str:
        volume = Path.home().anchor
        d = psutil.disk_usage(volume)
        return (
            f"{volume} {d.percent:.1f}% used, {d.free / 2**30:.1f} GiB free "
            f"of {d.total / 2**30:.1f} GiB"
        )

    def network() -> str:
        n = psutil.net_io_counters()
        if n is None:
            return "unavailable"
        return (
            f"cumulative traffic, {n.bytes_recv / 2**30:.2f} GiB received "
            f"and {n.bytes_sent / 2**30:.2f} GiB sent"
        )

    def battery() -> str:
        b = psutil.sensors_battery()
        if b is None:
            return "no battery detected"
        return f"{b.percent:.0f}% charged, " + ("plugged in" if b.power_plugged else "on battery")

    readers: dict[str, tuple[str, Callable[[], str]]] = {
        "cpu": ("CPU", cpu),
        "memory": ("Memory", memory),
        "gpu": ("GPU", gpu_telemetry),
        "disk": ("Disk", disk),
        "network": ("Network", network),
        "battery": ("Battery", battery),
        "uptime": (
            "Uptime",
            lambda: str(timedelta(seconds=max(0, int(time() - psutil.boot_time())))),
        ),
    }
    rows = []
    for key, (label, read) in readers.items():
        if section in ("all", key):
            try:
                value = read()
            except (OSError, psutil.Error, NotImplementedError):
                value = "unavailable"
            rows.append(f"{label}: {value}")
    return rows


def active_window_title() -> str:
    """Get the focused desktop window's title when the compositor exposes it."""
    try:
        import pywinctl

        window = pywinctl.getActiveWindow()
        return str(window.title if window and window.title else "No focused window")
    except (ImportError, KeyError, OSError, RuntimeError):
        return "Active window information is unavailable in this desktop session."


class Timers:
    def __init__(self, alert: Callable[[str], Awaitable[None]]) -> None:
        self.alert = alert
        self.tasks: set[asyncio.Task[None]] = set()
        self.keyed: dict[str, asyncio.Task[None]] = {}

    async def set_timer(self, seconds: int, label: str) -> str:
        """Schedule a local countdown and speak its label when the time expires."""
        if not 1 <= seconds <= 86400:
            raise ValueError("Choose a countdown between one second and one day")

        async def ring() -> None:
            await asyncio.sleep(seconds)
            await self.alert(f"Timer finished. {label}")

        check_effect()
        background = copy_context()
        background.run(foreground.set, None)
        task = asyncio.create_task(ring(), context=background)
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)
        if key := action_id.get():
            self.keyed[key] = task
            task.add_done_callback(lambda _: self.keyed.pop(key, None))
        return f"Timer set for {seconds} seconds."

    def cancel(self, key: str) -> bool:
        task = self.keyed.pop(key, None)
        if task is None or task.done():
            return False
        task.cancel()
        return True

    async def close(self) -> None:
        tasks = list(self.tasks)
        for task in tasks:
            task.cancel()
        for task in tasks:
            with suppress(asyncio.CancelledError):
                await task
