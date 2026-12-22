from datetime import date

from app.validate import check_bounds, fix_zip, ratio_checks, reject_value, suspicious


def test_placeholders_rejected():
    for v in (12, 1200, 9999999, 0, -5):
        assert reject_value("list_price", v)
    assert reject_value("sqft", 45000) is None and reject_value("sqft", 99)
    assert reject_value("list_price", 147000) is None


def test_price_floor_is_10k():
    assert reject_value("list_price", 9_999)
    assert reject_value("list_price", 94_000) is None


def test_45000_sqft_is_suspicious_not_rejected():
    col = [1500, 1800, 2035, 2470, 3082, 45000]
    assert suspicious("sqft", 45000, col) and suspicious("sqft", 2035, col) is None


def test_price_outlier_robust_z():
    col = [100_000, 110_000, 120_000, 130_000, 140_000, 150_000, 5_000_000]
    assert suspicious("list_price", 5_000_000, col)
    assert suspicious("list_price", 120_000, col) is None


def test_ratio_checks():
    assert ratio_checks(150_000, 200_000, 1500) == []
    assert len(ratio_checks(150_000, 2_000_000, 1500)) == 1
    assert len(ratio_checks(150_000, None, 5)) == 1


def test_zip():
    assert fix_zip("75236-9361", "TX", set(), set()) == ("75236", "plus4")
    assert fix_zip("75236", "TX", set(), set()) == ("75236", "ok")
    assert fix_zip("7302", "NJ", set(), set()) == ("07302", "padded")
    assert fix_zip("6414", "MO", {"64147", "64148"}, set()) == (None, "ambiguous")
    assert fix_zip("6414", "MO", {"64147", "64148"}, {"64147"}) == ("64147", "filled_sibling")
    assert fix_zip("3035", "GA", {"30353"}, set()) == ("30353", "filled_city")
    assert fix_zip("", "GA", set(), set()) == (None, "missing")


def test_future_date_flagged():
    issues = check_bounds(
        {"listed_date": date(2026, 12, 27), "beds": 3, "baths": 2, "year_built": 1990},
        date(2026, 12, 21),
    )
    assert any(i.reason == "future date" and i.kind == "suspicious" for i in issues)


def test_bad_bounds_rejected():
    issues = check_bounds({"beds": 20, "baths": 2.3, "year_built": 1700}, date(2026, 12, 21))
    assert {i.field for i in issues if i.kind == "rejected"} == {"beds", "baths", "year_built"}
    assert check_bounds({"beds": None, "baths": 2.5}, date(2026, 12, 21)) == []


def test_zip_multi_sibling_falls_to_unique_city():
    assert fix_zip("6414", "MO", {"64147"}, {"64147", "64148"}) == ("64147", "filled_city")


def test_suspicious_edges():
    assert suspicious("sqft", 250, [1500, 1800, 2000, 2500]) == "sqft outside 300-15000"
    # MAD == 0: z-score skipped, range rule only
    assert suspicious("sqft", 2000, [2000, 2000, 2000, 2000]) is None
    assert suspicious("list_price", 5_000_000, [100_000] * 4) is None
    assert suspicious("sqft", 20000, [2000, 2000, 2000, 2000]) == "sqft outside 300-15000"
    # fewer than 3 values: no z-score, range rule still applies
    assert suspicious("list_price", 5_000_000, [100_000, 120_000]) is None
    assert suspicious("sqft", 250, [1500, 1800]) == "sqft outside 300-15000"
