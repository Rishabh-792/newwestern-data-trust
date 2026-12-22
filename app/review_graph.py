"""One LangGraph thread per review item: gather -> suggest -> verify -> (suggest | human) -> apply.
decide() stays the single writer of decisions; the graph only calls it."""
import logging
import operator
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from functools import partial
from typing import Annotated, Literal, TypedDict

from langchain_core.runnables import RunnableConfig
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt

from app import ai

log = logging.getLogger(__name__)
EXIT = "exit"  # one checkpoint per run (at the interrupt, the end, or an error), not one per step


class ReviewState(TypedDict):
    item_id: int
    kind: str
    context: dict
    examples: list[dict]
    suggestion: dict | None
    attempts: int
    decision: dict | None
    steps: Annotated[list[dict], operator.add]


def _step(node: str, note: str = "") -> dict:
    return {"node": node, "at": datetime.now(timezone.utc).isoformat(), "note": note}


def thread_id(gen: int, batch_id: int, item_id: int) -> str:
    return f"{gen}:{batch_id}:{item_id}"


def build_graph(checkpointer, store, provider_for, pool, *, load_item=None, save_suggestion=None,
                decide_fn=None, suggest_fn=None, eval_run: str | None = None):
    """The app passes functools.partial(persist.fn, pool) for the three DB effects. eval_run: memory lives in
    ("eval", eval_run), which starts empty, so scorecard runs never see real reviewer answers."""
    if None in (load_item, save_suggestion, decide_fn):
        from app import persist  # Task 6
        load_item = load_item or partial(persist.get_item, pool)
        save_suggestion = save_suggestion or partial(persist.save_suggestion, pool)
        decide_fn = decide_fn or partial(persist.decide, pool)
    suggest_fn = suggest_fn or ai.suggest

    def ns(kind):
        return ("eval", eval_run) if eval_run else ("decisions", kind)

    def gather(state: ReviewState):
        item = load_item(state["item_id"])
        examples = [{**m.value, "item_id": int(m.key)} for m in store.search(ns(item["kind"]), limit=3)]
        return {"kind": item["kind"], "context": item, "examples": examples, "attempts": 0,
                "suggestion": None, "steps": [_step("gather", f"{len(examples)} past decisions")]}

    def suggest(state: ReviewState):  # no DB effect: a later failure retries from verify, not the paid call
        s = suggest_fn(provider_for(state["item_id"]), state["context"], state["examples"], pool)
        d = s.model_dump() if s is not None else None
        return {"suggestion": d, "steps": [_step("suggest", d["action"] if d else "no answer")]}

    def verify(state: ReviewState, config: RunnableConfig) -> Command[Literal["suggest", "human"]]:
        s, tid = state["suggestion"], config["configurable"]["thread_id"]
        if s is not None and ai.verify(state["context"], ai.Suggestion.model_validate(s)):
            save_suggestion(state["item_id"], s, tid)  # only verified suggestions reach the item row
            return Command(goto="human", update={"steps": [_step("verify", "ok")]})
        if state["attempts"] < 1:
            return Command(goto="suggest", update={"attempts": state["attempts"] + 1,
                                                   "steps": [_step("verify", "failed")]})
        if provider_for(state["item_id"]) != "none":  # marks the item "AI unsure"; no AI chosen is not unsure
            save_suggestion(state["item_id"], None, tid)
        return Command(goto="human", update={"suggestion": None, "steps": [
            _step("verify", "failed"), _step("unsure", "AI unsure")]})

    def human(state: ReviewState):
        return {"decision": interrupt({"item_id": state["item_id"], "suggestion": state["suggestion"]})}

    def apply(state: ReviewState):
        d, it = state["decision"], state["context"]
        if decide_fn(state["item_id"], d["action"], d.get("value"), "human"):  # False: someone else decided first
            _remember(store, ns(state["kind"]), state["item_id"], it, state["suggestion"], d)
        return {"steps": [_step("apply", d["action"])]}

    b = StateGraph(ReviewState)
    for name, fn in [("gather", gather), ("suggest", suggest), ("verify", verify),
                     ("human", human), ("apply", apply)]:
        b.add_node(name, fn)
    b.add_edge(START, "gather")
    b.add_edge("gather", "suggest")
    b.add_edge("suggest", "verify")
    b.add_edge("human", "apply")
    b.add_edge("apply", END)
    return b.compile(checkpointer=checkpointer, store=store)


def _remember(store, ns, item_id: int, item: dict, suggestion: dict | None, d: dict) -> None:
    """Upserts the decision into memory. chosen mirrors persist.decide: approve takes the (verified) suggestion,
    else the baseline."""
    if d["action"] == "edit":
        chosen = d.get("value")
    elif item["kind"] == "near_dup":
        chosen = "merge" if d["action"] == "approve" else "keep_separate"
    elif d["action"] == "approve" and suggestion and suggestion.get("value") is not None:
        chosen = suggestion["value"]
    else:
        chosen = item.get("baseline")
    store.put(ns, str(item_id), {"field": item.get("field"), "candidates": item.get("candidates", []),
                                 "chosen": chosen, "action": d["action"]})


def config(item: dict) -> dict:
    return {"configurable": {"thread_id": thread_id(item["gen"], item["batch_id"], item["id"])}}


# ponytail: in-process guards (one run per thread, 3 runs in all); one uvicorn worker only (a DB lease if that changes)
_BUSY: set[str] = set()
_BUSY_LOCK = threading.Lock()
# Never wait for a slot: polls run as BackgroundTasks on the shared anyio threadpool, so blocking here would starve routes
_RUN = threading.BoundedSemaphore(3)


def start_review(graph, item_id: int, load_item) -> None:
    """Starts the thread, or continues one stuck mid-run (values saved, never reached the human step).
    Returns at once when 3 runs are going; the card's next poll tries again."""
    if not _RUN.acquire(blocking=False):
        return
    try:
        cfg = config(load_item(item_id))
        tid = cfg["configurable"]["thread_id"]
        with _BUSY_LOCK:
            if tid in _BUSY:
                return
            _BUSY.add(tid)
        try:
            st = graph.get_state(cfg)
            if not st.values:
                graph.invoke({"item_id": item_id}, cfg, durability=EXIT)
            elif st.next and st.next not in (("human",), ("apply",)):  # apply waits for a human retry
                graph.invoke(None, cfg, durability=EXIT)
        finally:
            with _BUSY_LOCK:
                _BUSY.discard(tid)
    finally:
        _RUN.release()


def start_pending(graph, item_ids, load_item) -> None:
    def one(item_id):
        try:
            start_review(graph, item_id, load_item)
        except Exception:
            log.exception("review start failed for item %s", item_id)

    with ThreadPoolExecutor(max_workers=3) as ex:  # provider calls are capped by ai._SEM as well
        list(ex.map(one, item_ids))


def resume_review(graph, item_id: int, action: str, value, load_item, decide_fn) -> None:
    item = load_item(item_id)
    cfg = config(item)
    d = {"action": action, "value": value}
    nxt = graph.get_state(cfg).next
    if nxt == ("human",):
        graph.invoke(Command(resume=d), cfg, durability=EXIT)
    elif nxt == ("apply",):  # the last apply raised (bad edit value): retry with this decision
        graph.update_state(cfg, {"decision": d}, as_node="human")
        graph.invoke(None, cfg, durability=EXIT)
    elif decide_fn(item_id, action, value, "human"):  # no thread, still thinking, or finished: decide() directly
        _remember(graph.store, ("decisions", item["kind"]), item_id, item, item.get("ai_suggestion"), d)


def timeline(graph, item_id: int, load_item) -> list[dict]:
    return graph.get_state(config(load_item(item_id))).values.get("steps", [])
