import pytest

from tax_dom.payments.money import format_amount, parse_amount


@pytest.mark.parametrize(
    ("value", "cents"),
    [
        ("300", 30_000),
        ("5800.5", 580_050),
        ("1200.75", 120_075),
        ("0.50", 50),
        ("0.01", 1),
        ("999999999999.99", 99_999_999_999_999),
        # Each of these loses a cent when computed as int(float(value) * 100).
        ("0.29", 29),
        ("1.15", 115),
    ],
)
def test_parse_amount_valid_string_returns_exact_cents(value: str, cents: int) -> None:
    assert parse_amount(value) == cents


@pytest.mark.parametrize(
    "value",
    [
        "", "0", "0.00", "-5", "+5", ".5", "5.", "1.234", "007", "1,000", " 5 ", "5\n",
        "1e3", "NaN", "Infinity", "\u0665", "1000000000000", 300, 12.5, True, None,
    ],
)  # fmt: skip
def test_parse_amount_invalid_value_fails(value: object) -> None:
    with pytest.raises(ValueError, match="must be"):
        parse_amount(value)


@pytest.mark.parametrize(
    ("cents", "text"),
    [(1, "0.01"), (30_000, "300.00"), (100_000_000_000_000_000, "1" + "0" * 15 + ".00")],
)
def test_format_amount_returns_two_decimal_places(cents: int, text: str) -> None:
    assert format_amount(cents) == text
