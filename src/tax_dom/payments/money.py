"""Conversion between dollar strings of the API and the integer cents used everywhere else."""

import re
from decimal import Decimal

# No sign, exponent, spaces, separators or leading zeros. Twelve digits keep the total of the
# largest request far below the BIGINT limit.
AMOUNT_PATTERN = r"^(0|[1-9][0-9]{0,11})(\.[0-9]{1,2})?$"


def parse_amount(value: object) -> int:
    """Return the amount in cents; raise ``ValueError`` unless it is a positive dollar string."""
    # fullmatch, because "$" alone would accept a trailing newline.
    if not isinstance(value, str) or re.fullmatch(AMOUNT_PATTERN, value) is None:
        raise ValueError(
            "must be a string with up to 12 digits and at most 2 decimal places, like '1200.75'"
        )
    cents = int(Decimal(value) * 100)
    if cents == 0:
        raise ValueError("must be greater than zero")
    return cents


def format_amount(cents: int) -> str:
    """Return the amount in dollars, always with two decimal places."""
    return f"{Decimal(cents) / 100:.2f}"
