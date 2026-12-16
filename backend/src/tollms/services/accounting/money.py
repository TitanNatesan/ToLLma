"""Money math for canonical accounting (Decimal USD <-> integer micro-USD)."""

from __future__ import annotations

from decimal import ROUND_CEILING, Decimal

MICROS_PER_USD = Decimal(1_000_000)
MICRO_USD = Decimal("0.000001")


def usd_to_micros(amount: Decimal | float | int | str | None) -> int:
    """USD -> integer micro-USD rounded UP (never under-reserve a sub-micro amount)."""
    if amount is None:
        return 0
    try:
        value = Decimal(str(amount)) * MICROS_PER_USD
    except Exception:
        return 0
    return max(0, int(value.to_integral_value(rounding=ROUND_CEILING)))


def micros_to_usd_str(micros: int) -> str:
    """USD decimal string with at least 2 fractional digits (micro precision kept)."""
    text = format(Decimal(int(micros or 0)) / MICROS_PER_USD, "f")
    if "." not in text:
        return text + ".00"
    whole, frac = text.split(".", 1)
    if len(frac) < 2:
        frac += "0" * (2 - len(frac))
    return f"{whole}.{frac}"


def as_decimal(value: Decimal | float | int | str | None) -> Decimal | None:
    if value is None:
        return None
    if isinstance(value, Decimal):
        return value
    return Decimal(str(value))


def decimal_str(value: Decimal | None) -> str | None:
    if value is None:
        return None
    return str(value)
