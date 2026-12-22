import csv
from datetime import date
from pathlib import Path

import pytest

from app.ai import CityFix
from app.dedupe import house_key
from app.normalize import address_key, canonical_city
from app.pipeline import KNOWN_CITIES, run
from app.reader import read_csv

DATA = Path(__file__).resolve().parent.parent / "data"
TODAY = date(2026, 12, 21)


def key(r):
    return house_key(r["state"].strip(), canonical_city(r["city"], KNOWN_CITIES)[0], address_key(r["address"]))


@pytest.fixture(scope="module")
def rows():
    return read_csv((DATA / "messy-properties.csv").read_bytes())


@pytest.fixture(scope="module")
def res(rows):
    return run(rows, {}, {}, TODAY)


@pytest.fixture(scope="module")
def truth():
    with open(DATA / "properties.csv", encoding="utf-8-sig") as f:
        return {key(t): t for t in csv.DictReader(f)}


def by_key(res, rows):
    houses = {h.house_id: h for h in res.houses}
    return {key(rows[i]): houses[h] for i, h in res.row_house.items()}


def test_seed_houses(res):
    assert len(res.houses) == 120 and res.quarantined == []


def test_seed_truth_groups(res, rows, truth):
    assert len(truth) == 30
    grouped = 0
    for k in truth:
        idxs = {i for i, r in enumerate(rows) if key(r) == k}
        hids = {res.row_house[i] for i in idxs}
        assert len(idxs) > 1 and len(hids) == 1, k
        assert {i for i, h in res.row_house.items() if h in hids} == idxs, k
        grouped += len(idxs)
    assert grouped == 97


def test_seed_price_review(res):
    price = [s for s in res.review_items if s.kind == "price"]
    assert len(price) == 1 and "4347 ash" in price[0].payload["address"].lower()
    p = price[0].payload
    assert {(c["value"], c["source"]) for c in p["candidates"]} == {(341000, "county"), (322000, "legacy")}
    assert p["baseline"] == 341000


def test_seed_prices_match_truth_except_tie(res, rows, truth):
    houses = by_key(res, rows)
    for k, t in truth.items():
        got = houses[k].values["list_price"]
        if "4347 ash" in t["address"].lower():
            assert got is None and houses[k].methods["list_price"] == "conflict"
        else:
            assert got == float(t["list_price"]), k


def test_seed_placeholder_only_houses_incomplete(res):
    none = [h for h in res.houses if h.values["list_price"] is None and h.methods.get("list_price") != "conflict"]
    assert len(none) == 5 and not any(h.complete for h in none)
    sizes = {h: list(res.row_house.values()).count(h) for h in res.row_house.values()}
    assert all(sizes[h.house_id] == 1 for h in none)


def test_seed_future_dates_flagged(res):
    assert len([i for i in res.issues if i.reason == "future date"]) == 4


def test_seed_no_date_batch_item(res):
    assert not [s for s in res.review_items if s.kind == "date_batch"]
    assert res.date_order == {"-": "dmy", "/": "mdy"}


def test_date_batch_seed_once_per_contradicting_separator():
    def seeds(dates):
        rows = [{"address": f"{n} A St", "city": "Dallas", "state": "TX", "list_price": "100000",
                 "source": "county", "listed_date": d} for n, d in enumerate(dates, 1)]
        return [s.payload for s in run(rows, {}, {}, TODAY).review_items if s.kind == "date_batch"]

    assert seeds(["13-01-2026", "01-13-2026", "02-13-2026", "03-04-2026"]) == [{"separator": "-", "rows": [3]}]
    assert seeds(["13-01-2026", "01-13-2026"]) == []  # contradiction but nothing to decide


def test_non_finite_numbers_do_not_crash():
    rows = [{"address": "1 A St", "city": "Dallas", "state": "TX", "list_price": "NaN", "beds": "inf",
             "sqft": "1e999", "source": "county"}]
    res = run(rows, {}, {}, TODAY)
    assert res.houses[0].values["list_price"] is None and res.houses[0].values["beds"] is None
    assert {(i.field, i.reason) for i in res.issues} >= {("list_price", "not a number"), ("beds", "not a number")}


SNAPSHOT = {  # recorded on first green run; meaning of each count: DECISION_LOG.md running notes
    "rows": 187, "houses": 120, "quarantined": 0,
    "problems": {
        "duplicate_rows": {"before": 67, "after": 0},
        "city_spelling": {"before": 66, "after": 0},
        "zip": {"before": 32, "after": 17},
        "number_format": {"before": 17, "after": 0},
        "missing_required": {"before": 70, "after": 44},
        "value_conflicts": {"before": 8, "after": 1},
    },
    "issues": {"fixed": 94, "rejected": 10, "suspicious": 21},
    "sources": {
        "agent": {"rows": 37, "fixed_share": 0.459, "rejected_share": 0.027},
        "county": {"rows": 38, "fixed_share": 0.289, "rejected_share": 0.026},
        "legacy": {"rows": 39, "fixed_share": 0.513, "rejected_share": 0.077},
        "manual": {"rows": 42, "fixed_share": 0.595, "rejected_share": 0.095},
        "partner": {"rows": 31, "fixed_share": 0.355, "rejected_share": 0.032},
    },
    "fixes": {"rule": 94, "ai": 0},
}


def test_seed_summary_snapshot(res):
    assert res.summary == SNAPSHOT


def test_ai_city_only_applied_when_verified():
    s = "Atlnt"
    assert canonical_city(s, KNOWN_CITIES) == (None, "unresolved")
    rows = [{"address": "1 A St", "city": s, "state": "GA", "list_price": "100000", "source": "county"}]
    calls = []

    def fake(answer):
        def ai_city(strings, known):
            calls.append((strings, known))
            return {s: CityFix(answer, "high", "typo")}
        return ai_city

    res = run(rows, {}, {}, TODAY, ai_city=fake("Atlantis"))
    assert calls == [([s], KNOWN_CITIES)]
    assert res.houses[0].values["city"] == s and not res.houses[0].ai_corrected
    assert not [i for i in res.issues if i.reason.startswith("ai:")]

    res = run(rows, {}, {}, TODAY, ai_city=fake("Atlanta"))
    assert res.houses[0].values["city"] == "Atlanta" and res.houses[0].ai_corrected
    fix = [i for i in res.issues if i.field == "city" and i.kind == "fixed"]
    assert len(fix) == 1 and fix[0].reason.startswith("ai:") and fix[0].row == 0
