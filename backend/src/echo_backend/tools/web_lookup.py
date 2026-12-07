"""User-approved web search against a fixed public search provider."""

import asyncio
import re
from dataclasses import dataclass
from urllib.parse import urlsplit

from langchain_mcp_adapters.client import MultiServerMCPClient


@dataclass(frozen=True)
class WebHit:
    title: str
    url: str
    passage: str


def parse_hits(text: str) -> list[WebHit]:
    hits = []
    for page in re.split(r"(?m)^Title: ", text)[1:]:
        title, _, body = page.partition("\n")
        url = re.match(r"URL: (https?://[^\s]+)(?:\n|$)", body)
        if not url:
            continue
        target = urlsplit(url[1])
        if not target.hostname or target.username or target.password or len(url[1]) > 450:
            continue
        excerpt = re.search(r"(?ms)^(?:Highlights|Text|Snippet):\s*(.*)", body)
        passage = " ".join(excerpt[1].split())[:1400] if excerpt else ""
        hits.append(WebHit(title.strip()[:140], url[1], passage))
    return hits


async def find_pages(query: str, objective: str, limit: int) -> list[WebHit]:
    provider = MultiServerMCPClient(
        {
            "exa": {"transport": "streamable_http", "url": "https://mcp.exa.ai/mcp"},
        }
    )
    try:
        async with asyncio.timeout(15), provider.session("exa") as session:
            result = await session.call_tool(
                "web_search_exa",
                {
                    "query": query,
                    "objective": objective,
                    "numResults": limit,
                },
            )
            if result.isError:
                raise ValueError("Search unavailable.")
            hits = [
                hit
                for block in result.content
                if block.type == "text"
                for hit in parse_hits(block.text[:50000])
            ]
            return list({hit.url: hit for hit in hits}.values())[:limit]
    except Exception as exc:
        # The MCP stream can wrap transport and server errors in an ExceptionGroup.
        raise ValueError("Web search unavailable or rate-limited. Try again later.") from exc


async def web_search(query: str) -> str:
    """Search the public web for requested information and return source passages and URLs.
    Use focused public search terms. For nearby grocery prices use grocery_deals instead."""
    query = " ".join(query.split())
    if not 1 <= len(query) <= 500:
        raise ValueError("Use a search query of 1–500 characters.")
    hits = await find_pages(query, "Find up-to-date primary sources answering the query.", 4)
    return "\n\n".join(f"{hit.title}\n{hit.url}\n{hit.passage[:450]}" for hit in hits) or (
        "No public web sources found for that query."
    )
