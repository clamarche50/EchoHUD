"""Provisioned offline-core smoke. All audio is synthetic and stays in memory."""

import asyncio
import os
import sys
from ipaddress import ip_address
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
from unittest.mock import patch


async def main() -> None:
    os.environ.update(
        HF_HUB_OFFLINE="1",
        LANGSMITH_TRACING="false",
        LANGCHAIN_TRACING_V2="false",
        NO_PROXY="127.0.0.1,localhost,::1",
        HF_HUB_DISABLE_TELEMETRY="1",
    )
    denied: list[str] = []

    def local_only(event: str, args: tuple[object, ...]) -> None:
        if event not in {"socket.getaddrinfo", "socket.connect", "socket.sendto"}:
            return
        address = args[0] if event == "socket.getaddrinfo" else args[-1]
        host = address[0] if isinstance(address, tuple) else address
        if host is None or host in ("localhost", ""):
            return
        try:
            if ip_address(str(host)).is_loopback:
                return
        except ValueError:
            pass
        denied.append(event)
        raise PermissionError("Off-machine networking disabled for this smoke test.")

    sys.addaudithook(local_only)
    import numpy as np

    from echo_backend import main as backend
    from echo_backend.config import Config
    from echo_backend.speech import stt

    with (
        TemporaryDirectory(prefix="echohud-offline-") as folder,
        patch.object(backend, "DATA_DIR", Path(folder)),
        patch.object(backend, "CONFIG_DIR", Path(folder)),
        patch.object(stt, "CONFIG_DIR", Path(folder)),
    ):
        cfg = Config()
        cfg.speech.stt_model, cfg.speech.stt_language = "distil-small.en", "en"
        rt = backend.Runtime(cfg)
        start = perf_counter()
        samples, rate = await asyncio.to_thread(rt.speaker._synthesize, "What is two plus three?")
        pcm = np.interp(np.arange(0, len(samples), rate / 16000), np.arange(len(samples)), samples)
        prompt = await rt.transcriber.transcribe(pcm.astype(np.float32))
        assert prompt and ("three" in prompt.casefold() or "3" in prompt), prompt
        generated = []

        async def sink(audio, hz, started):
            assert len(audio) and np.max(np.abs(audio)) > 0
            generated.append(len(audio) / hz)
            started()

        with patch.object(rt.speaker, "_play", sink):
            await rt.start_turn(lambda: rt.respond(prompt))
        answer = rt.workspace.answer(rt.task_id)
        assert ("five" in answer.casefold() or "5" in answer) and generated, answer
        assert not denied, denied
        print(
            f"PASS · transcript={prompt!r} answer={answer!r} synthesized={sum(generated):.2f}s "
            f"elapsed={perf_counter() - start:.2f}s blocked_external_attempts={len(denied)}"
        )


if __name__ == "__main__":
    asyncio.run(main())
