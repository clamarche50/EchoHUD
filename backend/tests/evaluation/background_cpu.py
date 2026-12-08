"""Measure the CPU used by the background awareness loops with Recall and Moments on.

Runs the real `Companion` loops and desktop probes (focus, idle, power, apps, monitors, Wi-Fi,
calendar) in a throwaway data directory, with a saved routine that subscribes every trigger
probe, with an in-memory keyring so no Recall key is written
to the operating system. CPU time includes the probes' short-lived subprocesses: on Windows the
process runs inside a job object, whose accounting keeps exited children; on POSIX `os.times()`
counts waited-for children.

The speech pipeline (microphone, wake word, recognizer) is outside this measurement; it runs
whether or not Recall and Moments are on.

    python -m tests.evaluation.background_cpu --seconds 300
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import platform
import sys
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

BUDGET_PERCENT = 2.0
ROUTINES = """routines:
- name: Probe everything
  phrases: [probe everything]
  steps: [{tool: get_time, args: {}}]
  triggers:
  - {kind: time, value: "03:17"}
  - {kind: app, value: echohud-never-started}
  - {kind: monitors, value: "9"}
  - {kind: wifi, value: echohud-absent-network}
"""


class MemoryKeyring:
    def __init__(self) -> None:
        self.values: dict[tuple[str, str], str] = {}

    def get_password(self, service: str, account: str) -> str | None:
        return self.values.get((service, account))

    def set_password(self, service: str, account: str, value: str) -> None:
        self.values[(service, account)] = value

    def delete_password(self, service: str, account: str) -> None:
        self.values.pop((service, account), None)


def contain() -> Any:
    """On Windows, account this process and every child it starts in one job object."""
    if sys.platform != "win32":
        return None
    import win32api
    import win32job

    job = win32job.CreateJobObject(None, "")
    win32job.AssignProcessToJobObject(job, win32api.GetCurrentProcess())
    return job


def cpu_seconds(job: Any) -> float:
    if job is not None:
        import win32job

        info = win32job.QueryInformationJobObject(
            job, win32job.JobObjectBasicAccountingInformation
        )
        return float(info["TotalUserTime"] + info["TotalKernelTime"]) / 1e7  # 100 ns units
    times = os.times()
    return times.user + times.system + times.children_user + times.children_system


async def measure(seconds: float, warmup: float) -> dict[str, Any]:
    from echo_backend import recall
    from echo_backend.companion import Companion
    from echo_backend.config import Config
    from echo_backend.tools.cards import Cards

    recall.keyring = MemoryKeyring()  # type: ignore[assignment]
    job = contain()
    with TemporaryDirectory() as folder:
        data = Path(folder)
        (data / "privacy.json").write_text(json.dumps({"recall": True, "moments": True}))
        # Worst case: one trigger of every kind keeps every desktop probe subscribed.
        (data / "routines.yaml").write_text(ROUTINES, encoding="utf-8")
        cards = Cards(lambda _: None)
        companion = Companion(
            Config(), lambda: cards, lambda _: None, data=data, config_dir=data
        )
        task = asyncio.create_task(companion.run())
        try:
            await asyncio.sleep(warmup)
            begin_cpu, begin = cpu_seconds(job), time.perf_counter()
            await asyncio.sleep(seconds)
            used, wall = cpu_seconds(job) - begin_cpu, time.perf_counter() - begin
            assert companion.recall is not None and companion.moments is not None
            windows = len(companion.recall.moments(0, time.time() + 1))
            loops = sorted(name for name, t in companion.loops.items() if not t.done())
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
    cores = os.cpu_count() or 1
    one_core = 100 * used / wall
    return {
        "platform": f"{platform.system()} {platform.release()} {platform.machine()}",
        "python": platform.python_version(),
        "cores": cores,
        "wall_sec": round(wall, 1),
        "cpu_sec": round(used, 3),
        "percent_of_one_core": round(one_core, 3),
        "percent_of_machine": round(one_core / cores, 3),
        "recall_windows_recorded": windows,
        "loops": loops,
        "within_budget": one_core < BUDGET_PERCENT,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--seconds", type=float, default=300)
    parser.add_argument("--warmup", type=float, default=20)
    args = parser.parse_args()
    result = asyncio.run(measure(args.seconds, args.warmup))
    print(json.dumps(result, indent=2))
    sys.exit(0 if result["within_budget"] else 1)


if __name__ == "__main__":
    main()
