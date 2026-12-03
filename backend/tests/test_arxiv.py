from functools import partial

import httpx
import pytest

from echo_backend.tools import arxiv


async def test_details_reads_one_exact_version(monkeypatch: pytest.MonkeyPatch) -> None:
    urls = []

    def request(req: httpx.Request) -> httpx.Response:
        urls.append(str(req.url))
        return httpx.Response(
            200,
            text="""
        <meta name="citation_title" content="Speech &amp; sound">
        <meta name="citation_author" content="Jane Example">
        <meta name="citation_date" content="2026/12/01">
        <meta property="og:description" content="First. Second. Third sentence.">""",
        )

    monkeypatch.setattr(
        httpx, "AsyncClient", partial(httpx.AsyncClient, transport=httpx.MockTransport(request))
    )
    url = "https://arxiv.org/abs/2612.01891v1"
    result = await arxiv.arxiv_paper_details(url)
    assert all(
        s in result
        for s in [
            url,
            "Speech & sound",
            "Jane Example",
            "2026/12/01",
            "First. Second. Third sentence.",
        ]
    )
    assert "needs the arXiv ID" in await arxiv.arxiv_paper_details("https://example.com/2612.01891")
    assert urls == [url]


@pytest.fixture(autouse=True)
def reset_limits(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(arxiv, "_next_request", 0)
    monkeypatch.setattr(arxiv, "_cooldown_until", 0)


@pytest.mark.parametrize("failure", ["rate", "timeout", "invalid"])
async def test_backup_returns_only_arxiv_papers(
    monkeypatch: pytest.MonkeyPatch, failure: str
) -> None:
    hosts = []

    def request(req: httpx.Request) -> httpx.Response:
        hosts.append(req.url.host)
        if req.url.host == "export.arxiv.org":
            assert req.url.params["search_query"] == "all:speech recognition"
            assert req.url.params["sortBy"] == "submittedDate"
            if failure == "timeout":
                raise httpx.ReadTimeout("no response", request=req)
            if failure == "invalid":
                return httpx.Response(200, text="<html/>")
            return httpx.Response(429, headers={"Retry-After": "120"})
        assert req.url.params["query"] == 'prefix:10.48550 AND titles.title:("speech recognition")'
        assert req.url.params["sort"] == "-published"
        data = [
            {"id": "10.1234/other"},
            {
                "id": "10.48550/arXiv.2201.03881",
                "attributes": {
                    "titles": [{"title": "A speech recognition paper"}],
                    "descriptions": [
                        {"descriptionType": "Abstract", "description": "One. Two. Three."}
                    ],
                },
            },
        ]
        return httpx.Response(200, json={"data": data})

    monkeypatch.setattr(
        httpx, "AsyncClient", partial(httpx.AsyncClient, transport=httpx.MockTransport(request))
    )
    query = "speech recognition research papers recently published"
    result = await arxiv.arxiv_search(query)
    assert "A speech recognition paper\nhttps://arxiv.org/abs/2201.03881\nOne. Two." in result
    assert "Three." not in result
    assert hosts == ["export.arxiv.org", "api.datacite.org"]
    if failure == "rate":
        assert await arxiv.arxiv_search(query) == result
        assert hosts[-2:] == ["api.datacite.org"] * 2


@pytest.mark.parametrize(
    "entries",
    [
        "",
        """<entry><id>http://arxiv.org/abs/2201.03881</id>
<title>Speech</title><summary>Abstract.</summary></entry>""",
    ],
)
async def test_healthy_feed_uses_only_arxiv(monkeypatch: pytest.MonkeyPatch, entries: str) -> None:
    def request(req: httpx.Request) -> httpx.Response:
        assert req.url.host == "export.arxiv.org"
        return httpx.Response(200, text=f'<feed xmlns="{arxiv.ATOM[1:-1]}">{entries}</feed>')

    monkeypatch.setattr(
        httpx, "AsyncClient", partial(httpx.AsyncClient, transport=httpx.MockTransport(request))
    )
    result = await arxiv.arxiv_search("speech recognition")
    assert result == (
        "Speech\nhttp://arxiv.org/abs/2201.03881\nAbstract."
        if entries
        else "No matching arXiv papers were found."
    )
