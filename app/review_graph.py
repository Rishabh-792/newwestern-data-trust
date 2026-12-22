"""One LangGraph thread per review item: gather -> suggest -> verify -> (suggest | human) -> apply.
decide() stays the single writer of decisions; the graph only calls it."""
import logging
import operator
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from typing import Annotated, Literal, TypedDict

from langchain_core.runnables import RunnableConfig
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt

from app import ai

log = logging.getLogger(__name__)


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
                decide_fn=None, suggest_fn=None):
    if None in (load_item, save_suggestion, decide_fn):
        from app import persist  # Task 6
        load_item = load_item or persist.get_item
        save_suggestion = save_suggestion or persist.save_suggestion
        decide_fn = decide_fn or persist.decide
    suggest_fn = suggest_fn or ai.suggest

    def gather(state: ReviewState):
        item = load_item(state["item_id"])
        return {"kind": item["kind"], "context": item, "examples": [], "attempts": 0,
                "suggestion": None, "steps": [_step("gather")]}  # Task 12: store.search examples

    def suggest(state: ReviewState, config: RunnableConfig):
        s = suggest_fn(provider_for(state["item_id"]), state["context"], state["examples"], pool)
        d = s.model_dump() if s is not None else None
        save_suggestion(state["item_id"], d, config["configurable"]["thread_id"])
        return {"suggestion": d, "steps": [_step("suggest", d["action"] if d else "no answer")]}

    def verify(state: ReviewState, config: RunnableConfig) -> Command[Literal["suggest", "human"]]:
        s = state["suggestion"]
        if s is not None and ai.verify(state["context"], ai.Suggestion.model_validate(s)):
            return Command(goto="human", update={"steps": [_step("verify", "ok")]})
        if state["attempts"] < 1:
            return Command(goto="suggest", update={"attempts": state["attempts"] + 1,
                                                   "steps": [_step("verify", "failed")]})
        # clear the unverified suggestion from the item row
        save_suggestion(state["item_id"], None, config["configurable"]["thread_id"])
        return Command(goto="human", update={"suggestion": None, "steps": [
            _step("verify", "failed"), _step("unsure", "AI unsure")]})

    def human(state: ReviewState):
        return {"decision": interrupt({"item_id": state["item_id"], "suggestion": state["suggestion"]})}

    def apply(state: ReviewState):
        d = state["decision"]
        decide_fn(state["item_id"], d["action"], d.get("value"), "human")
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
    g = b.compile(checkpointer=checkpointer, store=store)
    g.load_item, g.decide_fn = load_item, decide_fn  # for start/resume helpers below
    return g


def _cfg(graph, item_id: int) -> dict:
    item = graph.load_item(item_id)
    return {"configurable": {"thread_id": thread_id(item["gen"], item["batch_id"], item_id)}}


def start_review(graph, item_id: int) -> None:
    cfg = _cfg(graph, item_id)
    if not graph.get_state(cfg).values:
        graph.invoke({"item_id": item_id}, cfg)


def start_pending(graph, item_ids) -> None:
    def one(item_id):
        try:
            start_review(graph, item_id)
        except Exception:
            log.exception("review start failed for item %s", item_id)

    with ThreadPoolExecutor(max_workers=3) as ex:
        list(ex.map(one, item_ids))


def resume_review(graph, item_id: int, action: str, value) -> None:
    cfg = _cfg(graph, item_id)
    if graph.get_state(cfg).next:
        graph.invoke(Command(resume={"action": action, "value": value}), cfg)
    else:
        graph.decide_fn(item_id, action, value, "human")


def timeline(graph, item_id: int) -> list[dict]:
    return graph.get_state(_cfg(graph, item_id)).values.get("steps", [])
