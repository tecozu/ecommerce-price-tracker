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


def test_ml_whole_reais_price_with_thousands_separator():
    """Regression: 'R$ 1.780' (no cents span) must be 1780.00, not 1.78."""
    from datetime import datetime

    from price_tracker.sources.mercadolivre import parse_listing

    html = """
    <div class="poly-card"><h3><a class="poly-component__title"
      href="https://www.mercadolivre.com.br/x/p/MLB78270054?pdp_filters=deal">Celular X</a></h3>
      <div class="poly-component__price">
        <s class="andes-money-amount andes-money-amount--previous"><span
          class="andes-money-amount__fraction">3.799</span></s>
        <div class="poly-price__current"><span class="andes-money-amount"><span
          class="andes-money-amount__fraction">1.780</span></span></div>
      </div></div>"""
    (obs,) = parse_listing(html, datetime(2026, 12, 26))
    assert str(obs.price) == "1780.00"
    assert str(obs.list_price) == "3799.00"
    assert obs.product_id == "MLB78270054"


_ML = "https://www.mercadolivre.com.br"


@pytest.mark.parametrize(
    "link, expected",
    [
        # catalog id (/p/) wins: stable across sellers
        (f"{_ML}/x/p/MLB78270054?pdp_filters=deal%3AMLB1599405-1", "MLB78270054"),
        # user-product ids (MLBU) must not fall through to the deal-filter id in the query string
        (f"{_ML}/x/up/MLBU6166212126?pdp_filters=deal%3AMLB1599405-1", "MLBU6166212126"),
        # legacy listing url
        ("https://produto.mercadolivre.com.br/MLB-19876543-air-fryer-_JM", "MLB19876543"),
    ],
)
def test_ml_product_id_ignores_query_string(link, expected):
    assert mercadolivre.product_id_from(link, "t") == expected


# --- rating and units sold on the /ofertas card (markup from a real capture, text made up) ---


def _card(review_html: str) -> str:
    return f"""
    <div class="poly-card"><h3><a class="poly-component__title"
      href="https://www.mercadolivre.com.br/x/p/MLB111">Item</a></h3>
      {review_html}
      <div class="poly-price__current"><span class="andes-money-amount__fraction">100</span></div>
    </div>"""


def _review(rating: str | None, sold: str | None, hidden: str) -> str:
    labels = ""
    if rating:
        labels += f'<span class="polylabel-label">{rating}</span> '
    if sold:
        labels += f'<span class="polylabel-label">| {sold}</span>'
    return (
        f'<span class="poly-component__review-compacted" aria-hidden="true">{labels}</span>'
        f'<span class="andes-visually-hidden">{hidden}</span>'
    )


def _parse_one(review_html: str):
    (obs,) = mercadolivre.parse_listing(_card(review_html), datetime(2026, 12, 28))
    return obs


def test_rating_and_units_sold_go_into_raw():
    obs = _parse_one(
        _review(
            "4.9",
            "+10mil vendidos",
            "Classificação 4.9 de 5 estrelas. Mais de 10mil produtos vendidos.",
        )
    )
    assert obs.raw == {"rating": "4.9", "sold_min": 10000}
    assert obs.price == Decimal("100.00")  # the price path is untouched


@pytest.mark.parametrize(
    ("sold_text", "expected"),
    [
        ("Mais de 100 produtos vendidos.", 100),
        ("Mais de 10mil produtos vendidos.", 10000),
        ("Mais de 1,5mil produtos vendidos.", 1500),
        ("Mais de 1M produtos vendidos.", 1000000),
        ("Mais de 2.500 produtos vendidos.", 2500),
    ],
)
def test_units_sold_lower_bound_formats(sold_text, expected):
    obs = _parse_one(_review(None, "x", sold_text))
    assert obs.raw == {"sold_min": expected}


def test_a_card_with_only_units_sold_has_no_rating():
    obs = _parse_one(_review(None, "+100 vendidos", "Mais de 100 produtos vendidos."))
    assert obs.raw == {"sold_min": 100}


def test_a_card_without_any_review_block_has_an_empty_raw():
    assert _parse_one("").raw == {}


@pytest.mark.parametrize("hidden", ["Classificação 7.2 de 5 estrelas.", "Classificação x de 5."])
def test_an_out_of_range_or_garbled_rating_is_dropped_not_guessed(hidden):
    obs = _parse_one(_review("7.2", None, hidden))
    assert "rating" not in obs.raw


def test_rating_is_read_from_the_accessible_text_when_the_visible_label_changes():
    obs = _parse_one(_review("★", None, "Classificação 4.5 de 5 estrelas."))
    assert obs.raw == {"rating": "4.5"}


# --- JSON-first parsing: the offers page embeds its items as JSON (synthetic fixture) ---------

OFFERS_JSON = FIXTURES / "mercadolivre_offers_json.html"
T2 = datetime(2026, 12, 28)


def _json_obs():
    return mercadolivre.parse_listing(OFFERS_JSON.read_text(encoding="utf-8"), T2)


def test_json_items_are_parsed_and_incomplete_ones_skipped():
    obs = _json_obs()
    assert [o.title for o in obs] == ["Fone Bluetooth X", "Cafeteira Y", "Patrocinado Z"]


def test_json_prices_are_exact_decimals_including_cents():
    fone, cafe, _ = _json_obs()
    assert (fone.price, fone.list_price) == (Decimal("1780.00"), Decimal("3799.00"))
    assert (cafe.price, cafe.list_price) == (Decimal("645.90"), Decimal("1855.71"))
    assert all(isinstance(o.price, Decimal) for o in _json_obs())


def test_json_product_ids_follow_the_same_rule_as_the_html_parser():
    fone, cafe, ad = _json_obs()
    assert (fone.product_id, cafe.product_id, ad.product_id) == ("MLB111", "MLB2222", "MLB333")


def test_json_url_drops_the_fragment_and_resolves_the_ad_redirect():
    fone, _, ad = _json_obs()
    assert (
        fone.url
        == "https://www.mercadolivre.com.br/loja-fone-bluetooth/p/MLB111?pdp_filters=deal%3AMLB1599405-1"
    )
    assert ad.url == "https://www.mercadolivre.com.br/patrocinado-z/p/MLB333"


def test_json_image_url_is_rebuilt_from_the_card_template():
    fone, cafe, _ = _json_obs()
    assert (
        fone.image_url
        == "https://http2.mlstatic.com/D_Q_NP_2X_900001-MLB1_012026-AB-fone-bluetooth-x.webp"
    )
    assert cafe.image_url == "https://http2.mlstatic.com/D_Q_NP_2X_900002-MLB1_012026-AB.webp"


def test_json_seller_is_the_visible_text_without_icon_placeholders():
    fone, cafe, _ = _json_obs()
    assert fone.seller == "Loja Teste"
    assert cafe.seller == "ACME por Mercado Livre"


def test_json_raw_carries_rating_sold_discount_and_the_sponsored_flag():
    fone, cafe, ad = _json_obs()
    assert fone.raw == {"rating": "4.9", "sold_min": 10000, "discount_pct": 53}
    assert cafe.raw == {"discount_pct": 65}
    assert ad.raw == {"sponsored": True}


def test_paging_is_read_from_the_embedded_json():
    paging = mercadolivre.parse_paging(OFFERS_JSON.read_text(encoding="utf-8"))
    assert paging == mercadolivre.Paging(limit=48, offset=0, total=12708, primary_results=1000)
    assert paging.has_next is True
    assert mercadolivre.Paging(48, 960, 12708, 1000).has_next is False


def test_paging_is_none_when_there_is_no_embedded_json():
    assert mercadolivre.parse_paging("<html><body>nothing</body></html>") is None


_HTML_CARD = """<div class="poly-card"><a class="poly-component__title"
  href="https://www.mercadolivre.com.br/x/p/MLB999">Do HTML</a>
  <div class="poly-price__current">
    <span class="andes-money-amount__fraction">50</span></div></div>"""


@pytest.mark.parametrize(
    "script",
    [
        "",  # no script at all
        '<script id="__NORDIC_RENDERING_CTX__">_n.ctx.r={not json};</script>',
        '<script id="__NORDIC_RENDERING_CTX__">_n.ctx.r={"appProps": {}};</script>',
        '<script id="__NORDIC_RENDERING_CTX__">_n.ctx.r={"appProps":{"pageProps":{"data":'
        '{"items": []}}}};</script>',
    ],
)
def test_without_usable_json_the_html_cards_are_used(script):
    (obs,) = mercadolivre.parse_listing(script + _HTML_CARD, T2)
    assert (obs.title, obs.price, obs.product_id) == ("Do HTML", Decimal("50.00"), "MLB999")


def test_when_json_is_usable_the_html_cards_are_not_read_twice():
    html = OFFERS_JSON.read_text(encoding="utf-8") + _HTML_CARD
    assert "Do HTML" not in [o.title for o in mercadolivre.parse_listing(html, T2)]


# --- rating and units sold from the Shopee affiliate API (checked on the BR API, 2026-12-30) ---


def test_shopee_query_asks_for_units_sold_and_rating():
    body = json.loads(shopee.build_payload(page=1, limit=10))
    assert "sales" in body["query"] and "ratingStar" in body["query"]


def _node(**over):
    base = {"itemId": 7, "productName": "Fone", "priceMin": "50.00", "priceDiscountRate": 0}
    return {**base, **over}


def test_shopee_raw_carries_rating_and_units_sold_under_the_same_keys_as_mercadolivre():
    # the API sends `sales` as an int and `ratingStar` as a STRING
    (obs,) = shopee.parse_nodes([_node(sales=13022, ratingStar="4.8")], T)
    assert obs.raw["rating"] == 4.8 and obs.raw["sold_min"] == 13022
    assert obs.raw["ratingStar"] == "4.8" and obs.raw["sales"] == 13022  # the node stays whole


@pytest.mark.parametrize("rating", [None, "", "abc", "7.5", "-1", "nan", True])
def test_shopee_unusable_rating_is_dropped_not_guessed(rating):
    (obs,) = shopee.parse_nodes([_node(sales=10, ratingStar=rating)], T)
    assert "rating" not in obs.raw and obs.raw["sold_min"] == 10


@pytest.mark.parametrize("sales", [None, -3, "12", 1.5, True])
def test_shopee_unusable_units_sold_are_dropped_not_guessed(sales):
    (obs,) = shopee.parse_nodes([_node(sales=sales, ratingStar="4.5")], T)
    assert "sold_min" not in obs.raw and obs.raw["rating"] == 4.5


def test_shopee_node_without_either_field_has_neither_key():
    (obs,) = shopee.parse_nodes([_node()], T)
    assert "rating" not in obs.raw and "sold_min" not in obs.raw
