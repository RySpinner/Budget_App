import pytest

from budget.money import cents_from_typed, display_dollars, format_cents, parse_cents


@pytest.mark.parametrize("text, cents", [
    ("$38.64 ", 3864), ("1,023.99", 102399), ("-15.25", -1525), ("(15.25)", -1525),
    ("$-0.01", -1), ("12", 1200), ("0.10", 10),
])
def test_parse_cents(text, cents):
    assert parse_cents(text) == cents


@pytest.mark.parametrize("bad", ["", "abc", "1.005", "$"])
def test_parse_cents_rejects_bad_input(bad):
    with pytest.raises(ValueError):
        parse_cents(bad)


def test_format_cents():
    assert format_cents(123456) == "$1,234.56"
    assert format_cents(-500) == "-$5.00"
    assert format_cents(7) == "$0.07"


def test_format_plain_round_trips():
    from budget.money import format_plain
    for cents in [0, 5, 1234, -1525, 102399]:
        assert parse_cents(format_plain(cents)) == cents
    assert format_plain(-500) == "-5.00"


def test_display_dollars_and_back_is_exact():
    """Showing an amount and reading it back never moves it by a cent, also where floats are inexact."""
    for cents in [*range(-20_000, 20_001), 110, 1_000_10, 123_456_789_01, 999_999_999_999_99]:
        assert cents_from_typed(display_dollars(cents)) == cents
    assert display_dollars(None) is None


@pytest.mark.parametrize("empty", [None, float("nan")])
def test_empty_typed_amount(empty):
    assert cents_from_typed(empty) is None


def test_typed_zero_is_not_empty():
    assert cents_from_typed(0.0) == 0


@pytest.mark.parametrize("bad", [1.005, 0.1 + 0.2, 1e13, float("inf")])
def test_typed_amount_is_rejected_not_rounded(bad):
    with pytest.raises(ValueError):
        cents_from_typed(bad)
