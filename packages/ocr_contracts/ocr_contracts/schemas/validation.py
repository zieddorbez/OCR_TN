"""Anomalies et verdict du moteur de validation (étape 4)."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from ocr_contracts.enums import CodeAnomalie, Severite, StatutDocument
from ocr_contracts.money import Montant


class Anomalie(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    code: CodeAnomalie
    severite: Severite
    champ: str | None = Field(default=None, description="Chemin du champ (CheminChamp)")
    message: str
    attendu: str | None = None
    lu: str | None = None


class ResultatValidation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    statut: Literal[StatutDocument.VALIDE_AUTO, StatutDocument.A_VERIFIER]
    anomalies: list[Anomalie] = Field(default_factory=list)
    ecart_ttc: Montant | None = Field(default=None, description="TTC calculé − TTC lu")
    confiance_min: float | None = Field(default=None, ge=0, le=1)
