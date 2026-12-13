"""Money helpers. Money is always an integer number of minor units plus an ISO-4217 currency code."""
from __future__ import annotations

from decimal import ROUND_HALF_EVEN, Decimal

MINOR_UNITS = {"USD": 2, "EUR": 2, "GBP": 2, "JPY": 0, "INR": 2, "CAD": 2, "AUD": 2}


def exponent(currency: str) -> int:
    try:
        return MINOR_UNITS[currency.upper()]
    except KeyError as e:
        raise ValueError(f"unsupported currency {currency}") from e


def to_minor(amount: str | int | Decimal, currency: str) -> int:
    """Parse a decimal string like '250.00' into minor units exactly. Floats are rejected."""
    if isinstance(amount, float):
        raise TypeError("floats are not accepted for money")
    d = Decimal(str(amount))
    q = d.scaleb(exponent(currency))
    if q != q.to_integral_value():
        raise ValueError(f"{amount} has more precision than {currency} allows")
    return int(q.to_integral_value(rounding=ROUND_HALF_EVEN))


def format_minor(minor: int, currency: str) -> str:
    e = exponent(currency)
    d = Decimal(minor).scaleb(-e)
    sym = {"USD": "$", "EUR": "€", "GBP": "£"}.get(currency.upper(), "")
    return f"{sym}{d:,.{e}f}" if sym else f"{d:,.{e}f} {currency.upper()}"
