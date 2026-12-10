"""Accès PostgreSQL du worker (SQLAlchemy 2.0, synchrone, psycopg 3).

Moteur créé paresseusement dans chaque processus enfant (jamais hérité du
parent au fork : les connexions ne se partagent pas entre processus). Petit
pool : un enfant ne traite qu'une tâche à la fois.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from functools import cache

from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session, sessionmaker

from ocr_worker.config import get_settings


@cache
def get_engine() -> Engine:
    settings = get_settings()
    return create_engine(
        settings.database_url.get_secret_value(),
        pool_size=2,
        max_overflow=1,
        pool_pre_ping=True,  # connexions coupées par un PgBouncer / failover cloud
        pool_recycle=1800,
        connect_args={"application_name": "ocr-worker", "connect_timeout": 10},
    )


@cache
def session_factory() -> sessionmaker[Session]:
    return sessionmaker(get_engine(), expire_on_commit=False)


def reset_engine() -> None:
    """À appeler après un fork : oublie le moteur du parent sans fermer ses sockets."""
    if get_engine.cache_info().currsize:
        get_engine().dispose(close=False)
    get_engine.cache_clear()
    session_factory.cache_clear()


@contextmanager
def transaction(factory: sessionmaker[Session] | None = None) -> Iterator[Session]:
    """Une transaction courte : commit à la sortie, rollback sur exception."""
    with (factory or session_factory())() as session, session.begin():
        yield session
