"""Tests de l'API sur un vrai PostgreSQL (ignorés sans OCR_TEST_DATABASE_URL).

    OCR_TEST_DATABASE_URL=postgresql+psycopg://compta:test@localhost:55432/compta pytest ocr-api

ATTENTION : la base est remise à zéro (downgrade base puis upgrade head).
"""

from __future__ import annotations

import os
import uuid

import pytest

URL = os.environ.get("OCR_TEST_DATABASE_URL")


class EnvoiFactice:
    def __init__(self) -> None:
        self.envois: list[tuple[str, dict]] = []
        self.en_panne = False

    async def envoyer(self, nom, charge):
        if self.en_panne:
            raise ConnectionError("redis injoignable")
        self.envois.append((nom, charge))


@pytest.fixture(scope="session")
def base():
    if not URL:
        pytest.skip("OCR_TEST_DATABASE_URL non défini")
    from alembic import command
    from ocr_contracts.db.migrate import make_config

    cfg = make_config(URL)
    command.downgrade(cfg, "base")
    command.upgrade(cfg, "head")
    return URL


@pytest.fixture
def envoi():
    return EnvoiFactice()


@pytest.fixture
def client(base, tmp_path, envoi):
    from fastapi.testclient import TestClient
    from ocr_contracts.stockage import ConfigStockage, StockageLocal

    from ocr_api.app import create_app
    from ocr_api.config import SettingsAPI

    settings = SettingsAPI(
        database_url=base, auth="entetes", storage_backend="local", local_storage_root=tmp_path,
        taille_max_mo=1,
    )
    stockage = StockageLocal(ConfigStockage(backend="local", local_root=tmp_path))
    app = create_app(settings, stockage=stockage, envoi=envoi)
    societe = uuid.uuid4()
    with TestClient(app) as c:
        c.headers.update({
            "X-Societe-Id": str(societe),
            "X-Utilisateur-Id": str(uuid.uuid4()),
            "X-Societe-Matricule": "7654321/B/A/M/000",
        })
        c.societe_id = societe
        c.stockage = stockage
        c.sessions = app.state.ocr.sessions
        yield c
