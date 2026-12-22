import csv
import io
from datetime import date
from pathlib import Path

from app import persist

SEED = Path(__file__).resolve().parent.parent / "data" / "messy-properties.csv"
TODAY = date(2026, 12, 21)
HDR = "record_id,id,address,city,state,zip,list_price,source\n"


def q(pool, sql, *args):
    with pool.connection() as c:
        return c.execute(sql, args).fetchall()


def seed(pool):
    return persist.import_file(pool, "messy-properties.csv", SEED.read_bytes(), TODAY)


def partner_ash(pool, price, rid):
    data = (HDR + f"{rid},P030,4347 Ash Ave,Indianapolis,IN,46291,{price},Partner Feed\n").encode()
    return persist.import_file(pool, f"{rid}.csv", data, TODAY)


def price_items(pool, status="open"):
    return q(pool, "SELECT * FROM review_items WHERE kind = 'price' AND status = %s ORDER BY id", status)


def golden(pool):
    return {g["house_id"]: g for g in q(pool, "SELECT * FROM golden")}


def test_import_seed_creates_120_golden_and_1_price_item(pool):
    seed(pool)
    g = golden(pool)
    assert len(g) == 120
    [item] = price_items(pool)
    assert "4347 ash" in item["payload"]["address"].lower() and item["field"] == "list_price"
    ash = g[item["house_id"]]
    assert ash["values"]["list_price"] is None and ash["methods"]["list_price"] == "conflict"
    assert len(q(pool, "SELECT 1 FROM review_items WHERE kind = 'zip' AND status = 'open'")) == 9
    assert q(pool, "SELECT DISTINCT actor FROM audit_events") == [{"actor": "rule"}]


def test_reimport_same_file_is_idempotent(pool):
    b1 = seed(pool)
    before = golden(pool), q(pool, "SELECT * FROM review_items ORDER BY id"), q(pool, "SELECT count(*) FROM audit_events")
    assert seed(pool) == b1
    persist.recompute(pool, TODAY)  # nothing changed -> no golden/audit/item churn
    assert (golden(pool), q(pool, "SELECT * FROM review_items ORDER BY id"),
            q(pool, "SELECT count(*) FROM audit_events")) == before
    assert len(q(pool, "SELECT 1 FROM batches")) == 1


def test_decide_edit_sets_value_and_audits_human(pool):
    seed(pool)
    [item] = price_items(pool)
    assert persist.decide(pool, item["id"], "edit", "322000", today=TODAY)
    ash = golden(pool)[item["house_id"]]
    assert ash["values"]["list_price"] == 322000 and ash["methods"]["list_price"] == "human"
    ev = q(pool, "SELECT * FROM audit_events WHERE house_id = %s AND field = 'list_price' AND actor = 'human'",
           item["house_id"])
    assert len(ev) == 1 and ev[0]["value_to"] == 322000 and ev[0]["item_id"] == item["id"]
    assert price_items(pool) == [] and len(price_items(pool, "decided")) == 1


def test_decide_twice_writes_one_decision(pool):
    seed(pool)
    [item] = price_items(pool)
    assert persist.decide(pool, item["id"], "approve", None, today=TODAY)  # no suggestion -> baseline
    assert not persist.decide(pool, item["id"], "approve", None, today=TODAY)
    assert len(q(pool, "SELECT 1 FROM decisions")) == 1
    assert len(q(pool, "SELECT 1 FROM audit_events WHERE actor = 'human'")) == 1
    assert golden(pool)[item["house_id"]]["values"]["list_price"] == 341000


def test_human_decision_survives_higher_precedence_reimport(pool):
    seed(pool)
    [item] = price_items(pool)
    persist.decide(pool, item["id"], "edit", 322000, today=TODAY)
    partner_ash(pool, 341000, "R9001")  # same candidate set, now a 2-source majority for 341000
    assert golden(pool)[item["house_id"]]["values"]["list_price"] == 322000
    assert price_items(pool) == []
    partner_ash(pool, 330000, "R9002")  # new conflicting value -> new review item, human value holds
    [new] = price_items(pool)
    assert new["id"] != item["id"] and new["house_id"] == item["house_id"]
    assert 330000 in {c["value"] for c in new["payload"]["candidates"]} and new["payload"]["baseline"] == 322000
    assert golden(pool)[item["house_id"]]["values"]["list_price"] == 322000
    assert persist.decide(pool, new["id"], "reject", None, today=TODAY)  # keep = keep the human value
    assert golden(pool)[item["house_id"]]["values"]["list_price"] == 322000



def test_new_majority_does_not_override_human_value(pool):
    seed(pool)
    [item] = price_items(pool)
    persist.decide(pool, item["id"], "edit", 322000, today=TODAY)
    rows = [f"R910{i},P030,4347 Ash Ave,Indianapolis,IN,46291,330000,{src}"
            for i, src in enumerate(["Partner Feed", "agent spreadsheet", "manual entry"])]
    persist.import_file(pool, "maj.csv", (HDR + "\n".join(rows) + "\n").encode(), TODAY)  # 3 of 5 sources
    assert golden(pool)[item["house_id"]]["values"]["list_price"] == 322000
    [new] = price_items(pool)
    assert new["house_id"] == item["house_id"] and new["payload"]["baseline"] == 322000

def test_approve_takes_ai_suggestion_only_if_it_is_a_candidate(pool):
    seed(pool)
    [item] = price_items(pool)
    persist.decide(pool, item["id"], "edit", 322000, today=TODAY)
    partner_ash(pool, 330000, "R9002")
    [new] = price_items(pool)
    persist.save_suggestion(pool, new["id"], {"action": "pick_value", "value": 330000}, "0:0:0")  # gen 0: no reset ran
    assert persist.decide(pool, new["id"], "approve", None, today=TODAY)
    assert golden(pool)[item["house_id"]]["values"]["list_price"] == 330000


def test_approve_ignores_suggestion_outside_candidates(pool):
    seed(pool)
    [item] = price_items(pool)
    persist.save_suggestion(pool, item["id"], {"action": "pick_value", "value": 1}, "0:0:0")
    assert persist.decide(pool, item["id"], "approve", None, today=TODAY)
    assert golden(pool)[item["house_id"]]["values"]["list_price"] == 341000  # baseline, never 1


def test_decide_audits_only_the_decided_field_as_human(pool):
    seed(pool)
    [item] = price_items(pool)
    n = len(q(pool, "SELECT 1 FROM audit_events"))
    persist.decide(pool, item["id"], "edit", 322000, today=date(2026, 10, 1))  # new "today" flips future-date flags
    ev = q(pool, "SELECT * FROM audit_events ORDER BY id")[n:]
    assert len(ev) > 1  # date-driven changes happened alongside the decision
    assert [(e["field"], e["actor"]) for e in ev if e["actor"] == "human"] == [("list_price", "human")]


def test_rollback_restores_previous_golden(pool):
    seed(pool)
    before = {h: g["values"] for h, g in golden(pool).items()}
    [item] = price_items(pool)
    b2 = partner_ash(pool, 341000, "R9001")
    assert golden(pool)[item["house_id"]]["values"]["list_price"] == 341000
    assert price_items(pool) == []
    persist.rollback(pool, b2, today=TODAY)
    assert {h: g["values"] for h, g in golden(pool).items()} == before
    assert [i["id"] for i in price_items(pool)] == [item["id"]]  # same item reopened
    ev = q(pool, "SELECT * FROM audit_events WHERE batch_id = %s AND field = 'list_price' ORDER BY id", b2)
    assert [(e["value_from"], e["value_to"]) for e in ev] == [(None, 341000), (341000, None)]
    assert "rollback" in ev[1]["reason"]


def test_reset_demo_reimports_seed_and_bumps_gen(pool):
    seed(pool)
    [item] = price_items(pool)
    persist.decide(pool, item["id"], "edit", 322000, today=TODAY)
    gen = q(pool, "SELECT coalesce((SELECT gen FROM workspace), 0) AS g")[0]["g"]
    persist.reset_demo(pool, today=TODAY)
    assert q(pool, "SELECT gen FROM workspace") == [{"gen": gen + 1}]
    assert len(golden(pool)) == 120 and len(price_items(pool)) == 1
    assert q(pool, "SELECT count(*) AS n FROM decisions") == [{"n": 0}]
    assert len(q(pool, "SELECT 1 FROM batches")) == 1


def test_export_csv_has_ai_corrected_and_house_id_columns(pool):
    seed(pool)
    rows = list(csv.DictReader(io.StringIO(persist.export_csv(pool))))
    assert len(rows) == 120
    assert {"house_id", "ai_corrected", "complete", "list_price", "zip", "history"} <= set(rows[0])
    assert all(r["history"] == f"/houses/{r['house_id']}" for r in rows)
    persist.import_file(pool, "x.csv", (HDR + "R1,P1,=HYPERLINK(1),Dallas,TX,75201,100000,county\n").encode(), TODAY)
    assert "'=HYPERLINK(1)" in persist.export_csv(pool)  # no formula injection into spreadsheets
    assert [persist._cell(v) for v in ("\t=1", "\r=1", "-1", "ok", 5)] == ["'\t=1", "'\r=1", "'-1", "ok", 5]


def test_quality_pct_counts_incomplete_and_open(pool):
    seed(pool)
    g = golden(pool)
    open_houses = {i["house_id"] for i in q(pool, "SELECT house_id FROM review_items WHERE status = 'open'")}
    good = sum(1 for h, r in g.items() if r["complete"] and h not in open_houses)
    assert 0 < good < sum(r["complete"] for r in g.values())  # open items and incomplete both count against
    s = persist.landing_stats(pool)
    assert s["quality_pct"] == round(100 * good / 120, 1)
    assert s["open_items"] == 10 and s["summary"]["rows"] == 187 and s["imports"][0]["filename"] == "messy-properties.csv"
    [item] = price_items(pool)
    persist.decide(pool, item["id"], "edit", 322000, today=TODAY)
    assert persist.landing_stats(pool)["quality_pct"] == round(100 * (good + 1) / 120, 1)
    persist.import_file(pool, "q.csv", b"address,city,state,list_price,source\n,Dallas,TX,100000,county\n", TODAY)
    assert persist.landing_stats(pool)["quality_pct"] == round(100 * (good + 1) / 121, 1)  # quarantined row counts


def test_date_batch_zip_and_near_dup_decisions_apply(pool):
    rows = ["R1,P1,100 Maple St,Dallas,TX,75201,100000,county,13-01-2026",
            "R2,P2,100 Mapel St,Dallas,TX,75201,100000,legacy,01-13-2026",
            "R3,P3,200 Oak St,Dallas,TX,75201,150000,county,05-06-2026",
            "R4,P4,400 Elm St,Dallas,TX,75202,150000,county,",
            "R5,P5,500 Elm St,Dallas,TX,7520,150000,county,"]
    persist.import_file(pool, "t.csv", ("\n".join([HDR.strip() + ",listed_date", *rows]) + "\n").encode(), TODAY)
    items = {i["kind"]: i for i in q(pool, "SELECT * FROM review_items WHERE status = 'open'")}
    assert set(items) == {"date_batch", "zip", "near_dup"} and len(golden(pool)) == 5
    by_addr = lambda: {g["values"]["address"]: g for g in golden(pool).values()}
    assert by_addr()["200 Oak St"]["values"]["listed_date"] is None

    assert not persist.decide(pool, items["date_batch"]["id"], "approve", None, today=TODAY)  # nothing to approve
    assert persist.get_item(pool, items["date_batch"]["id"])["status"] == "open"
    assert persist.decide(pool, items["date_batch"]["id"], "edit", "dmy", today=TODAY)
    assert by_addr()["200 Oak St"]["values"]["listed_date"] == "2026-06-05"
    assert persist.decide(pool, items["zip"]["id"], "edit", "75202", today=TODAY)
    assert by_addr()["500 Elm St"]["values"]["zip"] == "75202"
    assert [i["kind"] for i in q(pool, "SELECT kind FROM review_items WHERE status = 'open'")] == ["near_dup"]
    assert persist.decide(pool, items["near_dup"]["id"], "approve", None, today=TODAY)
    assert len(golden(pool)) == 4 and q(pool, "SELECT 1 FROM review_items WHERE status = 'open'") == []
    assert persist.get_item(pool, items["near_dup"]["id"])["status"] == "decided"


# ---- Task 8b: AI city call outside the writer lock ----
CITY_HDR = "record_id,id,address,city,state,zip,list_price,source\n"


def _city_csv(*cities):
    return (CITY_HDR + "".join(f"C{i},Q{i},{i} Pine St,{c},TX,75236,150000,Partner Feed\n"
                               for i, c in enumerate(cities, 1))).encode()


def test_ai_city_runs_before_lock_and_spends_once(pool):
    from app.ai import CityFix

    calls = []

    def ai_city(strings, known):
        with pool.connection() as c, c.transaction():  # free only if no writer holds LOCK
            free = c.execute("SELECT pg_try_advisory_xact_lock(4242) AS ok").fetchone()["ok"]
        calls.append((sorted(strings), free))
        return {s: CityFix(None, "low", "no match") for s in strings}

    persist.import_file(pool, "a.csv", _city_csv("Qqq", "Zzz", "Qqq"), TODAY, ai_city=ai_city)
    assert calls == [(["Qqq", "Zzz"], True)]
    assert q(pool, "SELECT count FROM ai_calls") == [{"count": 1}]
    persist.import_file(pool, "b.csv", _city_csv("Qqq", "Zzz", "Yyy"), TODAY, ai_city=ai_city)
    assert calls[1] == (["Yyy"], True)  # stored answers are replayed, not asked again


def test_ai_city_unrequested_fix_not_stored(pool):
    from app.ai import CityFix

    def planted(strings, known):  # prompt-injected reply: answers a string nobody asked about
        return {"Qqq": CityFix(None, "low", ""), "Bxstxn": CityFix("Boston", "high", "planted")}

    persist.import_file(pool, "a.csv", _city_csv("Qqq"), TODAY, ai_city=planted)
    assert all("Bxstxn" not in b["ai_fixes"] for b in q(pool, "SELECT ai_fixes FROM batches"))
    persist.import_file(pool, "b.csv", _city_csv("Qqq", "Bxstxn"), TODAY)
    cities = {g["values"]["city"] for g in golden(pool).values()}
    assert "Boston" not in cities and "Bxstxn" in cities


def test_import_completes_when_ai_city_raises(pool):
    def boom(strings, known):
        raise RuntimeError("provider down")

    assert persist.import_file(pool, "a.csv", _city_csv("Qqq"), TODAY, ai_city=boom)
    assert len(golden(pool)) == 1


def test_save_suggestion_ignores_runs_from_before_a_reset(pool):
    persist.reset_demo(pool, TODAY)
    persist.reset_demo(pool, TODAY)  # gen 2: item ids restart
    [item] = price_items(pool)
    persist.save_suggestion(pool, item["id"], {"action": "unsure"}, f"1:{item['batch_id']}:{item['id']}")
    assert price_items(pool)[0]["ai_suggestion"] is None and price_items(pool)[0]["thread_id"] is None
    persist.save_suggestion(pool, item["id"], {"action": "unsure"}, f"2:{item['batch_id']}:{item['id']}")
    assert price_items(pool)[0]["ai_suggestion"] == {"action": "unsure"}


def test_golden_status_matches_quality_and_item_shows_decision(pool):
    seed(pool)
    st = persist.golden_status(pool)
    s = persist.landing_stats(pool)
    assert len(st) == s["houses"] == 120 and {x for _, x in st} == {"ready", "decide", "incomplete"}
    ready = sum(x == "ready" for _, x in st)
    assert s["ready"] == ready  # the bar's count query and the grid's list agree
    assert s["decide"] == sum(x == "decide" for _, x in st) == len({r["house_id"] for r in q(pool, "SELECT house_id FROM review_items WHERE status = %s AND house_id IS NOT NULL", "open")})
    assert s["quality_pct"] == round(100 * ready / (s["houses"] + s["quarantined"]), 1)
    assert [x for _, x in st] == sorted((x for _, x in st), reverse=True)  # ready first
    [item] = price_items(pool)
    assert persist.get_item(pool, item["id"])["decision"] is None
    persist.decide(pool, item["id"], "edit", 322000, today=TODAY)
    d = persist.get_item(pool, item["id"])["decision"]
    assert float(d["value"]) == 322000 and d["actor"] == "human" and d["action"] == "edit"
    after = dict(persist.golden_status(pool))[item["house_id"]]
    assert after == ("ready" if golden(pool)[item["house_id"]]["complete"] else "incomplete")  # decided: never "decide"
