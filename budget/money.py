"""Converting between bank text, integer cents and what the screen shows.

Whole cents are the smallest unit of money, and every calculation uses them.
A float only ever appears at the edge of the screen: `display_dollars` makes
one for a table to show, and `cents_from_typed` turns one typed into a table
back into cents. Never add, compare or store the floats themselves.
"""

import math
from decimal import Decimal, InvalidOperation


def parse_cents(text: str) -> int:
    """Turn bank text like "$1,234.56 ", "-25.00" or "(25.00)" into cents.

    Raises ValueError if the text isn't a money amount or has fractions of a cent.
    """
    cleaned = text.strip().replace("$", "").replace(",", "").replace(" ", "")
    negative = False
    if cleaned.startswith("(") and cleaned.endswith(")"):
        negative, cleaned = True, cleaned[1:-1]
    if cleaned.startswith("-"):
        negative, cleaned = not negative, cleaned[1:]
    try:
        value = Decimal(cleaned)
    except InvalidOperation:
        raise ValueError(f"Not a money amount: {text!r}") from None
    cents = value * 100
    if cents != cents.to_integral_value():
        raise ValueError(f"Amount has fractions of a cent: {text!r}")
    return -int(cents) if negative else int(cents)


def display_dollars(cents: int | None) -> float | None:
    """12345 -> 123.45, for a table to show and sort. Display only: do no arithmetic on the result."""
    return None if cents is None else cents / 100


def cents_from_typed(dollars: float | None) -> int | None:
    """Turn a number from an editable table into cents: 123.45 -> 12345, an empty cell -> None.

    Reads the number's digits as text, so nothing is rounded.
    Raises ValueError if it has fractions of a cent.
    """
    if dollars is None or math.isnan(dollars):
        return None
    if abs(dollars) >= 1e13:   # above this, a float can't hold every cent
        raise ValueError(f"Amount is too large: {dollars}")
    return parse_cents(repr(float(dollars)))


def format_cents(cents: int) -> str:
    """12345 -> "$123.45", -500 -> "-$5.00"."""
    sign = "-" if cents < 0 else ""
    dollars, rem = divmod(abs(cents), 100)
    return f"{sign}${dollars:,}.{rem:02d}"


def format_plain(cents: int) -> str:
    """12345 -> "123.45", -500 -> "-5.00" (for editable amount fields)."""
    sign = "-" if cents < 0 else ""
    dollars, rem = divmod(abs(cents), 100)
    return f"{sign}{dollars}.{rem:02d}"
