"""Shopee Affiliate Open API (GraphQL) -> Observations.

Requests are signed with SHA256(app_id + timestamp + payload + secret). Signing and
parsing are pure functions, tested without network access.
"""

from __future__ import annotations

import hashlib
import json
import os
import time
from datetime import UTC, datetime
from decimal import Decimal

import requests

from price_tracker.models import Observation, parse_brl

SOURCE = "shopee"
DEFAULT_URL = "https://open-api.affiliate.shopee.com.br/graphql"
FIELDS = [
    "itemId",
    "productName",
    "priceMin",
    "priceDiscountRate",
    "productLink",
    "imageUrl",
    "shopName",
    "sales",  # Int32: units sold
    "ratingStar",  # String ("4.8"): the PRODUCT's rating (not the shop's)
]
QUERY = """
query ($sortType: Int, $page: Int, $limit: Int, $productCatId: Int) {
  productOfferV2(sortType: $sortType, page: $page, limit: $limit, productCatId: $productCatId) {
    nodes { %s }
    pageInfo { page limit hasNextPage }
  }
}
"""


def build_payload(page: int, limit: int, sort_type: int = 2, category: int | None = None) -> str:
    variables = {"sortType": sort_type, "page": page, "limit": limit, "productCatId": category}
    body = {
        "query": QUERY % " ".join(FIELDS),
        "variables": {k: v for k, v in variables.items() if v is not None},
    }
    return json.dumps(body, separators=(",", ":"))


def sign(app_id: str, secret: str, payload: str, timestamp: int) -> dict[str, str]:
    signature = hashlib.sha256(f"{app_id}{timestamp}{payload}{secret}".encode()).hexdigest()
    auth = f"SHA256 Credential={app_id}, Timestamp={timestamp}, Signature={signature}"
    return {
        "Authorization": auth,
        "Content-Type": "application/json",
    }


def _rating(value: object) -> float | None:
    """`ratingStar` arrives as a string. Only a finite number from 0 to 5 is a rating."""
    if isinstance(value, bool) or not isinstance(value, str | int | float):
        return None
    try:
        number = float(value)
    except ValueError:
        return None
    return number if 0 <= number <= 5 else None  # NaN fails both comparisons


def _units_sold(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


def _quality_signals(node: dict) -> dict:
    """Same keys the Mercado Livre parser uses (`rating`, `sold_min`), so consumers read one shape.

    `sales` is the units sold to date (exact, unlike Mercado Livre's lower bound). Anything missing
    or malformed is left out: no signal is better than an invented one.
    """
    out: dict = {}
    rating = _rating(node.get("ratingStar"))
    if rating is not None:
        out["rating"] = rating
    sold = _units_sold(node.get("sales"))
    if sold is not None:
        out["sold_min"] = sold
    return out


def parse_nodes(nodes: list[dict], observed_at: datetime) -> list[Observation]:
    out = []
    for n in nodes:
        price = parse_brl(n.get("priceMin"))
        if price is None:
            continue
        discount = Decimal(str(n.get("priceDiscountRate") or 0))
        list_price = (
            (price / (1 - discount / 100)).quantize(Decimal("0.01")) if 0 < discount < 100 else None
        )
        out.append(
            Observation(
                source=SOURCE,
                product_id=str(n["itemId"]),
                title=n.get("productName", ""),
                price=price,
                list_price=list_price,
                observed_at=observed_at,
                url=n.get("productLink"),
                image_url=n.get("imageUrl"),
                seller=n.get("shopName"),
                raw={**n, **_quality_signals(n)},
            )
        )
    return out


def fetch(pages: int = 1, limit: int = 50, category: int | None = None) -> list[Observation]:
    app_id, secret = os.environ["SHOPEE_APP_ID"], os.environ["SHOPEE_SECRET"]
    url = os.getenv("SHOPEE_URL", DEFAULT_URL)
    # raw timestamps are naive UTC (see Observation); never local time
    observed_at = datetime.now(UTC).replace(tzinfo=None)
    out: list[Observation] = []
    for page in range(1, pages + 1):
        payload = build_payload(page, limit, category=category)
        resp = requests.post(
            url, headers=sign(app_id, secret, payload, int(time.time())), data=payload, timeout=30
        )
        resp.raise_for_status()
        body = resp.json()
        if body.get("errors"):
            raise RuntimeError(f"Shopee API error: {body['errors']}")
        nodes = body["data"]["productOfferV2"]["nodes"]
        if not nodes:
            break
        out.extend(parse_nodes(nodes, observed_at))
    return out
