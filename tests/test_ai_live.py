"""Live provider smoke. Skipped unless RUN_LIVE_AI=1 and GOOGLE_API_KEY are set; never part of the default run."""
import os
from datetime import date

import pytest

from app import ai
from app.persist import SEED_FILE
from app.pipeline import run
from app.reader import read_csv

pytestmark = pytest.mark.skipif(not (os.environ.get("RUN_LIVE_AI") == "1" and os.environ.get("GOOGLE_API_KEY")),
                                reason="live AI smoke: set RUN_LIVE_AI=1 and GOOGLE_API_KEY")


def test_gemini_structured_suggestion():
    res = run(read_csv(SEED_FILE.read_bytes()), {}, {}, date(2026, 12, 21))
    [ash] = [s for s in res.review_items if s.kind == "price" and "Ash Ave" in s.payload["address"]]
    item = {"kind": "price", **ash.payload}
    assert sorted(c["value"] for c in item["candidates"]) == [322000, 341000]
    s = ai.suggest("gemini", item, [])
    print(f"model={ai.PROVIDERS['gemini'].model} suggestion={s!r}")
    assert isinstance(s, ai.Suggestion)
    assert ai.verify(item, s)
