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
        self.saved, self.calls, self.decided = [], [], set()

    def load_item(self, item_id):
        return {**ITEM, "id": item_id}

    def save_suggestion(self, item_id, s, tid):
        self.saved.append((item_id, s, tid))

    def suggest_fn(self, provider, item, examples, pool):
        self.calls.append(provider)
        return self.suggestions.pop(0)

    def decide(self, item_id, action, value, actor):  # idempotent like persist.decide
        first = item_id not in self.decided
        self.decided.add(item_id)
        self.calls.append(("decide", item_id, action, value, actor, first))
        return first


def make(suggestions):
    f = Fakes(suggestions)
    g = rg.build_graph(InMemorySaver(), InMemoryStore(), lambda i: "gemini", None,
                       load_item=f.load_item, save_suggestion=f.save_suggestion,
                       decide_fn=f.decide, suggest_fn=f.suggest_fn)
    return g, f


def cfg(item_id=7):
    return {"configurable": {"thread_id": rg.thread_id(1, 2, item_id)}}


def test_runs_to_interrupt_with_suggestion():
    g, f = make([GOOD])
    rg.start_review(g, 7)
    st = g.get_state(cfg())
    assert st.next == ("human",)
    assert st.values["suggestion"]["value"] == 510000
    assert f.saved == [(7, st.values["suggestion"], "1:2:7")]
    assert [s["node"] for s in rg.timeline(g, 7)] == ["gather", "suggest", "verify"]


def test_verify_failure_retries_once_then_unsure():
    g, f = make([BAD, BAD])
    rg.start_review(g, 7)
    st = g.get_state(cfg())
    assert st.next == ("human",)
    assert st.values["suggestion"] is None
    assert [s["node"] for s in rg.timeline(g, 7)] == [
        "gather", "suggest", "verify", "suggest", "verify", "unsure"]
    assert f.saved[-1] == (7, None, "1:2:7")  # unverified suggestion is not left on the item


def test_resume_applies_decision_via_decide():
    g, f = make([GOOD])
    rg.start_review(g, 7)
    rg.resume_review(g, 7, "pick_value", 510000)
    assert ("decide", 7, "pick_value", 510000, "human", True) in f.calls
    st = g.get_state(cfg())
    assert st.next == ()
    assert st.values["decision"] == {"action": "pick_value", "value": 510000}
    assert rg.timeline(g, 7)[-1]["node"] == "apply"


def test_resume_twice_one_decision():
    g, f = make([GOOD])
    rg.start_review(g, 7)
    rg.resume_review(g, 7, "pick_value", 510000)
    rg.resume_review(g, 7, "pick_value", 510000)
    decides = [c for c in f.calls if c[0] == "decide"]
    assert [c[-1] for c in decides] == [True, False]  # second falls back to decide, which no-ops
    assert [s["node"] for s in rg.timeline(g, 7)].count("apply") == 1


def test_start_review_is_noop_when_thread_exists():
    g, f = make([GOOD, GOOD])
    rg.start_review(g, 7)
    rg.start_review(g, 7)
    assert f.calls == ["gemini"]
    assert len(f.saved) == 1


def test_start_pending_skips_failures():
    g, f = make([GOOD, GOOD])
    load = f.load_item
    g.load_item = lambda i: (_ for _ in ()).throw(RuntimeError("gone")) if i == 99 else load(i)
    rg.start_pending(g, [99, 7, 8])
    assert g.get_state(cfg(7)).next == ("human",)
    assert g.get_state(cfg(8)).next == ("human",)
