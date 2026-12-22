"""Pure import pipeline: raw rows -> normalize -> validate -> dedupe -> resolve (spec 6.1-6.2). No I/O."""
import re
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date
from typing import Literal
from uuid import uuid4

from app.ai import CityFix
from app.dedupe import NormRow, assign_houses, house_key, levenshtein
from app.normalize import (_NUMERIC, address_key, canonical_city, canonical_source, clean_text,
                           learn_date_order, parse_date, parse_number)
from app.resolve import CONFLICT_FIELDS, REQUIRED, Decision, HouseResult, resolve_house
from app.validate import FieldIssue, check_bounds, fix_zip, column_stats, ratio_checks, reject_value, suspicious

# ponytail: closed list taken from the seed; extend when new cities appear
KNOWN_CITIES = ["Atlanta", "Fort Worth", "Kansas City", "Houston", "Dallas", "Memphis", "Indianapolis", "Newark", "Boston"]
NUMERIC = ["list_price", "arv_estimate", "repair_estimate", "rent_estimate_monthly", "sqft", "lot_sqft",
           "beds", "baths", "year_built", "days_listed"]
VALUE_FIELDS = ["list_price", "arv_estimate", "repair_estimate", "rent_estimate_monthly", "sqft", "lot_sqft"]
_ZIP_FIX = {"plus4": "zip+4 trimmed", "padded": "zip padded with leading 0",
            "filled_sibling": "zip filled from sibling row", "filled_city": "zip filled from city"}


@dataclass
class ReviewSeed:
    house_id: str | None  # None for batch-level items (date_batch)
    kind: Literal["price", "physical", "zip", "near_dup", "date_batch"]
    payload: dict


@dataclass
class Result:
    houses: list[HouseResult]
    row_house: dict[int, str]
    issues: list[FieldIssue]
    review_items: list[ReviewSeed]
    quarantined: list[int]
    date_order: dict
    summary: dict
    row_key: dict[int, str] = field(default_factory=dict)  # row idx -> house_key (persisted as a house link)


def _norm_row(idx: int, raw: dict, order: dict, today: date) -> NormRow | None:
    g = lambda k: clean_text(raw.get(k) or "")
    addr = g("address")
    key = address_key(addr or "")
    if not addr or not (key.number or key.street):
        return None
    r = NormRow(idx, g("record_id") or f"row{idx}", g("id") or "", canonical_source(g("source") or ""), key,
                (g("state") or "").upper(), None,
                {"address": addr, "property_type": g("property_type"), "status": g("status")},
                batch=int(raw.get("_batch") or 0))  # persist passes the batch id so newer imports win
    r.fields["state"] = r.state or None  # blank must not vote
    issue = lambda f, kind, a, b, why: r.issues.append(FieldIssue(f, kind, a, b, why, idx))
    city_raw = raw.get("city") or ""
    city, how = canonical_city(city_raw, KNOWN_CITIES)
    if city is None:
        city = g("city")
    elif city != city_raw:
        issue("city", "fixed", city_raw, city, "rule: city case/whitespace" if how == "exact" else f"rule: city {how}")
    r.city = r.fields["city"] = city
    for f in NUMERIC:
        s = (raw.get(f) or "").strip()
        v = parse_number(s) if s else None
        if s and v is None:
            issue(f, "rejected", s, None, "not a number")
        elif v is not None and not re.fullmatch(r"-?\d+(\.\d+)?", s):
            issue(f, "fixed", s, v, "rule: number format")
        if f in VALUE_FIELDS and (why := reject_value(f, v)):
            issue(f, "rejected", s, None, why)
            v = None
        r.fields[f] = v
    s = g("listed_date")
    d, status = parse_date(s, order) if s else (None, "ok")
    if d is None and s:
        issue("listed_date", "rejected", s, None, f"date {status}")
    r.fields["listed_date"] = d
    for i in check_bounds(r.fields, today):
        i.row = idx
        r.issues.append(i)
        if i.kind == "rejected":
            r.fields[i.field] = None
    return r


def run(rows: list[dict], known: dict[str, str], decisions: dict[tuple[str, str], Decision], today: date,
        ai_city: Callable[[list[str], list[str]], dict[str, CityFix]] | None = None,
        new_id: Callable[[], str] | None = None) -> Result:
    new_id = new_id or (lambda: uuid4().hex[:10])
    raw_dates = [(r.get("listed_date") or "").strip() for r in rows]
    order = learn_date_order(raw_dates)
    norm, quarantined = [], []
    for idx, raw in enumerate(rows):
        r = _norm_row(idx, raw, order, today)
        if r:
            norm.append(r)
        else:
            quarantined.append(idx)
    by_idx = {r.idx: r for r in norm}

    # AI spelling fallback: one batched call, applied only when deterministically verified
    unresolved = defaultdict(list)
    for r in norm:
        if r.city and r.city not in KNOWN_CITIES:
            unresolved[r.city].append(r)
    ai_rows = set()
    if unresolved and ai_city:
        for s, fx in ai_city(list(unresolved), KNOWN_CITIES).items():
            if s in unresolved and fx.city in KNOWN_CITIES and levenshtein(s.lower(), fx.city.lower()) <= 2:
                for r in unresolved[s]:
                    r.city = r.fields["city"] = fx.city
                    r.issues.append(FieldIssue("city", "fixed", s, fx.city, "ai: city spelling", r.idx))
                    ai_rows.add(r.idx)

    # suspicious values stay but cannot outvote clean ones
    cols = {f: [r.fields[f] for r in norm if r.fields[f] is not None] for f in VALUE_FIELDS}
    stats = {f: column_stats(c) for f, c in cols.items()}
    for r in norm:
        flags = [(f, why) for f in VALUE_FIELDS if r.fields[f] is not None and (why := suspicious(f, r.fields[f], cols[f], stats[f]))]
        flags += [("list_price" if w.startswith("price/ARV") else "sqft", w)
                  for w in ratio_checks(r.fields["list_price"], r.fields["arv_estimate"], r.fields["sqft"])]
        r.issues += [FieldIssue(f, "suspicious", r.fields[f], None, w, r.idx) for f, w in flags]

    dd = {}
    row_house, near = assign_houses(norm, known, new_id, dd)
    by_house = defaultdict(list)
    for r in norm:
        by_house[row_house[r.idx]].append(r)

    # ZIP after houses: siblings are rows of the same house
    seeds: list[ReviewSeed] = []
    first = {r.idx: fix_zip(rows[r.idx].get("zip"), r.state, (), ()) for r in norm}
    good = {i: z for i, (z, st) in first.items() if st in ("ok", "plus4")}
    city_zips = defaultdict(set)
    for i, z in good.items():
        city_zips[by_idx[i].city].add(z)
    bad_zip_rows = 0
    for r in norm:
        z, st = first[r.idx]
        raw_zip = (rows[r.idx].get("zip") or "").strip()
        if st not in ("ok", "plus4"):
            bad_zip_rows += 1
            sibs = sorted({good[o.idx] for o in by_house[row_house[r.idx]] if o.idx in good})
            z, st = fix_zip(raw_zip, r.state, sorted(city_zips[r.city]), sibs)
        elif st == "plus4":
            bad_zip_rows += 1
        if st in _ZIP_FIX:
            r.issues.append(FieldIssue("zip", "fixed", raw_zip, z, f"rule: {_ZIP_FIX[st]}", r.idx))
        elif st == "ambiguous":
            opts = sorted(c for c in city_zips[r.city] | set(sibs) if c.startswith(raw_zip))
            seeds.append(ReviewSeed(row_house[r.idx], "zip", {"address": r.fields["address"], "row": r.idx,
                                                               "zip": raw_zip, "options": opts}))
        elif st == "missing" and raw_zip:
            r.issues.append(FieldIssue("zip", "rejected", raw_zip, None, "invalid zip", r.idx))
        r.fields["zip"] = z

    houses = []
    for hid, rs in by_house.items():
        h = resolve_house(rs, {f: d for (k, f), d in decisions.items() if k == hid}, hid)
        h.ai_corrected = any(r.idx in ai_rows for r in rs)
        houses.append(h)
        for c in h.conflicts:
            seeds.append(ReviewSeed(hid, "price" if c.field == "list_price" else "physical", {
                "field": c.field, "address": h.values.get("address"),
                "candidates": [{"value": v, "source": s, "record_id": i} for v, s, i in c.candidates],
                "rejected": [i.value_from for r in rs for i in r.issues if i.kind == "rejected" and i.field == c.field],
                "baseline": c.baseline}))
    for n in near:
        hid = row_house[n.row_b] if n.row_b is not None else row_house[n.row_a]
        seeds.append(ReviewSeed(hid, "near_dup", {
            "row_a": n.row_a, "row_b": n.row_b, "house_a": row_house[n.row_a],
            "house_b": n.house_b or row_house[n.row_b], "address_a": by_idx[n.row_a].fields["address"],
            "address_b": by_idx[n.row_b].fields["address"] if n.row_b is not None else None, "reason": n.reason}))
    seeds += date_batch_seeds(raw_dates, order)

    issues = [i for r in norm for i in r.issues]
    return Result(houses, row_house, issues, seeds, quarantined, order,
                  _summary(rows, norm, by_house, houses, issues, seeds, bad_zip_rows) | ({"fuzzy_skipped": dd["fuzzy_skipped"]} if dd["fuzzy_skipped"] else {}),  # key only when >0
                  {r.idx: house_key(r.state, r.city, r.key) for r in norm})


def date_batch_seeds(raw_dates: list[str], order: dict) -> list[ReviewSeed]:
    # learn_date_order gives None both for "no unambiguous rows" and "contradicts itself": tell them apart
    unambiguous = {m[2] for s in raw_dates if (m := _NUMERIC.match(s)) and parse_date(s, {})[1] == "ok"}
    seeds = []
    for sep in sorted(unambiguous):
        amb = [i for i, s in enumerate(raw_dates) if (m := _NUMERIC.match(s)) and m[2] == sep
               and parse_date(s, {})[1] == "ambiguous"]
        if order.get(sep) is None and amb:  # only when there are rows to decide
            seeds.append(ReviewSeed(None, "date_batch", {"separator": sep, "rows": amb}))
    return seeds


def _summary(rows, norm, by_house, houses, issues, seeds, bad_zip_rows) -> dict:
    count = lambda pred: sum(1 for i in issues if pred(i))
    conflicts_before = sum(1 for rs in by_house.values() for f in CONFLICT_FIELDS
                           if len({r.fields[f] for r in rs if r.fields.get(f) is not None}) > 1)
    by_src = defaultdict(list)
    for r in norm:
        by_src[r.source].append(r)
    share = lambda rs, kind: round(sum(any(i.kind == kind for i in r.issues) for r in rs) / len(rs), 3)
    return {
        "rows": len(rows), "houses": len(houses), "quarantined": len(rows) - len(norm),
        "problems": {
            "duplicate_rows": {"before": len(norm) - len(houses), "after": sum(s.kind == "near_dup" for s in seeds)},
            "city_spelling": {"before": count(lambda i: i.field == "city" and i.kind == "fixed")
                              + sum(r.city not in KNOWN_CITIES for r in norm),
                              "after": sum(h.values.get("city") not in KNOWN_CITIES for h in houses)},
            "zip": {"before": bad_zip_rows, "after": sum(h.values.get("zip") is None for h in houses)},
            "number_format": {"before": count(lambda i: i.reason == "rule: number format"),
                              "after": count(lambda i: i.reason == "not a number")},
            "missing_required": {"before": sum(any(r.fields.get(f) is None for f in REQUIRED) for r in norm),
                                 "after": sum(not h.complete for h in houses)},
            "value_conflicts": {"before": conflicts_before, "after": sum(len(h.conflicts) for h in houses)},
        },
        "issues": {k: count(lambda i, k=k: i.kind == k) for k in ("fixed", "rejected", "suspicious")},
        "sources": {s: {"rows": len(rs), "fixed_share": share(rs, "fixed"), "rejected_share": share(rs, "rejected")}
                    for s, rs in sorted(by_src.items())},
        "fixes": {"rule": count(lambda i: i.reason.startswith("rule:")), "ai": count(lambda i: i.reason.startswith("ai:"))},
    }
