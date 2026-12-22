"""Web UI (Task 7). `pool` truncates first, so the client's lifespan seeds the demo (golden empty -> reset_demo)."""
import html

import pytest


def _one(pool, sql, *args):
    with pool.connection() as c:
        return c.execute(sql, args).fetchone()


def _count(pool, table):
    return _one(pool, f"SELECT count(*) AS n FROM {table}")["n"]


def _price_item(pool):
    return _one(pool, "SELECT id, house_id FROM review_items WHERE kind = 'price' AND status = 'open' ORDER BY id")


def test_landing_shows_quality_and_open_items(pool, client):
    from app.persist import landing_stats

    s = landing_stats(pool)
    assert s["houses"] > 0 and s["open_items"] > 0  # seeded on first boot
    r = client.get("/")
    assert r.status_code == 200
    page = html.unescape(r.text)
    assert "Data quality" in page and f"{s['quality_pct']}%" in page
    assert f"{s['open_items']} open" in page and 'href="/queue"' in page
    assert all(src in page for src in s["sources"])  # per-source table
    assert 'action="/import"' in page and "messy-properties.csv" in page  # upload form + import history


@pytest.mark.parametrize("name,data,msg", [
    ("empty.csv", b"", "empty"),
    ("header.csv", b"address,city,state,list_price,source\n", "no data rows"),
    ("pic.png", b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00", "not a CSV"),
    ("big.csv", b"a" * (5 * 1024 * 1024 + 1), "5 MB"),
])
def test_upload_bad_file_shows_error_no_batch(pool, client, name, data, msg):
    before = _count(pool, "batches")
    r = client.post("/import", files={"file": (name, data, "text/csv")})
    assert r.status_code == 400
    assert msg in html.unescape(r.text)
    assert _count(pool, "batches") == before


def test_decide_post_then_history_shows_human_event(pool, client):
    it = _price_item(pool)
    r = client.post(f"/items/{it['id']}/decide", data={"action": "edit", "value": "322000"})
    assert r.status_code == 200 and r.url.path == "/queue"  # redirected (no HX-Request)
    h = client.get(f"/houses/{it['house_id']}")
    assert h.status_code == 200
    assert "human" in h.text and "322000" in h.text.replace(",", "")


def test_decide_double_post_one_decision(pool, client):
    it = _price_item(pool)
    hx = {"HX-Request": "true"}
    a = client.post(f"/items/{it['id']}/decide", data={"action": "approve"}, headers=hx)
    b = client.post(f"/items/{it['id']}/decide", data={"action": "approve"}, headers=hx)
    assert a.status_code == b.status_code == 200
    assert "<html" not in a.text and "decided" in a.text.lower()  # partial card swap
    assert _one(pool, "SELECT count(*) AS n FROM decisions WHERE item_id = %s", it["id"])["n"] == 1


def test_decide_bad_value_is_not_a_500(pool, client):
    it = _price_item(pool)
    r = client.post(f"/items/{it['id']}/decide", data={"action": "edit", "value": "lots"})
    assert r.status_code == 400 and _count(pool, "decisions") == 0


def test_comment_persists(pool, client):
    it = _price_item(pool)
    r = client.post(f"/items/{it['id']}/comment", data={"body": "<b>call the county</b>"})
    assert r.status_code == 200
    assert _one(pool, "SELECT body FROM comments WHERE item_id = %s", it["id"])["body"] == "<b>call the county</b>"
    q = client.get("/queue").text
    assert "&lt;b&gt;call the county&lt;/b&gt;" in q and "<b>call the county</b>" not in q  # escaped


def test_export_download(pool, client):
    r = client.get("/export.csv")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/csv")
    header = r.text.splitlines()[0].split(",")
    assert "house_id" in header and "ai_corrected" in header


def test_reset_button(pool, client):
    it = _price_item(pool)
    client.post(f"/items/{it['id']}/decide", data={"action": "approve"})
    assert _count(pool, "decisions") == 1
    r = client.post("/reset")
    assert r.status_code == 200 and r.url.path == "/"
    assert _count(pool, "decisions") == 0 and _count(pool, "golden") > 0


def test_rollback_button(pool, client):
    bid = _one(pool, "SELECT id FROM batches ORDER BY id")["id"]
    r = client.post(f"/batches/{bid}/rollback")
    assert r.status_code == 200 and _count(pool, "golden") == 0


def test_landing_shows_scorecard(pool, client):
    page = client.get("/").text
    assert "Scorecard" in page and "Dedupe precision" in page
    assert "29/30" in page  # precedence-only price baseline on the seed
    assert "How computed" in page or "how computed" in page.lower()


def test_oversize_body_rejected_before_parsing(pool, client):
    from app.main import BODY_CAP

    before = _count(pool, "batches")
    big = b"a" * (BODY_CAP + 1)
    r = client.post("/import", content=big, headers={"content-type": "multipart/form-data; boundary=x"})
    assert r.status_code == 413  # the handler would have answered 400

    def chunks():  # no Content-Length: the middleware has to count what arrives
        for _ in range(BODY_CAP // 65536 + 2):
            yield b"a" * 65536
    r = client.post("/import", content=chunks(), headers={"content-type": "multipart/form-data; boundary=x"})
    assert r.status_code == 413 and _count(pool, "batches") == before


SEED_LINE = "Scorecard covers the seed file"


def test_scorecard_only_while_seed_active(pool, client):
    assert SEED_LINE not in client.get("/").text  # seed active: full panel (other tests check the numbers)
    bid = _one(pool, "SELECT id FROM batches ORDER BY id")["id"]
    client.post(f"/batches/{bid}/rollback")
    page = client.get("/").text
    assert SEED_LINE in page and "Dedupe precision" not in page
    from pathlib import Path
    other = b"".join((Path(__file__).parent.parent / "data" / "properties.csv").read_bytes().splitlines(True)[:4])
    assert client.post("/import", files={"file": ("messy-properties.csv", other, "text/csv")}).status_code == 200
    page = client.get("/").text  # a non-seed file only, even under the seed's name
    assert SEED_LINE in page and "Dedupe precision" not in page


# ---- Task 8b/9b/12: AI provider, review threads, memory ----

HX = {"HX-Request": "true"}
ELM = ("record_id,id,address,city,state,zip,list_price,source\n"
       "E1,P900,12 Elm St,Dallas,TX,75236,200000,Partner Feed\n"
       "E2,P900,12 Elm St,Dallas,TX,75236,210000,county_records\n"
       "E3,P901,9 Oak St,Qqq,TX,75236,150000,Partner Feed\n").encode()


def _keys(monkeypatch, *envs):
    from app import ai

    for spec in ai.PROVIDERS.values():
        monkeypatch.delenv(spec.key_env, raising=False)
    for e in envs:
        monkeypatch.setenv(e, "k")


def _booted(client, pool):
    """Seed items start lazily when their card polls; start them all, as POST /import does after an import."""
    from functools import partial

    from app import persist
    from app import review_graph as rg

    p = client.app.state.pool
    rg.start_pending(client.app.state.graph, persist.item_ids(p), partial(persist.get_item, p))


def _thread(pool, client, item_id):
    tid = _one(pool, "SELECT thread_id FROM review_items WHERE id = %s", item_id)["thread_id"]
    cfg = {"configurable": {"thread_id": tid}}
    return client.app.state.graph.get_state(cfg), cfg


def test_provider_dropdown_hides_unkeyed(pool, client, monkeypatch):
    _keys(monkeypatch, "GOOGLE_API_KEY")
    page = client.get("/").text
    assert 'value="gemini"' in page and 'value="none"' in page
    assert not any(f'value="{p}"' in page for p in ("grok", "openai", "anthropic", "huggingface"))
    _keys(monkeypatch)
    page = client.get("/").text
    assert 'value="gemini"' not in page and 'value="none" selected' in page


def test_import_completes_when_provider_raises(pool, client, monkeypatch):
    from app import ai

    _keys(monkeypatch, "GOOGLE_API_KEY")

    def boom(*a):
        raise RuntimeError("provider down")

    monkeypatch.setattr(ai, "get_structured_model", boom)
    _booted(client, pool)
    r = client.post("/import", data={"provider": "gemini"}, files={"file": ("elm.csv", ELM, "text/csv")})
    assert r.status_code == 200 and r.url.path == "/"
    assert client.cookies.get("provider") == "gemini"
    it = _one(pool, "SELECT id, ai_suggestion, thread_id FROM review_items "
                    "WHERE kind = 'price' AND payload->>'address' = '12 Elm St'")
    assert it["ai_suggestion"] is None and it["thread_id"]  # the review thread ran, AI gave nothing
    card = client.get(f"/items/{it['id']}", headers=HX).text
    assert "AI is unsure" in card and "every 2s" not in card
    import re
    assert int(re.search(r"AI was unsure on (\d+)", client.get("/").text).group(1)) >= 1


def test_decide_resumes_thread_and_remembers(pool, client):
    _booted(client, pool)
    it = _price_item(pool)
    st, cfg = _thread(pool, client, it["id"])
    assert st.next == ("human",)
    client.post(f"/items/{it['id']}/decide", data={"action": "edit", "value": "322000"})
    st = client.app.state.graph.get_state(cfg)
    assert st.next == () and st.values["steps"][-1]["node"] == "apply"
    assert _count(pool, "decisions") == 1
    m = client.app.state.store.get(("decisions", "price"), str(it["id"]))
    assert float(m.value["chosen"]) == 322000 and m.value["action"] == "edit"


def test_concurrent_double_resume_one_decision(pool, client):
    from concurrent.futures import ThreadPoolExecutor
    from functools import partial

    from app import persist
    from app import review_graph as rg

    _booted(client, pool)
    it = _price_item(pool)
    p, g = client.app.state.pool, client.app.state.graph
    go = partial(rg.resume_review, g, it["id"], "approve", None, partial(persist.get_item, p), partial(persist.decide, p))
    with ThreadPoolExecutor(2) as ex:
        list(ex.map(lambda _: go(), range(2)))
    assert _one(pool, "SELECT count(*) AS n FROM decisions WHERE item_id = %s", it["id"])["n"] == 1
    assert len(client.app.state.store.search(("decisions", "price"))) == 1


def test_card_polls_only_while_thinking(pool, client):
    _booted(client, pool)
    it = _price_item(pool)
    assert "every 2s" not in client.get(f"/items/{it['id']}", headers=HX).text  # waiting for a human
    _, cfg = _thread(pool, client, it["id"])
    g = client.app.state.graph
    g.checkpointer.delete_thread(cfg["configurable"]["thread_id"])
    g.invoke({"item_id": it["id"]}, cfg, interrupt_before=["suggest"])  # a run cut off before the AI answered
    card = client.get(f"/items/{it['id']}", headers=HX).text
    assert "AI is reviewing" in card and 'hx-trigger="every 2s"' in card
    card = client.get(f"/items/{it['id']}", headers=HX).text  # the poll restarted the stuck thread
    assert "AI is reviewing" not in card and "every 2s" not in card
    assert [s["node"] for s in g.get_state(cfg).values["steps"]][-1] == "unsure"


def test_card_cites_past_decisions_and_reset_forgets(pool, client):
    _booted(client, pool)
    ash = _price_item(pool)
    client.post(f"/items/{ash['id']}/decide", data={"action": "approve"})
    client.post("/import", files={"file": ("elm.csv", ELM, "text/csv")})
    elm = _one(pool, "SELECT id FROM review_items WHERE kind = 'price' AND payload->>'address' = '12 Elm St'")
    card = client.get(f"/items/{elm['id']}", headers=HX).text
    assert "Based on 1 past decision" in card and f'href="/items/{ash["id"]}"' in card
    page = client.get(f"/items/{ash['id']}")
    assert page.status_code == 200 and "<html" in page.text  # the cited link opens a full page
    assert "timeline" in card  # step timeline rendered
    client.post("/reset")
    assert client.app.state.store.search(("decisions",)) == []


def test_other_posts_capped_at_64kb(pool, client):
    r = client.post("/items/1/comment", content=b"body=" + b"a" * 1_000_000,
                    headers={"content-type": "application/x-www-form-urlencoded"})
    assert r.status_code == 413


def test_cross_origin_post_forbidden(pool, client):
    before = _count(pool, "batches")
    r = client.post("/reset", headers={"Origin": "https://evil.example"}, follow_redirects=False)
    assert r.status_code == 403
    assert _count(pool, "batches") == before  # nothing reset
    r = client.post("/reset", headers={"Origin": "http://testserver"}, follow_redirects=False)
    assert r.status_code == 303


def test_parcel_grid_is_one_image_without_tab_stops(pool, client):
    from app.persist import landing_stats

    s = landing_stats(pool)
    page = client.get("/").text
    label = (f'role="img" aria-label="{s["quality_pct"]}% ready: {s["ready"]} ready, {s["decide"]} need a decision, '
             f'{s["houses"] - s["ready"] - s["decide"]} missing data, {s["quarantined"]} quarantined"')
    assert label in page
    assert page.count('tabindex="-1"') == s["houses"] == page.count('<a href="/houses/')


def test_large_import_draws_bar_without_listing_houses(pool, client, monkeypatch):
    from app import main, persist

    monkeypatch.setattr(main, "GRID_MAX", 10)
    monkeypatch.setattr(persist, "golden_status", lambda p: pytest.fail("listed every house above the cutoff"))
    page = client.get("/").text
    assert 'class="bar" role="img"' in page and 'class="parcels"' not in page


def test_house_page_card_heading_sits_under_review_items(pool, client):
    it = _price_item(pool)
    page = client.get(f"/houses/{it['house_id']}").text
    assert f'<h3 id="item-{it["id"]}-h">' in page and 'class="card-link"' not in page
    swap = client.post(f"/items/{it['id']}/comment", data={"body": "ok"},
                       headers={**HX, "HX-Current-URL": f"http://testserver/houses/{it['house_id']}"}).text
    assert f'<h3 id="item-{it["id"]}-h">' in swap and 'class="card-link"' not in swap
    assert f'<h2 id="item-{it["id"]}-h">' in client.get("/queue").text


def test_stylesheet_url_carries_content_version(pool, client):
    import hashlib
    from pathlib import Path

    v = hashlib.sha1((Path(__file__).parent.parent / "app" / "static" / "style.css").read_bytes()).hexdigest()[:8]
    assert f'/static/style.css?v={v}"' in client.get("/").text  # a new deploy busts browsers' cached CSS


def test_security_headers_on_pages_and_refusals(client):
    for r in (client.get("/"), client.get("/static/style.css"),
              client.post("/reset", headers={"Origin": "https://evil.example"}, follow_redirects=False)):
        csp = r.headers["content-security-policy"]
        assert "default-src 'self'" in csp and "frame-ancestors 'none'" in csp
        assert "script-src 'self' https://cdn.jsdelivr.net" in csp  # htmx; no inline or eval scripts
        assert r.headers["x-content-type-options"] == "nosniff"
        assert r.headers["referrer-policy"] == "same-origin"
        assert r.headers["x-frame-options"] == "DENY"
