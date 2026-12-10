from __future__ import annotations

from alembic import context
from sqlalchemy import create_engine, pool, text

from ocr_contracts.db import SCHEMA, Base
from ocr_contracts.db.types import PydanticJSONB

config = context.config
target_metadata = Base.metadata

# Clé arbitraire mais fixe du verrou consultatif (« OCR » en ASCII).
_ADVISORY_LOCK_KEY = 0x4F4352


def include_name(name: str | None, type_: str, parent_names: dict) -> bool:
    # Ne regarder QUE le schéma `ocr` : les tables de l'application ne sont
    # jamais touchées par ces migrations.
    if type_ == "schema":
        return name == SCHEMA
    return True


def render_item(type_: str, obj: object, autogen_context) -> str | bool:
    # Une migration doit être figée : PydanticJSONB est rendu en JSONB pur.
    if type_ == "type" and isinstance(obj, PydanticJSONB):
        autogen_context.imports.add("from sqlalchemy.dialects import postgresql")
        return "postgresql.JSONB()"
    return False


def run_migrations_offline() -> None:
    context.configure(
        url=config.get_main_option("sqlalchemy.url"),
        target_metadata=target_metadata,
        literal_binds=True,
        include_schemas=True,
        include_name=include_name,
        version_table_schema=SCHEMA,
        compare_type=True,
        render_item=render_item,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    engine = create_engine(config.get_main_option("sqlalchemy.url"), poolclass=pool.NullPool)
    with engine.connect() as connection:
        connection.execute(text("SELECT pg_advisory_lock(:k)"), {"k": _ADVISORY_LOCK_KEY})
        try:
            connection.execute(text(f"CREATE SCHEMA IF NOT EXISTS {SCHEMA}"))
            connection.commit()
            context.configure(
                connection=connection,
                target_metadata=target_metadata,
                include_schemas=True,
                include_name=include_name,
                version_table_schema=SCHEMA,
                compare_type=True,
                render_item=render_item,
            )
            with context.begin_transaction():
                context.run_migrations()
        finally:
            connection.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": _ADVISORY_LOCK_KEY})
            connection.commit()
    engine.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
