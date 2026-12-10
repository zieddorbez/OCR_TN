from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Final

from sqlalchemy import DateTime, MetaData, Numeric, Uuid
from sqlalchemy.orm import DeclarativeBase

SCHEMA: Final = "ocr"

# Noms de contraintes déterministes : indispensables pour des migrations
# Alembic reproductibles (sinon PostgreSQL génère des noms arbitraires).
NAMING_CONVENTION: Final = {
    "ix": "ix_%(table_name)s_%(column_0_N_name)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    metadata = MetaData(schema=SCHEMA, naming_convention=NAMING_CONVENTION)
    type_annotation_map = {  # noqa: RUF012 (attribut de configuration SQLAlchemy)
        datetime: DateTime(timezone=True),
        Decimal: Numeric(15, 3),
        uuid.UUID: Uuid(as_uuid=True),
    }
