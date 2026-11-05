"""Deterministic synthetic price history, so the whole pipeline runs without scraping.

Each product follows a random walk around a base price, with three behaviours that the
analytics layer must tell apart:

* honest sales     - price really drops below its recent level for a few days;
* fake discounts   - the store inflates the "was" price while the real price stays flat
                     (the classic "de R$ 999 por R$ 499" that was always R$ 499);
* bait-and-switch  - price is raised shortly before a "sale" back to the normal level.
"""

from __future__ import annotations

import random
from datetime import datetime, timedelta
from decimal import Decimal

from price_tracker.models import Observation

SOURCE = "synthetic"
CATEGORIES = {
    "Headphones": (120, 900),
    "Air fryer": (250, 800),
    "Smartphone": (900, 4500),
    "Running shoes": (180, 700),
    "Coffee maker": (150, 1200),
    "Monitor 27in": (900, 2500),
}
BRANDS = ["Acme", "Nimbus", "Orion", "Vega", "Lumen", "Atlas", "Kappa"]


def _money(x: float) -> Decimal:
    return Decimal(f"{max(x, 1):.2f}")


def generate(
    n_products: int = 60, days: int = 90, end: datetime | None = None, seed: int = 7
) -> list[Observation]:
    rng = random.Random(seed)
    end = end or datetime(2026, 10, 31, 12)
    start = end - timedelta(days=days - 1)
    out: list[Observation] = []

    for i in range(n_products):
        category = rng.choice(list(CATEGORIES))
        low, high = CATEGORIES[category]
        base = rng.uniform(low, high)
        title = f"{rng.choice(BRANDS)} {category} {rng.choice(['Pro', 'Max', 'Lite', 'X', 'S'])}"
        pid = f"SYN{i:04d}"
        behaviour = rng.choices(
            ["stable", "honest_sale", "fake_discount", "bait_switch"], [0.55, 0.2, 0.15, 0.1]
        )[0]
        event_day = rng.randint(days // 2, days - 3)
        if behaviour == "honest_sale" and i % 2 == 0:
            event_day = days - 2  # some sales are still running on the last day (demo alerts)
        price = base
        for d in range(days):
            day = start + timedelta(days=d)
            price = max(base * 0.8, min(base * 1.2, price * (1 + rng.gauss(0, 0.01))))
            shown, was = price, None
            in_event = event_day <= d < event_day + rng.randint(3, 6)
            if behaviour == "honest_sale" and in_event:
                shown = price * rng.uniform(0.65, 0.8)
                was = price
            elif behaviour == "fake_discount" and d >= event_day:
                was = price * rng.uniform(1.6, 2.0)  # inflated "was" price, same real price
            elif behaviour == "bait_switch":
                if event_day - 10 <= d < event_day:
                    shown = price * 1.3  # raise first...
                elif in_event:
                    shown, was = price * 0.98, price * 1.3  # ...then "discount" back to normal
            # every 10th product is renamed by its store mid-period (exercises the SCD2 dim)
            shown_title = f"{title} (2026 model)" if i % 10 == 0 and d >= days // 3 else title
            for hour in (9, 21):  # two observations per day
                out.append(
                    Observation(
                        source=SOURCE,
                        product_id=pid,
                        title=shown_title,
                        price=_money(shown * (1 + rng.gauss(0, 0.002))),
                        list_price=_money(was) if was else None,
                        observed_at=day.replace(hour=hour),
                        url=f"https://example.com/p/{pid}",
                        seller=f"Store {i % 9}",
                        raw={"behaviour": behaviour},
                    )
                )
    return out
