import os
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from sqlalchemy import Engine, create_engine
from sqlalchemy.engine import URL, make_url
from sqlalchemy.orm import Session, sessionmaker


def build_engine(database_url: str | URL | None = None, **engine_options: Any) -> Engine:
    url = database_url or os.getenv("DATABASE_URL")
    if not url:
        raise RuntimeError("Set DATABASE_URL to a PostgreSQL connection URL.")

    parsed_url = make_url(url)
    if parsed_url.drivername == "postgresql":
        parsed_url = parsed_url.set(drivername="postgresql+psycopg")
    if parsed_url.drivername != "postgresql+psycopg":
        raise ValueError("DATABASE_URL must use PostgreSQL with the psycopg driver.")

    options = {
        "pool_pre_ping": True,
        "hide_parameters": True,
    }
    options.update(engine_options)
    return create_engine(parsed_url, **options)


def build_session_factory(engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(bind=engine, expire_on_commit=False)


def build_engine_from_environment() -> Engine:
    project_env = Path(__file__).resolve().parents[1] / ".env"
    load_dotenv(project_env, override=False)
    return build_engine()
