from app.dedupe import NormRow, assign_houses, house_key
from app.normalize import address_key


def row(idx, addr, rid="P001", city="Dallas", state="TX", source="county"):
    return NormRow(idx, f"R{idx}", rid, source, address_key(addr), state, city, {}, [])


def run(rows, known=None):
    n = iter(range(1000))
    return assign_houses(rows, known or {}, lambda: f"H{next(n)}")


def test_suffix_variants_merge():
    h, nd = run([row(0, "2765 Walnut Dr"), row(1, "2765 Walnut Drive", "P002")])
    assert h[0] == h[1] and not nd


def test_clone_attrs_different_street_do_not_merge():
    h, _ = run([row(0, "2765 Walnut Dr"), row(1, "1525 Hickory Ln"), row(2, "1525 Oak Ln")])
    assert len(set(h.values())) == 3


def test_same_id_different_address_do_not_merge():
    h, nd = run([row(0, "10 Main St"), row(1, "99 Elm St")])
    assert h[0] != h[1] and not nd


def test_same_address_different_ids_merge():
    h, _ = run([row(0, "10 Main St", "P1"), row(1, "10 Main Street", "P2")])
    assert h[0] == h[1]


def test_street_typo_merges_only_with_matching_id():
    h, nd = run([row(0, "5 Walnut St", "P1"), row(1, "5 Walnot St", "P1")])
    assert h[0] == h[1] and not nd
    h, nd = run([row(0, "5 Walnut St", "P1"), row(1, "5 Walnot St", "P2")])
    assert h[0] != h[1] and len(nd) == 1 and (nd[0].row_a, nd[0].row_b) == (0, 1)


def test_units_never_merge():
    h, nd = run([row(0, "5 Walnut St Apt 1", "P1"), row(1, "5 Walnut St Apt 2", "P1")])
    assert h[0] != h[1] and not nd


def test_known_address_reuses_house_id():
    r = row(0, "2765 Walnut Dr")
    known = {house_key("TX", "Dallas", r.key): "HX"}
    h, _ = run([r], known)
    assert h[0] == "HX"


def test_known_street_typo_emits_neardup_not_merge():
    old = row(0, "5 Walnut St")
    known = {house_key("TX", "Dallas", old.key): "HX"}
    h, nd = run([row(1, "5 Walnot St", "P1")], known)
    assert h[1] != "HX" and len(nd) == 1 and nd[0].house_b == "HX" and nd[0].row_a == 1 and nd[0].row_b is None


def test_neardup_once_per_house_and_not_when_merged():
    rows = [row(0, "5 Walnut St", "P1"), row(1, "5 Walnut St", "P2"), row(2, "5 Walnot St", "P3")]
    h, nd = run(rows)
    assert len(nd) == 1 and h[0] == h[1] != h[2]
    h, nd = run([row(0, "5 Walnut St", "P1"), row(1, "5 Walnut Ave", "P2"), row(2, "5 Walnut St", "P1", city="dallas")])
    assert h[0] == h[2]


def test_city_case_insensitive_block():
    h, nd = run([row(0, "5 Walnut St", "P1", city="Dallas"), row(1, "5 Walnot St", "P1", city="dallas")])
    assert h[0] == h[1]


def test_pipe_in_components_sanitized_and_malformed_known_skipped():
    r = row(0, "5 Wal|nut St", city="Dal|las")
    assert len(house_key("TX", r.city, r.key).split("|")) == 5
    h, nd = run([r], {"bad": "HB"})
    assert len(h) == 1 and not nd
