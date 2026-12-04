import asyncio
import base64
import hashlib
import json
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest

from echo_backend import calendar_accounts as accounts
from echo_backend import calendar_oauth as oauth


@pytest.mark.parametrize("provider", ["outlook", "google"])
async def test_contacts_pages(provider):
    next_url = oauth.GRAPH + "/contacts?$skip=100"

    def api(request):
        assert request.method == "GET"
        if provider == "google":
            assert request.url.params["pageToken"] == "page2"
            return httpx.Response(
                200,
                json={
                    "connections": [
                        {
                            "names": [{"displayName": "Ada"}],
                            "emailAddresses": [{"value": "ada@example.org"}],
                        }
                    ]
                },
            )
        assert str(request.url) == next_url
        return httpx.Response(
            200,
            json={
                "value": [
                    {"displayName": "Ada", "emailAddresses": [{"address": "ada@example.org"}]}
                ]
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(api)) as client:
        page = json.loads(
            await oauth.calendar_api(
                client,
                provider,
                {"action": "contacts", "cursor": next_url if provider == "outlook" else "page2"},
            )
        )
    assert page == {"contacts": [{"name": "Ada", "email": "ada@example.org"}], "cursor": ""}


async def test_final_approved_guests_follow_hud_edits():
    from echo_backend.agent.graph import ConfirmationGate
    from echo_backend.main import Runtime
    from echo_backend.protocol import ControlCommand

    runtime = Runtime.__new__(Runtime)
    runtime.clients = set()
    runtime.gate = ConfirmationGate(lambda _: None)
    guests = ["old@example.org"]
    organizer = accounts.Account("google", "one", "Calendar", "oauth")
    task = asyncio.create_task(
        runtime.gate.ask("calendar_create", {}, organizer=organizer, guests=guests)
    )
    await asyncio.sleep(0)
    action_id = runtime.gate.pending.action_id

    async def control(action, **payload):
        await runtime.control(
            ControlCommand(action=action, payload={"action_id": action_id, **payload})
        )

    await control("meeting_guests", attendees=["wrong@example.org"], action_id="expired")
    assert runtime.gate.pending.attendees == guests
    await control("meeting_guests", attendees=["new@example.org"])
    await control("confirm_action", approved=True, attendees=["not an address"])
    assert not task.done() and runtime.gate.pending.attendees == ["new@example.org"]
    await control(
        "confirm_action", approved=True, attendees=["final@example.org", "FINAL@example.org"]
    )
    assert await task and guests == ["final@example.org"]


@pytest.mark.parametrize("provider", ["google", "outlook"])
async def test_desktop_code_matches_browser_session(monkeypatch, provider):
    verifier = "x" * 48
    opened = asyncio.get_running_loop().create_future()
    loop = asyncio.get_running_loop()

    def browser(url):
        loop.call_soon_threadsafe(opened.set_result, url)
        return True

    monkeypatch.setattr(oauth.webbrowser, "open", browser)
    task = asyncio.create_task(oauth.browser_code(provider, "test-client", verifier))
    try:
        params = parse_qs(urlsplit(await asyncio.wait_for(opened, 3)).query)
        redirect = params["redirect_uri"][0]
        assert params["code_challenge_method"] == ["S256"]
        expected = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode()
        assert params["code_challenge"] == [expected.rstrip("=")]
        async with httpx.AsyncClient(trust_env=False) as client:
            wrong = await client.get(redirect, params={"state": "other", "code": "test"})
            assert wrong.status_code == 400 and not task.done()
            good = await client.get(redirect, params={"state": params["state"][0], "code": "test"})
            assert good.is_success
        assert await task == ("test", redirect)
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


@pytest.mark.parametrize("provider", ["google", "outlook"])
async def test_calendar_create_includes_receipt_and_instant(provider):
    payload = dict(
        action="create",
        id="a" * 32,
        start="2026-12-01T12:00:00-05:00",
        end="2026-12-01T13:00:00-05:00",
        title="Review",
    )

    def api(request):
        assert request.method == "POST"
        body = json.loads(request.content)
        if provider == "google":
            assert body == {
                "id": payload["id"],
                "summary": "Review",
                "start": {"dateTime": payload["start"]},
                "end": {"dateTime": payload["end"]},
            }
        else:
            assert body["transactionId"] == payload["id"] and body["subject"] == "Review"
            assert body["start"] == {"timeZone": "UTC", "dateTime": "2026-12-01T17:00:00"}
        return httpx.Response(201, json={"id": "receipt"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(api)) as client:
        assert await oauth.calendar_api(client, provider, payload) == "receipt"


async def test_graph_paged_meeting_lookup():
    calls = []

    def api(request):
        calls.append(request.url)
        if len(calls) == 1:
            return httpx.Response(
                200, json={"value": [], "@odata.nextLink": oauth.GRAPH + "/calendarView?$skip=50"}
            )
        assert request.url.params["$skip"] == "50"
        return httpx.Response(
            200,
            json={
                "value": [
                    {
                        "start": {"dateTime": "2099-01-01T17:00:00"},
                        "isAllDay": False,
                        "subject": "Review",
                        "onlineMeeting": {"joinUrl": "https://teams.microsoft.com/test"},
                    }
                ]
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(api)) as client:
        event = json.loads(await oauth.calendar_api(client, "outlook", {"action": "next_meeting"}))
    assert event["start"].endswith("+00:00") and event["title"] == "Review"
    assert event["location"].startswith("https://teams.microsoft.com/")
    assert len(calls) == 2


@pytest.mark.parametrize("meeting", ["teams", "google_meet"])
async def test_schedule_meeting_single_organizer_and_invitation(monkeypatch, tmp_path, meeting):
    from echo_backend.tools import calendar_tools as tools

    linked = tuple(accounts.Account(p, p, p, "oauth") for p in ("google", "outlook"))
    monkeypatch.setattr(accounts, "accounts", lambda: linked)
    monkeypatch.setattr(tools, "DATA_DIR", tmp_path)
    posted = []
    join = "https://example.org/join"

    def api(request):
        if request.method == "GET":
            assert meeting == "teams" and request.url.path.endswith("/me/calendar")
            return httpx.Response(200, json={"allowedOnlineMeetingProviders": ["teamsForBusiness"]})
        body = json.loads(request.content)
        posted.append(body)
        if meeting == "teams":
            assert request.url.host == "graph.microsoft.com"
            assert body["onlineMeetingProvider"] == "teamsForBusiness" and body["isOnlineMeeting"]
            assert body["attendees"] == [
                {"emailAddress": {"address": "sam@example.org"}, "type": "required"}
            ]
            result = {"onlineMeeting": {"joinUrl": join}}
        else:
            assert request.url.host == "www.googleapis.com"
            assert request.url.params["sendUpdates"] == "all"
            assert request.url.params["conferenceDataVersion"] == "1"
            assert body["conferenceData"]["createRequest"] == {
                "conferenceSolutionKey": {"type": "hangoutsMeet"},
                "requestId": body["id"],
            }
            assert body["attendees"] == [{"email": "sam@example.org"}]
            result = {"hangoutLink": join}
        return httpx.Response(201, json={"id": "saved", **result})

    async def remote(account, payload):
        async with httpx.AsyncClient(transport=httpx.MockTransport(api)) as client:
            return await oauth.calendar_api(client, account.provider, payload)

    monkeypatch.setattr(accounts, "request", remote)
    args = dict(
        title="Review",
        start="2027-01-04T13:00:00Z",
        end="2027-01-04T14:00:00Z",
        meeting=meeting,
        attendees=["sam@example.org", "sam@example.org"],
    )
    preview = tools.preview(**args, accounts=linked)
    assert "sam@example.org" in preview
    with pytest.raises(tools.CalendarWriteError):
        await tools.calendar_create(**args)
    token = tools.approved_accounts.set(linked)
    try:
        assert join in await tools.calendar_create(**args)
        assert "Already saved" in await tools.calendar_create(**args)
    finally:
        tools.approved_accounts.reset(token)
    assert len(posted) == 1


async def test_unsupported_teams_calendar_does_not_create_event():
    def api(request):
        assert request.method == "GET"
        return httpx.Response(200, json={"allowedOnlineMeetingProviders": []})

    async with httpx.AsyncClient(transport=httpx.MockTransport(api)) as client:
        with pytest.raises(oauth.MeetingRejected, match="does not support Teams"):
            await oauth.calendar_api(
                client,
                "outlook",
                dict(
                    action="create",
                    meeting="teams",
                    title="Review",
                    id="a" * 32,
                    start="2027-01-04T13:00:00Z",
                    end="2027-01-04T14:00:00Z",
                ),
            )


def test_refresh_rotation_and_disconnect(monkeypatch, tmp_path):
    store = {}
    monkeypatch.setattr(accounts, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(accounts.keyring, "get_password", lambda s, k: store.get(k))
    monkeypatch.setattr(accounts.keyring, "set_password", lambda s, k, v: store.update({k: v}))
    monkeypatch.setattr(accounts.keyring, "delete_password", lambda s, k: store.pop(k))
    monkeypatch.setattr(oauth, "registration", lambda provider: {"client_id": "example"})
    first, second = "A" * 3200, "B" * 3400

    async def refresh(client, provider, form):
        assert form == {"grant_type": "refresh_token", "refresh_token": first}
        return {"access_token": "temporary", "refresh_token": second}

    monkeypatch.setattr(oauth, "exchange", refresh)
    accounts.store_connection(
        "outlook", "Outlook work", {"client_id": "example", "type": "oauth", "refresh_token": first}
    )
    (account,) = accounts.accounts()
    assert accounts.access_token(account) == "temporary"
    assert all(len(v) <= 800 for v in store.values())
    assert not any("AAAA" in v or "temporary" in v for v in store.values())
    assert "BBBB" not in accounts.marker("outlook").read_text()
    accounts.disconnect("outlook")
    assert not store and not accounts.accounts()


@pytest.mark.parametrize("provider", ["google", "outlook"])
async def test_grant_and_account_verification(monkeypatch, provider):
    grants = []

    def api(request):
        if request.url == httpx.URL(oauth.TOKEN[provider]):
            grants.append(parse_qs(request.content.decode()))
            return httpx.Response(200, json={"access_token": "access", "refresh_token": "refresh"})
        assert request.headers["Authorization"] == "Bearer access"
        if request.url.host == "graph.microsoft.com":
            data = {
                "id": "calendar-id",
                "owner": {"address": "user@example.org"},
                "name": "Calendar",
            }
        elif request.url.path.endswith("/userinfo"):
            data = {"id": "subject-id", "email": "user@example.org"}
        else:
            assert str(request.url).startswith(oauth.GOOGLE_EVENTS)
            data = {"summary": "Calendar"}
        return httpx.Response(200, json=data)

    from functools import partial

    monkeypatch.setattr(
        httpx, "AsyncClient", partial(httpx.AsyncClient, transport=httpx.MockTransport(api))
    )
    monkeypatch.setattr(oauth, "registration", lambda p: {"client_id": "registered"})

    async def authorize(p, app, verifier):
        assert p == provider and app == "registered" and len(verifier) >= 43
        return "code", "http://localhost:1234/callback"

    monkeypatch.setattr(oauth, "browser_code", authorize)
    label, stored = await oauth.authorize(provider)
    assert label.endswith("user@example.org") and stored["refresh_token"] == "refresh"
    assert "access_token" not in stored and stored["destination"]
    assert grants[0]["grant_type"] == ["authorization_code"] and grants[0]["code"] == ["code"]
    assert len(grants[0]["code_verifier"][0]) >= 43
