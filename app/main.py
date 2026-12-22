import csv
import hashlib
from contextlib import asynccontextmanager
from datetime import date
from functools import partial
from itertools import groupby
from pathlib import Path

from fastapi import BackgroundTasks, FastAPI, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from langgraph.checkpoint.postgres import PostgresSaver
from langgraph.store.postgres import PostgresStore

from app import ai, evalrun, persist
from app import review_graph as rg
from app.db import get_pool, init_db
from app.reader import ImportProblem
from app.scorecard import row_key, score_against_truth

HERE = Path(__file__).parent
MAX_UPLOAD = 5 * 1024 * 1024
GRID_MAX = 2000  # landing parcel grid cells; above this a bar from counts, without listing every house
BODY_CAP = MAX_UPLOAD + 64 * 1024  # multipart boundaries and headers ride on top of the file
POST_CAP = 64 * 1024  # every POST except /import
TOO_BIG = "File is larger than 5 MB. Split it and upload the parts."
with open(HERE.parent / "data" / "properties.csv", encoding="utf-8-sig") as f:
    TRUTH = list(csv.DictReader(f))


# ponytail: provider per item in process memory; after a restart unfinished threads use the default provider
PROVIDER: dict[int, str] = {}


def default_provider() -> str:
    return (ai.available_providers() or ["none"])[0]


def provider_choice(request: Request, choice: str | None = None) -> str:
    """Form choice, else the cookie, else the default; anything unkeyed or unknown is ignored."""
    ok = ai.available_providers() + ["none"]
    return next((p for p in (choice, request.cookies.get("provider")) if p in ok), default_provider())


@asynccontextmanager
async def lifespan(app: FastAPI):
    p = app.state.pool = get_pool()
    init_db(p)
    saver, store = PostgresSaver(p), PostgresStore(p)  # the one shared pool (autocommit, dict_row, no prepare)
    saver.setup()
    store.setup()
    app.state.store = store
    app.state.load, app.state.decide = partial(persist.get_item, p), partial(persist.decide, p)
    app.state.graph = rg.build_graph(
        saver, store, lambda i: PROVIDER.get(i) or default_provider(), p, load_item=app.state.load,
        save_suggestion=partial(persist.save_suggestion, p), decide_fn=app.state.decide)
    with p.connection() as c:  # first boot only: a full rollback leaves batches, so decisions survive restarts
        first_boot = not c.execute("SELECT EXISTS (SELECT 1 FROM batches) AS x").fetchone()["x"]
    if first_boot:  # seed pre-imported; threads start when cards poll
        persist.reset_demo(p)
    yield
    p.close()


def review_open(provider: str) -> None:
    ids = persist.item_ids(pool())
    PROVIDER.update(dict.fromkeys(ids, provider))
    rg.start_pending(graph(), ids, app.state.load)


class UploadLimit:
    """Caps POST bodies before Starlette spools them (Content-Length first, then counted bytes) and
    rejects cross-origin POSTs: a present Origin must match Host (no Origin is allowed)."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["method"] != "POST":
            return await self.app(scope, receive, send)
        h = dict(scope["headers"])
        origin = h.get(b"origin")
        if origin is not None and origin.decode("latin-1").split("://", 1)[-1] != h.get(b"host", b"").decode("latin-1"):
            return await HTMLResponse("<p>Cross-origin request refused.</p>", 403)(scope, receive, send)
        cap, why = (BODY_CAP, TOO_BIG) if scope["path"] == "/import" else (POST_CAP, "Request body too large.")
        size = h.get(b"content-length", b"0")
        if not size.isdigit() or int(size) > cap:
            return await HTMLResponse(f'<p>{why} <a href="/">Back</a></p>', 413)(scope, receive, send)
        seen = 0

        async def counted():  # missing or false Content-Length: stop reading once past the cap
            nonlocal seen
            msg = await receive()
            seen += len(msg.get("body", b""))
            if seen > cap:
                raise HTTPException(413, why)  # FastAPI passes HTTPException through body parsing
            return msg

        await self.app(scope, counted, send)


SECURITY_HEADERS = [  # style-src needs 'unsafe-inline' for the overview bar widths and htmx's indicator style
    (b"content-security-policy", b"default-src 'self'; script-src 'self' https://cdn.jsdelivr.net; "
     b"style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; font-src https://fonts.gstatic.com; "
     b"img-src 'self' data:; form-action 'self'; frame-ancestors 'none'; base-uri 'self'; object-src 'none'"),
    (b"x-content-type-options", b"nosniff"),
    (b"x-frame-options", b"DENY"),
    (b"referrer-policy", b"same-origin"),
    (b"strict-transport-security", b"max-age=31536000"),
]


class SecurityHeaders:
    """Adds SECURITY_HEADERS to every HTTP response, the middleware's own refusals included."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)

        async def send_with_headers(msg):
            if msg["type"] == "http.response.start":
                msg["headers"] = [*msg.get("headers", []), *SECURITY_HEADERS]
            await send(msg)

        await self.app(scope, receive, send_with_headers)


app = FastAPI(lifespan=lifespan)
app.add_middleware(UploadLimit)
app.add_middleware(SecurityHeaders)  # added last, so it wraps UploadLimit's 403 and 413 too
app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")
templates = Jinja2Templates(directory=HERE / "templates")  # autoescape on
# content hash on the stylesheet URL, so each deploy busts cached CSS
templates.env.globals["css_v"] = hashlib.sha1((HERE / "static" / "style.css").read_bytes()).hexdigest()[:8]


def num(v):
    if v is None:
        return "empty"
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    return f"{v:,}" if isinstance(v, int) and not isinstance(v, bool) and v >= 10000 else v


templates.env.filters["num"] = num
templates.env.filters["pct"] = lambda v: "n/a" if v is None else f"{100 * v:.1f}%"


def pool():
    return app.state.pool


def graph():
    return app.state.graph


def with_thread(it: dict) -> dict:
    """Adds the review thread's timeline, cited memory and whether the AI is still working: an open item whose
    thread is not yet waiting for a human (not started, running, or cut off). Polling the card starts it."""
    st = graph().get_state(rg.config(it))
    it["steps"], it["examples"] = st.values.get("steps", []), st.values.get("examples", [])
    waiting = st.next in (("human",), ("apply",)) or (st.values and not st.next)
    it["thinking"] = it["status"] == "open" and not waiting
    return it


def _back(url: str) -> RedirectResponse:
    return RedirectResponse(url, status_code=303)


@app.get("/health")
def health():
    with pool().connection() as conn:
        conn.execute("SELECT 1")
    return {"ok": True, "db": True}


def scorecard() -> dict | None:
    """Scored against data/properties.csv, so only meaningful while the seed import is active."""
    s = persist.scorecard_inputs(pool())
    if not s["seed_active"]:
        return None
    links = s["links"]
    row_house = {i: links.get(row_key(r), f"row{i}") for i, r in enumerate(s["messy_rows"])}
    return score_against_truth(s["golden"], TRUTH, links.get, messy_rows=s["messy_rows"],
                               row_house=row_house, decided=s["decided"])


def landing(request: Request, error: str | None = None, status: int = 200):
    s = persist.landing_stats(pool())
    src = s["sources"]
    grid = 0 < s["houses"] + s["quarantined"] <= GRID_MAX
    worst = max(src, key=lambda k: src[k]["fixed_share"] + src[k]["rejected_share"], default=None)
    return templates.TemplateResponse(request, "landing.html", {
        "s": s, "worst": worst, "card": scorecard(), "error": error, "parcels": persist.golden_status(pool()) if grid else None,
        "open_count": s["open_items"],
        "runs": evalrun.latest_runs(pool()), "providers": ai.available_providers() + ["none"],
        "provider": provider_choice(request)}, status_code=status)


@app.post("/scorecard/run")
def scorecard_run(request: Request, tasks: BackgroundTasks, provider: str = Form()):
    if provider not in [*ai.available_providers(), "none"]:
        return landing(request, "Unknown or unconfigured provider.", 400)
    if provider != "none" and ai.budget_left(pool()) < 2:  # a run is two AI runs; refused before it takes the slot
        return landing(request, "Daily AI budget reached; run skipped.", 429)
    if not evalrun.claim(pool(), provider):
        return landing(request, f"{provider} was already run: once per 10 minutes per provider.", 429)
    tasks.add_task(evalrun.run_and_save, pool(), provider, evalrun.next_seed(pool(), provider))
    return _back("/")


def _remember_provider(resp, provider: str, background: BackgroundTasks):
    """Remembers the provider and starts review threads for the open items after the response is sent."""
    resp.set_cookie("provider", provider, max_age=365 * 86400, httponly=True, samesite="lax")
    background.add_task(review_open, provider)
    return resp


@app.get("/", response_class=HTMLResponse)
def index(request: Request):
    return landing(request)


@app.post("/import")
def upload(request: Request, file: UploadFile, background: BackgroundTasks, provider: str | None = Form(None)):
    data = file.file.read(MAX_UPLOAD + 1)
    if len(data) > MAX_UPLOAD:
        return landing(request, TOO_BIG, 400)
    p = provider_choice(request, provider)
    try:
        persist.import_file(pool(), file.filename or "upload.csv", data, date.today(),
                            ai.ai_city_fn(p) if p != "none" else None)
    except ImportProblem as e:
        return landing(request, str(e), 400)
    return _remember_provider(_back("/"), p, background)


@app.get("/queue", response_class=HTMLResponse)
def queue(request: Request, page: int = Query(1, ge=1, le=10**6)):
    ids = persist.item_ids(pool(), page=page)
    items = [with_thread(persist.get_item(pool(), i)) for i in ids[:persist.PAGE]]
    houses = [(h, list(g)) for h, g in groupby(items, key=lambda it: it["house_id"])]
    return templates.TemplateResponse(request, "queue.html", {
        "houses": houses, "page": page, "open_count": persist.open_count(pool()), "next_page": page + 1 if len(ids) > persist.PAGE else None})


def _card(request: Request, item_id: int, error: str | None = None, status: int = 200,
          background: BackgroundTasks | None = None):
    it = persist.get_item(pool(), item_id)
    if it is None:
        return Response("No such review item.", status_code=404)
    it = with_thread(it)
    if background is not None and it["thinking"]:  # start it lazily, or continue one a crash or redeploy cut off
        # ponytail: an item whose thread always fails keeps polling and retrying every 2s; add a retry cap if seen
        background.add_task(rg.start_pending, graph(), [item_id], app.state.load)  # no-op while it runs
    page = background is not None and "HX-Request" not in request.headers
    return templates.TemplateResponse(request, "item.html" if page else "_item.html",
                                      {"it": it, "error": error}, status_code=status)


@app.get("/items/{item_id}", response_class=HTMLResponse)
def item(request: Request, item_id: int, background: BackgroundTasks):
    """The card (htmx polls it while the AI is thinking), or a full page for links from cited decisions."""
    return _card(request, item_id, background=background)


@app.post("/items/{item_id}/decide")
def decide(request: Request, item_id: int, action: str = Form(), value: str | None = Form(None)):
    hx = "HX-Request" in request.headers
    if persist.get_item(pool(), item_id) is None:
        return Response("No such review item.", status_code=404)
    try:  # resumes the item's review thread; decide() directly when no thread waits for a human
        rg.resume_review(graph(), item_id, action, value or None, app.state.load, app.state.decide)
    except ValueError as e:  # bad edit value or action: show it on the card, never a 500
        return _card(request, item_id, str(e), 200 if hx else 400)  # htmx only swaps 2xx
    return _card(request, item_id) if hx else _back("/queue")


@app.post("/items/{item_id}/comment")
def comment(request: Request, item_id: int, body: str = Form("")):
    if persist.get_item(pool(), item_id) is None:
        return Response("No such review item.", status_code=404)
    try:
        persist.add_comment(pool(), item_id, body[:2000])
    except ValueError as e:
        return _card(request, item_id, str(e), 200 if "HX-Request" in request.headers else 400)
    return _card(request, item_id) if "HX-Request" in request.headers else _back("/queue")


@app.get("/houses/{house_id}", response_class=HTMLResponse)
def house(request: Request, house_id: str, page: int = Query(1, ge=1, le=10**6)):
    g = persist.golden_row(pool(), house_id)
    events = persist.house_history(pool(), house_id, page)
    if g is None and not events and page == 1:
        return Response("No such house.", status_code=404)
    ids = persist.item_ids(pool(), house_id, page)
    items = [with_thread(persist.get_item(pool(), i)) for i in ids[:persist.PAGE]]
    more = len(ids) > persist.PAGE or len(events) > persist.PAGE
    return templates.TemplateResponse(request, "house.html", {
        "house_id": house_id, "g": g, "events": events[:persist.PAGE], "items": items, "page": page,
        "next_page": page + 1 if more else None})


@app.get("/export.csv")
def export():
    return Response(persist.export_csv(pool()), media_type="text/csv",
                    headers={"Content-Disposition": 'attachment; filename="golden.csv"'})


@app.post("/reset")
def reset(request: Request, background: BackgroundTasks, provider: str | None = Form(None)):
    p = provider_choice(request, provider)
    persist.reset_demo(pool(), ai_city=ai.ai_city_fn(p) if p != "none" else None)
    PROVIDER.clear()  # item ids restart
    store = app.state.store  # memory cites item ids, which restart: forget it with the decisions
    for m in store.search(("decisions",), limit=10_000):  # ponytail: one delete per memory; fine at demo scale
        store.delete(m.namespace, m.key)
    return _remember_provider(_back("/"), p, background)


@app.post("/batches/{batch_id}/rollback")
def rollback(batch_id: int):
    persist.rollback(pool(), batch_id)
    return _back("/")
