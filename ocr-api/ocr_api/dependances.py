"""Dépendances FastAPI, toutes SURCHARGEABLES par l'application comptable :

    app.dependency_overrides[contexte_requete] = mon_contexte   # auth / société courante
    app.dependency_overrides[get_session] = ma_session          # sa propre AsyncSession

Multi-société : CHAQUE requête est filtrée par `ContexteRequete.societe_id`.
Un document d'une autre société répond 404 (jamais 403 : on ne révèle pas
son existence).
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, Header, HTTPException, Request, status
from ocr_contracts.identifiants import MatriculeInvalide, normaliser_matricule
from ocr_contracts.stockage import Stockage
from sqlalchemy.ext.asyncio import AsyncSession

from ocr_api.config import SettingsAPI
from ocr_api.taches import EnvoiTaches


@dataclass(frozen=True, slots=True)
class ContexteRequete:
    societe_id: uuid.UUID
    utilisateur_id: uuid.UUID | None
    # Matricule fiscal canonique de la société : contrôle « facture bien
    # adressée à nous » et distinction client / fournisseur à l'extraction.
    societe_matricule: str | None = None


def get_settings_api(request: Request) -> SettingsAPI:
    return request.app.state.ocr.settings


def get_stockage(request: Request) -> Stockage:
    return request.app.state.ocr.stockage


def get_envoi(request: Request) -> EnvoiTaches:
    return request.app.state.ocr.envoi


async def get_session(request: Request) -> AsyncIterator[AsyncSession]:
    async with request.app.state.ocr.sessions() as session:
        yield session


async def contexte_requete(
    request: Request,
    x_societe_id: Annotated[uuid.UUID | None, Header()] = None,
    x_utilisateur_id: Annotated[uuid.UUID | None, Header()] = None,
    x_societe_matricule: Annotated[str | None, Header()] = None,
) -> ContexteRequete:
    """Implémentation par défaut, à remplacer en intégration.

    Mode `OCR_AUTH=entetes` (développement, ou derrière une passerelle de
    confiance qui authentifie et réécrit ces en-têtes) uniquement.
    """
    settings: SettingsAPI = request.app.state.ocr.settings
    if settings.auth != "entetes":
        raise HTTPException(
            status.HTTP_500_INTERNAL_SERVER_ERROR,
            "Authentification non configurée : surcharger la dépendance contexte_requete",
        )
    if x_societe_id is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "En-tête X-Societe-Id manquant")
    matricule = None
    if x_societe_matricule:
        try:
            matricule = normaliser_matricule(x_societe_matricule)
        except MatriculeInvalide as exc:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "X-Societe-Matricule invalide") from exc
    return ContexteRequete(x_societe_id, x_utilisateur_id, matricule)


Contexte = Annotated[ContexteRequete, Depends(contexte_requete)]
Session = Annotated[AsyncSession, Depends(get_session)]
StockageDep = Annotated[Stockage, Depends(get_stockage)]
EnvoiDep = Annotated[EnvoiTaches, Depends(get_envoi)]
SettingsDep = Annotated[SettingsAPI, Depends(get_settings_api)]
