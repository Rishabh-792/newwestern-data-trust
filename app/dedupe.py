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
    **dict.fromkeys(["address", "city", "zip"], "location"),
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
MAX_BLOCK_STREETS = 10  # ponytail: fuzzy-compare at most this many distinct streets per block; real blocks have a handful, raise or add a q-gram index if not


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


_chars = lru_cache(maxsize=50_000)(Counter)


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


def assign_houses(rows, known, new_id: Callable[[], str]):
    """row idx -> house_id; `known` is keyed by house_key. Near-duplicate streets merge only on equal raw id."""
    known = dict(known)
    bkey = lambda st, ci, no, un: (st.upper(), (ci or "").lower(), no, un or "")
    seen: dict[tuple, dict[str, list[NormRow]]] = {}  # block -> street -> rows, in row order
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
            streets = [s for s in list(seen.get(block, {}))[:MAX_BLOCK_STREETS] if s != r.key.street and _near(s, r.key.street)]
            for o in sorted((o for s in streets for o in seen[block][s]), key=lambda o: o.idx):
                if o.raw_id == r.raw_id:
                    merged = out[o.idx]
                    break
                cand.setdefault(out[o.idx], NearDup(o.idx, r.idx, f"street '{o.key.street}' ~ '{r.key.street}', ids differ"))
            if merged is None:
                for street, hid in list(kblock.get(block, {}).items())[:MAX_BLOCK_STREETS]:  # no raw id, so review only
                    if street != r.key.street and hid not in cand and _near(street, r.key.street):
                        cand[hid] = NearDup(r.idx, None, f"street '{street}' ~ '{r.key.street}', known house", hid)
                near.extend(cand.values())
            known[hk] = merged or new_id()
        out[r.idx] = known[hk]
        seen.setdefault(block, {}).setdefault(r.key.street, []).append(r)
    return out, near
