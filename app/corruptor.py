"""Seeded corruptor + answer key + run scoring (spec 6.7). Pure stdlib, no I/O, `random.Random(seed)` only.

generate(seed, n_houses) -> (rows, AnswerKey): synthetic houses (2-4 copies each across shuffled seed source
labels, ~30% cloned-attribute distinct houses sharing a raw `id`), then distortions from 8 families.
  seen (rules were tuned on these):   case_ws, city_alias, seed_placeholder, zip_format, mixed_dates
  held_out (frozen, never tuned):     typo_edit12, new_sentinel, unseen_format

score_run(result, key) classifies every distortion (row, field) into exactly one bucket:
  fixed_right : the pipeline's value for that row/field equals the truth (a "fixed" FieldIssue whose value_to
                == truth; a date that parses to the truth; for an address, correctness = correct house assignment (the row is in
                the same house as its clean sibling rows, so case/Av/Str/#2/typo are all judged by that, never by
                our own address_key); for a date, the resolved house listed_date equals the truth).
  fixed_wrong : the pipeline changed it to something that is not the truth (wrong FieldIssue value_to; a date
                parsed to a different date; a street change that merged the row into a different house).
  flagged     : not fixed, but the row/field carries a rejected/suspicious FieldIssue, is in a zip/date_batch
                review seed (date_batch rows are always flagged), or (addresses) is in a near_dup seed. Eval runs answer no review items: pending = flagged.
  let_through : left wrong with nothing raised (incl. a street/city typo that split the house off silently).
weighted_error = 2*fixed_wrong + flagged (a wrong auto-fix costs twice a flag).
Held-out numbers from a protected run (the default) are reference-protected; `protected` is in the score output.
Unprotected address scoring: reference = majority predicted house of the true house's rows (ties -> let_through).
City typos also report how many canonical_city (difflib) alone resolves: the baseline an AI fallback is
compared against (AI column filled in by 11b).
"""
import random
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date, timedelta
from itertools import combinations

from app.normalize import canonical_city, parse_number
from app.pipeline import KNOWN_CITIES

COLUMNS = ["record_id", "id", "address", "city", "state", "zip", "property_type", "beds", "baths", "sqft",
           "year_built", "lot_sqft", "list_price", "arv_estimate", "repair_estimate", "rent_estimate_monthly",
           "days_listed", "status", "source", "listed_date"]
SEEN = ["case_ws", "city_alias", "seed_placeholder", "zip_format", "mixed_dates"]
HELD_OUT = ["typo_edit12", "new_sentinel", "unseen_format"]
SOURCES = ["manual entry", "LEGACY", "county_records", "agent spreadsheet", "Partner Feed"]
# city -> (state, zip bases); Newark/Boston give leading-zero ZIPs
CITIES = {"Atlanta": ("GA", [30301, 30318]), "Fort Worth": ("TX", [76148, 76107]),
          "Kansas City": ("MO", [64105, 64111]), "Houston": ("TX", [77002, 77030]),
          "Dallas": ("TX", [75201, 75236]), "Memphis": ("TN", [38103, 38112]),
          "Indianapolis": ("IN", [46204, 46220]), "Newark": ("NJ", [7102, 7105]), "Boston": ("MA", [2134, 2110])}
ALIASES = {"Kansas City": ["Kansas Cty"], "Fort Worth": ["Ft Worth", "Ft. Worth"]}
STREETS = ["Walnut", "Juniper", "Maple", "Cedar", "Birch", "Willow", "Aspen", "Sycamore", "Hickory", "Magnolia",
           "Chestnut", "Laurel", "Poplar", "Spruce", "Cypress", "Dogwood", "Elmwood", "Fairview", "Lakeview",
           "Ridgemont", "Sunset", "Meadow", "Harbor", "Prairie", "Orchard"]
SUFFIX = ["St", "Ave", "Dr", "Ct", "Ln", "Blvd"]
MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


@dataclass
class Distortion:
    row: int
    field: str
    family: str
    held_out: bool
    raw: str


@dataclass
class AnswerKey:
    row_house: list[int]          # true house of every row (by row index)
    truth: dict[int, dict]        # true house -> true value of every field (strings)
    distortions: list[Distortion]
    protected: bool = True        # False: no clean copy-0 reference, compound city+address rows allowed


def _typo(rng: random.Random, word: str) -> str:
    """1-2 random character edits (substitute/delete/insert) keeping the first letter; always != word."""
    for _ in range(20):
        w = word
        for _ in range(rng.choice([1, 2])):
            i = rng.randrange(1, len(w))
            op = rng.choice("sdi")
            c = rng.choice("abcdefghijklmnopqrstuvwxyz")
            w = w[:i] + c + w[i + 1:] if op == "s" else w[:i] + w[i + 1:] if op == "d" else w[:i] + c + w[i:]
        if w != word and w.lower() != word.lower():
            return w
    return word + "x"


def _houses(rng: random.Random, n: int) -> tuple[list[dict], list[int]]:
    """n houses (truth dicts), plus for each the index of the house whose raw id it shares."""
    n_clone = round(0.3 * n)
    names = list(CITIES)
    houses, id_of, used = [], [], set()
    for i in range(n - n_clone):
        city = names[i % len(names)]
        state, zips = CITIES[city]
        while True:
            street = f"{rng.choice(STREETS)} {rng.choice(SUFFIX)}"
            addr = f"{rng.randrange(100, 9999)} {street}"
            if i % 7 == 3:
                addr += f" Apt {rng.randrange(1, 9)}"
            if (city, addr) not in used:
                used.add((city, addr))
                break
        price = rng.randrange(80, 400) * 1000
        z = rng.choice(zips)
        d = date(2026, 1, 1) + timedelta(days=rng.randrange(0, 340))
        houses.append({"address": addr, "city": city, "state": state, "zip": f"{z:05d}",
                       "property_type": rng.choice(["Single Family", "Townhouse", "Duplex"]),
                       "beds": str(rng.randrange(1, 6)), "baths": str(rng.choice([1, 1.5, 2, 2.5, 3])),
                       "sqft": str(rng.randrange(900, 3000)), "year_built": str(rng.randrange(1950, 2020)),
                       "lot_sqft": str(rng.randrange(3000, 15000)), "list_price": str(price),
                       "arv_estimate": str(int(price * rng.uniform(1.15, 1.4)) // 1000 * 1000),
                       "repair_estimate": str(rng.randrange(5, 40) * 1000),
                       "rent_estimate_monthly": str(rng.randrange(900, 3000)),
                       "days_listed": str(rng.randrange(1, 120)), "status": rng.choice(["Active", "New", "Pending"]),
                       "listed_date": d.isoformat()})
        id_of.append(i)
    for _ in range(n_clone):  # same attributes, different address, colliding raw id
        src = rng.randrange(len(id_of))
        h = dict(houses[src])
        while True:
            h["address"] = f"{rng.randrange(100, 9999)} {rng.choice(STREETS)} {rng.choice(SUFFIX)}"
            if (h["city"], h["address"]) not in used:
                used.add((h["city"], h["address"]))
                break
        houses.append(h)
        id_of.append(id_of[src])
    return houses, id_of


def _address_variant(rng, true_addr: str):
    """(family, raw) candidates for the address field."""
    out = [("case_ws", true_addr.replace(" ", "  ", 1) if rng.random() < .5 else "  " + true_addr + " ")]
    words = true_addr.split()
    si = 1 if len(words) > 1 else 0
    typo = words[:]
    typo[si] = _typo(rng, words[si])
    out.append(("typo_edit12", " ".join(typo)))
    if " Apt " in true_addr:
        out.append(("unseen_format", true_addr.replace(" Apt ", " #")))
    elif words[-1] in ("Ave", "St"):
        out.append(("unseen_format", true_addr[:-len(words[-1])] + {"Ave": "Av", "St": "Str"}[words[-1]]))
    return out


def _date_variant(rng, iso: str):
    d = date.fromisoformat(iso)
    return [("mixed_dates", rng.choice([f"{d.day:02d}-{d.month:02d}-{d.year}", f"{d.month}/{d.day}/{d.year}"])),
            ("unseen_format", f"{MONTHS[d.month - 1]} {d.day} {d.year}")]


def generate(seed: int, n_houses: int = 40, protected: bool = True) -> tuple[list[dict], AnswerKey]:
    """protected=True (default): copy 0 of every house keeps address+city clean (a dedupe anchor) and a row gets at
    most one of city/address distortion, so all reported numbers are REFERENCE-PROTECTED and optimistic for
    held-out typos. protected=False removes both protections; report both. The flag is carried on the AnswerKey
    and echoed as `protected` in score_run output."""
    rng = random.Random(seed)
    houses, id_of = _houses(rng, n_houses)
    rows, row_house, dist = [], [], []
    for h, t in enumerate(houses):
        for n, src in enumerate(rng.sample(SOURCES, rng.randrange(2, 5))):  # copy 0 keeps address+city clean: a reference
            r = {**t, "record_id": f"R{len(rows) + 1:04d}", "id": f"P{id_of[h] + 1:03d}", "source": src}
            idx = len(rows)

            def hit(field, family, raw):
                dist.append(Distortion(idx, field, family, family in HELD_OUT, raw))
                r[field] = raw

            city_hit = (n > 0 or not protected) and rng.random() < .35  # protected: one house-identity distortion per row, never on copy 0
            if city_hit:  # city
                c = t["city"]
                opts = [("case_ws", rng.choice([c.upper(), c.lower(), f" {c}  "])),
                        ("typo_edit12", _typo(rng, c))] + [("city_alias", a) for a in ALIASES.get(c, [])]
                hit("city", *rng.choice(opts[2:] if len(opts) > 2 and rng.random() < .7 else opts))
            if rng.random() < .3:  # zip
                z = t["zip"]
                hit("zip", "zip_format", z[1:] if z[0] == "0" and rng.random() < .6 else f"{z}-{rng.randrange(1000, 9999)}")
            if (n > 0 or not protected) and not (city_hit and protected) and rng.random() < .3:  # address
                hit("address", *rng.choice(_address_variant(rng, t["address"])))
            if rng.random() < .15:  # price
                hit("list_price", *rng.choice([("seed_placeholder", rng.choice(["12", "1200", "9999999"])),
                                               ("new_sentinel", rng.choice(["0", "99999999", "-1"]))]))
            if rng.random() < .1:
                hit("sqft", "seed_placeholder", rng.choice(["120", "45000"]))
            if rng.random() < .4:  # date
                hit("listed_date", *rng.choice(_date_variant(rng, t["listed_date"])))
            rows.append({k: r[k] for k in COLUMNS})
            row_house.append(h)
    order = list(range(len(rows)))
    rng.shuffle(order)  # shuffle rows, remap the key
    new = {old: i for i, old in enumerate(order)}
    rows = [rows[o] for o in order]
    for i, r in enumerate(rows):
        r["record_id"] = f"R{i + 1:04d}"
    key = AnswerKey([row_house[o] for o in order], dict(enumerate(houses)),
                    [Distortion(new[d.row], d.field, d.family, d.held_out, d.raw) for d in dist], protected)
    return rows, key


def _eq(field: str, got, want: str) -> bool:
    if got is None:
        return False
    if isinstance(got, date):
        return got.isoformat() == want
    if field in ("list_price", "sqft"):
        return parse_number(str(got)) == parse_number(want)
    return str(got).strip() == want  # strings (zip "02134" != "2134")


def score_run(result, key: AnswerKey) -> dict:
    by_row = defaultdict(list)
    for i in result.issues:
        by_row[(i.row, i.field)].append(i)
    seed_rows = defaultdict(set)  # field -> rows named by review seeds
    for s in result.review_items:
        p = s.payload
        if s.kind == "zip":
            seed_rows["zip"].add(p["row"])
        elif s.kind == "date_batch":
            seed_rows["listed_date"].update(p["rows"])
        elif s.kind == "near_dup":
            seed_rows["address"].update(x for x in (p["row_a"], p["row_b"]) if x is not None)
    rh = result.row_house
    golden = {h.house_id: h.values for h in result.houses}
    dirty = {d.row for d in key.distortions if d.field in ("address", "city")}  # keys may differ legitimately
    members = defaultdict(list)  # true house -> rows
    for i, t in enumerate(key.row_house):
        members[t].append(i)
    owners = defaultdict(set)  # predicted house -> true houses it holds
    for i, h in rh.items():
        owners[h].add(key.row_house[i])

    def reference(d: Distortion):
        """Predicted house of the clean sibling rows; with no clean sibling, any house holding another sibling."""
        sibs = [i for i in members[key.row_house[d.row]] if i != d.row and i in rh]
        clean = Counter(rh[i] for i in sibs if i not in dirty)
        return {clean.most_common(1)[0][0]} if clean else {rh[i] for i in sibs}

    typo_rows = {d.row for d in key.distortions if d.family == "typo_edit12" and d.field in ("address", "city")}

    def unprotected_address(d: Distortion, ph) -> str:
        """No clean anchor: reference = the predicted house holding the majority of the true house's rows (ties ->
        let_through). A non-typo row judged only against typo-distorted siblings is attributed to the typo family."""
        if ph is None:
            return "let_through"
        me = key.row_house[d.row]
        sibs = [i for i in members[me] if i != d.row and i in rh]
        voters = [i for i in sibs if d.family == "typo_edit12" or i not in typo_rows]
        if d.family != "typo_edit12" and not voters:
            return "fixed_right" if any(rh[i] == ph for i in sibs) else "typo_split"
        top = Counter([rh[i] for i in voters] + [ph]).most_common(2)
        if len(top) > 1 and top[0][1] == top[1][1]:
            return "let_through"
        if top[0][0] == ph:
            return "fixed_right"
        if d.row in seed_rows["address"]:
            return "flagged"
        return "fixed_wrong" if owners[ph] - {me} else "let_through"

    def classify(d: Distortion) -> str:
        t = key.truth[key.row_house[d.row]][d.field]
        fixes = [i for i in by_row[(d.row, d.field)] if i.kind == "fixed"]
        ph = rh.get(d.row)
        if d.field == "address" and not key.protected:
            return unprotected_address(d, ph)
        if d.field == "address":  # correct = assigned to the house of its true siblings
            if ph is not None and ph in reference(d):
                return "fixed_right"
            if d.row in seed_rows["address"]:
                return "flagged"
            return "fixed_wrong" if ph is not None and owners[ph] - {key.row_house[d.row]} else "let_through"
        if d.field == "listed_date":
            if d.row in seed_rows["listed_date"]:
                return "flagged"
            got = golden.get(ph, {}).get("listed_date")
            if got is not None:
                return "fixed_right" if _eq(d.field, got, t) else "fixed_wrong"
        elif fixes:
            return "fixed_right" if _eq(d.field, fixes[-1].value_to, t) else "fixed_wrong"
        if any(i.kind in ("rejected", "suspicious") for i in by_row[(d.row, d.field)]) or d.row in seed_rows[d.field]:
            return "flagged"
        return "let_through"

    buckets = ("fixed_right", "fixed_wrong", "flagged", "let_through")
    fam = {f: {"held_out": f in HELD_OUT, "n": 0, **dict.fromkeys(buckets, 0)} for f in SEEN + HELD_OUT}
    for d in key.distortions:
        b = classify(d)
        if b == "typo_split":  # split caused by a held-out typo sibling: charge it to that family, not the seen one
            d, b = Distortion(d.row, d.field, "typo_edit12", True, d.raw), "let_through"
        fam[d.family]["n"] += 1
        fam[d.family][b] += 1
    for v in fam.values():
        v["weighted_error"] = 2 * v["fixed_wrong"] + v["flagged"]
    total = lambda held: {k: sum(v[k] for v in fam.values() if v["held_out"] == held)
                          for k in ("n", *buckets, "weighted_error")}

    tp = fp = fn = 0
    for i, j in combinations([i for i in range(len(key.row_house)) if i in rh], 2):
        true, p = key.row_house[i] == key.row_house[j], rh[i] == rh[j]
        tp += true and p
        fp += p and not true
        fn += true and not p

    typos = [d for d in key.distortions if d.family == "typo_edit12" and d.field == "city"]
    base = sum(canonical_city(d.raw, KNOWN_CITIES)[0] == key.truth[key.row_house[d.row]]["city"] for d in typos)
    return {"protected": key.protected, "families": fam, "seen": total(False), "held_out": total(True),
            "dedupe": {"precision": tp / (tp + fp) if tp + fp else None, "recall": tp / (tp + fn) if tp + fn else None,
                       "tp": tp, "fp": fp, "fn": fn},
            "city_typos": {"n": len(typos), "difflib_baseline_resolved": base, "ai_resolved": None}}

