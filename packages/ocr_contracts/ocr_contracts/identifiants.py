"""Identifiants fiscaux tunisiens.

Matricule fiscal (identifiant unique) :
    1234567 A P M 000
    │       │ │ │ └── n° d'établissement secondaire (000 = siège)
    │       │ │ └──── code catégorie : M, P, C, N ou E
    │       │ └────── code TVA : A, P, B, D, N
    │       └──────── clé de contrôle (lettre)
    └──────────────── 7 chiffres

Forme canonique stockée : `1234567APM000` (13 caractères, sans séparateur).
Ce module ne valide que la STRUCTURE. La correction des confusions OCR
(O→0, I→1…) est faite à l'étape 4, avant d'appeler `normaliser_matricule`.
"""

from __future__ import annotations

import re
from typing import Annotated, Final

from pydantic import AfterValidator, BeforeValidator, WithJsonSchema

CODES_TVA: Final = frozenset("APBDN")
CODES_CATEGORIE: Final = frozenset("MPCNE")

# Forme canonique (utilisée aussi par la contrainte CHECK PostgreSQL).
MATRICULE_CANONIQUE_REGEX: Final = r"^[0-9]{7}[A-Z][ABDNP][CEMNP][0-9]{3}$"
MATRICULE_CANONIQUE_SQL: Final = "^[0-9]{7}[A-Z][ABDNP][CEMNP][0-9]{3}$"

# Forme imprimée : séparateurs usuels entre les blocs, espaces tolérés.
_SEP = r"[\s/.\-]*"
# Le zéro de tête est parfois omis à l'impression (« 012325J/A/M/000 ») : 6 chiffres
# acceptés, complétés à 7.
_MATRICULE_IMPRIME = re.compile(
    rf"^(?P<num>\d{{6,7}}){_SEP}(?P<cle>[A-Za-z]){_SEP}(?P<tva>[A-Za-z]){_SEP}"
    rf"(?P<cat>[A-Za-z]){_SEP}(?P<etab>\d{{3}})$"
)
# Certaines factures n'impriment que l'identifiant court « 1234567/A ».
_MATRICULE_COURT = re.compile(rf"^(?P<num>\d{{7}}){_SEP}(?P<cle>[A-Za-z])$")


class MatriculeInvalide(ValueError):
    pass


def normaliser_matricule(texte: str) -> str:
    """'1234567/A/P/M/000' | '1234567 APM 000' | '1234567APM000' -> '1234567APM000'.

    '012325J/A/M/000' (6 chiffres, zéro de tête omis) -> '0012325JAM000'."""
    m = _MATRICULE_IMPRIME.match(texte.strip())
    if not m:
        raise MatriculeInvalide(f"format de matricule fiscal non reconnu : {texte!r}")
    cle, tva, cat = m["cle"].upper(), m["tva"].upper(), m["cat"].upper()
    if tva not in CODES_TVA:
        raise MatriculeInvalide(f"code TVA inconnu {tva!r} (attendu : A, P, B, D ou N)")
    if cat not in CODES_CATEGORIE:
        raise MatriculeInvalide(f"code catégorie inconnu {cat!r} (attendu : M, P, C, N ou E)")
    return f"{m['num'].zfill(7)}{cle}{tva}{cat}{m['etab']}"


def identifiant_court(texte: str) -> str | None:
    """'1234567/A' -> '1234567A' (identifiant sans codes TVA/catégorie), sinon None."""
    m = _MATRICULE_COURT.match(texte.strip())
    return f"{m['num']}{m['cle'].upper()}" if m else None


def formater_matricule(canonique: str) -> str:
    """'1234567APM000' -> '1234567/A/P/M/000' (affichage)."""
    c = canonique
    return f"{c[:7]}/{c[7]}/{c[8]}/{c[9]}/{c[10:]}"


def _avant(v: object) -> object:
    if isinstance(v, str):
        try:
            return normaliser_matricule(v)
        except MatriculeInvalide as exc:
            raise ValueError(str(exc)) from exc
    return v


def _apres(v: str) -> str:
    if not re.match(MATRICULE_CANONIQUE_REGEX, v):
        raise ValueError(f"matricule fiscal invalide : {v!r}")
    return v


MatriculeFiscal = Annotated[
    str,
    BeforeValidator(_avant),
    AfterValidator(_apres),
    WithJsonSchema(
        {
            "type": "string",
            "description": "Matricule fiscal tunisien, ex. 1234567/A/P/M/000",
            "examples": ["1234567/A/P/M/000"],
        }
    ),
]
"""Matricule fiscal ; accepte les formes imprimées, stocke la forme canonique."""
