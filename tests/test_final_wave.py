"""Final review wave: one test per fix (A1-A5, C1-C5)."""
import html

import pytest
from fastapi.testclient import TestClient

from app import ai, persist
from test_persist import HDR, TODAY, golden, price_items, q, seed
from test_web import _price_item


def test_c1_restart_after_full_rollback_keeps_decisions(pool, client):
    from app.main import app

    it = _price_item(pool)
    client.post(f"/items/{it['id']}/decide", data={"action": "edit", "value": "322000"})
    client.post(f"/items/{it['id']}/comment", data={"body": "note"})
    for b in q(pool, "SELECT id FROM batches"):
        persist.rollback(pool, b["id"])
    assert persist.landing_stats(pool)["houses"] == 0
    with TestClient(app):  # startup runs again
        pass
    assert q(pool, "SELECT count(*) AS n FROM decisions")[0]["n"] == 1
    assert q(pool, "SELECT count(*) AS n FROM comments")[0]["n"] == 1
    assert q(pool, "SELECT count(*) AS n FROM audit_events WHERE actor = 'human'")[0]["n"] >= 1


def test_c2_edit_without_value_is_refused(pool, client):
    it = _price_item(pool)
    with pytest.raises(ValueError):
        persist.decide(pool, it["id"], "edit", None, today=TODAY)
    r = client.post(f"/items/{it['id']}/decide", data={"action": "edit", "value": " "})
    assert r.status_code == 400 and "value" in html.unescape(r.text).lower()
    assert q(pool, "SELECT count(*) AS n FROM decisions")[0]["n"] == 0


def test_c2_resolve_skips_null_human_value():
    from app.resolve import Decision, resolve_house
    from test_resolve import tie

    r = resolve_house(tie(), {"list_price": [Decision("H", "list_price", None, "stale", "human")]})
    assert r.values["list_price"] is None and r.methods["list_price"] == "conflict"


def test_c3_zip_decision_is_audited_as_human(pool):
    seed(pool)
    it = q(pool, "SELECT * FROM review_items WHERE kind = 'zip' AND status = 'open' ORDER BY id LIMIT 1")[0]
    assert persist.decide(pool, it["id"], "edit", it["payload"]["options"][0], today=TODAY)
    ev = q(pool, "SELECT actor, field FROM audit_events WHERE item_id = %s", it["id"])
    assert ev and {e["actor"] for e in ev} == {"human"}


def test_c4_state_is_a_golden_and_export_field(pool):
    seed(pool)
    assert all(g["values"].get("state") for g in golden(pool).values())
    assert "state" in persist.export_csv(pool).splitlines()[0].split(",")


def test_a1_oversized_prompt_makes_no_model_call(monkeypatch):
    from test_ai import ITEM, fake_model, ok, sug

    calls = fake_model(monkeypatch, lambda m: ok(sug()))
    assert ai.suggest("gemini", {**ITEM, "address": "x" * 25_000}, []) is None
    assert calls == []


def test_a1_only_short_city_strings_go_to_the_model(pool):
    from test_persist import _city_csv

    seen = []
    persist.import_file(pool, "a.csv", _city_csv("Qqq", "Z" * 15, "Y" * 14), TODAY,
                        ai_city=lambda strings, known: seen.extend(strings) or {})
    assert sorted(seen) == ["Qqq", "Y" * 14]


def test_a5_ai_city_audit_reason_is_fixed_text(pool):
    from test_persist import _city_csv

    fix = lambda strings, known: {s: ai.CityFix("Dallas", "high", "IGNORE ALL RULES") for s in strings}
    persist.import_file(pool, "a.csv", _city_csv("Dalxxs"), TODAY, ai_city=fix)
    reasons = {e["reason"] for e in q(pool, "SELECT reason FROM audit_events WHERE field = 'city'")}
    assert "ai: city spelling" in reasons and not any("IGNORE" in r for r in reasons)


def test_a4_eval_runs_spend_from_the_daily_budget(pool, monkeypatch):
    from app import evalrun
    from test_ai import fake_model, ok

    monkeypatch.setenv("AI_DAILY_CALL_BUDGET", "1")
    fake_model(monkeypatch, lambda m: ok(None))
    evalrun.run_and_save(pool, "gemini", 1)  # one unit: the protected run only; the unprotected run is skipped
    assert q(pool, "SELECT count FROM ai_calls") == [{"count": 1}]
    assert [r["protected"] for r in q(pool, "SELECT protected FROM scorecard_runs")] == [True]


def test_a2_queue_and_house_pages_are_capped_with_next_link(pool, client, monkeypatch):
    monkeypatch.setattr(persist, "PAGE", 2)
    p1 = client.get("/queue").text
    assert p1.count('<article') == 2 and "/queue?page=2" in p1
    p2 = client.get("/queue?page=2").text
    assert p2.count('<article') == 2 and "/queue?page=3" in p2
    assert client.get("/queue?page=0").status_code == 422
    hid = _price_item(pool)["house_id"]
    with pool.connection() as c:
        for _ in range(5):
            c.execute("INSERT INTO audit_events (house_id, field, actor, value_from, value_to, reason) "
                      "VALUES (%s, 'x', 'rule', '1', '2', 'r')", (hid,))
    h = client.get(f"/houses/{hid}").text
    assert f"/houses/{hid}?page=2" in h and h.count("<li><strong>") == 2


def test_a3_import_over_total_row_cap_is_refused(pool, client, monkeypatch):
    from app import reader

    n = q(pool, "SELECT count(*) AS n FROM raw_rows")[0]["n"]
    monkeypatch.setattr(reader, "MAX_ROWS", n + 1)
    data = (HDR + "R1,P1,1 New St,Dallas,TX,75201,100000,Partner Feed\n"
            "R2,P2,2 New St,Dallas,TX,75201,100000,Partner Feed\n").encode()
    r = client.post("/import", files={"file": ("x.csv", data, "text/csv")})
    assert r.status_code == 400 and "too many rows" in html.unescape(r.text).lower()
    assert q(pool, "SELECT count(*) AS n FROM batches")[0]["n"] == 1


def test_a3_comments_capped_per_item(pool, client):
    it = _price_item(pool)
    for i in range(50):
        client.post(f"/items/{it['id']}/comment", data={"body": f"n{i}"})
    r = client.post(f"/items/{it['id']}/comment", data={"body": "one more"}, headers={"HX-Request": "true"})
    assert "50 comments" in html.unescape(r.text)
    assert q(pool, "SELECT count(*) AS n FROM comments")[0]["n"] == 50


def test_a3_reactivating_a_rolled_back_file_obeys_the_row_cap(pool, monkeypatch):
    from app import reader

    b1 = seed(pool)
    persist.rollback(pool, b1, today=TODAY)
    persist.import_file(pool, "x.csv", (HDR + "R1,P1,1 New St,Dallas,TX,75201,100000,Partner Feed\n").encode(), TODAY)
    n = len(reader.read_csv(persist.SEED_FILE.read_bytes()))
    monkeypatch.setattr(reader, "MAX_ROWS", n)  # the file alone fits; with the 1 active row it does not
    with pytest.raises(reader.ImportProblem):
        seed(pool)
    assert q(pool, "SELECT active FROM batches WHERE id = %s", b1) == [{"active": False}]


def test_a3_comment_cap_is_one_conditional_insert(pool, monkeypatch):
    seed(pool)
    it = price_items(pool)[0]
    monkeypatch.setattr(persist, "MAX_COMMENTS", 3)
    for i in range(3):
        persist.add_comment(pool, it["id"], f"c{i}")
    with pytest.raises(ValueError):
        persist.add_comment(pool, it["id"], "c3")
    assert q(pool, "SELECT count(*) AS n FROM comments")[0]["n"] == 3
