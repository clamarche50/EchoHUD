"""Native calendar authorization and delegated Google Calendar / Microsoft Graph requests."""

import asyncio
import base64
import hashlib
import json
import os
import secrets
import webbrowser
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlencode, urlsplit

import httpx

from echo_backend.config import CONFIG_DIR

GOOGLE_EVENTS = "https://www.googleapis.com/calendar/v3/calendars/primary/events"
GRAPH = "https://graph.microsoft.com/v1.0/me"
MS_AUTH = "https://login.microsoftonline.com/common/oauth2/v2.0"
AUTH = {"google": "https://accounts.google.com/o/oauth2/v2/auth", "outlook": MS_AUTH + "/authorize"}
TOKEN = {"google": "https://oauth2.googleapis.com/token", "outlook": MS_AUTH + "/token"}
SCOPES = {
    "google": "https://www.googleapis.com/auth/calendar.events.owned email",
    "outlook": "offline_access https://graph.microsoft.com/Calendars.ReadWrite",
}


def registration(provider: str) -> dict[str, str]:
    if provider not in AUTH:
        raise ValueError("Unknown calendar provider.")
    settings: dict[str, str] = {}
    for path in (
        Path(__file__).with_name("calendar_clients.json"),
        CONFIG_DIR / "calendar_clients.json",
    ):
        if path.exists():
            settings.update(json.loads(path.read_text(encoding="utf-8-sig")).get(provider, {}))
    for key in ("client_id", "client_secret") if provider == "google" else ("client_id",):
        if value := os.environ.get(f"ECHOHUD_{provider.upper()}_{key.upper()}"):
            settings[key] = value
    if not settings.get("client_id"):
        raise ValueError(
            f"The {provider} desktop client ID is missing. See Calendar setup in the README."
        )
    return {
        k: settings[k]
        for k in ("client_id", "client_secret")
        if settings.get(k) and (k == "client_id" or provider == "google")
    }


async def browser_code(provider: str, client_id: str, verifier: str) -> tuple[str, str]:
    state = secrets.token_urlsafe(32)
    code: asyncio.Future[str] = asyncio.get_running_loop().create_future()

    async def callback(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            request = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 5)
            method, target, _ = request.partition(b"\r\n")[0].decode("ascii").split()
            url = urlsplit(target)
            fields = parse_qs(url.query)
            valid = (
                method == "GET"
                and url.path == "/callback"
                and not code.done()
                and secrets.compare_digest(fields.get("state", [""])[0], state)
            )
            result = fields.get("code", [""])[0]
            if valid:
                if result and "error" not in fields:
                    code.set_result(result)
                else:
                    code.set_exception(ValueError("Calendar sign-in was cancelled or denied."))
            message = (
                "Return to EchoHUD to see the connection result."
                if valid
                else "Unrecognized calendar sign-in request."
            )
            status = "200 OK" if valid else "400 Bad Request"
            writer.write(
                (
                    f"HTTP/1.1 {status}\r\nContent-Type: text/plain\r\nCache-Control: no-store\r\n"
                    f"Connection: close\r\n\r\n{message}"
                ).encode()
            )
            await writer.drain()
        except (
            ValueError,
            OSError,
            asyncio.IncompleteReadError,
            asyncio.LimitOverrunError,
            TimeoutError,
        ):
            pass
        finally:
            writer.close()

    server = await asyncio.start_server(callback, "127.0.0.1", 0, limit=8192)
    async with server:
        port = server.sockets[0].getsockname()[1]
        host = "localhost" if provider == "outlook" else "127.0.0.1"
        redirect = f"http://{host}:{port}/callback"
        challenge = (
            base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
            .decode()
            .rstrip("=")
        )
        params = dict(
            client_id=client_id,
            redirect_uri=redirect,
            response_type="code",
            scope=SCOPES[provider],
            state=state,
            code_challenge=challenge,
            code_challenge_method="S256",
        )
        if provider == "google":
            params.update(access_type="offline", prompt="consent select_account")
        else:
            params.update(prompt="select_account")
        if not await asyncio.to_thread(webbrowser.open, AUTH[provider] + "?" + urlencode(params)):
            raise ValueError("Could not open the system browser.")
        try:
            return await asyncio.wait_for(code, 180), redirect
        except TimeoutError as exc:
            raise ValueError("Calendar sign-in timed out. Try Connect again.") from exc


async def exchange(
    client: httpx.AsyncClient, provider: str, form: dict[str, str]
) -> dict[str, Any]:
    response = await client.post(TOKEN[provider], data={**registration(provider), **form})
    if response.is_error:
        raise ValueError(f"{provider} could not authorize the calendar. Reconnect in Settings.")
    data: dict[str, Any] = response.json()
    if not data.get("access_token"):
        raise ValueError("Provider returned no access token.")
    return data


async def authorize(provider: str) -> tuple[str, dict[str, str]]:
    app = registration(provider)
    verifier = secrets.token_urlsafe(64)
    code, redirect = await browser_code(provider, app["client_id"], verifier)
    async with httpx.AsyncClient(timeout=30) as client:
        tokens = await exchange(
            client,
            provider,
            dict(
                grant_type="authorization_code",
                code=code,
                code_verifier=verifier,
                redirect_uri=redirect,
            ),
        )
        if not tokens.get("refresh_token"):
            raise ValueError("Offline calendar access was not granted. Connect again.")
        client.headers["Authorization"] = "Bearer " + tokens["access_token"]
        if provider == "google":
            response = await client.get("https://www.googleapis.com/oauth2/v2/userinfo")
            response.raise_for_status()
            owner = response.json()
            remote_id = owner["id"]
            label = "Google Calendar: " + owner["email"]
            # Verify the calendar grant as well as the identity grant.
            check = await client.get(GOOGLE_EVENTS, params={"maxResults": 1, "fields": "summary"})
            check.raise_for_status()
        else:
            response = await client.get(GRAPH + "/calendar", params={"$select": "id,name,owner"})
            response.raise_for_status()
            data = response.json()
            remote_id = data["id"]
            label = "Outlook: " + (data.get("owner", {}).get("address") or data["name"])
    return label, {
        "type": "oauth",
        "destination": hashlib.sha256(f"{provider}/{remote_id}".encode()).hexdigest(),
        "client_id": app["client_id"],
        "refresh_token": tokens["refresh_token"],
    }


async def events(
    client: httpx.AsyncClient, provider: str, now: datetime
) -> AsyncIterator[dict[str, str]]:
    until = (now + timedelta(days=366)).isoformat()
    if provider == "google":
        url = GOOGLE_EVENTS
        params = {
            "singleEvents": "true",
            "orderBy": "startTime",
            "timeMin": now.isoformat(),
            "timeMax": until,
            "maxResults": "50",
        }
    else:
        url = GRAPH + "/calendarView"
        params = {
            "startDateTime": now.isoformat(),
            "endDateTime": until,
            "$orderby": "start/dateTime",
            "$top": "50",
            "$select": "subject,start,isAllDay,isCancelled,onlineMeeting,location,bodyPreview",
        }
    while True:
        response = await client.get(url, params=params) if params else await client.get(url)
        response.raise_for_status()
        page = response.json()
        for item in page["items" if provider == "google" else "value"]:
            if provider == "google":
                if item.get("status") == "cancelled":
                    continue
                start = item["start"]
                yield dict(
                    title=item.get("summary") or "Meeting",
                    start=start.get("dateTime") or start["date"],
                    location=item.get("hangoutLink") or item.get("location", ""),
                    description=item.get("description", ""),
                )
            elif not item.get("isCancelled"):
                # Graph returns UTC unless a different time zone is explicitly requested.
                stamp = datetime.fromisoformat(item["start"]["dateTime"]).replace(tzinfo=UTC)
                yield dict(
                    title=item.get("subject") or "Meeting",
                    start=stamp.date().isoformat() if item["isAllDay"] else stamp.isoformat(),
                    location=(item.get("onlineMeeting") or {}).get("joinUrl")
                    or (item.get("location") or {}).get("displayName", ""),
                    description=item.get("bodyPreview") or "",
                )
        if provider == "google" and page.get("nextPageToken"):
            params["pageToken"] = page["nextPageToken"]
        elif provider == "outlook" and page.get("@odata.nextLink"):
            url = page["@odata.nextLink"]
            if httpx.URL(url).scheme != "https" or httpx.URL(url).host != "graph.microsoft.com":
                raise ValueError("Invalid Microsoft calendar continuation.")
            params = {}
        else:
            return


async def calendar_api(client: httpx.AsyncClient, provider: str, payload: dict[str, str]) -> str:
    action = payload["action"]
    if action == "create":
        if provider == "google":
            url = GOOGLE_EVENTS
            body = {
                "id": payload["id"],
                "summary": payload["title"],
                **{k: {"dateTime": payload[k]} for k in ("start", "end")},
            }
        else:
            url = GRAPH + "/events"
            body = {
                "transactionId": payload["id"],
                "subject": payload["title"],
                **{
                    k: {
                        "timeZone": "UTC",
                        "dateTime": datetime.fromisoformat(payload[k])
                        .astimezone(UTC)
                        .replace(tzinfo=None)
                        .isoformat(),
                    }
                    for k in ("start", "end")
                },
            }
        response = await client.post(url, json=body)
        response.raise_for_status()
        return str(response.json()["id"])
    if action not in ("list", "next_meeting"):
        raise ValueError("Unknown calendar action")
    now = datetime.now(UTC)
    rows = []
    async for event in events(client, provider, now):
        start = event["start"]
        if action == "next_meeting":
            if "T" in start and datetime.fromisoformat(start) >= now:
                return json.dumps(event)
        else:
            rows.append(start + " " + event["title"])
            if len(rows) == 30:
                break
    return "null" if action == "next_meeting" else "\n".join(rows)
