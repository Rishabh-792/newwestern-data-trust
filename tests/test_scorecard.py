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
