"""Parsers, one module per institution. cards.parser_key picks one by name.

To add an issuer: create budget/parsers/<issuer>.py with a
`parse(text: str) -> list[ParsedRow]` function, register it below, and add
tests/test_parser_<issuer>.py with a fake sample CSV in tests/fixtures/<issuer>/.
"""

from collections.abc import Callable

from budget.parsers import amex, apple_card, bcu, capital_one, chase, citi, sofi
from budget.parsers.base import ParsedRow

PARSERS: dict[str, Callable[[str], list[ParsedRow]]] = {
    "citi": citi.parse,
    "chase": chase.parse,
    "bcu": bcu.parse,
    "amex": amex.parse,
    "sofi": sofi.parse,
    "capital-one": capital_one.parse,
    "apple-card": apple_card.parse,
}

# Banks that may reword a transaction between exports. The importer recognises
# their rows by date, amount and running balance before looking at the
# description. The value is the raw_row column that holds the running balance.
BALANCE_COLUMNS: dict[str, str] = {
    "sofi": sofi.BALANCE_COLUMN,
}


def get_parser(parser_key: str) -> Callable[[str], list[ParsedRow]]:
    try:
        return PARSERS[parser_key]
    except KeyError:
        raise ValueError(f"No parser named {parser_key!r}. Known parsers: {sorted(PARSERS)}") from None
