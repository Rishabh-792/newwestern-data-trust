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
