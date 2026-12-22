from datetime import date
from types import SimpleNamespace

import pytest

from app.corruptor import COLUMNS, HELD_OUT, SEEN, AnswerKey, Distortion, generate, score_run
from app.normalize import address_key
from app.pipeline import ReviewSeed, run
from app.resolve import HouseResult
from app.validate import FieldIssue
from app.scorecard import _same

TODAY = date(2026, 12, 21)
SEEDS = [1, 2, 3]


def scored(seed):
    rows, key = generate(seed)
    return rows, key, score_run(run(rows, {}, {}, TODAY), key)


def test_generate_is_deterministic_per_seed():
    a, ka = generate(7)
    b, kb = generate(7)
    assert a == b and ka == kb
    assert a != generate(8)[0]
    assert all(list(r) == COLUMNS and all(isinstance(v, str) for v in r.values()) for r in a)


@pytest.mark.parametrize("seed", SEEDS)
def test_answer_key_covers_every_distortion(seed):
    rows, key = generate(seed)
    assert {d.family for d in key.distortions} == set(SEEN + HELD_OUT)
    assert len(key.row_house) == len(rows)
    for d in key.distortions:
        assert d.held_out == (d.family in HELD_OUT)
        assert rows[d.row][d.field] == d.raw != key.truth[key.row_house[d.row]][d.field]
    assert any(r["zip"].startswith("0") for r in rows)
    # cloned houses: distinct addresses, colliding raw ids
    ids = {}
    for r, h in zip(rows, key.row_house):
        ids.setdefault(r["id"], set()).add(h)
    assert any(len(hs) > 1 for hs in ids.values())


@pytest.mark.parametrize("seed", SEEDS)
def test_rules_fix_seen_families(seed):
    fam = scored(seed)[2]["families"]
    for f in ("case_ws", "city_alias", "zip_format", "mixed_dates"):
        assert fam[f]["n"] > 0 and fam[f]["let_through"] == 0, (f, fam[f])
        assert fam[f]["fixed_right"] > 0 and fam[f]["fixed_wrong"] == 0, (f, fam[f])


@pytest.mark.parametrize("seed", SEEDS)
def test_held_out_reported_separately(seed):
    s = scored(seed)[2]
    assert s["held_out"]["n"] == sum(s["families"][f]["n"] for f in HELD_OUT)
    assert s["seen"]["n"] == sum(s["families"][f]["n"] for f in SEEN)
    assert s["held_out"]["weighted_error"] == sum(s["families"][f]["weighted_error"] for f in HELD_OUT)
    assert s["city_typos"]["n"] > 0 and s["dedupe"]["precision"] is not None


def test_same_compares_zip_and_city_as_strings():
    assert not _same("zip", "2134", "02134")
    assert _same("zip", "02134", "02134")
    assert not _same("zip", 2134.0, "02134")
    assert _same("list_price", 147000.0, "147000")


@pytest.mark.parametrize("seed", SEEDS)
def test_generator_shape(seed):
    rows, key = generate(seed)
    copies = [key.row_house.count(h) for h in key.truth]
    assert all(2 <= c <= 4 for c in copies)
    base_of = {}
    for h, t in key.truth.items():
        base_of.setdefault(tuple(v for k, v in t.items() if k != "address"), []).append(h)
    clones = sum(len(g) - 1 for g in base_of.values())
    assert 0.2 <= clones / len(key.truth) <= 0.4
    for g in base_of.values():
        keys = [address_key(key.truth[h]["address"]) for h in g]
        assert len(set(keys)) == len(keys)


# ---- hand-built scorer tests: houses 0 (rows 0-2) and 1 (row 3)
TRUTH = {0: {"address": "1 Oak St", "city": "Dallas", "zip": "75201", "list_price": "100000", "listed_date": "2026-11-17"},
         1: {"address": "2 Elm St", "city": "Dallas", "zip": "75201", "list_price": "90000", "listed_date": "2026-11-17"}}


def hand(dist, row_house, issues=(), seeds=(), golden=None):
    key = AnswerKey([0, 0, 0, 1], TRUTH, [Distortion(2, dist[0], dist[1], dist[1] in HELD_OUT, dist[2])])
    houses = [HouseResult(h, v) for h, v in (golden or {}).items()]
    res = SimpleNamespace(issues=list(issues), review_items=list(seeds), row_house=row_house, houses=houses,
                          date_order={"-": "dmy", "/": "mdy"})
    fam = score_run(res, key)["families"][dist[1]]
    return [b for b in ("fixed_right", "fixed_wrong", "flagged", "let_through") if fam[b]]


ADDR = ("address", "case_ws", "  1 Oak St ")
SAME = {0: "a", 1: "a", 2: "a", 3: "b"}


def test_address_scored_by_house_assignment():
    assert hand(ADDR, SAME) == ["fixed_right"]
    assert hand(ADDR, {0: "a", 1: "a", 2: "b", 3: "b"}) == ["fixed_wrong"]  # merged into another house
    assert hand(ADDR, {0: "a", 1: "a", 2: "c", 3: "b"}) == ["let_through"]  # split off alone
    assert hand(ADDR, {0: "a", 1: "a", 3: "b"}) == ["let_through"]  # dropped from the result
    near = ReviewSeed("c", "near_dup", {"row_a": 0, "row_b": 2})
    assert hand(ADDR, {0: "a", 1: "a", 2: "c", 3: "b"}, seeds=[near]) == ["flagged"]


def test_field_buckets():
    fix = lambda to: FieldIssue("zip", "fixed", "2201", to, "rule", 2)
    z = ("zip", "zip_format", "2201")
    assert hand(z, SAME, [fix("75201")]) == ["fixed_right"]
    assert hand(z, SAME, [fix("75999")]) == ["fixed_wrong"]
    assert hand(z, SAME) == ["let_through"]
    assert hand(z, SAME, seeds=[ReviewSeed("a", "zip", {"row": 2})]) == ["flagged"]
    p = ("list_price", "seed_placeholder", "12")
    assert hand(p, SAME, [FieldIssue("list_price", "rejected", "12", None, "x", 2)]) == ["flagged"]
    assert hand(p, SAME, [FieldIssue("list_price", "suspicious", 12, None, "x", 2)]) == ["flagged"]
    assert hand(p, SAME) == ["let_through"]


def test_dates_scored_from_pipeline_output():
    d = ("listed_date", "mixed_dates", "17-11-2026")
    assert hand(d, SAME, golden={"a": {"listed_date": date(2026, 11, 17)}}) == ["fixed_right"]
    assert hand(d, SAME, golden={"a": {"listed_date": date(2026, 11, 12)}}) == ["fixed_wrong"]
    assert hand(d, SAME, golden={"a": {"listed_date": None}}) == ["let_through"]
    batch = ReviewSeed(None, "date_batch", {"separator": "-", "rows": [2]})
    assert hand(d, SAME, seeds=[batch], golden={"a": {"listed_date": None}}) == ["flagged"]


def test_unprotected_is_deterministic_and_labelled():
    a, ka = generate(7, protected=False)
    assert (a, ka) == generate(7, protected=False) and a != generate(7)[0]
    s = score_run(run(a, {}, {}, TODAY), ka)
    assert s["protected"] is False and ka.protected is False
    assert score_run(run(*[generate(7)[0], {}, {}, TODAY]), generate(7)[1])["protected"] is True
    assert s["held_out"]["n"] == sum(s["families"][f]["n"] for f in HELD_OUT)


def test_unprotected_has_compound_rows_and_no_clean_copy0():
    both = 0
    for seed in SEEDS:
        _, key = generate(seed, protected=False)
        rows_with = {}
        for d in key.distortions:
            rows_with.setdefault(d.row, set()).add(d.field)
        both += sum({"city", "address"} <= f for f in rows_with.values())
    assert both > 0


def hand_unprotected(row_house, dist=ADDR, typo_rows=()):
    ds = [Distortion(2, dist[0], dist[1], dist[1] in HELD_OUT, dist[2])]
    ds += [Distortion(r, "address", "typo_edit12", True, "x") for r in typo_rows]
    key = AnswerKey([0, 0, 0, 1], TRUTH, ds, protected=False)
    res = SimpleNamespace(issues=[], review_items=[], row_house=row_house, houses=[], date_order={})
    return score_run(res, key)["families"]


def test_unprotected_majority_reference():
    f = hand_unprotected({0: "a", 1: "a", 2: "a", 3: "b"})
    assert f["case_ws"]["fixed_right"] == 1
    f = hand_unprotected({0: "a", 1: "b2", 2: "c", 3: "b"})  # three-way split: no majority, tie -> let_through
    assert f["case_ws"]["let_through"] == 1


def test_unprotected_typo_split_attributed_to_typo_family():
    # row 2 (case_ws) has only typo siblings; they split off, so the split is the typo family's
    f = hand_unprotected({0: "t0", 1: "t1", 2: "a", 3: "b"}, typo_rows=(0, 1))
    assert f["case_ws"]["let_through"] == 0 and f["case_ws"]["n"] == 0
    assert f["typo_edit12"]["n"] == 3 and f["typo_edit12"]["let_through"] >= 1
