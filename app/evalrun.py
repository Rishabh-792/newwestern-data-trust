"""Eval runs: corrupt, clean in memory, score, cache. Never reads or writes golden, review_items or memory."""
import json
from datetime import date

from app.ai import ai_city_fn, spend
from app.corruptor import generate, score_run
from app.pipeline import run


def run_eval(provider: str, seed: int, protected: bool) -> dict:
    rows, key = generate(seed, protected=protected)
    ai = None if provider == "none" else ai_city_fn(provider)
    res = run(rows, {}, {}, date.today(), ai_city=ai)
    out = score_run(res, key)
    if ai:
        typos = {d.row for d in key.distortions if d.family == "typo_edit12" and d.field == "city"}
        out["city_typos"]["ai_resolved"] = sum(
            1 for i in res.issues if i.kind == "fixed" and i.field == "city" and i.row in typos
            and i.value_to == key.truth[key.row_house[i.row]]["city"])
    return out


def save_run(pool, provider: str, seed: int, protected: bool, results: dict) -> None:
    with pool.connection() as c:
        c.execute("INSERT INTO scorecard_runs (provider, seed, protected, results) VALUES (%s, %s, %s, %s)",
                  (provider, seed, protected, json.dumps(results)))


def run_and_save(pool, provider: str, seed: int) -> None:
    for protected in (True, False):
        if provider != "none" and not spend(pool):  # AI eval runs share the daily budget; an unfunded run is not saved
            continue
        save_run(pool, provider, seed, protected, run_eval(provider, seed, protected))


def latest_runs(pool) -> list[dict]:
    with pool.connection() as c:
        return c.execute("SELECT DISTINCT ON (provider, protected) provider, seed, protected, results, created_at "
                         "FROM scorecard_runs ORDER BY provider, protected DESC, created_at DESC, id DESC").fetchall()


def claim(pool, provider: str, minutes: int = 10) -> bool:
    """Atomically take the provider's 10-minute slot, before any AI work. A failed run keeps the slot."""
    with pool.connection() as c, c.transaction():
        c.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (provider,))  # serialises workers too
        hot = c.execute("SELECT greatest((SELECT max(claimed_at) FROM scorecard_claims WHERE provider = %s), "
                        "(SELECT max(created_at) FROM scorecard_runs WHERE provider = %s)) "
                        "> now() - make_interval(mins => %s) AS hot", (provider, provider, minutes)).fetchone()["hot"]
        if hot:
            return False
        c.execute("INSERT INTO scorecard_claims VALUES (%s, now()) "
                  "ON CONFLICT (provider) DO UPDATE SET claimed_at = now()", (provider,))
        return True


def next_seed(pool, provider: str) -> int:
    with pool.connection() as c:
        return c.execute("SELECT coalesce(max(seed), 0) + 1 AS s FROM scorecard_runs WHERE provider = %s",
                         (provider,)).fetchone()["s"]
