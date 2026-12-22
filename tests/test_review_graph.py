import pytest
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.store.memory import InMemoryStore

from app import review_graph as rg
from app.ai import Suggestion

ITEM = {"id": 7, "kind": "price", "field": "price", "address": "1 Ash Ave",
        "candidates": [{"value": 500000, "source": "a"}, {"value": 510000, "source": "b"}],
        "baseline": 500000, "batch_id": 2, "gen": 1}
GOOD = Suggestion(action="pick_value", value=510000, explanation="majority", confidence="high")
BAD = Suggestion(action="pick_value", value=999, explanation="invented", confidence="low")


class Fakes:
    def __init__(self, suggestions):
        self.suggestions = list(suggestions)
        self.saved, self.calls, self.decided, self.examples = [], [], set(), []

    def load_item(self, item_id):
        return {**ITEM, "id": item_id}

    def save_suggestion(self, item_id, s, tid):
        self.saved.append((item_id, s, tid))

    def suggest_fn(self, provider, item, examples, pool):
        self.calls.append(provider)
        self.examples.append(examples)
        s = self.suggestions.pop(0)
        if isinstance(s, Exception):
            raise s
        return s

    def decide(self, item_id, action, value, actor):  # idempotent like persist.decide
        if value == "bad":
            raise ValueError("value must be a non-negative number")
        first = item_id not in self.decided
        self.decided.add(item_id)
        self.calls.append(("decide", item_id, action, value, actor, first))
        return first


def make(suggestions, store=None, provider="gemini", **kw):
    f = Fakes(suggestions)
    g = rg.build_graph(InMemorySaver(), store or InMemoryStore(), lambda i: provider, None,
                       load_item=f.load_item, save_suggestion=f.save_suggestion,
                       decide_fn=f.decide, suggest_fn=f.suggest_fn, **kw)
    return g, f


def start(g, f, item_id=7):
    rg.start_review(g, item_id, f.load_item)


def resume(g, f, action, value, item_id=7):
    rg.resume_review(g, item_id, action, value, f.load_item, f.decide)


def steps(g, f, item_id=7):
    return [s["node"] for s in rg.timeline(g, item_id, f.load_item)]


def cfg(item_id=7):
    return {"configurable": {"thread_id": rg.thread_id(1, 2, item_id)}}


def test_runs_to_interrupt_with_suggestion():
    g, f = make([GOOD])
    start(g, f)
    st = g.get_state(cfg())
    assert st.next == ("human",)
    assert st.values["suggestion"]["value"] == 510000
    assert f.saved == [(7, st.values["suggestion"], "1:2:7")]
    assert steps(g, f) == ["gather", "suggest", "verify"]


def test_verify_failure_retries_once_then_unsure():
    g, f = make([BAD, BAD])
    start(g, f)
    st = g.get_state(cfg())
    assert st.next == ("human",)
    assert st.values["suggestion"] is None
    assert steps(g, f) == [
        "gather", "suggest", "verify", "suggest", "verify", "unsure"]
    assert f.saved[-1] == (7, None, "1:2:7")  # unverified suggestion is not left on the item


def test_resume_applies_decision_via_decide():
    g, f = make([GOOD])
    start(g, f)
    resume(g, f, "pick_value", 510000)
    assert ("decide", 7, "pick_value", 510000, "human", True) in f.calls
    st = g.get_state(cfg())
    assert st.next == ()
    assert st.values["decision"] == {"action": "pick_value", "value": 510000}
    assert steps(g, f)[-1] == "apply"


def test_resume_twice_one_decision():
    g, f = make([GOOD])
    start(g, f)
    resume(g, f, "pick_value", 510000)
    resume(g, f, "pick_value", 510000)
    decides = [c for c in f.calls if c[0] == "decide"]
    assert [c[-1] for c in decides] == [True, False]  # second falls back to decide, which no-ops
    assert steps(g, f).count("apply") == 1


def test_start_review_is_noop_when_thread_exists():
    g, f = make([GOOD, GOOD])
    start(g, f)
    start(g, f)
    assert f.calls == ["gemini"]
    assert len(f.saved) == 1


def test_start_pending_skips_failures():
    g, f = make([GOOD, GOOD])
    load = f.load_item
    rg.start_pending(g, [99, 7, 8], lambda i: (_ for _ in ()).throw(RuntimeError("gone")) if i == 99 else load(i))
    assert g.get_state(cfg(7)).next == ("human",)
    assert g.get_state(cfg(8)).next == ("human",)


def test_start_review_retries_stuck_thread():
    g, f = make([RuntimeError("provider crashed mid-run"), GOOD])
    with pytest.raises(RuntimeError):
        start(g, f)
    assert g.get_state(cfg()).next == ("suggest",)  # values saved, run never reached human
    start(g, f)
    assert g.get_state(cfg()).next == ("human",)
    assert g.get_state(cfg()).values["suggestion"]["value"] == 510000


def test_resume_while_not_at_human_falls_back_to_decide():
    g, f = make([RuntimeError("crash")])
    with pytest.raises(RuntimeError):
        start(g, f)
    resume(g, f, "approve", None)
    assert ("decide", 7, "approve", None, "human", True) in f.calls
    assert g.get_state(cfg()).next == ("suggest",)  # the graph was not driven by the resume


def test_resume_after_failed_apply_uses_new_decision():
    g, f = make([GOOD])
    start(g, f)
    with pytest.raises(ValueError):
        resume(g, f, "edit", "bad")
    assert g.get_state(cfg()).next == ("apply",)
    resume(g, f, "edit", 505000)
    st = g.get_state(cfg())
    assert st.next == () and st.values["decision"] == {"action": "edit", "value": 505000}
    assert ("decide", 7, "edit", 505000, "human", True) in f.calls


# ---- memory (Task 12) ----

def test_apply_writes_memory_upsert():
    store = InMemoryStore()
    g, f = make([GOOD], store)
    start(g, f)
    resume(g, f, "approve", None)
    resume(g, f, "approve", None)
    [m] = store.search(("decisions", "price"))
    assert m.key == "7"
    assert m.value == {"field": "price", "candidates": ITEM["candidates"], "chosen": 510000, "action": "approve"}


def test_memory_chosen_value_per_action():
    for action, value, chosen in [("edit", 505000, 505000), ("reject", None, 500000)]:
        store = InMemoryStore()
        g, f = make([GOOD], store)
        start(g, f)
        resume(g, f, action, value)
        assert store.get(("decisions", "price"), "7").value["chosen"] == chosen


def test_gather_reads_latest_three(pool):
    from langgraph.store.postgres import PostgresStore

    store = PostgresStore(pool)
    store.setup()
    for i in (1, 2, 3, 4):
        store.put(("decisions", "price"), str(i), {"field": "price", "candidates": [], "chosen": i, "action": "edit"})
    store.put(("decisions", "zip"), "5", {"field": "zip", "candidates": [], "chosen": "x", "action": "edit"})
    g, f = make([GOOD], store)
    start(g, f)
    ex = g.get_state(cfg()).values["examples"]
    assert [e["item_id"] for e in ex] == [4, 3, 2]  # newest first, own kind only
    assert f.examples == [ex]  # handed to the model


def test_eval_namespace_isolated():
    store = InMemoryStore()
    store.put(("decisions", "price"), "1", {"field": "price", "candidates": [], "chosen": 1, "action": "edit"})
    g, f = make([GOOD], store, eval_run="r1")
    start(g, f)
    assert g.get_state(cfg()).values["examples"] == []  # eval starts empty: no answer-key leak
    resume(g, f, "approve", None)
    assert [m.key for m in store.search(("eval", "r1"))] == ["7"]
    assert [m.key for m in store.search(("decisions", "price"))] == ["1"]


# ---- fix round 1 ----

def test_start_review_skips_when_run_cap_is_full():
    g, f = make([GOOD])
    held = [rg._RUN.acquire(blocking=False) for _ in range(3)]
    try:
        assert all(held)
        start(g, f)  # returns at once: a poll never queues behind running reviews
        assert f.calls == [] and not g.get_state(cfg()).values
    finally:
        for _ in held:
            rg._RUN.release()
    start(g, f)
    assert g.get_state(cfg()).next == ("human",)


def test_unverified_suggestion_never_written():
    g, f = make([BAD, GOOD])
    start(g, f)
    assert f.saved == [(7, GOOD.model_dump(), "1:2:7")]  # suggest has no DB effect; verify saves what passed


def test_no_ai_provider_leaves_item_unmarked():
    g, f = make([None, None], provider="none")
    start(g, f)
    assert g.get_state(cfg()).next == ("human",) and f.saved == []  # not counted as "AI unsure"


def test_decide_fallback_also_remembers():
    store = InMemoryStore()
    g, f = make([], store)
    resume(g, f, "reject", None)  # no thread yet (AI still thinking): decide() directly
    assert store.get(("decisions", "price"), "7").value == {
        "field": "price", "candidates": ITEM["candidates"], "chosen": 500000, "action": "reject"}
    resume(g, f, "approve", None)  # second decide is a no-op: memory unchanged
    assert store.get(("decisions", "price"), "7").value["action"] == "reject"
