"""Desktop Recall: a private, text-only timeline of focused windows.

Off by default. When enabled it records the application, window title and a file name seen in
the title, only when focus or title changes. Nothing is captured as an image. Each row is
encrypted with AES-GCM under a key kept in the OS keyring, rows expire after the retention
period, and password managers, private browsing and banking windows are never recorded.
A personal week of titles is small, so search decrypts the requested time range in memory
instead of keeping a plaintext full-text index on disk.
"""

from __future__ import annotations

import base64
import json
import os
import re
import sqlite3
from collections.abc import Awaitable, Callable, Iterator
from contextlib import closing, contextmanager, suppress
from dataclasses import dataclass
from datetime import datetime, time, timedelta
from pathlib import Path
from time import time as now_epoch

import keyring
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from keyring.errors import KeyringError

from echo_backend.agent.embeddings import Embedder, lexical_scores
from echo_backend.tools.cards import Cards, Choice
from echo_backend.watchers.bus import FocusChanged

SERVICE = "EchoHUD recall"
ACCOUNT = "timeline-key"
AAD = b"echohud-recall-v1"
DENIED_APPS = (
    "1password",
    "keepass",
    "bitwarden",
    "lastpass",
    "dashlane",
    "enpass",
    "keychain access",
    "passwords",
    "proton pass",
    "roboform",
    "nordpass",
    "credentialuibroker",
    "consent.exe",
    "logonui",
    "lockapp",
    "echohud",
)
DENIED_TITLES = re.compile(
    r"\b(?:inprivate|incognito|private browsing|navigation privée|fenêtre privée|"
    r"password|passwords|mot de passe|passcode|2fa|one-time code|"
    r"bank|banking|banque|desjardins|paypal|credit card|carte de crédit|"
    r"keepass|bitwarden|1password)\b"
    # Sign-in pages, not every title that mentions logging in ("Login fails - Jira").
    r"|^\s*(?:sign in|log in|login|connexion|se connecter|identifiez-vous)\b",
    re.I,
)
FILE_NAME = re.compile(
    r"([\w ()'.,&+-]{1,120}\.(?:pdf|docx?|xlsx?|pptx?|odt|ods|txt|md|csv|json|ya?ml|toml|py|"
    r"ts|tsx|js|jsx|rs|go|java|kt|cs|cpp|c|h|html?|css|ipynb|png|jpe?g|svg|psd|fig|zip))\b",
    re.I,
)


def private_window(app: str, title: str) -> bool:
    lowered = app.casefold()
    return any(name in lowered for name in DENIED_APPS) or bool(DENIED_TITLES.search(title))


def file_in_title(title: str) -> str:
    match = FILE_NAME.search(title)
    return match[1].strip(" -–—") if match else ""


@dataclass(frozen=True)
class Moment:
    start: float
    end: float
    app: str
    title: str
    file: str

    def line(self) -> str:
        when = datetime.fromtimestamp(self.start).astimezone()
        minutes = max(1, round((self.end - self.start) / 60))
        return f"{when:%a %H:%M} · {minutes} min · {self.app} · {self.title}"


DAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
JOURS = ("lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche")
PARTS = {
    "morning": (time(5), time(12)),
    "matin": (time(5), time(12)),
    "before lunch": (time(5), time(12, 30)),
    "avant le dîner": (time(5), time(12, 30)),
    "avant le déjeuner": (time(5), time(12, 30)),
    "afternoon": (time(12), time(18)),
    "après-midi": (time(12), time(18)),
    "after lunch": (time(12, 30), time(18)),
    "evening": (time(17), time(23, 59)),
    "soir": (time(17), time(23, 59)),
}


def time_range(when: str, now: datetime) -> tuple[datetime, datetime]:
    """Interpret phrases such as "Tuesday afternoon", "before lunch" or "last 3 hours"."""
    text = when.casefold().strip()
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
    if match := re.search(r"(?:last|past|dernières?)\s+(\d+)\s*(?:hours?|heures?|h)\b", text):
        return now - timedelta(hours=int(match[1])), now
    if re.search(r"\b(?:last|past) hour\b|dernière heure", text):
        return now - timedelta(hours=1), now
    day = midnight
    if re.search(r"\byesterday\b|\bhier\b", text):
        day = midnight - timedelta(days=1)
    for index, names in enumerate(zip(DAYS, JOURS, strict=True)):
        if any(re.search(rf"\b{n}\b", text) for n in names):
            back = (now.weekday() - index) % 7 or (7 if "last" in text or "dernier" in text else 0)
            day = midnight - timedelta(days=back)
    part = next((PARTS[p] for p in sorted(PARTS, key=len, reverse=True) if p in text), None)
    if part:
        start = datetime.combine(day.date(), part[0], tzinfo=now.tzinfo)
        end = datetime.combine(day.date(), part[1], tzinfo=now.tzinfo)
        return start, min(end, now)
    if day != midnight or re.search(r"\btoday\b|aujourd'hui|ce matin", text):
        return day, min(day + timedelta(days=1), now)
    return now - timedelta(days=7), now


class Recall:
    def __init__(self, path: Path, *, retention_days: int = 7, embedder: Embedder | None = None):
        self.path = path
        self.retention_days = retention_days
        self.embedder = embedder
        self.key: bytes | None = None
        self.last: tuple[str, str] | None = None
        path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.execute("CREATE TABLE IF NOT EXISTS timeline(at REAL, nonce BLOB, data BLOB)")
            db.execute("CREATE INDEX IF NOT EXISTS timeline_at ON timeline(at)")

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        with closing(sqlite3.connect(self.path)) as db, db:
            yield db

    def cipher(self, *, create: bool = True) -> AESGCM | None:
        """The timeline cipher. Reading never creates a key: no key means nothing to read."""
        if self.key is None:
            try:
                stored = keyring.get_password(SERVICE, ACCOUNT)
                if not stored and not create:
                    return None
                if not stored:
                    stored = base64.b64encode(AESGCM.generate_key(bit_length=256)).decode()
                    keyring.set_password(SERVICE, ACCOUNT, stored)
            except KeyringError as exc:
                raise ValueError("Recall needs the OS keyring to protect its timeline.") from exc
            self.key = base64.b64decode(stored)
        return AESGCM(self.key)

    def record(self, event: FocusChanged) -> bool:
        """Store one focus change. Returns False when it was skipped."""
        key = (event.app, event.title)
        if key == self.last or not event.title.strip():
            return False
        self.last = key
        if private_window(event.app, event.title):
            return False
        payload = json.dumps(
            {"app": event.app[:128], "title": event.title[:256], "file": file_in_title(event.title)}
        ).encode()
        nonce = os.urandom(12)
        cipher = self.cipher()
        assert cipher is not None
        sealed = cipher.encrypt(nonce, payload, AAD)
        with self.connect() as db:
            db.execute("INSERT INTO timeline VALUES (?,?,?)", (event.at, nonce, sealed))
            db.execute(
                "DELETE FROM timeline WHERE at<?", (now_epoch() - self.retention_days * 86400,)
            )
        return True

    def moments(self, start: float, end: float) -> list[Moment]:
        """Decrypt the range and merge consecutive rows of the same window."""
        with self.connect() as db:
            rows = db.execute(
                "SELECT at,nonce,data FROM timeline WHERE at>=? AND at<=? ORDER BY at",
                (start - 3600, end),
            ).fetchall()
            following = db.execute("SELECT min(at) FROM timeline WHERE at>?", (end,)).fetchone()[0]
        cipher = self.cipher(create=False)
        if cipher is None:
            return []
        decoded = []
        for at, nonce, data in rows:
            try:
                decoded.append((at, json.loads(cipher.decrypt(nonce, data, AAD))))
            except Exception:
                continue  # A row from a deleted key is unreadable by design.
        merged: list[Moment] = []
        for index, (at, row) in enumerate(decoded):
            until = decoded[index + 1][0] if index + 1 < len(decoded) else (following or end)
            if until < start:
                continue
            item = Moment(max(at, start), min(until, end), row["app"], row["title"], row["file"])
            if merged and (merged[-1].app, merged[-1].title) == (item.app, item.title):
                merged[-1] = Moment(merged[-1].start, item.end, item.app, item.title, item.file)
            else:
                merged.append(item)
        return merged

    async def search(self, query: str, start: float, end: float, limit: int = 5) -> list[Moment]:
        moments = [m for m in self.moments(start, end) if m.end - m.start >= 5]
        if not moments:
            return []
        documents = {str(i): f"{m.app} {m.title}" for i, m in enumerate(moments)}
        scores = await self.embedder.similarities(query, documents) if self.embedder else {}
        floor = 0.35
        if not scores:
            scores, floor = lexical_scores(query, documents), 0.0
        ranked = sorted(
            (i for i in documents if scores.get(i, 0) > floor),
            key=lambda i: (-scores[i], -(moments[int(i)].end - moments[int(i)].start)),
        )
        if not ranked and not query.strip():
            ranked = [str(i) for i in range(len(moments))][::-1]
        return [moments[int(i)] for i in ranked[:limit]]

    def forget_all(self) -> None:
        with self.connect() as db:
            db.execute("DELETE FROM timeline")
        self.last = None
        with suppress(KeyringError):
            keyring.delete_password(SERVICE, ACCOUNT)  # Old backups become unreadable.
        self.key = None


class RecallTools:
    """The agent-facing search over Recall, with HUD cards to act on each result."""

    def __init__(
        self,
        recall: Callable[[], Recall | None],
        cards: Cards,
        find_file: Callable[[str], Awaitable[str]] | None = None,
    ) -> None:
        self.recall, self.cards, self.find_file = recall, cards, find_file

    async def recall_search(self, query: str, when: str = "") -> str:
        """Search the private Desktop Recall timeline of windows, documents and pages the user
        had in focus during the last week, e.g. "the PDF I read Tuesday afternoon" or "the error
        I saw before lunch". Put the time phrase in `when`, the subject in `query`."""
        recall = self.recall()
        if recall is None:
            return "Desktop Recall is off. Turn it on in Settings, under Privacy."
        now = datetime.now().astimezone()
        start, end = time_range(when or query, now)
        found = await recall.search(query, start.timestamp(), end.timestamp())
        if not found:
            span = f"{start:%a %H:%M} and {end:%a %H:%M}"
            return f"Nothing in Recall matches {query!r} between {span}."
        for moment in found:
            actions: dict[str, Choice] = {}
            if moment.file and self.find_file:
                actions["Find this file"] = self.locate_action(self.find_file, moment.file)
            actions["Focus window"] = self.focus_action(moment.title)
            self.cards.show(moment.title[:120] or moment.app, moment.line(), actions)
        return "Found in Recall:\n" + "\n".join(m.line() for m in found)

    @staticmethod
    def locate_action(find_file: Callable[[str], Awaitable[str]], name: str) -> Choice:
        async def locate(_: str) -> str:
            return await find_file(name)

        return locate

    @staticmethod
    def focus_action(title: str) -> Choice:
        async def focus(_: str) -> str:
            import asyncio

            from echo_backend.tools.desktop import window_control

            try:
                return await asyncio.to_thread(window_control, "focus", title)
            except ValueError:
                return "That window is no longer open."

        return focus
