import pytest
from pydantic import TypeAdapter, ValidationError

from echo_backend.protocol import (
    AssistantState,
    ControlCommand,
    ServerEvent,
    SpectrumEvent,
    StateEvent,
)


def test_wire_round_trip() -> None:
    event = StateEvent(state=AssistantState.LISTENING, detail="wake")
    assert TypeAdapter(ServerEvent).validate_json(event.model_dump_json()) == event
    assert ControlCommand.model_validate_json('{"action":"interrupt"}').payload == {}


@pytest.mark.parametrize("bands", [[0.0] * 31, [1.01] * 32, [-0.1] * 32, [float("nan")] * 32])
def test_reject_invalid_bands(bands: list[float]) -> None:
    with pytest.raises(ValidationError):
        SpectrumEvent(source="mic", bands=bands, rms=0)


def test_confirmation_parameters_are_redacted():
    import asyncio

    from echo_backend.agent.graph import ConfirmationGate

    events = []

    def capture(event):
        events.append(event.model_dump())
        gate.resolve(event.action_id, False)

    gate = ConfirmationGate(capture)
    assert asyncio.run(gate.ask("example", {"api_key": "sensitive"})) is False
    assert events[0]["type"] == "confirmation_request"
    assert events[0]["parameters"] == {"api_key": "[redacted]"}
