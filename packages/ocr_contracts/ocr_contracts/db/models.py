"""Tables du schéma `ocr`.

`societe_id` est présent sur toutes les tables métier : chaque requête de
l'API DOIT filtrer dessus (isolation des sociétés). Il n'y a pas de clé
étrangère vers la table des sociétés de l'application, car celle-ci vit hors du
schéma `ocr` et peut avoir un autre nom ; l'API garantit la cohérence.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Date,
    Enum,
    ForeignKey,
    Identity,
    Index,
    Integer,
    Numeric,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from ocr_contracts.db.base import Base
from ocr_contracts.db.types import PydanticJSONB
from ocr_contracts.enums import CodeParametreFiscal, SourceTexte, StatutDocument
from ocr_contracts.identifiants import MATRICULE_CANONIQUE_SQL
from ocr_contracts.schemas import (
    Anomalie,
    FactureExtraite,
    FactureValeurs,
    ProfilFournisseur,
    ResultatOCRBrut,
    ZonesModele,
)


def _enum(enum_cls: type, nom: str) -> Enum:
    # VARCHAR + CHECK plutôt qu'un type ENUM natif PostgreSQL : ajouter une
    # valeur ne demande pas d'ALTER TYPE (non transactionnel sur les anciennes
    # versions et délicat sur certains services managés).
    return Enum(
        enum_cls,
        name=nom,
        native_enum=False,
        create_constraint=True,
        length=32,
        validate_strings=True,
        values_callable=lambda e: [m.value for m in e],
    )


class _Horodatage:
    cree_le: Mapped[datetime] = mapped_column(server_default=func.now())
    modifie_le: Mapped[datetime] = mapped_column(server_default=func.now(), onupdate=func.now())


# ---------------------------------------------------------------------------


class OcrDocument(_Horodatage, Base):
    """Une pièce téléversée et tout son cycle de lecture / validation."""

    __tablename__ = "document"

    id: Mapped[uuid.UUID] = mapped_column(
        primary_key=True, default=uuid.uuid4, server_default=text("gen_random_uuid()")
    )
    societe_id: Mapped[uuid.UUID]
    statut: Mapped[StatutDocument] = mapped_column(
        _enum(StatutDocument, "statut"), default=StatutDocument.EN_ATTENTE_FICHIER
    )

    # --- Fichier ------------------------------------------------------------
    nom_fichier: Mapped[str] = mapped_column(String(255))
    mime_type: Mapped[str] = mapped_column(String(64))
    taille_octets: Mapped[int] = mapped_column(BigInteger)
    # SHA-256 calculé par le client (WebCrypto) et imposé à S3 dans l'URL
    # pré-signée (x-amz-checksum-sha256) : le bucket refuse un fichier différent.
    sha256: Mapped[str] = mapped_column(String(64))
    storage_key: Mapped[str] = mapped_column(String(1024))
    nb_pages: Mapped[int | None] = mapped_column(SmallInteger)

    # --- Résultats (JSONB typés) ---------------------------------------------
    pipeline_version: Mapped[int | None] = mapped_column(SmallInteger)
    raw_ocr: Mapped[ResultatOCRBrut | None] = mapped_column(PydanticJSONB(ResultatOCRBrut))
    extraction: Mapped[FactureExtraite | None] = mapped_column(PydanticJSONB(FactureExtraite))
    correction: Mapped[FactureValeurs | None] = mapped_column(PydanticJSONB(FactureValeurs))
    anomalies: Mapped[list[Anomalie]] = mapped_column(
        PydanticJSONB(list[Anomalie]), default=list, server_default=text("'[]'::jsonb")
    )
    confiance_min: Mapped[Decimal | None] = mapped_column(Numeric(4, 3))
    modele_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("fournisseur_modele.id", ondelete="SET NULL")
    )

    # --- Colonnes dénormalisées (listes, filtres, détection de doublons) -----
    # Alimentées depuis `correction` si présente, sinon depuis `extraction`.
    fournisseur_matricule: Mapped[str | None] = mapped_column(String(13))
    numero_facture: Mapped[str | None] = mapped_column(String(64))
    date_facture: Mapped[date | None] = mapped_column(Date)
    total_ttc: Mapped[Decimal | None]

    # --- Traitement ----------------------------------------------------------
    tentatives: Mapped[int] = mapped_column(SmallInteger, default=0, server_default=text("0"))
    erreur: Mapped[str | None] = mapped_column(Text)
    traitement_debut: Mapped[datetime | None]
    traitement_fin: Mapped[datetime | None]

    # --- Validation humaine --------------------------------------------------
    cree_par: Mapped[uuid.UUID | None]
    valide_par: Mapped[uuid.UUID | None]
    valide_le: Mapped[datetime | None]
    # Validée malgré une anomalie bloquante : motif obligatoire (audit).
    validation_forcee: Mapped[bool] = mapped_column(default=False, server_default=text("false"))
    motif_forcage: Mapped[str | None] = mapped_column(Text)

    # Verrou optimiste : deux comptables (ou comptable + worker) ne peuvent pas
    # s'écraser mutuellement ; le second reçoit StaleDataError (=> HTTP 409).
    version: Mapped[int] = mapped_column(Integer, server_default=text("1"))
    __mapper_args__ = {"version_id_col": version}  # noqa: RUF012 (configuration SQLAlchemy)

    pages: Mapped[list[OcrPage]] = relationship(
        back_populates="document",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="OcrPage.numero",
        lazy="selectin",
    )

    __table_args__ = (
        UniqueConstraint("societe_id", "sha256"),
        Index("ix_document_societe_statut_cree_le", "societe_id", "statut", text("cree_le DESC")),
        Index(
            "ix_document_societe_fournisseur_numero",
            "societe_id",
            "fournisseur_matricule",
            "numero_facture",
        ),
        Index("ix_document_societe_date_facture", "societe_id", "date_facture"),
        Index(
            "ix_document_extraction_gin",
            "extraction",
            postgresql_using="gin",
            postgresql_ops={"extraction": "jsonb_path_ops"},
        ),
        CheckConstraint(
            f"fournisseur_matricule IS NULL OR fournisseur_matricule ~ '{MATRICULE_CANONIQUE_SQL}'",
            name="matricule_format",
        ),
        CheckConstraint("sha256 ~ '^[0-9a-f]{64}$'", name="sha256_format"),
        CheckConstraint("taille_octets > 0", name="taille_positive"),
        CheckConstraint(
            "NOT validation_forcee OR length(btrim(motif_forcage)) >= 5", name="motif_forcage"
        ),
        CheckConstraint("total_ttc IS NULL OR total_ttc >= 0", name="ttc_positif"),
        CheckConstraint(
            "confiance_min IS NULL OR (confiance_min >= 0 AND confiance_min <= 1)",
            name="confiance_bornee",
        ),
    )


class OcrPage(Base):
    """Une page traitée : dimensions et image redressée affichée à l'écran."""

    __tablename__ = "page"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    document_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("document.id", ondelete="CASCADE"))
    numero: Mapped[int] = mapped_column(SmallInteger)
    largeur_px: Mapped[int] = mapped_column(Integer)
    hauteur_px: Mapped[int] = mapped_column(Integer)
    dpi: Mapped[int] = mapped_column(SmallInteger)
    angle_redressement: Mapped[Decimal] = mapped_column(
        Numeric(6, 2), default=Decimal(0), server_default=text("0")
    )
    source_texte: Mapped[SourceTexte] = mapped_column(_enum(SourceTexte, "source_texte"))
    image_key: Mapped[str] = mapped_column(String(1024))

    document: Mapped[OcrDocument] = relationship(back_populates="pages")

    __table_args__ = (
        UniqueConstraint("document_id", "numero"),
        CheckConstraint("numero >= 1", name="numero_positif"),
        CheckConstraint("largeur_px > 0 AND hauteur_px > 0", name="dimensions_positives"),
    )


class FournisseurModele(_Horodatage, Base):
    """Mémoire fournisseur : zones apprises pour (société, matricule, mise en page).

    Un fournisseur peut avoir plusieurs modèles (ancienne / nouvelle charte,
    facture / avoir) : ils se distinguent par l'empreinte de mise en page,
    calculée à l'étape 4 à partir de la position des libellés fixes.
    """

    __tablename__ = "fournisseur_modele"

    id: Mapped[uuid.UUID] = mapped_column(
        primary_key=True, default=uuid.uuid4, server_default=text("gen_random_uuid()")
    )
    societe_id: Mapped[uuid.UUID]
    matricule_fiscal: Mapped[str] = mapped_column(String(13))
    empreinte: Mapped[str] = mapped_column(String(64))
    libelle: Mapped[str | None] = mapped_column(String(255))
    zones: Mapped[ZonesModele] = mapped_column(
        PydanticJSONB(ZonesModele), default=ZonesModele, server_default=text("'{}'::jsonb")
    )
    profil: Mapped[ProfilFournisseur] = mapped_column(
        PydanticJSONB(ProfilFournisseur),
        default=ProfilFournisseur,
        server_default=text("'{}'::jsonb"),
    )
    nb_utilisations: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"))
    nb_corrections: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"))
    dernier_usage_le: Mapped[datetime | None]
    actif: Mapped[bool] = mapped_column(default=True, server_default=text("true"))

    version: Mapped[int] = mapped_column(Integer, server_default=text("1"))
    __mapper_args__ = {"version_id_col": version}  # noqa: RUF012 (configuration SQLAlchemy)

    __table_args__ = (
        UniqueConstraint("societe_id", "matricule_fiscal", "empreinte"),
        CheckConstraint(f"matricule_fiscal ~ '{MATRICULE_CANONIQUE_SQL}'", name="matricule_format"),
    )


class ParametreFiscal(_Horodatage, Base):
    """Taux et montants légaux datés (lois de finances). Communs à toutes les sociétés.

    Plusieurs taux de TVA sont en vigueur simultanément : une ligne par taux.
    La validation d'une facture utilise les paramètres en vigueur à sa DATE.
    """

    __tablename__ = "parametre_fiscal"

    id: Mapped[int] = mapped_column(Integer, Identity(), primary_key=True)
    code: Mapped[CodeParametreFiscal] = mapped_column(_enum(CodeParametreFiscal, "code"))
    valeur: Mapped[Decimal]
    date_debut: Mapped[date] = mapped_column(Date)
    date_fin: Mapped[date | None] = mapped_column(Date)
    libelle: Mapped[str] = mapped_column(String(255))
    reference_legale: Mapped[str | None] = mapped_column(String(255))
    a_confirmer: Mapped[bool] = mapped_column(default=False, server_default=text("false"))

    __table_args__ = (
        UniqueConstraint("code", "valeur", "date_debut"),
        CheckConstraint("date_fin IS NULL OR date_fin > date_debut", name="periode_valide"),
        CheckConstraint("valeur >= 0", name="valeur_positive"),
        Index("ix_parametre_fiscal_code_periode", "code", "date_debut", "date_fin"),
    )
