"""Pay in the reader's currency, at fixed rates.

A fixed table keeps a run reproducible and offline; the brief states the date of the rates.
"""

from datetime import date

AS_OF = "2026-12-11"  # European Central Bank reference rates, read from api.frankfurter.dev
PER_USD = {"USD": 1.0, "INR": 92.42, "GBP": 0.77177, "EUR": 0.92421}
CURRENCIES = tuple(PER_USD)
# What Adzuna's salary figures are in, for the countries the table can convert.
EURO_COUNTRIES = ("at", "be", "de", "es", "fr", "it", "nl")
CURRENCY_OF = {"in": "INR", "us": "USD", "gb": "GBP"} | dict.fromkeys(EURO_COUNTRIES, "EUR")
SYMBOLS = {"USD": "$", "GBP": "£", "EUR": "€"}


def money(value: float, code: str) -> str:
    """Rupees are read in lakhs; the others in whole units. An unknown currency has no symbol."""
    if code == "INR":
        return f"₹{value / 100_000:.1f} lakh"
    return f"{SYMBOLS.get(code, '')}{value:,.0f}"


def rate(source: str, target: str) -> float:
    """Units of the target currency for one unit of the source."""
    return PER_USD[target] / PER_USD[source]


def converted_note(as_of: str) -> str:
    day = date.fromisoformat(as_of)
    return f"converted at fixed rates as of {day.day} {day:%b %Y}"
