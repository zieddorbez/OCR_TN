"""Montants en dinars tunisiens : `Decimal` à 3 décimales (millimes), jamais `float`.

Règles :
- Entrées acceptées : `Decimal`, `int`, `str` ("1234.567"). Un `float` est
  REFUSÉ : sa valeur binaire est déjà fausse (0.1 + 0.2 != 0.3).
- Plus de 3 décimales significatives => refus (pas d'arrondi silencieux d'une
  saisie). Les calculs internes arrondissent explicitement avec `arrondir_dt`.
- Plafond : NUMERIC(15,3) => |montant| < 10^12 DT.
- Sérialisation JSON en chaîne ("1234.567") : aucune perte côté JSONB,
  TypeScript (decimal.js) ou LLM.

Le format OCR ("1 234,567", "1.234,567 DT"…) est normalisé à l'étape 4,
AVANT d'arriver ici : ce type n'accepte que la forme canonique.
"""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Annotated, Any, Final

from pydantic import AfterValidator, BeforeValidator, PlainSerializer, WithJsonSchema

MILLIME: Final = Decimal("0.001")
ZERO_DT: Final = Decimal("0.000")
TOLERANCE_EQUILIBRE: Final = Decimal("0.005")
_MAX_ABS: Final = Decimal("1e12")
_CENTIEME: Final = Decimal("0.01")

MONTANT_REGEX: Final = r"^-?\d{1,12}(\.\d{1,3})?$"
TAUX_REGEX: Final = r"^\d{1,3}(\.\d{1,2})?$"


def arrondir_dt(valeur: Decimal) -> Decimal:
    """Arrondi comptable au millime (demi supérieur, usage en Tunisie)."""
    return valeur.quantize(MILLIME, rounding=ROUND_HALF_UP)


def _vers_decimal(valeur: Any) -> Decimal:
    if isinstance(valeur, bool):
        raise ValueError("booléen refusé")  # noqa: TRY004 (pydantic ne convertit que ValueError)
    if isinstance(valeur, float):
        raise ValueError(  # noqa: TRY004 (pydantic ne convertit que ValueError)
            "float refusé : fournir une chaîne ou un Decimal (précision millime)"
        )
    if isinstance(valeur, Decimal):
        d = valeur
    elif isinstance(valeur, int):
        d = Decimal(valeur)
    elif isinstance(valeur, str):
        texte = valeur.strip()
        if not texte:
            raise ValueError("montant vide")
        try:
            d = Decimal(texte)
        except InvalidOperation as exc:
            raise ValueError(f"montant illisible : {valeur!r}") from exc
    else:
        raise ValueError(f"type non supporté : {type(valeur).__name__}")  # noqa: TRY004
    if not d.is_finite():
        raise ValueError("montant non fini")
    return d


def _valider_montant(d: Decimal) -> Decimal:
    q = arrondir_dt(d)
    if q != d:
        raise ValueError(f"plus de 3 décimales : {d}")
    if abs(q) >= _MAX_ABS:
        raise ValueError("montant hors limites (NUMERIC(15,3))")
    return q


def _valider_positif(d: Decimal) -> Decimal:
    if d < 0:
        raise ValueError("montant négatif interdit (un avoir se signale par type_document=AVOIR)")
    return d


def _valider_taux(d: Decimal) -> Decimal:
    q = d.quantize(_CENTIEME, rounding=ROUND_HALF_UP)
    if q != d:
        raise ValueError(f"taux : 2 décimales maximum ({d})")
    if not (Decimal(0) <= q <= Decimal(100)):
        raise ValueError("taux hors de [0, 100]")
    return q


_serialiser = PlainSerializer(lambda d: format(d, "f"), return_type=str, when_used="json")

Montant = Annotated[
    Decimal,
    BeforeValidator(_vers_decimal),
    AfterValidator(_valider_montant),
    _serialiser,
    WithJsonSchema({"type": "string", "pattern": MONTANT_REGEX, "examples": ["1234.567"]}),
]
"""Montant signé en DT, 3 décimales."""

MontantPositif = Annotated[
    Montant,
    AfterValidator(_valider_positif),
    WithJsonSchema(
        {"type": "string", "pattern": MONTANT_REGEX.replace("^-?", "^"), "examples": ["1.000"]}
    ),
]
"""Montant >= 0 (cas général d'une facture)."""

Taux = Annotated[
    Decimal,
    BeforeValidator(_vers_decimal),
    AfterValidator(_valider_taux),
    _serialiser,
    WithJsonSchema({"type": "string", "pattern": TAUX_REGEX, "examples": ["19.00"]}),
]
"""Taux en pourcentage (19.00 = 19 %), 2 décimales."""


def somme(montants: list[Decimal | None]) -> Decimal:
    """Somme en ignorant les absents ; résultat au millime."""
    return arrondir_dt(sum((m for m in montants if m is not None), ZERO_DT))


def egal_au_millime(a: Decimal, b: Decimal, tolerance: Decimal = TOLERANCE_EQUILIBRE) -> bool:
    return abs(a - b) <= tolerance
