import csv
from contextlib import asynccontextmanager
from datetime import date
from itertools import groupby
from pathlib import Path

from fastapi import BackgroundTasks, FastAPI, Form, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from app import evalrun, persist
from app.ai import available_providers
from app.db import get_pool, init_db
from app.reader import ImportProblem
from app.scorecard import row_key, score_against_truth

HERE = Path(__file__).parent
MAX_UPLOAD = 5 * 1024 * 1024
BODY_CAP = MAX_UPLOAD + 64 * 1024  # multipart boundaries and headers ride on top of the file
TOO_BIG = "File is larger than 5 MB. Split it and upload the parts."
with open(HERE.parent / "data" / "properties.csv", encoding="utf-8-sig") as f:
    TRUTH = list(csv.DictReader(f))


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.pool = get_pool()
    init_db(app.state.pool)
    if persist.landing_stats(app.state.pool)["houses"] == 0:  # first boot: seed pre-imported
        persist.reset_demo(app.state.pool)
    yield
    app.state.pool.close()


class UploadLimit:
    """Caps POST /import bodies before Starlette spools them: Content-Length first, then counted bytes."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["method"] != "POST" or scope["path"] != "/import":
            return await self.app(scope, receive, send)
        size = dict(scope["headers"]).get(b"content-length", b"0")
        if not size.isdigit() or int(size) > BODY_CAP:
            return await HTMLResponse(f'<p>{TOO_BIG} <a href="/">Back</a></p>', 413)(scope, receive, send)
        seen = 0

        async def counted():  # missing or false Content-Length: stop reading once past the cap
            nonlocal seen
            msg = await receive()
            seen += len(msg.get("body", b""))
            if seen > BODY_CAP:
                raise HTTPException(413, TOO_BIG)  # FastAPI passes HTTPException through body parsing
            return msg

        await self.app(scope, counted, send)


app = FastAPI(lifespan=lifespan)
app.add_middleware(UploadLimit)
app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")
templates = Jinja2Templates(directory=HERE / "templates")  # autoescape on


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
    worst = max(src, key=lambda k: src[k]["fixed_share"] + src[k]["rejected_share"], default=None)
    return templates.TemplateResponse(request, "landing.html", {
        "s": s, "worst": worst, "card": scorecard(), "error": error,
        "runs": evalrun.latest_runs(pool()), "providers": [*available_providers(), "none"]}, status_code=status)


_running: set[str] = set()  # ponytail: per process; a second worker could start a duplicate run


def _eval_job(provider: str, seed: int):
    try:
        evalrun.run_and_save(pool(), provider, seed)
    finally:
        _running.discard(provider)


@app.post("/scorecard/run")
def scorecard_run(request: Request, tasks: BackgroundTasks, provider: str = Form()):
    if provider not in [*available_providers(), "none"]:
        return landing(request, "Unknown or unconfigured provider.", 400)
    if provider in _running or evalrun.too_soon(pool(), provider):
        return landing(request, f"{provider} was already run: once per 10 minutes per provider.", 429)
    _running.add(provider)
    tasks.add_task(_eval_job, provider, evalrun.next_seed(pool(), provider))
    return _back("/")


@app.get("/", response_class=HTMLResponse)
def index(request: Request):
    return landing(request)


@app.post("/import")
def upload(request: Request, file: UploadFile):
    data = file.file.read(MAX_UPLOAD + 1)
    if len(data) > MAX_UPLOAD:
        return landing(request, TOO_BIG, 400)
    try:
        persist.import_file(pool(), file.filename or "upload.csv", data, date.today())
    except ImportProblem as e:
        return landing(request, str(e), 400)
    return _back("/")


@app.get("/queue", response_class=HTMLResponse)
def queue(request: Request):
    # ponytail: one query per item; a joined reader if queues ever reach hundreds
    items = [persist.get_item(pool(), i) for i in persist.item_ids(pool())]
    houses = [(h, list(g)) for h, g in groupby(items, key=lambda it: it["house_id"])]
    return templates.TemplateResponse(request, "queue.html", {"houses": houses})


def _card(request: Request, item_id: int, error: str | None = None, status: int = 200):
    it = persist.get_item(pool(), item_id)
    if it is None:
        return Response("No such review item.", status_code=404)
    return templates.TemplateResponse(request, "_item.html", {"it": it, "error": error}, status_code=status)


@app.post("/items/{item_id}/decide")
def decide(request: Request, item_id: int, action: str = Form(), value: str | None = Form(None)):
    hx = "HX-Request" in request.headers
    try:
        persist.decide(pool(), item_id, action, value or None)  # Task 9b swaps in the review graph here
    except ValueError as e:  # bad edit value or action: show it on the card, never a 500
        return _card(request, item_id, str(e), 200 if hx else 400)  # htmx only swaps 2xx
    return _card(request, item_id) if hx else _back("/queue")


@app.post("/items/{item_id}/comment")
def comment(request: Request, item_id: int, body: str = Form("")):
    if persist.get_item(pool(), item_id) is None:
        return Response("No such review item.", status_code=404)
    persist.add_comment(pool(), item_id, body[:2000])
    return _card(request, item_id) if "HX-Request" in request.headers else _back("/queue")


@app.get("/houses/{house_id}", response_class=HTMLResponse)
def house(request: Request, house_id: str):
    g = persist.golden_row(pool(), house_id)
    events = persist.house_history(pool(), house_id)
    if g is None and not events:
        return Response("No such house.", status_code=404)
    items = [persist.get_item(pool(), i) for i in persist.item_ids(pool(), house_id)]
    return templates.TemplateResponse(request, "house.html", {
        "house_id": house_id, "g": g, "events": events, "items": items})


@app.get("/export.csv")
def export():
    return Response(persist.export_csv(pool()), media_type="text/csv",
                    headers={"Content-Disposition": 'attachment; filename="golden.csv"'})


@app.post("/reset")
def reset():
    persist.reset_demo(pool())
    return _back("/")


@app.post("/batches/{batch_id}/rollback")
def rollback(batch_id: int):
    persist.rollback(pool(), batch_id)
    return _back("/")
