"""Mercado Livre search-result pages -> Observations.

Parsing is a pure function over HTML, so it is unit-tested against a saved fixture.
Fetching uses Playwright (optional extra `[scrape]`) because listings render client-side.
Respect the site's terms of use and rate limits; this collector is meant for small,
personal-scale monitoring.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from urllib.parse import parse_qs, unquote, urlparse

from bs4 import BeautifulSoup

from price_tracker.models import Observation, parse_brl

SOURCE = "mercadolivre"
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
    out: dict = {}
    rating = _rating(accessible, labels[0] if labels else None)
    if rating is not None:
        out["rating"] = rating
    sold = _sold_min(accessible) or _sold_min(" ".join(labels[1:]))
    if sold is not None:
        out["sold_min"] = sold
    return out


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


def parse_listing(html: str, observed_at: datetime) -> list[Observation]:
    soup = BeautifulSoup(html, "html.parser")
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
