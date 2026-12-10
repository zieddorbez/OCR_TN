"""Ressources partagées de l'API OCR (moteur SQL, stockage, envoi de tâches).

Application autonome : `create_app()` s'en charge. Application comptable :

    @asynccontextmanager
    async def lifespan(app):
        async with demarrer_ocr(app):
            yield

    app.include_router(routeur, prefix="/ocr/v1")
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass

from fastapi import FastAPI
from ocr_contracts.stockage import Stockage, creer_stockage
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from ocr_api.config import SettingsAPI, get_settings
from ocr_api.taches import EnvoiCelery, EnvoiTaches


@dataclass(slots=True)
class EtatOCR:
    settings: SettingsAPI
    stockage: Stockage
    envoi: EnvoiTaches
    engine: AsyncEngine
    sessions: async_sessionmaker[AsyncSession]


@asynccontextmanager
async def demarrer_ocr(
    app: FastAPI,
    settings: SettingsAPI | None = None,
    stockage: Stockage | None = None,
    envoi: EnvoiTaches | None = None,
) -> AsyncIterator[EtatOCR]:
    settings = settings or get_settings()
    engine = create_async_engine(
        settings.database_url.get_secret_value(),
        pool_size=settings.db_pool_size,
        max_overflow=settings.db_pool_size,
        pool_pre_ping=True,
        pool_recycle=1800,
        connect_args={"application_name": "ocr-api"},
    )
    envoi_cree = envoi is None
    envoi = envoi or EnvoiCelery(settings.broker_url)
    etat = EtatOCR(
        settings=settings,
        stockage=stockage or creer_stockage(settings.config_stockage()),
        envoi=envoi,
        engine=engine,
        sessions=async_sessionmaker(engine, expire_on_commit=False),
    )
    app.state.ocr = etat
    try:
        yield etat
    finally:
        await engine.dispose()
        if envoi_cree and isinstance(envoi, EnvoiCelery):
            envoi.fermer()
