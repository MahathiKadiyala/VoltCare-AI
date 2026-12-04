from __future__ import annotations

from langgraph.checkpoint.postgres import PostgresSaver
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool
from sqlalchemy.engine import make_url


def create_checkpoint_resources(
    database_url: str,
) -> tuple[ConnectionPool, PostgresSaver]:
    url = make_url(database_url)
    if url.drivername not in {"postgresql", "postgresql+psycopg"}:
        raise ValueError("DATABASE_URL must use PostgreSQL with the psycopg driver.")

    conninfo = url.set(drivername="postgresql").render_as_string(
        hide_password=False
    )
    pool = ConnectionPool(
        conninfo=conninfo,
        min_size=1,
        max_size=5,
        kwargs={
            "autocommit": True,
            "prepare_threshold": 0,
            "row_factory": dict_row,
        },
        open=False,
        name="voltcare-langgraph-checkpoints",
    )
    initialized = False
    try:
        pool.open(wait=True, timeout=30)
        checkpointer = PostgresSaver(
            pool,
            serde=JsonPlusSerializer(allowed_msgpack_modules=None),
        )
        checkpointer.setup()
        initialized = True
        return pool, checkpointer
    finally:
        if not initialized:
            pool.close()
