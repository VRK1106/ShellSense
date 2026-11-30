"""Date and clock queries: today, days until/since a date, time in a city.

Pure and offline. City times use fixed offsets plus the DST-aware regions
already handled by conversion_parser.get_tz_offset (no tzdata needed).
"""
import datetime
import re

# city -> tz code understood by conversion_parser.get_tz_offset
CITY_TZ = {
    "london": "UK", "paris": "CE", "berlin": "CE", "madrid": "CE", "rome": "CE",
    "athens": "EE", "helsinki": "EE",
    "new york": "ET", "nyc": "ET", "toronto": "ET", "chicago": "CT",
    "denver": "MT", "los angeles": "PT", "la": "PT", "san francisco": "PT",
    "sydney": "AET", "melbourne": "AET",
    "tokyo": "JST", "seoul": "KST", "delhi": "IST", "mumbai": "IST",
    "bangalore": "IST", "bengaluru": "IST", "kolkata": "IST", "chennai": "IST",
    "india": "IST", "karachi": "PKT", "dhaka": "BDT", "dubai": "GST",
    "singapore": "SGT", "hong kong": "HKT", "beijing": "CST_CN", "shanghai": "CST_CN",
}
_FIXED = {"JST": 9.0, "KST": 9.0, "GST": 4.0, "SGT": 8.0, "HKT": 8.0, "CST_CN": 8.0}

_DATE_RE = r"(\d{4})-(\d{1,2})-(\d{1,2})"


def _fmt_days(n: int, direction: str) -> str:
    unit = "day" if abs(n) == 1 else "days"
    return f"{abs(n)} {unit} {direction}"


def _offset(code: str):
    if code in _FIXED:
        return _FIXED[code]
    from shellsense.services.conversion_parser import get_tz_offset
    return get_tz_offset(code)


def evaluate_date(query: str):
    """Return (handled, result). Never raises."""
    if not isinstance(query, str):
        return False, None
    q = re.sub(r"[?\s]+$", "", query.lower().strip())
    q = re.sub(r"^(what is|what's|whats|show|tell me)\s+", "", q)
    today = datetime.date.today()

    if q in ("today", "date", "todays date", "today's date", "the date", "current date",
             "what day is it", "day", "what day is today", "today date"):
        return True, today.strftime("%A, %d %B %Y")

    m = re.match(rf"^(?:days?\s+)?(until|till|to|since|from)\s+{_DATE_RE}$", q) or \
        re.match(rf"^days\s+(until|till|to|since|from)\s+{_DATE_RE}$", q)
    if m:
        try:
            target = datetime.date(int(m.group(2)), int(m.group(3)), int(m.group(4)))
        except ValueError:
            return True, "Invalid date. Use YYYY-MM-DD"
        delta = (target - today).days
        if delta == 0:
            return True, "Today"
        return True, _fmt_days(delta, "to go") if delta > 0 else _fmt_days(delta, "ago")

    m = re.match(r"^(?:what(?:'s| is)?\s+)?(?:the\s+)?(?:time|clock)\s+(?:in|at)\s+([a-z ]+)$", q)
    if m:
        city = m.group(1).strip()
        code = CITY_TZ.get(city)
        off = _offset(code) if code else None
        if off is None:
            return False, None
        now = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(hours=off)
        return True, f"{now.strftime('%I:%M %p').lstrip('0')}, {now.strftime('%a %d %b')} in {city.title()}"
    return False, None
