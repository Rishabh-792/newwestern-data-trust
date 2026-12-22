"""Pure normalization rules (spec 6.1). No I/O."""
import math
import re
from dataclasses import dataclass
from datetime import date, datetime
from difflib import SequenceMatcher


def clean_text(s):
    return " ".join(s.split()) or None if s else None


_SOURCES = {
    "county records": "county", "county": "county", "legacy": "legacy", "legacy system": "legacy",
    "partner feed": "partner", "partner": "partner", "agent spreadsheet": "agent",
    "agent listing": "agent", "agent": "agent", "manual entry": "manual", "manual": "manual",
}


def canonical_source(s):
    return _SOURCES.get(" ".join(s.lower().replace("_", " ").split()), "manual")


_CITY_ALIASES = {"kansas cty": "Kansas City", "ft worth": "Fort Worth", "ft. worth": "Fort Worth"}


def canonical_city(s, known):
    c = clean_text(s)
    if not c:
        return None, "unresolved"
    c = c.title()
    by_lower = {k.lower(): k for k in known}
    if c.lower() in by_lower:
        return by_lower[c.lower()], "exact"
    target = _CITY_ALIASES.get(c.lower())
    if target and target.lower() in by_lower:
        return by_lower[target.lower()], "alias"
    scored = sorted(((SequenceMatcher(None, c.lower(), k).ratio(), k) for k in by_lower), reverse=True)
    if scored and scored[0][0] >= 0.85 and (len(scored) == 1 or scored[1][0] < scored[0][0]):
        return by_lower[scored[0][1]], "fuzzy"
    return None, "unresolved"


@dataclass(frozen=True)
class AddressKey:
    number: str
    street: str
    unit: str | None


_WORDS = {
    **dict.fromkeys(["street", "str"], "st"), **dict.fromkeys(["avenue", "av"], "ave"),
    "lane": "ln", "drive": "dr", "boulevard": "blvd", "court": "ct", "road": "rd",
    "place": "pl", "circle": "cir", "parkway": "pkwy",
    "north": "n", "south": "s", "east": "e", "west": "w",
    "northeast": "ne", "northwest": "nw", "southeast": "se", "southwest": "sw",
    "first": "1st", "second": "2nd", "third": "3rd", "fourth": "4th", "fifth": "5th",
}
_UNIT = re.compile(r"(?:\b(?:apt|unit)\b\.?\s*#?|#)\s*([a-z0-9-]+)")


def address_key(address):
    t = address.lower()
    unit = None
    m = _UNIT.search(t)
    if m:
        unit = m.group(1)
        t = t[:m.start()] + " " + t[m.end():]
    toks = [_WORDS.get(w, w) for w in re.sub(r"[^a-z0-9\s]", " ", t).split()]
    number = toks.pop(0) if toks and toks[0][0].isdigit() else ""
    return AddressKey(number, " ".join(toks), unit)


def parse_number(s):
    if s is None:
        return None
    t = re.sub(r"[$,\s]|sqft", "", s.lower())
    try:
        v = float(t)
    except ValueError:
        return None
    return v if math.isfinite(v) else None  # "nan"/"inf"/"1e999" are not numbers


_NUMERIC = re.compile(r"^(\d{1,2})([-/])(\d{1,2})\2(\d{4})$")


def learn_date_order(raw_dates):
    seen = {"-": set(), "/": set()}
    for raw in raw_dates:
        m = _NUMERIC.match(raw.strip())
        if m:
            a, sep, b = int(m[1]), m[2], int(m[3])
            if a > 12 >= b:
                seen[sep].add("dmy")
            elif b > 12 >= a:
                seen[sep].add("mdy")
    return {sep: next(iter(v)) if len(v) == 1 else None for sep, v in seen.items()}


def parse_date(s, order):
    t = (s or "").strip()
    try:
        if m := re.match(r"^(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})$", t):
            return date(int(m[1]), int(m[2]), int(m[3])), "ok"
        if m := re.match(r"^([A-Za-z]+)\.? (\d{1,2}),? (\d{4})$", t):
            for fmt in ("%b", "%B"):
                try:
                    mon = datetime.strptime(m[1], fmt).month
                    return date(int(m[3]), mon, int(m[2])), "ok"
                except ValueError:
                    pass
        elif m := _NUMERIC.match(t):
            a, b, y = int(m[1]), int(m[3]), int(m[4])
            o = "dmy" if a > 12 >= b else "mdy" if b > 12 >= a else order.get(m[2])
            if o is None:
                return None, "ambiguous"
            return (date(y, b, a) if o == "dmy" else date(y, a, b)), "ok"
    except ValueError:
        pass
    return None, "unparsed"
