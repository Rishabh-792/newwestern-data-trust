from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.db import get_pool, init_db


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.pool = get_pool()
    init_db(app.state.pool)
    yield
    app.state.pool.close()


app = FastAPI(lifespan=lifespan)


@app.get("/health")
def health():
    with app.state.pool.connection() as conn:
        conn.execute("SELECT 1")
    return {"ok": True, "db": True}
