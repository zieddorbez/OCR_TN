"""Schéma initial du module OCR.

Revision ID: 0001_schema_initial
Revises:
Create Date: 2026-12-10

Le schéma `ocr` lui-même est créé par env.py (il héberge aussi la table de
version Alembic). Les colonnes JSONB sont typées côté application
(PydanticJSONB) mais restent du JSONB pur en base.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0001_schema_initial"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# gen_random_uuid() est natif depuis PostgreSQL 13 (aucune extension requise).


def upgrade() -> None:
    op.create_table(
        "fournisseur_modele",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("societe_id", sa.Uuid(), nullable=False),
        sa.Column("matricule_fiscal", sa.String(length=13), nullable=False),
        sa.Column("empreinte", sa.String(length=64), nullable=False),
        sa.Column("libelle", sa.String(length=255), nullable=True),
        sa.Column(
            "zones", postgresql.JSONB(), server_default=sa.text("'{}'::jsonb"), nullable=False
        ),
        sa.Column(
            "profil", postgresql.JSONB(), server_default=sa.text("'{}'::jsonb"), nullable=False
        ),
        sa.Column("nb_utilisations", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("nb_corrections", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("dernier_usage_le", sa.DateTime(timezone=True), nullable=True),
        sa.Column("actif", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("version", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column(
            "cree_le", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.Column(
            "modifie_le",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "matricule_fiscal ~ '^[0-9]{7}[A-Z][ABDNP][CEMNP][0-9]{3}$'",
            name=op.f("ck_fournisseur_modele_matricule_format"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_fournisseur_modele")),
        sa.UniqueConstraint(
            "societe_id",
            "matricule_fiscal",
            "empreinte",
            name=op.f("uq_fournisseur_modele_societe_id_matricule_fiscal_empreinte"),
        ),
        schema="ocr",
    )
    op.create_table(
        "parametre_fiscal",
        sa.Column("id", sa.Integer(), sa.Identity(always=False), nullable=False),
        sa.Column(
            "code",
            sa.Enum(
                "TVA_TAUX",
                "TIMBRE_FISCAL",
                "FODEC_TAUX",
                name="code",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column("valeur", sa.Numeric(precision=15, scale=3), nullable=False),
        sa.Column("date_debut", sa.Date(), nullable=False),
        sa.Column("date_fin", sa.Date(), nullable=True),
        sa.Column("libelle", sa.String(length=255), nullable=False),
        sa.Column("reference_legale", sa.String(length=255), nullable=True),
        sa.Column("a_confirmer", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column(
            "cree_le", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.Column(
            "modifie_le",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "date_fin IS NULL OR date_fin > date_debut",
            name=op.f("ck_parametre_fiscal_periode_valide"),
        ),
        sa.CheckConstraint("valeur >= 0", name=op.f("ck_parametre_fiscal_valeur_positive")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_parametre_fiscal")),
        sa.UniqueConstraint(
            "code", "valeur", "date_debut", name=op.f("uq_parametre_fiscal_code_valeur_date_debut")
        ),
        schema="ocr",
    )
    op.create_index(
        "ix_parametre_fiscal_code_periode",
        "parametre_fiscal",
        ["code", "date_debut", "date_fin"],
        unique=False,
        schema="ocr",
    )
    op.create_table(
        "document",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("societe_id", sa.Uuid(), nullable=False),
        sa.Column(
            "statut",
            sa.Enum(
                "EN_ATTENTE_FICHIER",
                "EN_FILE",
                "EN_COURS",
                "VALIDE_AUTO",
                "A_VERIFIER",
                "VALIDE",
                "ERREUR",
                name="statut",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column("nom_fichier", sa.String(length=255), nullable=False),
        sa.Column("mime_type", sa.String(length=64), nullable=False),
        sa.Column("taille_octets", sa.BigInteger(), nullable=False),
        sa.Column("sha256", sa.String(length=64), nullable=False),
        sa.Column("storage_key", sa.String(length=1024), nullable=False),
        sa.Column("nb_pages", sa.SmallInteger(), nullable=True),
        sa.Column("pipeline_version", sa.SmallInteger(), nullable=True),
        sa.Column("raw_ocr", postgresql.JSONB(), nullable=True),
        sa.Column("extraction", postgresql.JSONB(), nullable=True),
        sa.Column("correction", postgresql.JSONB(), nullable=True),
        sa.Column(
            "anomalies", postgresql.JSONB(), server_default=sa.text("'[]'::jsonb"), nullable=False
        ),
        sa.Column("confiance_min", sa.Numeric(precision=4, scale=3), nullable=True),
        sa.Column("modele_id", sa.Uuid(), nullable=True),
        sa.Column("fournisseur_matricule", sa.String(length=13), nullable=True),
        sa.Column("numero_facture", sa.String(length=64), nullable=True),
        sa.Column("date_facture", sa.Date(), nullable=True),
        sa.Column("total_ttc", sa.Numeric(precision=15, scale=3), nullable=True),
        sa.Column("tentatives", sa.SmallInteger(), server_default=sa.text("0"), nullable=False),
        sa.Column("erreur", sa.Text(), nullable=True),
        sa.Column("traitement_debut", sa.DateTime(timezone=True), nullable=True),
        sa.Column("traitement_fin", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cree_par", sa.Uuid(), nullable=True),
        sa.Column("valide_par", sa.Uuid(), nullable=True),
        sa.Column("valide_le", sa.DateTime(timezone=True), nullable=True),
        sa.Column("version", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column(
            "cree_le", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.Column(
            "modifie_le",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "fournisseur_matricule IS NULL OR fournisseur_matricule ~ '^[0-9]{7}[A-Z][ABDNP][CEMNP][0-9]{3}$'",
            name=op.f("ck_document_matricule_format"),
        ),
        sa.CheckConstraint("sha256 ~ '^[0-9a-f]{64}$'", name=op.f("ck_document_sha256_format")),
        sa.CheckConstraint(
            "confiance_min IS NULL OR (confiance_min >= 0 AND confiance_min <= 1)",
            name=op.f("ck_document_confiance_bornee"),
        ),
        sa.CheckConstraint("taille_octets > 0", name=op.f("ck_document_taille_positive")),
        sa.CheckConstraint(
            "total_ttc IS NULL OR total_ttc >= 0", name=op.f("ck_document_ttc_positif")
        ),
        sa.ForeignKeyConstraint(
            ["modele_id"],
            ["ocr.fournisseur_modele.id"],
            name=op.f("fk_document_modele_id_fournisseur_modele"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_document")),
        sa.UniqueConstraint("societe_id", "sha256", name=op.f("uq_document_societe_id_sha256")),
        schema="ocr",
    )
    op.create_index(
        "ix_document_extraction_gin",
        "document",
        ["extraction"],
        unique=False,
        schema="ocr",
        postgresql_using="gin",
        postgresql_ops={"extraction": "jsonb_path_ops"},
    )
    op.create_index(
        "ix_document_societe_date_facture",
        "document",
        ["societe_id", "date_facture"],
        unique=False,
        schema="ocr",
    )
    op.create_index(
        "ix_document_societe_fournisseur_numero",
        "document",
        ["societe_id", "fournisseur_matricule", "numero_facture"],
        unique=False,
        schema="ocr",
    )
    op.create_index(
        "ix_document_societe_statut_cree_le",
        "document",
        ["societe_id", "statut", sa.literal_column("cree_le DESC")],
        unique=False,
        schema="ocr",
    )
    op.create_table(
        "page",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("document_id", sa.Uuid(), nullable=False),
        sa.Column("numero", sa.SmallInteger(), nullable=False),
        sa.Column("largeur_px", sa.Integer(), nullable=False),
        sa.Column("hauteur_px", sa.Integer(), nullable=False),
        sa.Column("dpi", sa.SmallInteger(), nullable=False),
        sa.Column(
            "angle_redressement",
            sa.Numeric(precision=6, scale=2),
            server_default=sa.text("0"),
            nullable=False,
        ),
        sa.Column(
            "source_texte",
            sa.Enum(
                "PDF_NATIF",
                "OCR",
                name="source_texte",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column("image_key", sa.String(length=1024), nullable=False),
        sa.CheckConstraint(
            "largeur_px > 0 AND hauteur_px > 0", name=op.f("ck_page_dimensions_positives")
        ),
        sa.CheckConstraint("numero >= 1", name=op.f("ck_page_numero_positif")),
        sa.ForeignKeyConstraint(
            ["document_id"],
            ["ocr.document.id"],
            name=op.f("fk_page_document_id_document"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_page")),
        sa.UniqueConstraint("document_id", "numero", name=op.f("uq_page_document_id_numero")),
        schema="ocr",
    )


def downgrade() -> None:
    op.drop_table("page", schema="ocr")
    op.drop_index("ix_document_societe_statut_cree_le", table_name="document", schema="ocr")
    op.drop_index("ix_document_societe_fournisseur_numero", table_name="document", schema="ocr")
    op.drop_index("ix_document_societe_date_facture", table_name="document", schema="ocr")
    op.drop_index(
        "ix_document_extraction_gin",
        table_name="document",
        schema="ocr",
        postgresql_using="gin",
        postgresql_ops={"extraction": "jsonb_path_ops"},
    )
    op.drop_table("document", schema="ocr")
    op.drop_index("ix_parametre_fiscal_code_periode", table_name="parametre_fiscal", schema="ocr")
    op.drop_table("parametre_fiscal", schema="ocr")
    op.drop_table("fournisseur_modele", schema="ocr")
