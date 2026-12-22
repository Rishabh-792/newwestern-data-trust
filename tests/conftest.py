import os

import pytest
from fastapi.testclient import TestClient

if os.environ.get("RUN_LIVE_AI") != "1":  # the default suite never reaches a live provider
    os.environ.pop("LANGSMITH_TRACING", None)
    from app.ai import PROVIDERS

    for _spec in PROVIDERS.values():
        os.environ.pop(_spec.key_env, None)


@pytest.fixture(scope="session")
def db_url():
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.skip("TEST_DATABASE_URL not set; skipping DB tests")
    return url


@pytest.fixture
def pool(db_url, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.delenv("DATABASE_URL_UNPOOLED", raising=False)  # never reach Neon from tests
    from app.db import get_pool, init_db

    p = get_pool()
    init_db(p)
    with p.connection() as conn:  # truncate every app table so tests are isolated
        tables = [r["tablename"] for r in conn.execute(
            "SELECT tablename FROM pg_tables WHERE schemaname = 'public'")]
        if tables:
            conn.execute("TRUNCATE " + ", ".join(f'"{t}"' for t in tables) + " CASCADE")
    yield p
    p.close()


@pytest.fixture
def client(db_url, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.delenv("DATABASE_URL_UNPOOLED", raising=False)  # never reach Neon from tests
    from app.main import app

    with TestClient(app) as c:
        yield c
