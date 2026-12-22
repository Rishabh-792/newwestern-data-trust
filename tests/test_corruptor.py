from datetime import date

import pytest

from app.corruptor import COLUMNS, HELD_OUT, SEEN, generate, score_run
from app.pipeline import run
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
    assert any(t["zip"].startswith("0") for t in key.truth.values())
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
