"""Fetchers must stamp raw observations as naive UTC, whatever the machine's timezone."""

import sys
import time
import types
from datetime import UTC, datetime, timedelta

import pytest

from price_tracker.sources import mercadolivre, shopee


@pytest.fixture
def far_east_timezone(monkeypatch):
    """Local time is UTC+9 (no DST), so a local-time stamp would be 9h off UTC."""
    monkeypatch.setenv("TZ", "Asia/Tokyo")
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()


def _assert_is_utc_now(stamp: datetime):
    assert stamp.tzinfo is None  # DuckDB `timestamp` is naive; the convention is "naive = UTC"
    utc_now = datetime.now(UTC).replace(tzinfo=None)
    assert abs(utc_now - stamp) < timedelta(seconds=30)


def test_shopee_fetch_stamps_naive_utc(monkeypatch, far_east_timezone):
    monkeypatch.setenv("SHOPEE_APP_ID", "test-app")
    monkeypatch.setenv("SHOPEE_SECRET", "test-secret")

    class Resp:
        def raise_for_status(self):
            pass

        def json(self):
            node = {"itemId": 1, "productName": "Mouse", "priceMin": "80.00"}
            return {"data": {"productOfferV2": {"nodes": [node]}}}

    monkeypatch.setattr(shopee.requests, "post", lambda *a, **k: Resp())
    (obs,) = shopee.fetch(pages=1)
    _assert_is_utc_now(obs.observed_at)


def test_mercadolivre_fetch_stamps_naive_utc(monkeypatch, far_east_timezone):
    html = """
    <div class="poly-card"><h3><a class="poly-component__title"
      href="https://www.mercadolivre.com.br/x/p/MLB1">Item</a></h3>
      <div class="poly-price__current"><span class="andes-money-amount"><span
        class="andes-money-amount__fraction">10</span></span></div></div>"""

    class Page:
        def __init__(self):
            self.visited = 0

        def goto(self, url):
            self.visited += 1

        def wait_for_load_state(self, state):
            pass

        def content(self):
            return html if self.visited == 1 else ""

    class Browser:
        def new_page(self):
            return Page()

        def close(self):
            pass

    class Playwright:
        chromium = types.SimpleNamespace(launch=lambda headless: Browser())

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    fake = types.ModuleType("playwright.sync_api")
    fake.sync_playwright = lambda: Playwright()
    monkeypatch.setitem(sys.modules, "playwright", types.ModuleType("playwright"))
    monkeypatch.setitem(sys.modules, "playwright.sync_api", fake)

    (obs,) = mercadolivre.fetch("https://lista.mercadolivre.com.br/x?a=b", max_pages=2)
    _assert_is_utc_now(obs.observed_at)
