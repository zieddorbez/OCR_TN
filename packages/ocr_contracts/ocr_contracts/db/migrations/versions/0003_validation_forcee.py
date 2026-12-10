"""Validation forcée par le comptable (motif obligatoire).

Revision ID: 0003_validation_forcee
Revises: 0002_parametres_fiscaux
Create Date: 2026-12-10

Une facture comportant une anomalie bloquante peut être validée quand le
comptable a vérifié le document papier (ex. FODEC appliqué à une partie des
articles, facture d'un fournisseur étranger…). Le motif est conservé pour
l'audit.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0003_validation_forcee"
down_revision: str | Sequence[str] | None = "0002_parametres_fiscaux"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "document",
        sa.Column("validation_forcee", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        schema="ocr",
    )
    op.add_column("document", sa.Column("motif_forcage", sa.Text(), nullable=True), schema="ocr")
    op.create_check_constraint(
        op.f("ck_document_motif_forcage"),
        "document",
        "NOT validation_forcee OR length(btrim(motif_forcage)) >= 5",
        schema="ocr",
    )


def downgrade() -> None:
    op.drop_constraint(op.f("ck_document_motif_forcage"), "document", schema="ocr", type_="check")
    op.drop_column("document", "motif_forcage", schema="ocr")
    op.drop_column("document", "validation_forcee", schema="ocr")
