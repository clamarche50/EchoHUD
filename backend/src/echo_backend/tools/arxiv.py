"""Search arXiv, with its DataCite DOI records as a backup."""

import asyncio
import re
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from time import monotonic
from xml.etree.ElementTree import ParseError

import httpx
from defusedxml import ElementTree
from defusedxml.common import DefusedXmlException

_lock = asyncio.Lock()
_next_request = 0.0
_cooldown_until = 0.0
ATOM = "{http://www.w3.org/2005/Atom}"


class SearchUnavailable(Exception):
    """A search failed before any reliable results were available."""


class _CitationMetadata(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.fields: dict[str, list[str]] = {}

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "meta":
            attributes = dict(attrs)
            key = attributes.get("name") or attributes.get("property")
            value = attributes.get("content")
            if key and value:
                self.fields.setdefault(key, []).append(" ".join(value.split()))


async def arxiv_paper_details(paper_id: str) -> str:
    """Fetch the title, authors, submission date and abstract for one paper.

    Use the arXiv ID or abstract URL from the previous search result for the named paper.
    """
    match = re.fullmatch(
        r"(?:arxiv:\s*|https?://arxiv\.org/abs/)?"
        r"((?:\d{4}\.\d{4,5}|[a-z]+(?:[.-][a-z]+)*/\d{7})(?:v[1-9]\d*)?)",
        paper_id.strip(),
        re.I,
    )
    if not match:
        return "A paper lookup needs the arXiv ID or the arxiv.org abstract link from the search."
    identifier = match.group(1)
    url = "https://arxiv.org/abs/" + identifier
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(12, connect=5)) as client:
            response = await client.get(url)
            if response.status_code == 404:
                raise SearchUnavailable(f"arXiv has no abstract page for {identifier}.")
            response.raise_for_status()
        metadata = _CitationMetadata()
        metadata.feed(response.text)
        fields = metadata.fields
        if not fields.get("citation_title") or not fields.get("og:description"):
            raise ValueError("Missing paper title or abstract")
        return "\n".join(
            (
                fields["citation_title"][0],
                url,
                "Authors: " + ", ".join(fields.get("citation_author", ["unlisted"])),
                "Submitted: " + fields.get("citation_date", ["unlisted"])[0],
                "Abstract: " + fields["og:description"][0],
            )
        )
    except (httpx.HTTPError, ValueError) as exc:
        raise SearchUnavailable(f"The arXiv abstract page for {identifier} {reason(exc)}.") from exc


def retry_seconds(header: str) -> float:
    if header.isascii() and header.isdecimal():
        return float(header)
    try:
        return (parsedate_to_datetime(header) - datetime.now(UTC)).total_seconds()
    except (TypeError, ValueError, OverflowError):
        return 60


def reason(exc: Exception) -> str:
    if isinstance(exc, httpx.TimeoutException):
        return "timed out"
    if isinstance(exc, httpx.HTTPStatusError):
        code = exc.response.status_code
        return "is limiting requests" if code == 429 else f"returned HTTP {code}"
    if isinstance(exc, httpx.RequestError):
        return "could not be reached"
    return "returned unreadable search results"


def paper(title: str, url: str, abstract: str) -> str:
    summary = " ".join(re.split(r"(?<=[.!?])\s+", " ".join(abstract.split()))[:2])
    return f"{' '.join(title.split())}\n{url}\n{summary}".strip()


async def atom_search(client: httpx.AsyncClient, topic: str, recent: bool) -> str:
    global _next_request, _cooldown_until
    async with _lock:
        if monotonic() < _cooldown_until:
            raise SearchUnavailable("is in a retry waiting period")
        await asyncio.sleep(max(0, _next_request - monotonic()))
        _next_request = monotonic() + 3
        params = {"search_query": "all:" + topic, "max_results": "3"}
        if recent:
            params.update(sortBy="submittedDate", sortOrder="descending")
        response = await client.get("https://export.arxiv.org/api/query", params=params)
        if response.status_code in {429, 503}:
            delay = retry_seconds(response.headers.get("Retry-After", "60"))
            _cooldown_until = monotonic() + max(3, delay)
        response.raise_for_status()
    root = ElementTree.fromstring(response.content)
    if root.tag != ATOM + "feed":
        raise ValueError("Expected an Atom feed")
    papers = []
    for entry in root.findall(ATOM + "entry")[:3]:
        title = entry.findtext(ATOM + "title") or ""
        url = entry.findtext(ATOM + "id") or ""
        if not title or not re.match(r"https?://arxiv\.org/abs/", url):
            raise ValueError("Expected an arXiv paper")
        papers.append(paper(title, url, entry.findtext(ATOM + "summary") or ""))
    return "\n\n".join(papers) or "No matching arXiv papers were found."


async def datacite_search(client: httpx.AsyncClient, topic: str, recent: bool) -> str:
    phrase = topic.replace("\\", "\\\\").replace('"', '\\"')
    params = {"query": f'prefix:10.48550 AND titles.title:("{phrase}")', "page[size]": "3"}
    if recent:
        params["sort"] = "-published"
    response = await client.get("https://api.datacite.org/dois", params=params)
    response.raise_for_status()
    items = response.json()["data"]
    if not isinstance(items, list):
        raise ValueError("Expected a list of records")
    papers = []
    for item in items[:3]:
        identifier = re.fullmatch(
            r"10\.48550/arxiv\.(\d{4}\.\d{4,5}|[a-z.-]+/\d{7})(v\d+)?", item["id"], re.I
        )
        if not identifier:
            continue
        attrs = item["attributes"]
        abstract = next(
            (
                d["description"]
                for d in attrs.get("descriptions", [])
                if d.get("descriptionType") == "Abstract"
            ),
            "",
        )
        url = "https://arxiv.org/abs/" + identifier.group(1) + (identifier.group(2) or "")
        papers.append(paper(attrs["titles"][0]["title"], url, abstract))
    if papers:
        return "arXiv papers found through DataCite:\n\n" + "\n\n".join(papers)
    return "The arXiv API was unavailable. DataCite found no arXiv titles matching that phrase."


async def arxiv_search(query: str, recent: bool = False) -> str:
    """Find up to three arXiv papers. Supply topic keywords and set recent for newest first.

    Uses DataCite's arXiv index if the direct API is unavailable.
    """
    # Older model calls include the sort instruction in the keyword argument.
    sorting = re.search(r"\s+(?:recently published|published recently)\s*$", query, re.I)
    if sorting:
        recent = True
        query = query[: sorting.start()]
    topic = re.sub(r"\s+(?:research\s+)?papers\s*$", "", query.strip(), flags=re.I).strip()
    if not topic:
        return "Which topic should I search arXiv for?"
    async with httpx.AsyncClient(
        timeout=httpx.Timeout(12, connect=5), headers={"User-Agent": "EchoHUD/0.1 (paper search)"}
    ) as client:
        try:
            return await atom_search(client, topic, recent)
        except SearchUnavailable as exc:
            primary = str(exc)
        except (httpx.HTTPError, ValueError, ParseError, DefusedXmlException) as exc:
            primary = reason(exc)
        try:
            return await datacite_search(client, topic, recent)
        except (httpx.HTTPError, ValueError, TypeError, KeyError, IndexError) as exc:
            raise SearchUnavailable(
                f"The arXiv API {primary}, and DataCite {reason(exc)}. "
                "I couldn't retrieve papers this time."
            ) from exc
