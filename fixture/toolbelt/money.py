"""Exact money amounts, stored as a whole number of the smallest unit."""
import re
from dataclasses import dataclass
from decimal import ROUND_HALF_EVEN, Decimal

DECIMALS = {"JPY": 0, "KRW": 0, "KWD": 3, "BHD": 3}  # every other currency has two


@dataclass(frozen=True)
class Money:
    units: int  # cents, paise, yen, fils ...
    currency: str

    @classmethod
    def parse(cls, text, currency):
        """Read '1,234.50'. More decimals than the currency has are an error, not rounded away."""
        places = DECIMALS.get(currency, 2)
        m = re.fullmatch(r"(-?)(\d{1,3}(?:,\d{3})+|\d+)(?:\.(\d+))?", text.strip())
        if not m or len(m[3] or "") > places:
            raise ValueError(f"'{text}' is not a valid {currency} amount")
        units = int(m[2].replace(",", "") + (m[3] or "").ljust(places, "0"))
        return cls(-units if m[1] else units, currency)

    def __str__(self):
        places = DECIMALS.get(self.currency, 2)
        whole, part = divmod(abs(self.units), 10 ** places)
        return f"{'-' if self.units < 0 else ''}{whole:,}{f'.{part:0{places}d}' if places else ''} {self.currency}"

    def __add__(self, other):
        if self.currency != other.currency:
            raise ValueError(f"cannot add {other.currency} to {self.currency}")
        return Money(self.units + other.units, self.currency)

    def percent(self, rate):
        """`rate` percent of this amount, rounded half to even."""
        exact = Decimal(self.units) * Decimal(str(rate)) / 100
        return Money(int(exact.quantize(Decimal(1), ROUND_HALF_EVEN)), self.currency)

    def split(self, weights):
        """Divide by whole-number weights without losing a single unit, also for negative amounts such as refunds.

        Leftover units go to the parts that were cut the most, earlier parts first.
        """
        total = sum(weights)
        if total <= 0 or min(weights) < 0:
            raise ValueError("weights must not be negative and must not all be zero")
        sign = -1 if self.units < 0 else 1
        exact = [divmod(abs(self.units) * w, total) for w in weights]
        parts = [whole for whole, _ in exact]
        left = abs(self.units) - sum(parts)
        for i in sorted(range(len(parts)), key=lambda i: -exact[i][1])[:left]:
            parts[i] += 1
        return [Money(sign * p, self.currency) for p in parts]
