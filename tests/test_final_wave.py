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
