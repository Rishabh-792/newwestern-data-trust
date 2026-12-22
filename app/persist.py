"""Batches, recompute golden, decide, audit, rollback (spec 6.3). golden = f(active raw rows, decisions, house links)."""
import csv
import hashlib
import io
import json
import math
import re
from collections import defaultdict
from dataclasses import asdict
from functools import cache
from datetime import date
from pathlib import Path

from psycopg.types.json import Jsonb

from app.ai import MAX_PROMPT, CityFix, _eq, city_prompt, spend
from app.normalize import parse_date
from app.pipeline import KNOWN_CITIES, date_batch_seeds, run
from app import reader
from app.reader import ImportProblem, read_csv
from app.resolve import Decision, fingerprint

SEED_FILE = Path(__file__).resolve().parent.parent / "data" / "messy-properties.csv"
APP_TABLES = "batches, raw_rows, houses, house_addresses, golden, review_items, decisions, comments, audit_events"
# ponytail: one global writer lock; per-house locks if concurrent imports ever matter
LOCK = "SELECT pg_advisory_xact_lock(4242)"
MAX_COMMENTS = 50
PAGE = 100  # queue and house pages list at most this many items / events
ROW_KEYS = ("row", "rows", "row_a", "row_b")  # global row positions shift between recomputes: not identity


def _j(v):
    return json.loads(json.dumps(v, default=str))


def _sha(s: str) -> str:
    return hashlib.sha1(s.encode()).hexdigest()


def _candidates(p: dict) -> list:
    return [(c["value"], c["source"], c["record_id"]) for c in p.get("candidates", [])]


def _seed_key(house_id, kind, field, p: dict) -> str:
    rest = fingerprint(_candidates(p)) if kind in ("price", "physical") else \
        _sha(json.dumps({k: v for k, v in p.items() if k not in ROW_KEYS}, sort_keys=True, default=str))
    return f"{house_id}|{kind}|{field}|{rest}"


def _city_fn(fixes: dict, live=None):
    """Replays stored AI city fixes; asks `live` only for strings never answered (one batched call per import).
    Only answers to strings actually sent are kept: an injected reply cannot plant fixes later imports replay."""
    def ai_city(strings, known):
        miss = [s for s in strings if s not in fixes]
        if miss and live:
            fixes.update({s: asdict(fx) for s, fx in live(miss, known).items() if s in miss})
        return {s: CityFix(**fixes[s]) for s in strings if s in fixes}
    return ai_city


def _ask_ai_city(pool, rows, today, live, stored=()):
    """Runs the provider call before LOCK, so writers never wait out LLM latency; one budget unit per import.
    Returns a `live` replacement answering from the prefetched fixes, or None. AI failure never blocks an import."""
    if live is None:
        return None
    sent = []
    run(rows, {}, {}, today, ai_city=lambda strings, known: sent.extend(strings) or {})  # pure: which cities are unresolved
    # longer than the longest known city + 2 edits cannot verify: never sent
    miss = [s for s in sent if s not in stored and len(s) <= 14]
    try:
        if not miss or len(city_prompt(miss, KNOWN_CITIES)) > MAX_PROMPT or not spend(pool):
            return None
        got = {s: f for s, f in live(miss, KNOWN_CITIES).items() if s in miss}  # only what was sent
    except Exception:
        return None
    return lambda strings, known: {s: got[s] for s in strings if s in got}


def _gen(c) -> int:
    return c.execute("SELECT coalesce((SELECT gen FROM workspace), 0) AS g").fetchone()["g"]


# ---- writers: every one takes LOCK first, then works in one transaction ----

def import_file(pool, filename: str, data: bytes, today: date, ai_city=None) -> int:
    rows = read_csv(data)  # ImportProblem before anything is written
    with pool.connection() as c:  # cheap pre-check, so a refused file never costs an AI call; LOCK re-checks
        _row_cap(c, rows, _hashes(rows)[1])
    with pool.connection() as c:  # a stale read is fine: a string answered meanwhile is only asked twice
        stored = {s for b in c.execute("SELECT ai_fixes FROM batches WHERE active") for s in b["ai_fixes"]}
    ai_city = _ask_ai_city(pool, rows, today, ai_city, stored)
    with pool.connection() as c, c.transaction():
        c.execute(LOCK)
        return _import(c, filename, rows, today, ai_city)


def _hashes(rows):
    hashes = [_sha(json.dumps(r, sort_keys=True)) for r in rows]
    return hashes, _sha("\n".join(sorted(hashes)))


@cache
def _seed_hash_set() -> str:
    return _hashes(read_csv(SEED_FILE.read_bytes()))[1]


def _row_cap(c, rows, hash_set):
    """Every recompute replays all active rows, so the workspace is capped, not just the file."""
    if c.execute("SELECT EXISTS (SELECT 1 FROM batches WHERE active AND row_hash_set = %s) AS x", (hash_set,)).fetchone()["x"]:
        return  # already active: adds nothing
    active = c.execute("SELECT count(*) AS n FROM raw_rows r JOIN batches b ON b.id = r.batch_id WHERE b.active").fetchone()["n"]
    if active + len(rows) > reader.MAX_ROWS:
        raise ImportProblem(f"Too many rows: the workspace holds {active:,} and the limit is {reader.MAX_ROWS:,}. Roll back an import first.")


def _import(c, filename, rows, today, ai_city):
    hashes, hash_set = _hashes(rows)
    old = c.execute("SELECT id, active FROM batches WHERE row_hash_set = %s", (hash_set,)).fetchone()
    _row_cap(c, rows, hash_set)  # a new batch or a reactivation adds rows: before any write
    if old:  # identical file: same batch; re-importing a rolled-back file brings it back
        if not old["active"]:
            c.execute("UPDATE batches SET active = true WHERE id = %s", (old["id"],))
            _recompute(c, today, {"batch_id": old["id"], "reason": f"re-import of {filename}"})
        return old["id"]
    fixes = {}
    for b in c.execute("SELECT ai_fixes FROM batches WHERE active ORDER BY id"):
        fixes.update(b["ai_fixes"])
    known = {r["key"]: r["house_id"] for r in c.execute("SELECT key, house_id FROM house_addresses")}
    # ai_city answers from fixes prefetched before LOCK (_ask_ai_city); it never calls a provider here
    res = run(rows, known, {}, today, ai_city=_city_fn(fixes, ai_city))  # this import alone
    summary, order = res.summary, res.date_order
    bid = c.execute("INSERT INTO batches (filename, row_hash_set, summary, date_order, ai_fixes) "
                    "VALUES (%s, %s, %s, %s, %s) RETURNING id",
                    (filename, hash_set, Jsonb(_j(summary)), Jsonb(order), Jsonb(fixes))).fetchone()["id"]
    c.cursor().executemany("INSERT INTO raw_rows (batch_id, idx, row_hash, data) VALUES (%s, %s, %s, %s)",
                           [(bid, i, h, Jsonb(r)) for i, (h, r) in enumerate(zip(hashes, rows))])
    _recompute(c, today, {"batch_id": bid})
    return bid


def recompute(pool, today: date) -> None:
    with pool.connection() as c, c.transaction():
        c.execute(LOCK)
        _recompute(c, today)


def _recompute(c, today, cause=None):
    batches = c.execute("SELECT id, date_order, ai_fixes FROM batches WHERE active ORDER BY id").fetchall()
    decided = c.execute("SELECT d.*, i.kind, i.payload FROM decisions d JOIN review_items i ON i.id = d.item_id "
                        "ORDER BY d.id").fetchall()
    decisions, human_item = defaultdict(list), {}
    for d in decided:
        if d["kind"] in ("price", "physical"):
            decisions[(d["house_id"], d["field"])].append(
                Decision(d["house_id"], d["field"], d["value"], d["fingerprint"], d["actor"]))
            human_item[(d["house_id"], d["field"])] = d["item_id"]
    by_item = {d["item_id"]: d for d in decided}
    zips = {d["payload"]["raw_row"]: d["value"] for d in decided if d["kind"] == "zip" and d["value"]}

    rows, raw_ids, fixes, seeds = [], [], {}, []
    for b in batches:
        fixes.update(b["ai_fixes"])
        raws = c.execute("SELECT id, data FROM raw_rows WHERE batch_id = %s ORDER BY idx", (b["id"],)).fetchall()
        for s in date_batch_seeds([(r["data"].get("listed_date") or "").strip() for r in raws], b["date_order"]):
            s.payload |= {"batch_id": b["id"], "options": ["dmy", "mdy"]}
            seeds.append(s)
        for r in raws:
            d = {**r["data"], "_batch": b["id"]}
            if r["id"] in zips:
                d["zip"] = zips[r["id"]]
            # dates are learned per import (spec 6.1): hand run() ISO so it never mixes batches' orders
            v, _ = parse_date(d.get("listed_date") or "", b["date_order"])
            if v:
                d["listed_date"] = v.isoformat()
            rows.append(d)
            raw_ids.append(r["id"])
    known = {r["key"]: r["house_id"] for r in c.execute("SELECT key, house_id FROM house_addresses")}
    res = run(rows, known, dict(decisions), today, ai_city=_city_fn(fixes))
    latest = batches[-1]["id"] if batches else None

    cur = c.cursor()
    cur.executemany("INSERT INTO houses (id) VALUES (%s) ON CONFLICT DO NOTHING", [(h.house_id,) for h in res.houses])
    cur.executemany("INSERT INTO house_addresses (key, house_id) VALUES (%s, %s) ON CONFLICT DO NOTHING",
                    sorted({(res.row_key[i], h) for i, h in res.row_house.items()}))

    # golden diff -> audit
    why = {(res.row_house[i.row], i.field): i.reason for i in res.issues if i.kind == "fixed" and i.row in res.row_house}
    old = {g["house_id"]: g for g in c.execute("SELECT * FROM golden")}
    new = {h.house_id: h for h in res.houses}
    audit, upsert = [], []
    for hid in sorted(old.keys() | new.keys()):
        h, o = new.get(hid), old.get(hid)
        nv = _j(h.values) if h else {}
        ov = o["values"] if o else {}
        for f in sorted(ov.keys() | nv.keys()):
            if ov.get(f) == nv.get(f):
                continue
            method = h.methods.get(f) if h else None
            reason = why.get((hid, f)) or method or "house removed"
            # actor comes from the method, except changes a human ZIP / date-format / merge decision caused
            by_human = method == "human" or _decided_here(by_item.get((cause or {}).get("item_id")), hid, f)
            ev = {"actor": "human" if by_human else "ai" if reason.startswith("ai:") else "rule",
                  "reason": reason, "batch_id": latest,
                  "item_id": human_item.get((hid, f)) if method == "human" else None} | (cause or {})
            audit.append((hid, f, ev["actor"], Jsonb(ov.get(f)), Jsonb(nv.get(f)), ev["reason"], ev["batch_id"],
                          ev["item_id"]))
        if h:
            row = (nv, _j(h.methods), _j(h.sources), h.complete, h.ai_corrected)
            if not o or row != (o["values"], o["methods"], o["sources"], o["complete"], o["ai_corrected"]):
                upsert.append((hid, *map(Jsonb, row[:3]), *row[3:]))
    cur.executemany("INSERT INTO golden (house_id, values, methods, sources, complete, ai_corrected) "
                    "VALUES (%s, %s, %s, %s, %s, %s) ON CONFLICT (house_id) DO UPDATE SET values = EXCLUDED.values, "
                    "methods = EXCLUDED.methods, sources = EXCLUDED.sources, complete = EXCLUDED.complete, "
                    "ai_corrected = EXCLUDED.ai_corrected, updated_at = now()", upsert)
    c.execute("DELETE FROM golden WHERE house_id = ANY(%s)", (sorted(old.keys() - new.keys()),))
    cur.executemany("INSERT INTO audit_events (house_id, field, actor, value_from, value_to, reason, batch_id, item_id) "
                    "VALUES (%s, %s, %s, %s, %s, %s, %s, %s)", audit)

    # review items: identity = (house, kind, field, fingerprint-or-payload); decided seeds never re-open
    items = {i["seed"]: i for i in c.execute("SELECT id, seed, status, kind, payload FROM review_items ORDER BY id")}
    live = set()
    for s in res.review_items + seeds:
        p = dict(s.payload)
        if s.kind == "zip":
            p["raw_row"] = raw_ids[p["row"]]
        if s.kind == "near_dup":  # the row that moves on "merge", and the house it joins
            p["move_key"] = res.row_key[p["row_b"] if p["row_b"] is not None else p["row_a"]]
            p["into"] = p["house_a"] if p["row_b"] is not None else p["house_b"]
        field = {"price": "list_price", "physical": p.get("field"), "zip": "zip"}.get(s.kind)
        key = _seed_key(s.house_id, s.kind, field, p)
        live.add(key)
        it = items.get(key)
        if it is None:
            c.execute("INSERT INTO review_items (house_id, kind, field, payload, seed, batch_id) "
                      "VALUES (%s, %s, %s, %s, %s, %s)",
                      (s.house_id, s.kind, field, Jsonb(_j(p)), key, p.get("batch_id", latest)))
        elif it["status"] == "superseded":
            c.execute("UPDATE review_items SET status = 'open', payload = %s WHERE id = %s", (Jsonb(_j(p)), it["id"]))
    # near_dup seeds vanish once both rows' keys are stored house links: they close only by decision or a lost house
    gone = [i["id"] for i in items.values() if i["status"] == "open" and i["seed"] not in live and (
        i["kind"] != "near_dup" or not {i["payload"]["house_a"], i["payload"]["house_b"]} <= new.keys())]
    c.execute("UPDATE review_items SET status = 'superseded' WHERE id = ANY(%s)", (gone,))


def _decided_here(d, hid, field) -> bool:
    """Is this golden delta what the just-decided ZIP / date-format / merge item is about? (price/physical: by method)"""
    if not d:
        return False
    p = d["payload"]
    return ((d["kind"] == "zip" and (hid, field) == (d["house_id"], "zip")) or
            (d["kind"] == "date_batch" and field == "listed_date") or
            (d["kind"] == "near_dup" and hid in (p["house_a"], p["house_b"])))


def decide(pool, item_id: int, action: str, value=None, actor: str = "human", today: date | None = None) -> bool:
    """The single writer of decisions. False when the item is not open (double POST, superseded, unknown)."""
    if action not in ("approve", "reject", "edit"):
        raise ValueError(f"unknown action {action!r}")
    with pool.connection() as c, c.transaction():
        c.execute(LOCK)
        it = c.execute("SELECT * FROM review_items WHERE id = %s FOR UPDATE", (item_id,)).fetchone()
        if not it or it["status"] != "open":
            return False
        p, kind, sug = it["payload"], it["kind"], it["ai_suggestion"]
        if kind == "near_dup":
            if action == "edit":
                raise ValueError("near-duplicates are merged (approve) or kept separate (reject)")
            v = "merge" if action == "approve" else "keep_separate"
        else:
            if action == "edit" and (value is None or not str(value).strip()):
                raise ValueError("enter a value to save")
            # AI never writes a value outside the candidates: an unmatched suggestion falls back to the baseline;
            # ZIPs and date orders are text ("02134" is not "2134")
            same = (lambda a, b: str(a) == str(b)) if kind in ("zip", "date_batch") else _eq
            s = sug.get("value") if sug else None
            v = {"approve": s if s is not None and any(o is not None and same(s, o) for o in _options(p)) else p.get("baseline"),
                 "reject": p.get("baseline"), "edit": value}[action]
            if kind == "date_batch" and v not in ("dmy", "mdy"):
                return False  # nothing to apply: the item stays open
            if action == "approve" and v is None:  # same rule as an empty edit: never write a null decision
                raise ValueError("no suggestion matches a current candidate; pick a value instead")
            v = _check(kind, v)
        c.execute("INSERT INTO decisions (item_id, house_id, field, value, fingerprint, actor, action) "
                  "VALUES (%s, %s, %s, %s, %s, %s, %s) ON CONFLICT (item_id) DO NOTHING",
                  (item_id, it["house_id"], it["field"], Jsonb(v),
                   fingerprint(_candidates(p)) if kind in ("price", "physical") else None, actor, action))
        c.execute("UPDATE review_items SET status = 'decided' WHERE id = %s", (item_id,))
        if v == "merge":  # house link: the near row's address now belongs to the other house
            c.execute("INSERT INTO house_addresses (key, house_id) VALUES (%s, %s) "
                      "ON CONFLICT (key) DO UPDATE SET house_id = EXCLUDED.house_id", (p["move_key"], p["into"]))
        if kind == "date_batch" and v:
            c.execute("UPDATE batches SET date_order = date_order || jsonb_build_object(%s::text, %s::text) "
                      "WHERE id = %s", (p["separator"], v, it["batch_id"]))
        _recompute(c, today or date.today(), {"item_id": item_id})
    return True


def _options(p: dict) -> list:
    return [c["value"] for c in p.get("candidates", [])] + p.get("options", [])


def _check(kind, v):
    """Trust boundary: edit values arrive from a form."""
    if v is None:
        return None
    if kind == "zip":
        if not re.fullmatch(r"\d{5}", str(v).strip()):
            raise ValueError("zip must be 5 digits")
        return str(v).strip()
    if kind == "date_batch":
        if v not in ("dmy", "mdy"):
            raise ValueError("date order must be dmy or mdy")
        return v
    f = float(str(v).replace(",", "").replace("$", "").strip())
    if not math.isfinite(f) or f < 0:
        raise ValueError("value must be a non-negative number")
    return f


def add_comment(pool, item_id: int, body: str) -> None:
    if body and body.strip():
        with pool.connection() as c, c.transaction():
            c.execute("SELECT pg_advisory_xact_lock(4243, %s)", (item_id,))  # one writer per item: count + insert is exact
            if c.execute("SELECT count(*) AS n FROM comments WHERE item_id = %s", (item_id,)).fetchone()["n"] >= MAX_COMMENTS:
                raise ValueError(f"This item already has {MAX_COMMENTS} comments.")
            c.execute("INSERT INTO comments (item_id, body) VALUES (%s, %s)", (item_id, body.strip()))


def save_suggestion(pool, item_id: int, suggestion: dict | None, thread_id: str) -> None:
    """No-op for a run started before a reset: item ids restart, so the id may now be another item."""
    with pool.connection() as c:
        c.execute("UPDATE review_items SET ai_suggestion = %s, thread_id = %s WHERE id = %s "
                  "AND %s = coalesce((SELECT gen FROM workspace), 0)",
                  (Jsonb(suggestion) if suggestion is not None else None, thread_id, item_id,
                   int(thread_id.split(":")[0])))


def rollback(pool, batch_id: int, today: date | None = None) -> None:
    with pool.connection() as c, c.transaction():
        c.execute(LOCK)
        if c.execute("UPDATE batches SET active = false WHERE id = %s AND active RETURNING id", (batch_id,)).fetchone():
            _recompute(c, today or date.today(), {"batch_id": batch_id, "reason": f"rollback of import {batch_id}"})


def reset_demo(pool, today: date | None = None, ai_city=None) -> None:
    rows = read_csv(SEED_FILE.read_bytes())
    ai_city = _ask_ai_city(pool, rows, today or date.today(), ai_city)  # reset forgets stored fixes: ask for all
    with pool.connection() as c, c.transaction():
        c.execute(LOCK)
        c.execute(f"TRUNCATE {APP_TABLES} RESTART IDENTITY CASCADE")
        c.execute("INSERT INTO workspace (id, gen) VALUES (1, 1) ON CONFLICT (id) DO UPDATE SET gen = workspace.gen + 1")
        _import(c, SEED_FILE.name, rows, today or date.today(), ai_city)


# ---- readers ----

def get_item(pool, item_id: int) -> dict | None:
    with pool.connection() as c:
        it = c.execute("SELECT * FROM review_items WHERE id = %s", (item_id,)).fetchone()
        if not it:
            return None
        p = it.pop("payload")
        comments = c.execute("SELECT body, created_at FROM comments WHERE item_id = %s ORDER BY id", (item_id,)).fetchall()
        decision = c.execute("SELECT value, actor, action FROM decisions WHERE item_id = %s", (item_id,)).fetchone()
        return {**p, **it, "address": p.get("address") or p.get("address_b") or p.get("address_a"),
                "candidates": p.get("candidates") or [{"value": o} for o in p.get("options", [])],
                "baseline": p.get("baseline"), "near_match": it["kind"] == "near_dup",
                "gen": _gen(c), "comments": comments, "decision": decision}


def house_history(pool, house_id: str, page: int = 1) -> list[dict]:
    """One PAGE+1 slice of the house's audit events (the extra row says a next page exists)."""
    with pool.connection() as c:
        return c.execute("SELECT * FROM audit_events WHERE house_id = %s ORDER BY id LIMIT %s OFFSET %s",
                         (house_id, PAGE + 1, page * PAGE - PAGE)).fetchall()


def export_csv(pool) -> str:
    with pool.connection() as c:
        golden = c.execute("SELECT * FROM golden ORDER BY house_id").fetchall()
    fields = sorted({f for g in golden for f in g["values"]})
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(["house_id", *fields, "complete", "ai_corrected", "history"])
    for g in golden:
        w.writerow([g["house_id"], *(_cell(g["values"].get(f)) for f in fields), g["complete"], g["ai_corrected"],
                    f"/houses/{g['house_id']}"])
    return out.getvalue()


def _cell(v):
    return "'" + v if isinstance(v, str) and v[:1] in ("=", "+", "-", "@", "\t", "\r") else v  # CSV formula injection


# one status per golden house: an open review item wins, then missing fields, else ready
_STATUS = ("SELECT house_id, CASE WHEN EXISTS (SELECT 1 FROM review_items i WHERE i.house_id = g.house_id AND "
           "i.status = 'open') THEN 'decide' WHEN complete THEN 'ready' ELSE 'incomplete' END AS s FROM golden g")


def landing_stats(pool) -> dict:
    with pool.connection() as c:
        imports = c.execute("SELECT id, filename, active, created_at, summary FROM batches ORDER BY id DESC").fetchall()
        houses = c.execute("SELECT count(*) AS n, count(*) FILTER (WHERE s = 'ready') AS good, "
                           f"count(*) FILTER (WHERE s = 'decide') AS decide FROM ({_STATUS}) t").fetchone()
        open_items = c.execute("SELECT count(*) AS n FROM review_items WHERE status = 'open'").fetchone()["n"]
        # AI unsure = the review thread ran and left no usable suggestion (parse error, exception, budget, verify)
        ai_unsure = c.execute("SELECT count(*) AS n FROM review_items WHERE status <> 'superseded' AND thread_id "
                              "IS NOT NULL AND (ai_suggestion IS NULL OR ai_suggestion->>'action' = 'unsure')"
                              ).fetchone()["n"]
    active = [b for b in imports if b["active"]]
    quarantined = sum(b["summary"]["quarantined"] for b in active)
    total = houses["n"] + quarantined
    summary = active[0]["summary"] if active else {}
    return {"summary": summary, "sources": summary.get("sources", {}), "houses": houses["n"],
            "quarantined": quarantined, "quality_pct": round(100 * houses["good"] / total, 1) if total else 0.0,
            "open_items": open_items, "ai_unsure": ai_unsure, "imports": imports, "ready": houses["good"],
            "decide": houses["decide"]}


def golden_status(pool) -> list[tuple[str, str]]:
    """(house_id, "ready" | "incomplete" | "decide") per golden house, in that order; same rule as landing_stats."""
    # only called while the landing grid is drawn (GRID_MAX cells); past that the bar uses landing_stats' counts
    with pool.connection() as c:
        return [(r["house_id"], r["s"]) for r in c.execute(_STATUS + " ORDER BY s DESC, house_id")]


def item_ids(pool, house_id: str | None = None, page: int | None = None) -> list[int]:
    """Open items (the queue), or every item of one house (its history page). page=N: one PAGE+1 slice (the extra
    id says a next page exists)."""
    with pool.connection() as c:
        q = ("SELECT id FROM review_items WHERE status = 'open' ORDER BY house_id NULLS FIRST, id" if house_id is None
             else "SELECT id FROM review_items WHERE house_id = %(h)s ORDER BY id")
        if page:
            q += " LIMIT %(n)s OFFSET %(o)s"
        return [r["id"] for r in c.execute(q, {"h": house_id, "n": PAGE + 1, "o": (page or 1) * PAGE - PAGE})]


def open_count(pool) -> int:
    with pool.connection() as c:
        return c.execute("SELECT count(*) AS n FROM review_items WHERE status = 'open'").fetchone()["n"]


def golden_row(pool, house_id: str) -> dict | None:
    with pool.connection() as c:
        return c.execute("SELECT * FROM golden WHERE house_id = %s", (house_id,)).fetchone()


def scorecard_inputs(pool) -> dict:
    """What scorecard.score_against_truth needs, read from the persisted state (house links stand in for row_house)."""
    with pool.connection() as c:
        golden = {g["house_id"]: g["values"] for g in c.execute("SELECT house_id, values FROM golden")}
        rows = [r["data"] for r in c.execute("SELECT r.data FROM raw_rows r JOIN batches b ON b.id = r.batch_id "
                                             "WHERE b.active ORDER BY b.id, r.idx")]
        links = {r["key"]: r["house_id"] for r in c.execute("SELECT key, house_id FROM house_addresses")}
        seed = c.execute("SELECT EXISTS (SELECT 1 FROM batches WHERE active AND row_hash_set = %s) AS x",
                         (_seed_hash_set(),)).fetchone()["x"]  # the seed's rows, whatever the file was called
        decided = c.execute("SELECT d.house_id, d.field, i.ai_suggestion -> 'value' AS ai_value, "
                            "i.payload -> 'baseline' AS baseline FROM decisions d JOIN review_items i ON i.id = d.item_id "
                            "WHERE i.kind IN ('price', 'physical') AND i.ai_suggestion IS NOT NULL").fetchall()
    return {"golden": golden, "messy_rows": rows, "links": links, "decided": decided, "seed_active": seed}
