"""Pure address identity (spec 6.2). No I/O."""
from collections import Counter
from functools import lru_cache
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from app.normalize import AddressKey
from app.validate import FieldIssue

PRECEDENCE = {
    "physical": ["county", "legacy", "partner", "agent", "manual"],
    "market": ["partner", "agent", "county", "legacy", "manual"],
    "location": ["county", "partner", "agent", "legacy", "manual"],
}
FIELD_GROUP = {
    **dict.fromkeys(["sqft", "beds", "baths", "year_built", "lot_sqft", "property_type"], "physical"),
    **dict.fromkeys(["list_price", "status", "days_listed", "listed_date"], "market"),
    **dict.fromkeys(["address", "city", "state", "zip"], "location"),
    **dict.fromkeys(["arv_estimate", "repair_estimate", "rent_estimate_monthly"], "estimates"),
}


@dataclass
class NormRow:
    idx: int
    record_id: str
    raw_id: str
    source: str
    key: AddressKey
    state: str
    city: str | None
    fields: dict[str, Any]
    issues: list[FieldIssue] = field(default_factory=list)
    batch: int = 0


@dataclass
class NearDup:
    row_a: int
    row_b: int
    reason: str
    house_b: str | None = None  # set (with row_b=None) when the match is a house from an earlier import


def house_key(state: str, city: str | None, key: AddressKey) -> str:
    parts = [state.upper(), (city or "").lower(), key.number, key.street, key.unit or ""]
    return "|".join(" ".join(p.replace("|", " ").split()) for p in parts)


def levenshtein(a: str, b: str) -> int:
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[-1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def jaro_winkler(a: str, b: str) -> float:
    if a == b:
        return 1.0
    w = max(max(len(a), len(b)) // 2 - 1, 0)
    ma, mb = [False] * len(a), [False] * len(b)
    m = 0
    for i, ca in enumerate(a):
        for j in range(max(0, i - w), min(len(b), i + w + 1)):
            if not mb[j] and b[j] == ca:
                ma[i] = mb[j] = True
                m += 1
                break
    if not m:
        return 0.0
    sa = [c for c, f in zip(a, ma) if f]
    sb = [c for c, f in zip(b, mb) if f]
    t = sum(x != y for x, y in zip(sa, sb)) / 2
    j = (m / len(a) + m / len(b) + (m - t) / m) / 3
    p = 0
    for x, y in zip(a, b):
        if x != y or p == 4:
            break
        p += 1
    return j + p * 0.1 * (1 - j)


MAX_STREET = 100  # longer streets are never fuzzy-matched
NEAR_BUDGET = 250_000  # ponytail: one global cap on fuzzy street comparisons per run (a few seconds under the writer lock); past it rows skip the fuzzy check and are counted. Real files never reach it; add a q-gram index to lift the ceiling


def _within_one(a: str, b: str) -> bool:
    """levenshtein(a, b) <= 1 in O(n)."""
    if abs(len(a) - len(b)) > 1:
        return False
    i = 0
    while i < min(len(a), len(b)) and a[i] == b[i]:
        i += 1
    if len(a) == len(b):
        return a[i + 1:] == b[i + 1:]  # substitution (or equal)
    if len(a) > len(b):
        a, b = b, a
    return a[i:] == b[i + 1:]  # one insertion


_chars = lru_cache(maxsize=4096)(Counter)


def _near(a: str, b: str) -> bool:
    if len(a) > MAX_STREET or len(b) > MAX_STREET:
        return False
    if _within_one(a, b):
        return True
    # JW >= 0.92 needs jaro >= 0.867, so matches m >= and m <= shared characters (multiset): cheap provable reject
    if not a or not b:
        return False
    shared = sum((_chars(a) & _chars(b)).values())
    if shared * (1 / len(a) + 1 / len(b)) < 1.59:
        return False
    return jaro_winkler(a, b) >= 0.92


def assign_houses(rows, known, new_id: Callable[[], str], stats: dict | None = None, budget: int | None = None):
    """row idx -> house_id; `known` is keyed by house_key. Near-duplicate streets merge only on equal raw id.
    `stats["fuzzy_skipped"]` gets the number of rows whose fuzzy check was cut short by the comparison budget."""
    left = NEAR_BUDGET if budget is None else budget
    skipped = 0
    known = dict(known)
    bkey = lambda st, ci, no, un: (st.upper(), (ci or "").lower(), no, un or "")
    seen: dict[tuple, dict[str, dict[tuple, NormRow]]] = {}  # block -> street -> (house, raw id) -> first such row: enough for merge and near-dup
    kblock: dict[tuple, dict[str, str]] = {}  # block -> street -> house id, earlier imports only (this run's houses are in `seen`)
    for k, hid in known.items():
        parts = k.split("|", 4)
        if len(parts) == 5:
            st, ci, no, street, un = parts
            kblock.setdefault((st, ci, no, un), {}).setdefault(street, hid)
    out: dict[int, str] = {}
    near: list[NearDup] = []
    for r in rows:
        hk = house_key(r.state, r.city, r.key)
        block = bkey(r.state, r.city, r.key.number, r.key.unit)
        if hk not in known:
            cand: dict[str, NearDup] = {}
            merged = None
            streets, cut = [], False
            for s in seen.get(block, ()):
                if s == r.key.street:
                    continue
                if left <= 0:
                    cut = True
                    break
                left -= 1
                if _near(s, r.key.street):
                    streets.append(s)
            n = sum(len(seen[block][s]) for s in streets)  # pre-pay the expansion and its sort
            if n > left:
                cut, n, streets = True, 0, []
            left -= n
            for o in sorted((o for s in streets for o in seen[block][s].values()), key=lambda o: o.idx):
                if o.raw_id == r.raw_id:
                    merged = out[o.idx]
                    break
                if out[o.idx] not in cand:
                    cand[out[o.idx]] = NearDup(o.idx, r.idx, f"street '{o.key.street}' ~ '{r.key.street}', ids differ")
            if merged is None:
                for street, hid in kblock.get(block, {}).items():  # no raw id, so review only
                    if street == r.key.street or hid in cand:
                        continue
                    if left <= 0:
                        cut = True
                        break
                    left -= 1
                    if _near(street, r.key.street):
                        cand[hid] = NearDup(r.idx, None, f"street '{street}' ~ '{r.key.street}', known house", hid)
                near.extend(cand.values())
            skipped += cut
            known[hk] = merged or new_id()
        out[r.idx] = known[hk]
        seen.setdefault(block, {}).setdefault(r.key.street, {}).setdefault((out[r.idx], r.raw_id), r)
    _chars.cache_clear()
    if stats is not None:
        stats["fuzzy_skipped"] = skipped
    return out, near
