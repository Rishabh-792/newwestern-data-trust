"""Pure per-house field resolution (spec 6.2). No I/O."""
import hashlib
import statistics
from dataclasses import dataclass, field

from app.dedupe import FIELD_GROUP, PRECEDENCE

CONFLICT_FIELDS = {"list_price", "sqft", "beds", "baths", "year_built", "lot_sqft"}
LATEST_BATCH_FIELDS = {"status", "days_listed", "listed_date"}
REQUIRED = ["list_price", "sqft", "beds", "baths", "zip", "city"]


@dataclass
class Decision:
    house_id: str
    field: str
    value: object
    fingerprint: str
    actor: str


@dataclass
class Conflict:
    field: str
    candidates: list
    baseline: object


@dataclass
class HouseResult:
    house_id: str
    values: dict = field(default_factory=dict)
    methods: dict = field(default_factory=dict)
    sources: dict = field(default_factory=dict)
    conflicts: list = field(default_factory=list)
    complete: bool = True
    ai_corrected: bool = False


def fingerprint(candidates) -> str:
    vals = sorted({str(float(c[0])) if isinstance(c[0], (int, float)) else str(c[0]) for c in candidates})
    return hashlib.sha1("|".join(vals).encode()).hexdigest()


def resolve_house(rows, decisions, house_id: str = "") -> HouseResult:
    res = HouseResult(house_id)
    fields = {f for r in rows for f in r.fields}
    for f in sorted(fields | set(REQUIRED)):
        order = PRECEDENCE.get(FIELD_GROUP.get(f, "physical"), PRECEDENCE["physical"])
        rank = lambda c: order.index(c[1]) if c[1] in order else len(order)
        # candidate = (value, source, record_id, batch)
        cands = [(r.fields[f], r.source, r.record_id, r.batch) for r in rows if r.fields.get(f) is not None]
        sus = {r.record_id for r in rows if any(i.kind == "suspicious" and i.field == f for i in r.issues)}
        clean = [c for c in cands if c[2] not in sus]
        use = clean or cands
        latest: dict = {}  # a source's newer batch supersedes its older ones
        for c in use:
            latest[c[1]] = max(latest.get(c[1], c[3]), c[3])
        use = [c for c in use if c[3] == latest[c[1]]]
        if not use:
            res.values[f] = None
            continue
        votes: dict = {}
        for c in use:
            votes.setdefault(c[0], set()).add(c[1])
        total = len({c[1] for c in use})
        top = sorted(votes.values(), key=len, reverse=True)
        win = next((v for v, s in votes.items() if len(s) * 2 > total and (len(top) < 2 or len(top[1]) < len(s))), None)
        best = lambda v: min((c for c in use if c[0] == v), key=rank)
        pub = [c[:3] for c in use]
        # a human decision replays while the reviewer's candidate set is unchanged, even if a new copy forms a majority
        # (persist passes a list per field: every past decision, so a rollback can bring an older one back)
        ds = decisions.get(f) if f in CONFLICT_FIELDS else None
        ds = [x for x in (ds if isinstance(ds, list) else [ds]) if x and x.value is not None]
        d = next((x for x in ds if x.fingerprint == fingerprint(pub)), None)
        if d:
            res.values[f], res.methods[f] = d.value, "human"
        elif ds:  # never auto-change a human value, even for a new majority: hold it and ask again
            res.values[f], res.methods[f] = ds[-1].value, "human"
            if {float(v) for v in votes} != {float(ds[-1].value)}:
                res.conflicts.append(Conflict(f, pub, ds[-1].value))
        elif win is not None:
            res.values[f], res.sources[f] = win, best(win)[1]
            res.methods[f] = "sibling" if len(cands) == 1 and len(rows) > 1 else "majority"
        elif f in CONFLICT_FIELDS:
            res.values[f], res.methods[f] = None, "conflict"
            res.conflicts.append(Conflict(f, pub, min(use, key=rank)[0]))
        elif FIELD_GROUP.get(f) == "estimates":
            res.values[f], res.methods[f] = statistics.median(c[0] for c in use), "median"
        else:
            key = (lambda c: (-c[3], rank(c))) if f in LATEST_BATCH_FIELDS else rank
            c = min(use, key=key)
            res.values[f], res.sources[f], res.methods[f] = c[0], c[1], "precedence"
    pending = {c.field for c in res.conflicts}
    res.complete = all(res.values.get(f) is not None or f in pending for f in REQUIRED)
    return res
