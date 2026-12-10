"""Application autonome (développement, ou déploiement séparé derrière une
passerelle). En intégration, monter `routeur` dans l'API comptable."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from ocr_api import __version__
from ocr_api.config import SettingsAPI, get_settings
from ocr_api.etat import demarrer_ocr
from ocr_api.routes import routeur


def create_app(settings: SettingsAPI | None = None, **ressources: object) -> FastAPI:
    settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        async with demarrer_ocr(app, settings, **ressources):  # type: ignore[arg-type]
            yield

    app = FastAPI(
        title="Module OCR – factures fournisseurs",
        version=__version__,
        lifespan=lifespan,
        docs_url=None if settings.environment == "production" else "/docs",
        openapi_url=None if settings.environment == "production" else "/openapi.json",
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origines,
        allow_methods=["GET", "POST", "PUT", "DELETE"],
        allow_headers=["Content-Type", "If-Match", "Authorization", "X-Societe-Id",
                       "X-Utilisateur-Id", "X-Societe-Matricule"],
        expose_headers=["ETag"],
    )
    app.include_router(routeur, prefix="/ocr/v1")

    @app.get("/sante", include_in_schema=False)
    async def sante() -> dict[str, str]:
        return {"statut": "ok"}

    @app.get("/sante/pret", include_in_schema=False)
    async def pret(request: Request) -> JSONResponse:
        try:
            async with request.app.state.ocr.engine.connect() as conn:
                await conn.execute(text("SELECT 1"))
        except (SQLAlchemyError, OSError):
            return JSONResponse({"statut": "base injoignable"}, status_code=503)
        return JSONResponse({"statut": "ok"})

    return app
