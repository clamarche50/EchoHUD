"""Québec flyer evidence and public branch locations. No customer location leaves the directory."""

import json
import re
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from html.parser import HTMLParser
from time import monotonic
from typing import Any

import httpx

DIRECTORIES = {
    "maxi": "loblaws",
    "provigo": "loblaws",
    "super c": "super_c_ca",
    "walmart": "walmart_ca",
}
PRODUCT = re.compile(r"https://www\.circulairesquebec\.com/produit/[a-z0-9-]{3,220}")


@dataclass(frozen=True)
class Branch:
    name: str
    address: str
    lat: float
    lon: float
    store_id: str


@dataclass(frozen=True)
class FlyerPrice:
    title: str
    seller: str
    price: Decimal
    start: date
    until: date
    url: str
    size: str
    keywords: str


_directories: dict[str, tuple[float, dict[str, list[Branch]]]] = {}
_indexes: dict[tuple[str, str], tuple[float, list[FlyerPrice]]] = {}
FLYER_ROOT = "https://www.circulairesquebec.com"


async def page_text(
    client: httpx.AsyncClient, url: str, params: dict[str, str] | None = None
) -> str:
    async with client.stream("GET", url, params=params) as response:
        response.raise_for_status()
        body = bytearray()
        async for chunk in response.aiter_bytes():
            body.extend(chunk)
            if len(body) > 3_000_000:
                raise ValueError("Unexpected flyer page size.")
    return body.decode("utf-8", errors="replace")


async def branches(client: httpx.AsyncClient, brand: str) -> list[Branch]:
    brand = brand.casefold()
    dataset = DIRECTORIES.get(brand)
    if not dataset:
        return []
    cached = _directories.get(dataset)
    if cached and cached[0] > monotonic():
        return cached[1].get(brand, [])
    response = await client.get(
        f"https://data.alltheplaces.xyz/runs/latest/output/{dataset}.geojson"
    )
    if response.is_redirect:
        url = response.headers["location"]
        if not re.fullmatch(
            rf"https://alltheplaces-data\.openaddresses\.io/runs/[\d-]+/output/{dataset}\.geojson",
            url,
        ):
            raise ValueError("Unexpected directory source.")
        response = await client.get(url)
    response.raise_for_status()
    result: dict[str, list[Branch]] = {}
    for feature in response.json()["features"]:
        p = feature.get("properties") or {}
        geom = feature.get("geometry") or {}
        name, address = p.get("name"), p.get("addr:street_address")
        banner = str(p.get("brand", "")).casefold()
        if (
            p.get("addr:state") not in {"QC", "Québec", "Quebec"}
            or banner not in DIRECTORIES
            or not name
            or not address
            or geom.get("type") != "Point"
        ):
            continue
        try:
            lon, lat = map(float, geom["coordinates"][:2])
        except (KeyError, TypeError, ValueError):
            continue
        result.setdefault(banner, []).append(
            Branch(str(name)[:90], str(address)[:100], lat, lon, str(p.get("ref") or ""))
        )
    _directories[dataset] = monotonic() + 86400, result
    return result.get(brand, [])


class FlyerCards(HTMLParser):
    """Read the product, price and validity fields that power each visible flyer card."""

    def __init__(self) -> None:
        super().__init__()
        self.card = ""
        self.prices: list[FlyerPrice] = []
        self.cards_seen = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attributes = dict(attrs)
        data = attributes.get("x-data") or ""
        if tag == "div" and data.startswith("dealCard("):
            self.card = data
            self.cards_seen += 1
        if tag != "a" or not self.card:
            return
        path = (attributes.get("href") or "").split("?", 1)[0]
        url = FLYER_ROOT + path
        if not PRODUCT.fullmatch(url):
            return
        card, self.card = self.card, ""

        # Read individual JSON values. JavaScript outside those values is never executed.
        def field(name: str) -> Any:
            key = re.search(f'"{name}"\\s*:\\s*', card)
            return json.JSONDecoder().raw_decode(card[key.end() :])[0] if key else None

        try:
            price_info, validity = field("pricing"), field("validity")
            if (
                price_info["priceType"] != "simple"
                or price_info.get("memberOnly")
                or price_info.get("multiBuy")
                or price_info.get("isPackageDeal")
                or price_info.get("priceSuspect")
                or price_info.get("salePriceUnit")
                or price_info.get("range")
            ):
                return
            raw = price_info.get("nonMemberPrice") or price_info["price"]
            price = Decimal(str(raw))
            start = date.fromisoformat(validity["validFrom"][:10])
            until = date.fromisoformat(validity["validTo"][:10])
            title, seller = field("itemName"), field("merchantName")
            if not isinstance(title, str) or not isinstance(seller, str):
                return
            size = str((field("quantity") or {}).get("formatted") or "")[:48]
            names = [
                v["value"]
                for v in field("itemNameByLang") or []
                if isinstance(v, dict) and isinstance(v.get("value"), str)
            ]
            if price.is_finite() and 0 < price < 100000:
                self.prices.append(
                    FlyerPrice(
                        " ".join(title.split())[:160],
                        seller[:60],
                        price,
                        start,
                        until,
                        url,
                        size,
                        " ".join(names)[:300],
                    )
                )
        except (KeyError, ValueError, TypeError, InvalidOperation, AttributeError):
            return


async def flyer_prices(client: httpx.AsyncClient, brand: str, aisle: str) -> list[FlyerPrice]:
    if brand not in DIRECTORIES:
        return []
    key = brand, aisle
    cached = _indexes.get(key)
    if cached and cached[0] > monotonic():
        return cached[1]
    page = await page_text(
        client, FLYER_ROOT + "/" + brand.replace(" ", "-"), {"category": aisle} if aisle else None
    )
    cards = FlyerCards()
    cards.feed(page)
    if not cards.cards_seen:
        raise ValueError("No readable flyer cards.")
    _indexes[key] = monotonic() + 1800, cards.prices
    return cards.prices
