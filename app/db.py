import os
from pathlib import Path

from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool


def get_pool() -> ConnectionPool:
    return ConnectionPool(
        os.environ.get("DATABASE_URL_UNPOOLED") or os.environ["DATABASE_URL"],
        min_size=1,
        max_size=5,
        kwargs={"autocommit": True, "prepare_threshold": 0, "row_factory": dict_row},
        check=ConnectionPool.check_connection,
        open=True,
    )


def init_db(pool: ConnectionPool) -> None:
    sql = (Path(__file__).parent / "schema.sql").read_text()
    with pool.connection() as conn:
        conn.execute(sql, prepare=False)  # multi-statement script: never prepared
