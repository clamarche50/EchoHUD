"""Read-only grocery comparisons. Keep branch observations separate from provincial flyers."""

import asyncio
import math
import os
import re
from collections import defaultdict
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from email.utils import parsedate_to_datetime
from time import monotonic
from typing import Any
from urllib.parse import urlsplit
from xml.etree import ElementTree

import httpx
from pydantic import BaseModel, ConfigDict, Field, field_validator

from echo_backend.tools import grocery_flyers
from echo_backend.tools.weather import Place, folded, locate
from echo_backend.tools.web_lookup import find_pages

OPEN_PRICES = "https://prices.openfoodfacts.net/api/v1/prices"
MAXI = "https://api.reefapi.com/maxi/v1"
FLYERS = "https://bidou.store/flux/rabais-qc.xml"
POSTCODE = re.compile(r"([ABCEGHJ-NPRSTVXY]\d[ABCEGHJ-NPRSTVWXYZ])(?:\s?\d[A-Z]\d)?", re.I)
MAX_ITEMS = 20
RADIUS = 5
BEER = ("beer", "biere", "beers", "bieres")
DAIRY = {"milk", "lait", "egg", "eggs", "oeuf", "oeufs", "butter", "beurre", "cheese", "fromage"}
ALIASES = (
    BEER,
    ("milk", "lait"),
    ("egg", "eggs", "oeuf", "oeufs"),
    ("butter", "beurre"),
    ("bread", "pain"),
    ("apple", "apples", "pomme", "pommes"),
    ("cheese", "fromage"),
    ("banana", "bananas", "banane", "bananes"),
    ("chicken", "poulet"),
    ("rice", "riz"),
    ("coffee", "cafe"),
)


class GroceryRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    items: list[str] = Field(min_length=1, max_length=MAX_ITEMS)
    location: str = Field(default="", max_length=160)

    @field_validator("items")
    @classmethod
    def clean_items(cls, values: list[str]) -> list[str]:
        unique: dict[str, str] = {}
        for value in values:
            item = " ".join(value.split())
            if not 1 <= len(item) <= 80:
                raise ValueError("Use 1–80 characters per grocery item.")
            unique.setdefault(item.casefold(), item)
        return list(unique.values())


def preview(args: Mapping[str, object]) -> str:
    request = GroceryRequest.model_validate(args)
    area = request.location or "approximate current location from ipwho.is"
    description = (
        f"Compare {', '.join(request.items)} within 5 km of {area}. "
        "Look up a named area with Open-Meteo or a Canadian postal area with GEO.ca. "
        "Send the search centre to Open Prices. Check public Québec flyers from Bidou and "
        "Circulaires Québec against the All The Places branch directory. "
        "For missing prices, send unmatched items and the area to Exa to find public flyer pages."
    )
    if os.environ.get("ECHOHUD_REEF_API_KEY"):
        description += (
            " Near Québec, send nearby Maxi branch IDs and item names to ReefAPI for shelf prices. "
            f"Up to {6 * len(request.items)} provider credits."
        )
    return description


def words(text: str) -> set[str]:
    return set(re.findall(r"[a-z]+|\d+(?:[.,]\d+)?", folded(text).replace("œ", "oe")))


def matches(query: str, title: str) -> bool:
    tokens = words(title)
    required = words(query)
    if required.intersection({"egg", "eggs", "oeuf", "oeufs"}):
        egg_products = {
            "liquid",
            "liquide",
            "liquides",
            "yolk",
            "yolks",
            "whites",
            "pasta",
            "noodles",
        }
        if tokens & egg_products and not required & egg_products:
            return False
    beer_extras = {"root", "ginger", "glass", "gingembre"}
    if required.intersection(BEER):
        alcohol_free = (
            r"\b(de[- ]?alcoholi[sz]ed|desalcoolisee?|non[- ]alcoholic|"
            r"sans alcool|alcohol[- ]free)\b"
        )
        if re.search(alcohol_free, folded(title)) and not re.search(alcohol_free, folded(query)):
            return False
    if (
        required.intersection(BEER)
        and not required.intersection(beer_extras)
        and tokens.intersection(beer_extras)
    ):
        return False
    for group in ALIASES:
        if tokens.intersection(group):
            tokens.update(group)
    return bool(required) and required <= tokens


def amount(raw: object) -> Decimal | None:
    try:
        value = Decimal(str(raw))
    except InvalidOperation:
        return None
    return value if value.is_finite() and 0 < value < 1000000 else None


def distance(place: Place, latitude: Any, longitude: Any) -> float:
    try:
        lat, lon = float(latitude), float(longitude)
    except (TypeError, ValueError):
        return math.inf
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        return math.inf
    phi, theta = map(math.radians, (place.latitude, lat))
    a = math.sin((theta - phi) / 2) ** 2 + math.cos(phi) * math.cos(theta) * (
        math.sin(math.radians(lon - place.longitude) / 2) ** 2
    )
    return 12742 * math.asin(math.sqrt(min(1, a)))


def clean(raw: object, limit: int = 140) -> str:
    return " ".join(raw.split())[:limit] if isinstance(raw, str) else ""


@dataclass(frozen=True)
class Offer:
    title: str
    size: str
    price: Decimal
    currency: str
    basis: str
    store: str
    km: float
    day: date
    source: str
    detail: str = ""
    flyer: bool = False
    keywords: str = ""

    def comparison(self) -> tuple[str, Decimal]:
        if self.basis in {"KILOGRAM", "LITER"}:
            return ("kg" if self.basis == "KILOGRAM" else "L", self.price)
        pack = re.fullmatch(
            r"(?:(\d+)\s*[x×]\s*)?(\d+(?:[.,]\d+)?)\s*(kg|g|ml|cl|l|ct|count)",
            self.size.strip().lower(),
        )
        if pack:
            count, number, unit = pack.groups()
            quantity = Decimal(count or "1") * Decimal(number.replace(",", "."))
            factor, label = {
                "kg": (1, "kg"),
                "g": (1000, "kg"),
                "l": (1, "L"),
                "ml": (1000, "L"),
                "cl": (100, "L"),
                "ct": (1, "item"),
                "count": (1, "item"),
            }[unit]
            if quantity:
                return label, self.price * factor / quantity
        return "package", self.price


def in_quebec_area(place: Place) -> bool:
    # Only query the optional Maxi directory near its Québec/New Brunswick service area.
    # The final eligibility check always uses the individual branch coordinates.
    return 44.5 <= place.latitude <= 63 and -80 <= place.longitude <= -57


async def origin(client: httpx.AsyncClient, location: str) -> Place:
    if postal := POSTCODE.fullmatch(location):
        prefix = postal[1].upper()
        response = await client.get(
            "https://geolocator.api.geo.ca/", params={"q": prefix, "keys": "fsa", "lang": "en"}
        )
        response.raise_for_status()
        for row in response.json():
            if row.get("key") == "fsa" and row.get("name", "").upper() == prefix:
                return Place(
                    f"{prefix} postal-area centre",
                    float(row["lat"]),
                    float(row["lng"]),
                    country_code="CA",
                    region="Québec" if prefix[0] in "GHJ" else "",
                )
        raise ValueError("Postal area unavailable. Enter a city or latitude,longitude.")
    return await locate(client, location)


async def observations(
    client: httpx.AsyncClient, place: Place, today: date
) -> tuple[list[Offer], str]:
    start = today - timedelta(days=6)
    offers: list[Offer] = []
    seen: set[tuple[int, str, str]] = set()
    for page in range(1, 4):
        response = await client.get(
            OPEN_PRICES,
            params={
                "lat": place.latitude,
                "lon": place.longitude,
                "radius_km": RADIUS,
                "date__gte": start.isoformat(),
                "date__lte": today.isoformat(),
                "kind": "COMMUNITY",
                "order_by": "-date,-id",
                "size": 100,
                "page": page,
            },
        )
        response.raise_for_status()
        data = response.json()
        for row in data["items"]:
            loc, product = row.get("location") or {}, row.get("product") or {}
            km = distance(place, loc.get("osm_lat"), loc.get("osm_lon"))
            try:
                day = date.fromisoformat(row["date"])
                record_id = int(row["id"])
                store_id = int(loc["id"])
            except (TypeError, ValueError, KeyError):
                continue
            if km > RADIUS or not start <= day <= today or row.get("duplicate_of"):
                continue
            if loc.get("type") == "ONLINE" or loc.get("osm_tag_key") in {"office", "tourism"}:
                continue
            title = clean(
                product.get("product_name")
                or row.get("product_name")
                or str(row.get("category_tag") or "").removeprefix("en:").replace("-", " ")
            )
            store = clean(loc.get("osm_display_name") or loc.get("osm_name"), 115)
            price, currency = amount(row.get("price")), clean(row.get("currency"))
            if not title or not store or not price or not re.fullmatch("[A-Z]{3}", currency):
                continue
            basis = row.get("price_per")
            if basis is None and row.get("type") == "PRODUCT" and row.get("product_code"):
                basis = "UNIT"  # The API omits price_per for packaged barcoded products.
            if basis not in {"UNIT", "KILOGRAM", "LITER"}:
                continue
            key = (store_id, str(row.get("product_code") or title), basis)
            if key in seen:
                continue
            seen.add(key)
            if row.get("discount_type") not in {None, "", "SALE", "SEASONAL"}:
                continue  # No membership, minimum quantity or expiring-stock assumptions.
            brand = clean(product.get("brands"), 50)
            display = f"{brand} {title}" if brand and folded(brand) not in folded(title) else title
            offers.append(
                Offer(
                    display,
                    clean(product.get("quantity"), 40),
                    price,
                    currency,
                    basis,
                    store,
                    km,
                    day,
                    f"{OPEN_PRICES}/{record_id}",
                    "discount observed" if row.get("price_is_discounted") else "observed",
                )
            )
        if page >= data["pages"]:
            return offers, ""
    return offers, "Open Prices comparison limited to the 300 most recent local observations."


async def maxi_prices(
    client: httpx.AsyncClient, place: Place, request: GroceryRequest, today: date, key: str
) -> tuple[list[Offer], str]:
    directory = await grocery_flyers.branches(client, "maxi")
    stores = [
        (distance(place, branch.lat, branch.lon), branch) for branch in directory if branch.store_id
    ]
    nearby = sorted((s for s in stores if s[0] <= RADIUS), key=lambda s: s[0])[:3]
    offers: list[Offer] = []
    note = "Maxi checks up to three nearby branches and 48 listings per item."
    deadline = monotonic() + 35
    for km, branch in nearby:
        store_id = branch.store_id
        for item in request.items:
            if monotonic() >= deadline:
                return offers, "Maxi time limit reached. Only completed lookups are included."
            try:
                response = await client.post(
                    f"{MAXI}/search",
                    headers={"x-api-key": key},
                    json={
                        "store_id": store_id,
                        "query": item,
                        "sort": "price_asc",
                        "page_size": 48,
                    },
                )
                response.raise_for_status()
                payload = response.json()
                if (
                    payload.get("ok") is not True
                    or (payload.get("meta") or {}).get("mode") != "live"
                ):
                    raise ValueError("Live Maxi catalogue unavailable.")
                data = payload["data"]
                if (
                    data.get("store_defaulted") is not False
                    or str(data.get("store_id")) != store_id
                ):
                    raise ValueError("Unconfirmed branch.")
                for product in data["results"]:
                    title = " ".join(
                        filter(None, [clean(product.get("brand"), 50), clean(product.get("title"))])
                    )
                    size = clean(product.get("package_size"), 40)
                    price = amount(product.get("price"))
                    if not (
                        price
                        and product.get("currency") == "CAD"
                        and product.get("stock_status") == "in_stock"
                        and product.get("price_is_estimate") is False
                        and matches(item, title + " " + size)
                    ):
                        continue
                    deal = product.get("deal") or {}
                    if product.get("multi_buy") or deal.get("type") in {"multi_buy", "member_only"}:
                        continue
                    if deal.get("expires") and str(deal["expires"])[:10] < today.isoformat():
                        continue
                    sku = str(product.get("product_id", ""))
                    if not re.fullmatch(r"[\w-]{1,45}", sku):
                        continue
                    offers.append(
                        Offer(
                            title,
                            size,
                            price,
                            "CAD",
                            "UNIT",
                            ", ".join(filter(None, [branch.name, branch.address])),
                            km,
                            today,
                            f"https://www.maxi.ca/en/p/{sku}",
                            "Maxi shelf price via ReefAPI",
                        )
                    )
            except (httpx.HTTPError, ValueError, KeyError, TypeError):
                return (
                    offers,
                    "Maxi search stopped early. Only completed branch lookups are included.",
                )
    return offers, note if nearby else "No mapped Maxi branch found within 5 km."


async def regional_flyers(
    client: httpx.AsyncClient, items: list[str], today: date
) -> dict[str, str]:
    response = await client.get(FLYERS)
    response.raise_for_status()
    leads: dict[str, str] = {}
    if len(response.content) > 500_000:
        raise ValueError("Unexpected flyer size.")
    for entry in ElementTree.fromstring(response.content).findall("channel/item"):
        title = clean(entry.findtext("title"), 220)
        link = clean(entry.findtext("link"), 350)
        if urlsplit(link).hostname != "bidou.store" or not link.startswith("https://"):
            continue
        day = parsedate_to_datetime(entry.findtext("pubDate") or "").date()
        if not 0 <= (today - day).days < 7:
            continue
        for item in items:
            if item not in leads and matches(item, title.partition(" : ")[0]):
                leads[item] = f"{title} (Bidou, {day}) {link}"
    return leads


async def local_flyers(
    client: httpx.AsyncClient, request: GroceryRequest, place: Place, today: date
) -> tuple[list[Offer], str]:
    """Match current public offers to the nearest mapped branch of each eligible banner."""
    deadline = monotonic() + 30
    local: list[tuple[float, str, grocery_flyers.Branch]] = []
    incomplete = False
    for brand in grocery_flyers.DIRECTORIES:
        try:
            branches = await grocery_flyers.branches(client, brand)
        except (httpx.HTTPError, ValueError, TypeError, KeyError):
            incomplete = True
            continue
        distances = [(distance(place, b.lat, b.lon), b) for b in branches]
        if distances:
            km, branch = min(distances, key=lambda pair: pair[0])
            if km <= RADIUS:
                local.append((km, brand, branch))
    offers: list[Offer] = []
    checked: set[tuple[str, str]] = set()
    for item in request.items:
        tokens = words(item)
        aisle = "Alcohol" if tokens.intersection(BEER) else "Dairy & Eggs" if tokens & DAIRY else ""
        for km, brand, branch in sorted(local, key=lambda row: row[0]):
            key = brand, aisle
            if key in checked:
                continue
            if len(checked) >= 8 or monotonic() >= deadline:
                incomplete = True
                break
            checked.add(key)
            try:
                sales = await grocery_flyers.flyer_prices(client, brand, aisle)
            except (httpx.HTTPError, ValueError, KeyError, TypeError):
                incomplete = True
                continue
            for sale in sales:
                if (
                    not sale.start <= today <= sale.until
                    or folded(sale.seller) != brand
                    or not any(
                        matches(q, f"{sale.title} {sale.size} {sale.keywords}")
                        for q in request.items
                    )
                ):
                    continue
                offers.append(
                    Offer(
                        sale.title,
                        sale.size,
                        sale.price,
                        "CAD",
                        "UNIT",
                        f"{branch.name}, {branch.address}",
                        km,
                        today,
                        sale.url,
                        f"flyer through {sale.until}",
                        flyer=True,
                        keywords=sale.keywords,
                    )
                )
    note = (
        "Branch directory: All The Places. Compare advertised prices at nearby branches. "
        "Check pack sizes and branch participation before shopping."
    )
    if incomplete:
        note += " Some flyer listings could not be checked."
    return offers, note if local or incomplete else ""


def report(
    request: GroceryRequest,
    place: Place,
    offers: list[Offer],
    notes: list[str],
    leads: dict[str, str],
) -> str:
    lines = [f"Grocery prices within 5 km of {place.label} (straight-line distance)."]
    for item in request.items:
        groups: dict[tuple[bool, str, str], dict[str, Offer]] = defaultdict(dict)
        for offer in offers:
            if not matches(item, f"{offer.title} {offer.size} {offer.keywords}"):
                continue
            unit, value = offer.comparison()
            stores = groups[(offer.flyer, offer.currency, unit)]
            old = stores.get(offer.store)
            if old is None or (value, offer.price, -offer.day.toordinal()) < (
                old.comparison()[1],
                old.price,
                -old.day.toordinal(),
            ):
                stores[offer.store] = offer
        lines.append(f"\n{item}")
        # Keep space for every list item in the graph's bounded display payload.
        allowance = 12000 // len(request.items)
        detail_lines: list[str] = []
        if not groups:
            lines.append("No recent matching price verified at a nearby branch.")
        for (flyer, currency, unit), stores in sorted(groups.items()):
            ranked = sorted(stores.values(), key=lambda x: (x.comparison()[1], x.price, x.km))
            heading = (
                f"Advertised per {unit} ({currency}), verify at these branches:"
                if flyer
                else f"Lowest found per {unit} ({currency}), by store:"
            )
            for offer in ranked[:3]:
                price = f"{currency} {offer.price:.2f}"
                if offer.basis != "UNIT":
                    price += f"/{unit}"
                elif unit != "package":
                    price += f" ({offer.comparison()[1]:.2f}/{unit})"
                entry = (
                    f"• {offer.store} · {offer.km:.1f} km · {offer.title} "
                    f"{offer.size} · {price} · {offer.detail}"
                    + ("" if flyer else f", {offer.day}")
                    + f"\n  {offer.source}"
                )
                block = (heading + "\n" if heading else "") + entry
                if detail_lines and len(block) + 1 > allowance:
                    break
                detail_lines.append(block)
                allowance -= len(block) + 1
                heading = ""
        lines.extend(detail_lines)
        if item in leads and (not detail_lines or len(leads[item]) < allowance):
            lines.append("Québec flyer lead (check branch participation): " + leads[item])
    lines.extend(note for note in notes if note)
    lines.append("Open Prices / Open Food Facts (ODbL). Observed prices and stock can change.")
    return "\n".join(lines)


async def search(client: httpx.AsyncClient, request: GroceryRequest, today: date) -> str:
    try:
        place = await origin(client, request.location)
    except (ValueError, KeyError, TypeError, httpx.HTTPError) as exc:
        raise ValueError(
            "Could not locate the search centre. Try a city and country, a Canadian "
            "postal area, or latitude,longitude."
        ) from exc
    if not (-90 <= place.latitude <= 90 and -180 <= place.longitude <= 180):
        raise ValueError("Invalid search centre. Specify a city or coordinates.")
    offers: list[Offer] = []
    notes: list[str] = []
    leads: dict[str, str] = {}
    try:
        observed, note = await observations(client, place, today)
        offers.extend(observed)
        notes.append(note)
    except (httpx.HTTPError, KeyError, TypeError, ValueError):
        notes.append("Open Prices unavailable. Local observation coverage is incomplete.")
    if in_quebec_area(place) and (key := os.environ.get("ECHOHUD_REEF_API_KEY")):
        try:
            async with asyncio.timeout(45):
                shelf, note = await maxi_prices(client, place, request, today, key)
            offers.extend(shelf)
            notes.append(note)
        except (httpx.HTTPError, KeyError, TypeError, ValueError, TimeoutError):
            notes.append("Maxi lookup unavailable. Check the ReefAPI key, quota or connection.")
    quebec = place.country_code == "CA" and folded(place.region) == "quebec"
    if quebec or (in_quebec_area(place) and re.fullmatch(r"[-+\d., ]+", place.label)):
        try:
            async with asyncio.timeout(45):
                nearby, note = await local_flyers(client, request, place, today)
            offers.extend(nearby)
            notes.append(note)
        except TimeoutError:
            notes.append("Local flyer lookup timed out.")
    if quebec:
        try:
            leads = await regional_flyers(client, request.items, today)
        except (httpx.HTTPError, ValueError, TypeError, ElementTree.ParseError):
            notes.append("Québec weekly flyer feed unavailable.")
    missing = [
        item
        for item in request.items
        if item not in leads
        and not any(
            matches(item, f"{offer.title} {offer.size} {offer.keywords}") for offer in offers
        )
    ]
    if missing:
        area = place.label
        if re.fullmatch(r"[-+\d., ]+", area):
            area = f"{place.latitude:.2f}, {place.longitude:.2f}"
        try:
            pages = await find_pages(
                f"Grocery store weekly flyer prices {today} near {area}: " + ", ".join(missing),
                "Find current grocery retailer flyers for these items. Prefer local branches "
                "with addresses, sale dates, package sizes and prices.",
                4,
            )
            if pages:
                notes.append("Flyer pages to check (branch, prices and dates unverified):")
                for page in pages:
                    notes.append(f"• {page.title}\n  {page.url}")
        except ValueError:
            notes.append("Web flyer search unavailable.")
    return report(request, place, offers, notes, leads)


async def grocery_deals(items: list[str], location: str = "") -> str:
    """Compare nearby grocery prices for a single item or a shopping list (up to 20 items).
    Use original product names, brands and package sizes. Leave location empty for current
    approximate location. Accept a city, Canadian postal code or coordinates. Radius 5 km."""
    request = GroceryRequest(items=items, location=location)
    async with httpx.AsyncClient(
        timeout=8, headers={"User-Agent": "EchoHUD/1.0 (grocery prices)"}
    ) as client:
        return await search(client, request, date.today())
