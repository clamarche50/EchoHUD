"""Connect calendar destinations from the HUD or terminal."""

import argparse
import asyncio
import getpass
import hashlib
import hmac
import json
import re
import sys
import time
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import NamedTemporaryFile
from uuid import uuid4

import httpx
import keyring
from filelock import FileLock

from echo_backend import calendar_oauth
from echo_backend.config import CONFIG_DIR
from echo_backend.foreground import check_effect

PROVIDERS = ("google", "outlook")
SERVICE = "EchoHUD calendar connections"


@dataclass(frozen=True)
class Account:
    provider: str
    key: str
    label: str
    kind: str = "legacy"
    destination: str = ""


def marker(provider: str) -> Path:
    if provider not in PROVIDERS:
        raise ValueError("Unknown calendar provider")
    return CONFIG_DIR / f"calendar-{provider}.json"


def accounts() -> tuple[Account, ...]:
    linked = []
    for provider in PROVIDERS:
        try:
            data = json.loads(marker(provider).read_text(encoding="utf-8"))
        except FileNotFoundError:
            continue
        linked.append(
            Account(
                provider,
                data["key"],
                data["label"],
                data.get("kind", "legacy"),
                data.get("destination", ""),
            )
        )
    return tuple(linked)


async def google(settings: dict[str, str], payload: dict[str, str]) -> str:
    body = json.dumps({**payload, "timestamp": int(time.time())}, separators=(",", ":"))
    mac = hmac.new(settings["secret"].encode(), body.encode(), hashlib.sha256).hexdigest()
    async with httpx.AsyncClient(timeout=30) as client:
        response = await client.post(settings["url"], json={"body": body, "mac": mac})
        # Apps Script serves ContentService results from a one-time Google URL.
        if response.status_code in (302, 303):
            location = response.headers["location"]
            url = httpx.URL(location)
            if url.scheme != "https" or url.host != "script.googleusercontent.com":
                raise ValueError("Check the web app deployment access settings")
            response = await client.get(location)
        response.raise_for_status()
    result = response.json()
    if result.get("ok") is not True or not isinstance(result.get("result"), str):
        raise ValueError("Google Calendar did not confirm the request")
    return str(result["result"])


def outlook(settings: dict[str, str], payload: dict[str, str]) -> dict[str, str]:
    if sys.platform != "win32":
        raise ValueError("The classic Outlook connector requires Windows")
    import pythoncom
    import win32com.client

    pythoncom.CoInitialize()
    try:
        session = win32com.client.Dispatch("Outlook.Application").GetNamespace("MAPI")
        if payload["action"] == "connect":
            folder = session.PickFolder()
            if folder is None or folder.DefaultItemType != 1:
                raise ValueError("Select a writable calendar folder in classic Outlook")
            return {"entry": folder.EntryID, "store": folder.StoreID, "label": folder.FolderPath}
        folder = session.GetFolderFromID(settings["entry"], settings["store"])
        if payload["action"] == "next_meeting":
            now = datetime.now().astimezone()
            items = folder.Items
            items.Sort("[Start]")
            items.IncludeRecurrences = True
            horizon = now + timedelta(days=366)
            candidates = items.Restrict(
                f"[Start] >= '{now:%m/%d/%Y %I:%M %p}' AND [Start] < '{horizon:%m/%d/%Y %I:%M %p}'"
            )
            item = candidates.GetFirst()
            while item is not None:
                if not item.AllDayEvent and item.Start.timestamp() >= now.timestamp():
                    return {
                        "result": json.dumps(
                            {
                                "title": item.Subject,
                                "start": item.Start.isoformat(),
                                "location": item.Location or "",
                                "description": item.Body or "",
                            }
                        )
                    }
                item = candidates.GetNext()
            return {"result": "null"}
        if payload["action"] == "list":
            items = folder.Items
            items.Sort("[Start]", True)
            rows = []
            for i in range(1, min(items.Count, 30) + 1):
                item = items(i)
                start = item.Start.date() if item.AllDayEvent else item.Start
                rows.append(f"{start.isoformat()} {item.Subject}")
            return {"result": "\n".join(rows)}
        if payload["action"] != "create":
            raise ValueError("Unknown calendar action")
        event = folder.Items.Add(1)
        event.Subject = payload["title"]
        event.Start = datetime.fromisoformat(payload["start"]).astimezone()
        event.End = datetime.fromisoformat(payload["end"]).astimezone()
        event.Save()
        if not event.EntryID:
            raise RuntimeError("Outlook did not return a saved item ID")
        return {"result": str(event.EntryID)}
    finally:
        pythoncom.CoUninitialize()


def discard_chunks(account_key: str, record: dict[str, str]) -> None:
    for n in range(int(record.get("chunks", "0"))):
        keyring.delete_password(SERVICE, f"{account_key}:{record['generation']}:{n}")


def save_settings(account_key: str, settings: dict[str, str]) -> None:
    # Windows Credential Manager limits the size of each credential.
    record = dict(settings)
    previous = json.loads(keyring.get_password(SERVICE, account_key) or "{}")
    token = record.pop("refresh_token", "")
    pieces = [token[i : i + 800] for i in range(0, len(token), 800)]
    record.update(generation=uuid4().hex, chunks="0")
    try:
        for index, piece in enumerate(pieces):
            keyring.set_password(SERVICE, f"{account_key}:{record['generation']}:{index}", piece)
            record["chunks"] = str(index + 1)
        keyring.set_password(SERVICE, account_key, json.dumps(record))
    except Exception:
        discard_chunks(account_key, record)
        raise
    discard_chunks(account_key, previous)


def remove_settings(account_key: str) -> None:
    record = json.loads(keyring.get_password(SERVICE, account_key) or "{}")
    discard_chunks(account_key, record)
    keyring.delete_password(SERVICE, account_key)


def access_token(account: Account) -> str:
    with FileLock(str(marker(account.provider)) + ".lock", timeout=45):
        if account not in accounts():
            raise ValueError("Calendar connection changed")
        record = json.loads(keyring.get_password(SERVICE, account.key) or "{}")
        if record.get("client_id") != calendar_oauth.registration(account.provider)["client_id"]:
            raise ValueError("Calendar registration changed. Reconnect in Settings.")
        pieces = []
        for index in range(int(record["chunks"])):
            piece = keyring.get_password(SERVICE, f"{account.key}:{record['generation']}:{index}")
            if not piece:
                raise ValueError("Reconnect the calendar.")
            pieces.append(piece)
        refresh = "".join(pieces)

        async def renew() -> dict[str, str]:
            async with httpx.AsyncClient(timeout=30) as client:
                return await calendar_oauth.exchange(
                    client,
                    account.provider,
                    {"grant_type": "refresh_token", "refresh_token": refresh},
                )

        tokens = asyncio.run(renew())
        if tokens.get("refresh_token") and tokens["refresh_token"] != refresh:
            save_settings(account.key, {**record, "refresh_token": tokens["refresh_token"]})
        return tokens["access_token"]


async def request(account: Account, payload: dict[str, str]) -> str:
    if account not in accounts():
        raise ValueError("Calendar connection changed")
    raw = await asyncio.to_thread(keyring.get_password, SERVICE, account.key)
    if not raw:
        raise ValueError("Reconnect the calendar")
    settings = json.loads(raw)
    if payload.get("meeting") and settings.get("type") != "oauth":
        raise calendar_oauth.MeetingRejected("Reconnect this calendar using browser sign-in.")
    if settings.get("type") == "oauth":
        token = await asyncio.to_thread(access_token, account)
        async with httpx.AsyncClient(
            timeout=30, headers={"Authorization": "Bearer " + token}
        ) as client:
            return await calendar_oauth.calendar_api(client, account.provider, payload)
    check_effect()
    if account.provider == "google":
        return await google(settings, payload)
    return (await asyncio.to_thread(outlook, settings, payload))["result"]


def connect(provider: str, *, legacy: bool = False) -> None:
    if not legacy:
        label, settings = asyncio.run(calendar_oauth.authorize(provider))
    elif provider == "google":
        url = input("Google Apps Script deployment URL: ").strip()
        if not re.fullmatch(r"https://script\.google\.com/macros/s/[\w-]+/exec", url):
            raise ValueError("Expected an Apps Script /exec deployment URL")
        settings = {"url": url, "secret": getpass.getpass("Pairing key: ").strip()}
        label = "Google Calendar: " + asyncio.run(google(settings, {"action": "connect"}))
    else:
        settings = outlook({}, {"action": "connect"})
        label = "Outlook: " + settings["label"]
    store_connection(provider, label, settings)


def store_connection(provider: str, label: str, settings: dict[str, str]) -> None:
    path = marker(provider)
    path.parent.mkdir(parents=True, exist_ok=True)
    with FileLock(str(path) + ".lock"):
        old = next((a for a in accounts() if a.provider == provider), None)
        destination = settings.get("destination", "")
        if old and old.kind == "legacy" and old.provider == "google" and old.label == label:
            destination = old.destination or old.key
        elif old and old.kind == "oauth" and destination:
            previous = json.loads(keyring.get_password(SERVICE, old.key) or "{}")
            if previous.get("destination") == destination:
                destination = old.destination or destination
        account = Account(provider, uuid4().hex, label, settings.get("type", "legacy"), destination)
        save_settings(account.key, settings)
        try:
            with NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
                tmp.write(json.dumps(asdict(account)).encode())
            Path(tmp.name).replace(path)
        except OSError:
            remove_settings(account.key)
            raise
        if old:
            remove_settings(old.key)


def disconnect(provider: str) -> None:
    path = marker(provider)
    path.parent.mkdir(parents=True, exist_ok=True)
    with FileLock(str(path) + ".lock"):
        if path.exists():
            key = json.loads(path.read_text())["key"]
            remove_settings(key)
            path.unlink()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    reconcile = commands.add_parser("reconcile", help="Record a manually verified calendar outcome")
    reconcile.add_argument("reference")
    reconcile.add_argument("outcome", choices=["present", "absent"])
    commands.add_parser("status")
    for command in ("connect", "disconnect"):
        commands.add_parser(command).add_argument("provider", choices=PROVIDERS)
    legacy = commands.add_parser("connect-legacy", help="Use Apps Script or classic Outlook")
    legacy.add_argument("provider", choices=PROVIDERS)
    args = parser.parse_args()
    if args.action == "reconcile":
        from echo_backend.tools.calendar_tools import reconcile_write

        reconcile_write(args.reference, args.outcome == "present")
        print("Calendar outcome recorded.")
        return
    if args.action in ("connect", "connect-legacy"):
        connect(args.provider, legacy=args.action == "connect-legacy")
    elif args.action == "disconnect":
        disconnect(args.provider)
    print("Connected calendars:", ", ".join(a.label for a in accounts()) or "none")


if __name__ == "__main__":
    main()
