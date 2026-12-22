from datetime import date

from app.normalize import (address_key, canonical_city, canonical_source,
                           clean_text, learn_date_order, parse_date, parse_number)


def test_clean_text():
    assert clean_text("  a   b ") == "a b" and clean_text("  ") is None and clean_text(None) is None


def test_source_aliases():
    assert {canonical_source(s) for s in ["county_records", "County Records"]} == {"county"}
    assert canonical_source("Legacy System") == canonical_source("LEGACY") == "legacy"
    assert canonical_source("Partner Feed") == "partner"
    assert canonical_source("agent spreadsheet") == canonical_source("Agent Listing") == "agent"
    assert canonical_source("subagent feed") == canonical_source("not county") == "manual"
    assert canonical_source("manual entry") == canonical_source("whatever") == "manual"


def test_city():
    known = ["Atlanta", "Fort Worth", "Kansas City", "Houston", "Dallas", "Memphis", "Indianapolis"]
    assert canonical_city(" ATLANTA ", known) == ("Atlanta", "exact")
    assert canonical_city("Kansas Cty", known) == ("Kansas City", "alias")
    assert canonical_city("Ft. Worth", known) == ("Fort Worth", "alias")
    assert canonical_city("Ft Worth", ["Atlanta"]) == (None, "unresolved")
    assert canonical_city("Indianaplis", known) == ("Indianapolis", "fuzzy")
    assert canonical_city("Springfield", known) == (None, "unresolved")
    assert canonical_city(None, known) == (None, "unresolved")


def test_address_key_suffix_and_unit():
    assert address_key("2765 Walnut Drive") == address_key("2765 walnut dr.")
    assert address_key("2765 walnut dr").street == "walnut dr"
    assert address_key("12 Oak St #2").unit == "2"
    assert address_key("12 Oak Street Apt 2") == address_key("12 Oak St #2")
    assert len({address_key(f"12 Oak St {u}") for u in ("#2", "Apt #2", "Apt. 2", "Unit 2")}) == 1
    assert address_key("1525 Hickory Ln") != address_key("5235 Hickory Ln")
    assert address_key("9 North First Avenue") == address_key("9 N 1st Ave")
    assert len({address_key("1 A St"), address_key("1 a street")}) == 1
    assert address_key("Main St").number == ""


def test_numbers():
    assert parse_number("$144,000.0") == 144000 and parse_number("2,630 sqft") == 2630
    assert parse_number("") is None and parse_number(None) is None and parse_number("abc") is None
    assert all(parse_number(s) is None for s in ("nan", "inf", "-inf", "1e999"))


def test_date_order_learned_and_contradiction():
    assert learn_date_order(["17-11-2026", "11/24/2026", "05-06-2026"]) == {"-": "dmy", "/": "mdy"}
    assert learn_date_order(["17-11-2026", "11-24-2026"])["-"] is None
    assert learn_date_order(["05-06-2026", "2026-11-17"]) == {"-": None, "/": None}


def test_parse_date():
    o = {"-": "dmy", "/": "mdy"}
    assert parse_date("06-12-2026", o) == (date(2026, 12, 6), "ok")
    assert parse_date("5/25/2026", o) == (date(2026, 5, 25), "ok")
    assert parse_date("06-12-2026", {"-": None, "/": "mdy"})[1] == "ambiguous"
    assert parse_date("25-12-2026", {"-": None, "/": None}) == (date(2026, 12, 25), "ok")
    assert parse_date("Nov 17 2026", o)[0] == date(2026, 11, 17)
    for s in ["November 17 2026", "Nov 17, 2026", "2026-11-17", "2026/11/17", "2026.11.17"]:
        assert parse_date(s, {"-": None, "/": None}) == (date(2026, 11, 17), "ok"), s
    assert parse_date("", o) == (None, "unparsed") and parse_date("garbage", o) == (None, "unparsed")
    assert parse_date("31-02-2026", o) == (None, "unparsed")
