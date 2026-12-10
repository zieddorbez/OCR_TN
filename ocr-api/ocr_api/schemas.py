"""Corps de requête et de réponse de l'API (montants en chaînes, 3 décimales)."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal

from ocr_contracts.enums import SourceTexte, StatutDocument
from ocr_contracts.schemas import (
    Anomalie,
    BBox,
    FactureExtraite,
    FactureValeurs,
)
from ocr_contracts.schemas.facture import CheminChamp
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

MimeAccepte = Literal[
    "application/pdf", "image/jpeg", "image/png", "image/webp", "image/tiff", "image/heic"
]
EXTENSIONS: dict[str, str] = {
    "application/pdf": "pdf", "image/jpeg": "jpg", "image/png": "png", "image/webp": "webp",
    "image/tiff": "tiff", "image/heic": "heic",
}
Sha256 = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$", to_lower=True)]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


# --- dépôt -------------------------------------------------------------------------------


class CreationDocument(_Strict):
    nom_fichier: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=255)]
    mime_type: MimeAccepte
    taille_octets: int = Field(gt=0)
    sha256: Sha256 = Field(description="SHA-256 hexadécimal du fichier, calculé par le client")


class Depot(BaseModel):
    """PUT `url` avec exactement `entetes`, puis POST …/depot-termine."""

    url: str
    methode: Literal["PUT"] = "PUT"
    entetes: dict[str, str]
    expire_le: datetime


class LancementTraitement(_Strict):
    use_llm: bool = Field(default=False, description="Autoriser le repli LLM local si activé")


# --- lecture -----------------------------------------------------------------------------


class PageDocument(BaseModel):
    numero: int
    largeur_px: int
    hauteur_px: int
    source_texte: SourceTexte
    url_image: str


class DocumentResume(BaseModel):
    id: uuid.UUID
    statut: StatutDocument
    nom_fichier: str
    cree_le: datetime
    fournisseur_matricule: str | None
    numero_facture: str | None
    date_facture: date | None
    total_ttc: Decimal | None
    confiance_min: Decimal | None
    nb_anomalies: int
    version: int


class DocumentDetail(DocumentResume):
    mime_type: str
    taille_octets: int
    nb_pages: int | None
    tentatives: int
    erreur: str | None
    anomalies: list[Anomalie]
    extraction: FactureExtraite | None
    correction: FactureValeurs | None
    valeurs: FactureValeurs | None = Field(
        description="Valeurs courantes (correction sinon extraction) : point de départ du formulaire"
    )
    pages: list[PageDocument]
    url_original: str | None
    valide_le: datetime | None
    valide_par: uuid.UUID | None
    validation_forcee: bool
    motif_forcage: str | None


class CreationReponse(BaseModel):
    document: DocumentDetail
    depot: Depot | None = Field(
        description="Absent si le stockage n'accepte pas le dépôt direct : utiliser PUT …/fichier"
    )
    existant: bool = Field(default=False, description="Même fichier déjà déposé par la société")


class PageDocuments(BaseModel):
    elements: list[DocumentResume]
    curseur_suivant: str | None


# --- correction / validation -------------------------------------------------------------


class Correction(_Strict):
    valeurs: FactureValeurs


class ResultatRevalidation(BaseModel):
    statut: StatutDocument
    anomalies: list[Anomalie]
    ecart_ttc: Decimal | None
    version: int


class Validation(_Strict):
    zones: dict[CheminChamp, BBox] = Field(
        default_factory=dict,
        description="Zones désignées à la main sur l'image pour les champs corrigés",
    )
    forcer: bool = False
    motif: Annotated[str, StringConstraints(strip_whitespace=True, min_length=5, max_length=1000)] | None = None


class Erreur(BaseModel):
    """Contenu de `detail` dans les réponses d'erreur : {"detail": {code, message, …}}."""

    code: str
    message: str
    anomalies: list[Anomalie] | None = None
    document_id: uuid.UUID | None = None


class BlocTexte(BaseModel):
    page: int
    texte: str
    confiance: float
    bbox: BBox


class TexteOCR(BaseModel):
    """Texte OCR positionné : l'écran de validation lit le texte sous une zone
    tracée par le comptable pour préremplir le champ."""

    blocs: list[BlocTexte]
