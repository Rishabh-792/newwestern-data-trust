from datetime import datetime, timedelta, timezone


def _n(pool, table):
    with pool.connection() as c:
        return c.execute(f"SELECT count(*) AS n FROM {table}").fetchone()["n"]


def test_score_script_writes_rows(pool, db_url):
    from scripts.score import main

    before = {t: _n(pool, t) for t in ("golden", "review_items", "decisions", "houses")}
    assert main(["--provider", "none", "--seeds", "1", "2"]) == 0
    with pool.connection() as c:
        rows = c.execute("SELECT provider, seed, protected, results FROM scorecard_runs ORDER BY id").fetchall()
    assert [(r["seed"], r["protected"]) for r in rows] == [(1, True), (1, False), (2, True), (2, False)]
    assert all(r["provider"] == "none" and "seen" in r["results"] and "held_out" in r["results"] for r in rows)
    assert {t: _n(pool, t) for t in before} == before  # eval is in memory: golden/review/memory untouched


def test_run_button_rate_limited(pool, client):
    r = client.post("/scorecard/run", data={"provider": "none"}, follow_redirects=False)
    assert r.status_code == 303 and _n(pool, "scorecard_runs") == 2  # protected + unprotected, run in the background
    r = client.post("/scorecard/run", data={"provider": "none"})
    assert r.status_code == 429 and "once per 10 minutes" in r.text and _n(pool, "scorecard_runs") == 2
    with pool.connection() as c:  # age the cache past the window: allowed again
        c.execute("UPDATE scorecard_runs SET created_at = %s", (datetime.now(timezone.utc) - timedelta(minutes=11),))
    assert client.post("/scorecard/run", data={"provider": "none"}, follow_redirects=False).status_code == 303
    assert _n(pool, "scorecard_runs") == 4


def test_run_button_rejects_unknown_provider(pool, client):
    assert client.post("/scorecard/run", data={"provider": "bogus"}).status_code == 400


def test_landing_lists_cached_runs(pool, client):
    client.post("/scorecard/run", data={"provider": "none"})
    page = client.get("/").text
    assert "Cached provider runs" in page and "unprotected" in page and "How computed" in page
