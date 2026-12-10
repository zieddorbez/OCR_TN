"""Colonne JSONB typée par un schéma Pydantic.

- Écriture : la valeur est validée puis sérialisée en mode JSON (montants en
  chaîne "1234.567" => aucune perte de précision dans PostgreSQL).
- Lecture : le JSON est revalidé et rendu sous forme d'objet Pydantic.

Attention : les modifications EN PLACE (`doc.extraction.total_ttc = …`) ne sont
pas détectées par l'ORM. Toujours réaffecter un nouvel objet :
    doc.extraction = doc.extraction.model_copy(update={...})
"""

from __future__ import annotations

from typing import Any

from pydantic import TypeAdapter
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.engine import Dialect
from sqlalchemy.types import TypeDecorator


class PydanticJSONB(TypeDecorator[Any]):
    impl = JSONB(none_as_null=True)
    cache_ok = True

    def __init__(self, pydantic_type: Any) -> None:
        super().__init__()
        self.pydantic_type = pydantic_type
        self._adapter: TypeAdapter[Any] = TypeAdapter(pydantic_type)

    def process_bind_param(self, value: Any, dialect: Dialect) -> Any:
        if value is None:
            return None
        valide = self._adapter.validate_python(value)
        return self._adapter.dump_python(valide, mode="json")

    def process_result_value(self, value: Any, dialect: Dialect) -> Any:
        if value is None:
            return None
        return self._adapter.validate_python(value)

    def coerce_compared_value(self, op: Any, value: Any) -> Any:
        # Les comparaisons JSONB (@>, ->>…) utilisent le type JSONB brut.
        return self.impl
