"""Interactive HUD results. Buttons only invoke callbacks bound to that result."""

import asyncio
from collections.abc import Awaitable, Callable
from time import time
from uuid import uuid4

from echo_backend.foreground import Generation, check_effect, foreground
from echo_backend.protocol import CardEvent

Choice = Callable[[str], Awaitable[str]]


class Cards:
    def __init__(self, publish: Callable[[CardEvent], None]) -> None:
        self.publish = publish
        self.events: dict[str, CardEvent] = {}
        self.actions: dict[str, dict[str, Choice]] = {}
        self.owners: dict[str, Generation] = {}
        self.shown_at: dict[str, float] = {}

    def latest(self) -> CardEvent | None:
        """The most recently shown result card, for resolving "this"."""
        visible = [k for k in self.shown_at if k in self.events and not self.events[k].transient]
        return self.events[max(visible, key=self.shown_at.__getitem__)] if visible else None

    def restore(self, cards: list[CardEvent]) -> None:
        self.events.clear()
        self.actions.clear()
        self.owners.clear()
        for card in cards:
            self.events[card.card_id] = card
            self.actions[card.card_id] = {}

    def show(
        self,
        title: str,
        body: str,
        actions: dict[str, Choice],
        *,
        editable: bool = False,
        key: str | None = None,
        dismiss: bool = True,
        list_id: str | None = None,
        position: int | None = None,
        transient: bool = False,
        bookmark_editor: str | None = None,
        bookmark_id: str | None = None,
    ) -> str:
        check_effect()
        key = key or uuid4().hex
        if key in self.events:
            return key
        if len(self.events) >= 60:
            raise ValueError("Close some HUD results first.")
        choices = list(actions)
        if dismiss:
            choices.append("Cancel" if actions else "Close")
        event = CardEvent(
            card_id=key,
            title=title,
            body=body,
            choices=choices,
            editable=editable,
            list_id=list_id,
            position=position,
            transient=transient,
            bookmark_editor=bookmark_editor,
            bookmark_id=bookmark_id,
        )
        self.events[key], self.actions[key] = event, actions
        self.shown_at[key] = time()
        if actions and (owner := foreground.get()):
            self.owners[key] = owner
        self.publish(event)
        return key

    def dismiss(self, key: str) -> None:
        self.actions.pop(key, None)
        self.owners.pop(key, None)
        self.shown_at.pop(key, None)
        if self.events.pop(key, None):
            self.publish(CardEvent(card_id=key, removed=True))

    async def choose(self, key: str, choice: str, text: str) -> str:
        event = self.events.get(key)
        if not event or choice not in event.choices:
            return ""
        callback = self.actions[key].get(choice)
        author = self.owners.get(key)
        self.dismiss(key)
        if callback:
            try:
                if author and (author.superseded.is_set() or author.held.is_set()):
                    raise ValueError("This proposal was interrupted. Request a fresh preview.")
                check_effect()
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
    from echo_backend.tools.system_tools import write_clipboard

    await asyncio.to_thread(write_clipboard, text)
    return "Copied to clipboard."
