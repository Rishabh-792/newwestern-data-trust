"""Seed-truth scorecard (spec 6.7): cleaner vs the 30 clean houses and vs dumb baselines. Pure, no I/O."""
from itertools import combinations

from app.dedupe import PRECEDENCE, house_key
from app.normalize import address_key, canonical_city, canonical_source, parse_number
from app.pipeline import KNOWN_CITIES
from app.validate import reject_value

FIELDS = ["list_price", "sqft", "beds", "baths", "zip", "city"]
NUMERIC_FIELDS = {"list_price", "sqft", "beds", "baths"}
PLACEHOLDERS = {"list_price": {12, 1200, 9999999}, "sqft": {120, 45000}}


def row_key(r: dict) -> str:
    city = canonical_city(r.get("city") or "", KNOWN_CITIES)[0] or (r.get("city") or "").strip()
    return house_key((r.get("state") or "").strip(), city, address_key(r.get("address") or ""))


def _same(f: str, got, want) -> bool:
    if got is None or want is None:
        return False
    if f in NUMERIC_FIELDS:  # zip/city are strings: "2134" must not equal "02134"
        try:
            return float(got) == float(want)
        except (TypeError, ValueError):
            return False
    return str(got).strip() == str(want).strip()


def score_against_truth(golden: dict, truth_rows: list[dict], house_of, *, messy_rows: list[dict],
                        row_house: dict, decided=()) -> dict:
    truth = {row_key(t): t for t in truth_rows}
    hid = {k: house_of(k) for k in truth}
    n = len(truth)

    # dedupe: pairwise over messy rows that belong to a truth house
    rows = [(i, row_key(r)) for i, r in enumerate(messy_rows) if row_key(r) in truth]
    tp = fp = fn = 0
    for (i, ki), (j, kj) in combinations(rows, 2):
        true, pred = ki == kj, row_house.get(i) == row_house.get(j)
        tp += true and pred
        fp += pred and not true
        fn += true and not pred

    acc = {f: {"correct": sum(_same(f, (golden.get(hid[k]) or {}).get(f), t[f]) for k, t in truth.items()), "total": n}
           for f in FIELDS}

    caught = total = 0
    for f, bad in PLACEHOLDERS.items():
        for i, k in rows:
            v = parse_number(messy_rows[i].get(f) or "")
            if v in bad:
                total += 1
                caught += (golden.get(hid[k]) or {}).get(f) != v

    # baseline: pure market precedence over non-placeholder values, no voting
    order = PRECEDENCE["market"]
    rank = lambda src: order.index(src) if src in order else len(order)
    base, pending = 0, 0
    for k, t in truth.items():
        cands = [(rank(canonical_source(messy_rows[i].get("source") or "")), v) for i, kk in rows if kk == k
                 if (v := parse_number(messy_rows[i].get("list_price") or "")) is not None and reject_value("list_price", v) is None]
        base += bool(cands) and min(cands)[1] == float(t["list_price"])
        pending += (golden.get(hid[k]) or {}).get("list_price") is None
    right = acc["list_price"]["correct"]

    by_house = {hid[k]: t for k, t in truth.items()}
    scored = [(d, by_house[d["house_id"]]) for d in decided if d["house_id"] in by_house]
    ai = {"ai_right": sum(_same(d["field"], d["ai_value"], t[d["field"]]) for d, t in scored),
          "baseline_right": sum(_same(d["field"], d["baseline"], t[d["field"]]) for d, t in scored), "n": len(scored)}

    return {
        "dedupe": {"precision": tp / (tp + fp) if tp + fp else None, "recall": tp / (tp + fn) if tp + fn else None,
                   "tp": tp, "fp": fp, "fn": fn},
        "field_accuracy": acc,
        "placeholders_caught": {"caught": caught, "total": total},
        "baselines": {"precedence_only_price": f"{base}/{n}",
                      "majority_review_price": f"{right}/{n}" + (f" (+{pending} pending)" if pending else "")},
        "ai_vs_precedence": ai,
    }
