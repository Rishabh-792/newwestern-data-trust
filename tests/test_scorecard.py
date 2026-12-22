import csv
from datetime import date
from pathlib import Path

import pytest

from app.pipeline import run
from app.reader import read_csv
from app.resolve import Decision, fingerprint
from app.scorecard import row_key, score_against_truth

DATA = Path(__file__).resolve().parent.parent / "data"
TODAY = date(2026, 12, 21)


@pytest.fixture(scope="module")
def rows():
    return read_csv((DATA / "messy-properties.csv").read_bytes())


@pytest.fixture(scope="module")
def truth():
    with open(DATA / "properties.csv", encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def score(rows, truth, res):
    house_of = {row_key(rows[i]): h for i, h in res.row_house.items()}.get
    golden = {h.house_id: h.values for h in res.houses}
    return score_against_truth(golden, truth, house_of, messy_rows=rows, row_house=res.row_house)


@pytest.fixture(scope="module")
def card(rows, truth):
    return score(rows, truth, run(rows, {}, {}, TODAY))


def test_seed_dedupe_perfect(card):
    assert card["dedupe"]["precision"] == 1.0 and card["dedupe"]["recall"] == 1.0


def test_precedence_only_baseline_is_29_of_30(card):
    assert card["baselines"]["precedence_only_price"] == "29/30"
    assert card["baselines"]["majority_review_price"] == "29/30 (+1 pending)"


def test_after_ash_ave_edit_price_is_30_of_30(rows, truth):
    ids = lambda: iter(f"h{i}" for i in range(10**4))  # stable house ids across the two runs
    nid = ids().__next__
    res = run(rows, {}, {}, TODAY, new_id=nid)
    s = next(s for s in res.review_items if s.kind == "price")
    fp = fingerprint([(c["value"], c["source"], c["record_id"]) for c in s.payload["candidates"]])
    d = Decision(s.house_id, "list_price", 322000, fp, "human")
    card = score(rows, truth, run(rows, {}, {(s.house_id, "list_price"): d}, TODAY, new_id=ids().__next__))
    assert card["field_accuracy"]["list_price"] == {"correct": 30, "total": 30}
    assert card["baselines"]["majority_review_price"] == "30/30"


def test_no_decided_items(card):
    assert card["ai_vs_precedence"]["n"] == 0


def test_seed_other_fields_and_placeholders(card):
    acc = card["field_accuracy"]
    assert all(acc[f] == {"correct": 30, "total": 30} for f in ("sqft", "beds", "baths", "zip", "city"))
    assert card["placeholders_caught"] == {"caught": 10, "total": 10}


def test_scorer_drops_when_cleaner_is_wrong(rows, truth):
    res = run(rows, {}, {}, TODAY)
    house_of = {row_key(rows[i]): h for i, h in res.row_house.items()}.get
    keys = [row_key(t) for t in truth]
    a, b = house_of(keys[0]), house_of(keys[1])
    golden = {h.house_id: dict(h.values) for h in res.houses}
    golden[b]["zip"] = "00000"
    for g in golden.values():  # placeholders reaching golden
        g["sqft"], g["list_price"] = 120, 12
    merged = {i: (a if h == b else h) for i, h in res.row_house.items()}
    c = score_against_truth(golden, truth, house_of, messy_rows=rows, row_house=merged)
    assert c["dedupe"]["fp"] > 0 and c["dedupe"]["precision"] < 1
    assert c["field_accuracy"]["list_price"]["correct"] < 30 and c["field_accuracy"]["zip"]["correct"] < 30
    assert c["placeholders_caught"]["caught"] < 10
    split = dict(res.row_house)
    i = next(i for i, h in res.row_house.items() if h == a)
    split[i] = "other"
    c = score_against_truth(golden, truth, house_of, messy_rows=rows, row_house=split)
    assert c["dedupe"]["fn"] > 0 and c["dedupe"]["recall"] < 1


def test_ai_vs_precedence_with_decided(rows, truth):
    res = run(rows, {}, {}, TODAY)
    house_of = {row_key(rows[i]): h for i, h in res.row_house.items()}.get
    ash = house_of(next(row_key(t) for t in truth if "4347 ash" in t["address"].lower()))
    golden = {h.house_id: h.values for h in res.houses}
    decided = [{"house_id": ash, "field": "list_price", "ai_value": 322000, "baseline": 341000},
               {"house_id": ash, "field": "city", "ai_value": None, "baseline": None}]
    c = score_against_truth(golden, truth, house_of, messy_rows=rows, row_house=res.row_house, decided=decided)
    assert c["ai_vs_precedence"] == {"ai_right": 1, "baseline_right": 0, "n": 2}


def test_empty_run_has_no_pr(truth):
    c = score_against_truth({}, truth, lambda k: None, messy_rows=[], row_house={})
    assert c["dedupe"]["precision"] is None and c["dedupe"]["recall"] is None
