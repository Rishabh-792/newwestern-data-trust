"""Pure address identity (spec 6.2). No I/O."""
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


def _near(a: str, b: str) -> bool:
    return levenshtein(a, b) <= 1 or jaro_winkler(a, b) >= 0.92


def assign_houses(rows, known, new_id: Callable[[], str]):
    """row idx -> house_id; `known` is keyed by house_key. Near-duplicate streets merge only on equal raw id."""
    known = dict(known)
    seen: list[NormRow] = []  # ponytail: linear scans per row, block index if imports reach 100k rows
    out: dict[int, str] = {}
    near: list[NearDup] = []
    for r in rows:
        hk = house_key(r.state, r.city, r.key)
        if hk not in known:
            block = (r.state.upper(), (r.city or "").lower(), r.key.number, r.key.unit or "")
            cand: dict[str, NearDup] = {}
            merged = None
            for o in seen:
                if (o.state.upper(), (o.city or "").lower(), o.key.number, o.key.unit or "") != block \
                        or o.key.street == r.key.street or not _near(o.key.street, r.key.street):
                    continue
                if o.raw_id == r.raw_id:
                    merged = out[o.idx]
                    break
                cand.setdefault(out[o.idx], NearDup(o.idx, r.idx, f"street '{o.key.street}' ~ '{r.key.street}', ids differ"))
            if merged is None:
                for k, hid in known.items():  # earlier imports: no raw id, so review only
                    parts = k.split("|", 4)
                    if len(parts) != 5:
                        continue
                    st, ci, no, street, un = parts
                    if (st, ci, no, un) == block and street != r.key.street and hid not in cand and _near(street, r.key.street):
                        cand[hid] = NearDup(r.idx, None, f"street '{street}' ~ '{r.key.street}', known house", hid)
                near.extend(cand.values())
            known[hk] = merged or new_id()
        out[r.idx] = known[hk]
        seen.append(r)
    return out, near
