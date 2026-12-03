"""Interactive HUD results. Buttons only invoke callbacks bound to that result."""

import asyncio
from collections.abc import Awaitable, Callable
from uuid import uuid4

from echo_backend.protocol import CardEvent

Choice = Callable[[str], Awaitable[str]]


class Cards:
    def __init__(self, publish: Callable[[CardEvent], None]) -> None:
        self.publish = publish
        self.events: dict[str, CardEvent] = {}
        self.actions: dict[str, dict[str, Choice]] = {}

    def show(
        self,
        title: str,
        body: str,
        actions: dict[str, Choice],
        *,
        editable: bool = False,
        key: str | None = None,
        dismiss: bool = True,
    ) -> None:
        key = key or uuid4().hex
        if key in self.events:
            return
        if len(self.events) >= 60:
            raise ValueError("Close some HUD results first.")
        choices = list(actions)
        if dismiss:
            choices.append("Cancel" if actions else "Close")
        event = CardEvent(card_id=key, title=title, body=body, choices=choices, editable=editable)
        self.events[key], self.actions[key] = event, actions
        self.publish(event)

    async def choose(self, key: str, choice: str, text: str) -> str:
        event = self.events.get(key)
        if not event or choice not in event.choices:
            return ""
        callback = self.actions.pop(key).get(choice)
        del self.events[key]
        self.publish(CardEvent(card_id=key, removed=True))
        if callback:
            try:
                return await callback(text if event.editable else event.body)
            except Exception as exc:
                if event.editable:
                    # Preserve the edited draft if the source selection disappeared.
                    self.show(event.title, text, {"Copy": copy_text}, editable=True)
                return f"{choice} failed: {exc}"
        return ""


def click(function: Callable[[], str]) -> Choice:
    async def run(_: str) -> str:
        return await asyncio.to_thread(function)

    return run


async def copy_text(text: str) -> str:
    import pyperclip

    await asyncio.to_thread(pyperclip.copy, text)
    return "Copied to clipboard."
