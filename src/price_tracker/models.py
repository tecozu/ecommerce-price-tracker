"""Common record every source produces, plus Brazilian price parsing."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal, InvalidOperation


@dataclass(frozen=True)
class Observation:
    """One price seen for one product at one moment, from one source."""

    source: str
    product_id: str
    title: str
    price: Decimal
    observed_at: datetime
    list_price: Decimal | None = None  # the "was" price the store shows next to the price
    url: str | None = None
    image_url: str | None = None
    seller: str | None = None
    raw: dict = field(default_factory=dict, compare=False)


_BRL = re.compile(r"[^\d,.\-]")


def parse_brl(value: str | float | int | Decimal | None) -> Decimal | None:
    """'R$ 1.299,90' -> Decimal('1299.90'); also accepts plain numbers. None if unparseable."""
    if value is None:
        return None
    if isinstance(value, Decimal):
        return value
    if isinstance(value, int | float):
        return Decimal(str(value)).quantize(Decimal("0.01"))
    text = _BRL.sub("", value.strip())
    if not text:
        return None
    if "," in text:  # Brazilian format: '.' groups thousands, ',' is the decimal mark
        text = text.replace(".", "").replace(",", ".")
    try:
        return Decimal(text).quantize(Decimal("0.01"))
    except InvalidOperation:
        return None
