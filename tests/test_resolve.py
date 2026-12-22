from app.dedupe import NormRow
from app.normalize import address_key
from app.resolve import Decision, fingerprint, resolve_house
from app.validate import FieldIssue

K = address_key("1 A St")


def row(idx, source, batch=0, issues=(), **f):
    base = dict(list_price=None, sqft=None, beds=None, baths=None, zip="75001", city="Dallas")
    base.update(f)
    return NormRow(idx, f"R{idx}", "P1", source, K, "TX", "Dallas", base, list(issues), batch)


def full(idx, source, **f):
    return row(idx, source, **{"list_price": 1.0, "sqft": 1000, "beds": 3, "baths": 2, **f})


def test_majority_price_wins():
    rows = [full(0, "county", list_price=147000), full(1, "legacy", list_price=147000),
            full(2, "partner", list_price=147000), full(3, "agent", list_price=None,
            issues=[FieldIssue("list_price", "rejected", 1200, None, "x")])]
    r = resolve_house(rows, {})
    assert r.values["list_price"] == 147000 and r.methods["list_price"] == "majority"


def tie():
    return [full(0, "county", list_price=341000), full(1, "legacy", list_price=322000)]


def test_tie_goes_to_conflict_with_precedence_baseline():
    r = resolve_house(tie(), {}); c = r.conflicts[0]
    assert c.field == "list_price" and c.baseline == 341000 and r.values["list_price"] is None
    assert r.methods["list_price"] == "conflict" and r.complete


def test_human_decision_replays_until_fingerprint_changes():
    c = resolve_house(tie(), {}).conflicts[0]
    d = {"list_price": Decision("H", "list_price", 322000, fingerprint(c.candidates), "me")}
    r = resolve_house(tie(), d)
    assert r.values["list_price"] == 322000 and r.methods["list_price"] == "human" and not r.conflicts
    new = tie() + [full(2, "partner", list_price=999000)]
    assert resolve_house(new, d).conflicts[0].field == "list_price"


def test_missing_beds_filled_from_sibling_else_incomplete():
    r = resolve_house([full(0, "county", beds=None), full(1, "legacy", beds=4)], {})
    assert r.values["beds"] == 4 and r.methods["beds"] == "sibling" and r.complete
    r = resolve_house([full(0, "county", beds=None)], {})
    assert r.values["beds"] is None and not r.complete


def test_suspicious_value_excluded_from_vote():
    rows = [full(0, "county", sqft=45000, issues=[FieldIssue("sqft", "suspicious", 45000, None, "x")]),
            full(1, "legacy", sqft=2917)]
    r = resolve_house(rows, {})
    assert r.values["sqft"] == 2917 and not r.conflicts


def test_estimates_median_and_market_latest_batch():
    rows = [full(0, "county", arv_estimate=100), full(1, "legacy", arv_estimate=200),
            full(2, "agent", arv_estimate=900)]
    assert resolve_house(rows, {}).values["arv_estimate"] == 200
    rows = [row(0, "partner", 0, status="active"), row(1, "legacy", 1, status="sold")]
    assert resolve_house(rows, {}).values["status"] == "sold"


def test_fingerprint_ignores_duplicate_values():
    assert fingerprint([(1, "a", "r"), (2, "b", "r")]) == fingerprint([(2, "a", "r"), (1, "b", "r"), (1, "c", "r")])


def test_same_source_latest_batch_wins():
    rows = [full(0, "county", list_price=100000), row(1, "county", 1, list_price=120000)]
    r = resolve_house(rows, {})
    assert r.values["list_price"] == 120000 and not r.conflicts


def test_same_source_same_batch_two_prices_conflicts():
    rows = [full(0, "county", list_price=100000), full(1, "county", list_price=120000)]
    r = resolve_house(rows, {})
    assert r.methods["list_price"] == "conflict" and r.values["list_price"] is None


def test_fingerprint_int_float_equal():
    assert fingerprint([(341000, "a", "r")]) == fingerprint([(341000.0, "b", "r")])


def test_new_conflict_keeps_latest_human_value_as_value_and_baseline():
    c = resolve_house(tie(), {}).conflicts[0]
    d = {"list_price": [Decision("H", "list_price", 322000, fingerprint(c.candidates), "me")]}
    r = resolve_house(tie() + [full(2, "partner", list_price=330000)], d)
    assert r.values["list_price"] == 322000 and r.methods["list_price"] == "human"
    assert r.conflicts[0].baseline == 322000 and r.complete


def test_majority_never_silently_overrides_a_human_value():
    c = resolve_house(tie(), {}).conflicts[0]
    d = {"list_price": [Decision("H", "list_price", 322000, fingerprint(c.candidates), "me")]}
    rows = tie() + [full(2, "partner", list_price=330000), full(3, "agent", list_price=330000),
                    full(4, "manual", list_price=330000)]  # 3 of 5 sources: a strict majority
    r = resolve_house(rows, d)
    assert r.values["list_price"] == 322000 and r.methods["list_price"] == "human"
    assert r.conflicts[0].baseline == 322000
    only_human = [full(0, "county", list_price=322000), full(1, "legacy", list_price=322000)]
    r = resolve_house(only_human, d)
    assert r.values["list_price"] == 322000 and r.methods["list_price"] == "human" and not r.conflicts
