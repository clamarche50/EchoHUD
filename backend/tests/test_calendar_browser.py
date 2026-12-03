import asyncio
import base64
import hashlib
import json
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest

from echo_backend import calendar_accounts as accounts
from echo_backend import calendar_oauth as oauth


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
