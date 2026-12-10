"""Paramètres fiscaux initiaux (TVA, FODEC, timbre).

Revision ID: 0002_parametres_fiscaux
Revises: 0001_schema_initial
Create Date: 2026-12-10

Les lignes `a_confirmer = true` doivent être vérifiées par un expert-comptable
(date d'effet, référence légale) avant la mise en production. Les évolutions
futures (loi de finances) se font par l'administration : clôturer l'ancienne
ligne (date_fin) et insérer la nouvelle, sans écrire de migration.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date
from decimal import Decimal

import sqlalchemy as sa
from alembic import op

revision: str = "0002_parametres_fiscaux"
down_revision: str | Sequence[str] | None = "0001_schema_initial"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_table = sa.table(
    "parametre_fiscal",
    sa.column("code", sa.String),
    sa.column("valeur", sa.Numeric(15, 3)),
    sa.column("date_debut", sa.Date),
    sa.column("date_fin", sa.Date),
    sa.column("libelle", sa.String),
    sa.column("reference_legale", sa.String),
    sa.column("a_confirmer", sa.Boolean),
    schema="ocr",
)

_DEBUT_2018 = date(2018, 1, 1)

PARAMETRES = [
    # Taux de TVA en vigueur depuis la loi de finances 2018 (19 / 13 / 7 %).
    ("TVA_TAUX", Decimal(19), _DEBUT_2018, "TVA taux normal", "Loi de finances 2018", False),
    (
        "TVA_TAUX",
        Decimal(13),
        _DEBUT_2018,
        "TVA taux intermédiaire",
        "Loi de finances 2018",
        False,
    ),
    ("TVA_TAUX", Decimal(7), _DEBUT_2018, "TVA taux réduit", "Loi de finances 2018", False),
    ("TVA_TAUX", Decimal(0), _DEBUT_2018, "Exonéré / suspendu", None, False),
    ("FODEC_TAUX", Decimal(1), date(2000, 1, 1), "FODEC (produits industriels)", None, True),
    ("TIMBRE_FISCAL", Decimal("1.000"), date(2022, 1, 1), "Timbre fiscal sur facture", None, True),
]


def upgrade() -> None:
    op.bulk_insert(
        _table,
        [
            {
                "code": code,
                "valeur": valeur,
                "date_debut": debut,
                "date_fin": None,
                "libelle": libelle,
                "reference_legale": reference,
                "a_confirmer": a_confirmer,
            }
            for code, valeur, debut, libelle, reference, a_confirmer in PARAMETRES
        ],
    )


def downgrade() -> None:
    for code, valeur, debut, *_ in PARAMETRES:
        op.execute(
            _table.delete()
            .where(_table.c.code == code)
            .where(_table.c.valeur == valeur)
            .where(_table.c.date_debut == debut)
        )
