import hashlib
import json
from datetime import datetime
from decimal import Decimal
from pathlib import Path

import duckdb
import pytest

from price_tracker.models import parse_brl
from price_tracker.sources import mercadolivre, shopee, synthetic
from price_tracker.store import load

FIXTURES = Path(__file__).parent / "fixtures"
T = datetime(2026, 10, 31, 9)


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("R$ 1.299,90", "1299.90"),
        ("649,95", "649.95"),
        ("189", "189.00"),
        (149.9, "149.90"),
        ("", None),
        ("abc", None),
        (None, None),
    ],
)
def test_parse_brl(raw, expected):
    assert parse_brl(raw) == (Decimal(expected) if expected else None)


def test_mercadolivre_listing_parser():
    html = (FIXTURES / "mercadolivre_listing.html").read_text(encoding="utf-8")
    obs = mercadolivre.parse_listing(html, T)

    assert len(obs) == 2  # sponsored card without price is skipped
    fryer, phones = obs
    assert fryer.product_id == "MLB19876543"
    assert fryer.url == "https://www.mercadolivre.com.br/fritadeira-air-fryer/p/MLB-19876543"
    assert fryer.price == Decimal("649.95")
    assert fryer.list_price == Decimal("1299.90")
    assert fryer.image_url == "https://http2.mlstatic.com/a.webp"  # lazy-load placeholder resolved
    assert fryer.seller == "Loja Acme"
    assert phones.product_id == "MLB24681357"
    assert phones.list_price is None


def test_shopee_signature_matches_spec():
    payload = shopee.build_payload(page=1, limit=10)
    headers = shopee.sign("123", "s3cr3t", payload, 1_700_000_000)
    expected = hashlib.sha256(f"1231700000000{payload}s3cr3t".encode()).hexdigest()
    assert headers["Authorization"].endswith(f"Signature={expected}")
    assert json.loads(payload)["variables"] == {"sortType": 2, "page": 1, "limit": 10}


def test_shopee_parse_derives_list_price_from_discount():
    nodes = [
        {
            "itemId": 42,
            "productName": "Mouse",
            "priceMin": "80.00",
            "priceDiscountRate": 20,
            "productLink": "https://shopee.com.br/x",
            "shopName": "Shop",
        },
        {"itemId": 43, "productName": "Broken", "priceMin": None},
    ]
    (obs,) = shopee.parse_nodes(nodes, T)
    assert obs.product_id == "42"
    assert obs.list_price == Decimal("100.00")


def test_synthetic_is_deterministic():
    a = synthetic.generate(n_products=5, days=10)
    b = synthetic.generate(n_products=5, days=10)
    assert a == b and len(a) == 5 * 10 * 2


def test_load_is_idempotent(tmp_path):
    db = tmp_path / "p.duckdb"
    obs = synthetic.generate(n_products=3, days=5)
    assert load(db, obs) == len(obs)
    assert load(db, obs) == 0
    with duckdb.connect(str(db)) as con:
        assert con.execute("select count(*) from raw.price_observations").fetchall()[0][0] == len(
            obs
        )
