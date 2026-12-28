"""Mercado Livre search-result pages -> Observations.

Parsing is a pure function over HTML, so it is unit-tested against a saved fixture.

The /ofertas page ships its items twice: as rendered `poly-card` HTML and as JSON inside
`<script id="__NORDIC_RENDERING_CTX__">` (`appProps.pageProps.data.items`). `parse_listing` reads
the JSON first (exact prices with cents, discount, ids, no dependence on CSS class names) and
falls back to the HTML cards when the JSON is missing, malformed or empty.
Fetching uses Playwright (optional extra `[scrape]`) because listings render client-side.
Respect the site's terms of use and rate limits; this collector is meant for small,
personal-scale monitoring.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from urllib.parse import parse_qs, unquote, urlparse

from bs4 import BeautifulSoup

from price_tracker.models import Observation, parse_brl

SOURCE = "mercadolivre"
_CTX_SCRIPT_ID = "__NORDIC_RENDERING_CTX__"
_PLACEHOLDER = re.compile(r"\{(\w+)\}")
_CENTS = Decimal("0.01")
_ITEM_ID = re.compile(r"(MLBU?-?\d+)")  # MLBU = "user product" ids


_RATING = re.compile(r"(\d+(?:[.,]\d+)?)\s*de\s*5", re.IGNORECASE)
_SOLD = re.compile(r"([\d.,]+)\s*(mil|M)?\s*(?:produtos\s+)?vendidos", re.IGNORECASE)
_NUMBER = re.compile(r"^\d+(?:[.,]\d+)?$")


def _rating(text: str, fallback: str | None) -> str | None:
    """'Classificação 4.9 de 5 estrelas' -> '4.9'. Out of range or garbled -> None (never guess)."""
    match = _RATING.search(text)
    raw = match.group(1) if match else (fallback if fallback and _NUMBER.match(fallback) else None)
    if raw is None:
        return None
    try:
        value = Decimal(raw.replace(",", "."))
    except InvalidOperation:
        return None
    return str(value) if Decimal(0) <= value <= Decimal(5) else None


def _sold_min(text: str) -> int | None:
    """'Mais de 10mil produtos vendidos' -> 10000: a lower bound (at least), not an exact count."""
    match = _SOLD.search(text)
    if match is None:
        return None
    digits, unit = match.group(1), (match.group(2) or "").lower()
    # With a unit ('10mil', '1,5mil', '1M') a comma or dot is a decimal separator; without one
    # ('2.500') it groups thousands.
    number = digits.replace(",", ".") if unit else digits.replace(".", "").replace(",", "")
    try:
        value = Decimal(number)
    except InvalidOperation:
        return None
    return int(value * {"": 1, "mil": 1_000, "m": 1_000_000}[unit])


def _review_signals_from_text(accessible: str, labels: list[str] | None = None) -> dict:
    out: dict = {}
    rating = _rating(accessible, labels[0] if labels else None)
    if rating is not None:
        out["rating"] = rating
    sold = _sold_min(accessible) or _sold_min(" ".join((labels or [])[1:]))
    if sold is not None:
        out["sold_min"] = sold
    return out


def _review_signals(card) -> dict:
    """Rating and units sold from the compact review block of an /ofertas card.

    The block shows a star rating and 'N vendidos'. It does NOT show the number of reviews:
    that count lives on the product page, which this parser never reads. Results go to `raw`
    (an existing JSON column), so no schema or dbt change is needed.
    """
    block = card.select_one(".poly-component__review-compacted")
    if block is None:
        return {}
    hidden = block.find_next_sibling(class_="andes-visually-hidden")
    accessible = hidden.get_text(" ", strip=True) if hidden else ""
    labels = [x.get_text(strip=True) for x in block.select(".polylabel-label")]
    return _review_signals_from_text(accessible, labels)


def _amount(node) -> str | None:
    if node is None:
        return None
    frac = node.select_one("span.andes-money-amount__fraction")
    if frac is None:
        return None
    cents = node.select_one("span.andes-money-amount__cents")
    # "fraction" is always whole reais ('1.780' = one thousand seven hundred eighty). Without an
    # explicit cents span we must still add ',00', otherwise parse_brl reads '1.780' as 1.78.
    return frac.get_text(strip=True) + "," + (cents.get_text(strip=True) if cents else "00")


def clean_link(link: str) -> str:
    """Strip click-tracking redirects and fragments."""
    link = link.split("#")[0]
    parsed = urlparse(link)
    if parsed.netloc.startswith("click1."):
        target = parse_qs(parsed.query).get("url")
        if target:
            return unquote(target[0]).split("#")[0]
    return link


def product_id_from(link: str, title: str) -> str:
    # Search the URL *path* only: the query string carries deal/filter ids ('deal:MLB1599405-1')
    # that are identical for every card on the page and would merge unrelated products.
    match = _ITEM_ID.search(urlparse(link).path)
    return match.group(1).replace("-", "") if match else re.sub(r"\W+", "-", title.lower())[:80]


@dataclass(frozen=True)
class Paging:
    """Where this page sits in the result set (`data.paging` in the embedded JSON)."""

    limit: int
    offset: int
    total: int
    primary_results: int  # how many results the site lets you page through (about 1000)

    @property
    def has_next(self) -> bool:
        return self.offset + self.limit < min(self.total, self.primary_results)


def _embedded_data(soup: BeautifulSoup) -> dict | None:
    """The `data` object of the embedded JSON, or None when it is absent, broken or unexpected."""
    script = soup.find("script", id=_CTX_SCRIPT_ID)
    text = script.string if script is not None else None
    if not text or "=" not in text:
        return None
    try:
        # parse_float=Decimal: 645.9 stays exactly 645.9 (money is never a float)
        ctx, _ = json.JSONDecoder(parse_float=Decimal).raw_decode(text.split("=", 1)[1].lstrip())
        data = ctx["appProps"]["pageProps"]["data"]
    except (ValueError, KeyError, TypeError):
        return None
    return data if isinstance(data, dict) and isinstance(data.get("items"), list) else None


def parse_paging(html: str) -> Paging | None:
    data = _embedded_data(BeautifulSoup(html, "html.parser"))
    paging = data.get("paging") if data else None
    try:
        return Paging(
            limit=int(paging["limit"]),
            offset=int(paging["offset"]),
            total=int(paging["total"]),
            primary_results=int(paging["primaryResults"]),
        )
    except (KeyError, TypeError, ValueError):
        return None


def _money(value) -> Decimal | None:
    try:
        amount = Decimal(str(value)).quantize(_CENTS)
    except (InvalidOperation, ValueError):
        return None
    return amount if amount > 0 else None


def _render(text: str, values: list) -> str:
    """'{label} por Mercado Livre {icon}' -> 'ACME por Mercado Livre': what the user sees."""
    labels = {
        v.get("key"): (v.get("label") or {}).get("text", "")
        for v in values
        if isinstance(v, dict) and v.get("type") == "label"
    }
    rendered = _PLACEHOLDER.sub(lambda m: labels.get(m.group(1), ""), text)
    return re.sub(r"\s+", " ", rendered).strip()


def _image_from(card: dict, context: dict) -> str | None:
    pictures = card.get("pictures") or {}
    ids = pictures.get("pictures") or []
    template = context.get("picture_template")
    if not ids or not template:
        return None
    return (
        template.replace(
            "{square}", pictures.get("square") or context.get("picture_square_default", "Q")
        )
        .replace("{2x}", "_2X")
        .replace("{id}", ids[0]["id"])
        .replace("{size}", context.get("picture_size_default", "AB"))
        .replace("{sanitized_title}", pictures.get("sanitized_title") or "")
    )


def _json_product_id(link: str, title: str, meta: dict) -> str:
    """Same id the HTML parser gives (price history is keyed on it); metadata only as a fallback."""
    if _ITEM_ID.search(urlparse(link).path):
        return product_id_from(link, title)
    for key in ("product_id", "user_product_id", "id"):
        if meta.get(key):
            return str(meta[key])
    return product_id_from(link, title)


def _observation_from_item(item: dict, context: dict, observed_at: datetime) -> Observation | None:
    card = item["card"]
    meta = card["metadata"]
    parts = {c["type"]: c.get(c["type"]) for c in card["components"]}
    title = ((parts.get("title") or {}).get("text") or "").strip()
    price_block = parts.get("price") or {}
    price = _money((price_block.get("current_price") or {}).get("value"))
    if not title or price is None:
        return None  # incomplete card
    list_price = None
    for label in price_block.get("price_labels") or []:
        for v in label.get("values") or []:
            if v.get("type") == "price" and (v.get("price") or {}).get("previous"):
                list_price = _money(v["price"].get("value"))
    raw: dict = _review_signals_from_text((parts.get("review_compacted") or {}).get("alt_text", ""))
    pct = price_block.get("discount_pct")
    if isinstance(pct, int) and not isinstance(pct, bool) and 0 < pct < 100:
        raw["discount_pct"] = pct
    if item.get("type") == "MCLIC":
        raw["sponsored"] = True  # paid placement: a real product and price, but not organic
    url = meta.get("url") or ""
    link = clean_link(
        ("" if url.startswith("http") else "https://") + url + (meta.get("url_params") or "")
    )
    seller = parts.get("seller")
    return Observation(
        source=SOURCE,
        product_id=_json_product_id(link, title, meta),
        title=title,
        price=price,
        list_price=list_price,
        observed_at=observed_at,
        url=link,
        image_url=_image_from(card, context),
        seller=_render(seller.get("text", ""), seller.get("values") or []) or None
        if seller
        else None,
        raw=raw,
    )


def _parse_embedded_items(data: dict, observed_at: datetime) -> list[Observation]:
    context = data.get("polycardContext") or {}
    out: list[Observation] = []
    for item in data["items"]:
        try:
            obs = _observation_from_item(item, context, observed_at)
        except (KeyError, TypeError, ValueError, AttributeError, IndexError):
            continue  # one odd item must not lose the rest of the page
        if obs is not None:
            out.append(obs)
    return out


def parse_listing(html: str, observed_at: datetime) -> list[Observation]:
    soup = BeautifulSoup(html, "html.parser")
    data = _embedded_data(soup)
    if data is not None:
        from_json = _parse_embedded_items(data, observed_at)
        if from_json:
            return from_json
    out: list[Observation] = []
    for card in soup.select("div.poly-card"):
        title_el = card.select_one("a.poly-component__title")
        price = parse_brl(_amount(card.select_one("div.poly-price__current")))
        if title_el is None or price is None:
            continue  # ads / incomplete cards
        title = title_el.get_text(strip=True)
        link = clean_link(title_el.get("href", ""))
        img = card.select_one("img.poly-component__picture")
        image = None
        if img is not None:
            image = img.get("src")
            if image and image.startswith("data:image"):  # lazy-loaded placeholder
                image = img.get("data-src")
        seller = card.select_one(".poly-component__seller")
        out.append(
            Observation(
                source=SOURCE,
                product_id=product_id_from(link, title),
                title=title,
                price=price,
                list_price=parse_brl(_amount(card.select_one("s.andes-money-amount--previous"))),
                observed_at=observed_at,
                url=link,
                image_url=image,
                seller=seller.get_text(strip=True) if seller else None,
                raw=_review_signals(card),
            )
        )
    return out


def fetch(search_url: str, max_pages: int = 3, headless: bool = True) -> list[Observation]:
    from playwright.sync_api import sync_playwright  # optional dependency

    # raw timestamps are naive UTC (see Observation); never local time
    observed_at = datetime.now(UTC).replace(tzinfo=None)
    out: list[Observation] = []
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=headless)
        page = browser.new_page()
        for n in range(1, max_pages + 1):
            page.goto(f"{search_url}&page={n}")
            page.wait_for_load_state("networkidle")
            found = parse_listing(page.content(), observed_at)
            if not found:
                break
            out.extend(found)
        browser.close()
    return out
