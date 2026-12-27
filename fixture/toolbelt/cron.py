"""Cron expressions: minute, hour, day of month, month, day of week."""
from datetime import timedelta

MONTHS = {n: i for i, n in enumerate("JAN FEB MAR APR MAY JUN JUL AUG SEP OCT NOV DEC".split(), 1)}
DAYS = {n: i for i, n in enumerate("SUN MON TUE WED THU FRI SAT".split())}


def _parse_field(text, low, high, names=None):
    """Parse one field such as '*', '5', '1-5', '*/15', '10-40/10' or 'MON,WED' into a set of numbers."""
    def number(s):
        value = (names or {}).get(s.upper())
        if value is None:
            if not s.isdigit():
                raise ValueError(f"bad value '{s}' in cron field '{text}'")
            value = int(s)
        if not low <= value <= high:
            raise ValueError(f"{value} is outside {low}-{high}")
        return value

    out = set()
    for part in text.split(","):
        span, _, step = part.partition("/")
        if step and (not step.isdigit() or int(step) == 0):
            raise ValueError(f"bad step in '{part}'")
        if span == "*":
            first, last = low, high
        elif "-" in span:
            first, last = (number(s) for s in span.split("-", 1))
            if first > last:
                raise ValueError(f"range '{span}' runs backwards")
        else:
            first = number(span)
            last = high if step else first
        out.update(range(first, last + 1, int(step or 1)))
    return out


class Cron:
    """Sunday is 0 or 7. If day of month and day of week are both limited, a day matches when either one fits."""

    def __init__(self, expression):
        fields = expression.split()
        if len(fields) != 5:
            raise ValueError("a cron expression has five fields")
        minute, hour, dom, month, dow = fields
        self.minutes, self.hours = _parse_field(minute, 0, 59), _parse_field(hour, 0, 23)
        self.month_days = _parse_field(dom, 1, 31)
        self.months = _parse_field(month, 1, 12, MONTHS)
        self.week_days = {d % 7 for d in _parse_field(dow, 0, 7, DAYS)}
        self.any_month_day, self.any_week_day = dom == "*", dow == "*"

    def _day_matches(self, t):
        in_month = t.day in self.month_days
        in_week = (t.weekday() + 1) % 7 in self.week_days
        if self.any_month_day or self.any_week_day:
            return in_month and in_week
        return in_month or in_week

    def matches(self, t):
        return (t.minute in self.minutes and t.hour in self.hours and t.month in self.months
                and self._day_matches(t))

    def next_after(self, t):
        """First matching minute after `t`. Raises ValueError if there is none, as for 30 February."""
        t = t.replace(second=0, microsecond=0) + timedelta(minutes=1)
        limit = t + timedelta(days=366 * 8)  # 29 February can be eight years away
        while t < limit:
            if t.month not in self.months:
                t = t.replace(year=t.year + t.month // 12, month=t.month % 12 + 1, day=1, hour=0, minute=0)
            elif not self._day_matches(t):
                t = t.replace(hour=0, minute=0) + timedelta(days=1)
            elif t.hour not in self.hours:
                t = t.replace(minute=0) + timedelta(hours=1)
            elif t.minute not in self.minutes:
                t += timedelta(minutes=1)
            else:
                return t
        raise ValueError("this cron expression never matches")
