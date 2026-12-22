import math
import re
import statistics
from dataclasses import dataclass
from datetime import date
from typing import Literal

PRICE_FIELDS = {"list_price", "arv_estimate"}
LEADING_ZERO_STATES = {"NJ", "MA", "CT", "RI", "NH", "VT", "ME", "PR"}
_SENTINEL = re.compile(r"^(9{5,}|0+|1)$")


@dataclass
class FieldIssue:
    field: str
    kind: Literal["rejected", "suspicious", "fixed", "incomplete"]
    value_from: object
    value_to: object
    reason: str
    row: int | None = None


def reject_value(field: str, v: float | None) -> str | None:
    if v is None:
        return None
    if v < 0:
        return "negative"
    if _SENTINEL.match(str(int(v))):
        return "placeholder"
    if field == "list_price" and v < 10_000:
        return "price below 10000"
    if field == "sqft" and v < 100:
        return "sqft below 100"
    return None


def column_stats(column: list[float]) -> tuple[int, float, float]:
    """(n, median, MAD) of the log column; compute once per field, not per row."""
    logs = [math.log(x) for x in column if x and x > 0]
    if len(logs) < 3:
        return len(logs), 0.0, 0.0
    med = statistics.median(logs)
    return len(logs), med, statistics.median(abs(x - med) for x in logs)


def suspicious(field: str, v: float, column: list[float], stats: tuple[int, float, float] | None = None) -> str | None:
    if field == "sqft" and not 300 <= v <= 15000:
        return "sqft outside 300-15000"
    n, med, mad = stats or column_stats(column)
    if v <= 0 or n < 3:
        return None
    if mad == 0:  # only the range rule applies
        return None
    if abs(0.6745 * (math.log(v) - med) / mad) > 3.5:
        return f"{field} outlier"
    return None


def ratio_checks(price, arv, sqft) -> list[str]:
    out = []
    if price and arv and not 0.2 <= price / arv <= 1.5:
        out.append("price/ARV outside 0.2-1.5")
    if price and sqft and not 10 <= price / sqft <= 2000:
        out.append("price/sqft outside 10-2000")
    return out


def check_bounds(row: dict, today: date) -> list[FieldIssue]:
    out = []

    def bad(field, v, ok):
        if v is not None and not ok:
            out.append(FieldIssue(field, "rejected", v, None, f"{field} out of bounds"))

    beds, baths, year = row.get("beds"), row.get("baths"), row.get("year_built")
    bad("beds", beds, beds is None or (beds == int(beds) and 0 <= beds <= 15))
    bad("baths", baths, baths is None or (baths * 2 == int(baths * 2) and 0 <= baths <= 10))
    bad("year_built", year, year is None or 1800 <= year <= today.year + 1)
    d = row.get("listed_date")
    if d is not None and d > today:
        out.append(FieldIssue("listed_date", "suspicious", d, None, "future date"))
    return out


def fix_zip(zip_raw, state, city_zips, sibling_zips):
    z = (zip_raw or "").strip()
    if not z:
        return None, "missing"
    if re.fullmatch(r"\d{5}-\d{4}", z):
        return z[:5], "plus4"
    if re.fullmatch(r"\d{5}", z):
        return z, "ok"
    if re.fullmatch(r"\d{4}", z):
        if (state or "").upper() in LEADING_ZERO_STATES:
            return "0" + z, "padded"
        sib = [c for c in sibling_zips if c.startswith(z)]
        city = [c for c in city_zips if c.startswith(z)]
        if len(sib) == 1:
            return sib[0], "filled_sibling"
        if len(city) == 1:
            return city[0], "filled_city"
        if sib or city:
            return None, "ambiguous"
    return None, "missing"
