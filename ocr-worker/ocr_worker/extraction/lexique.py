"""Libellés français et arabes des champs d'une facture tunisienne.

Les motifs s'appliquent au texte NORMALISÉ (`normaliser_texte`) : minuscules,
sans accents, ponctuation remplacée par des espaces. « Total H.T. » devient
« total h t », « الأداءات » devient « الاداءات ».

L'ordre compte : un libellé plus précis passe avant un libellé plus général
(« total ttc » avant « total »), et `exclusions` empêche « TVA » de capter la
ligne « Total TTC (TVA incluse) ».
"""

from __future__ import annotations

import re
from typing import Final


class Libelle:
    __slots__ = ("_exclu", "_re", "cle")

    def __init__(self, cle: str, motifs: tuple[str, ...], exclusions: tuple[str, ...] = ()) -> None:
        self.cle = cle
        self._re = re.compile("|".join(f"(?:{m})" for m in motifs))
        self._exclu = re.compile("|".join(f"(?:{m})" for m in exclusions)) if exclusions else None

    def chercher(self, norm: str) -> re.Match[str] | None:
        if self._exclu is not None and self._exclu.search(norm):
            return None
        return self._re.search(norm)


_B = r"(?<![a-z0-9])"  # début de mot (\b ne convient pas à l'arabe normalisé)
_E = r"(?![a-z0-9])"

LIBELLES: Final[tuple[Libelle, ...]] = (
    Libelle(
        "total_ttc",
        (
            _B + r"(total|montant|net)?\s*t\s?t\s?c" + _E,
            r"toutes\s+taxes\s+comprises",
            r"المجموع\s+باعتبار\s+(كل\s+)?الاداءات",
            r"المبلغ\s+الجملي",
        ),
    ),
    Libelle(
        "total_ht",
        (
            _B + r"(total|montant|net|base)\s*(brut\s*)?h\s?t(va)?" + _E,
            _B + r"hors\s+tax",
            r"(دون|بدون)\s+(اعتبار|احتساب)\s+الاداء",
            r"خارج\s+الاداء",
        ),
        exclusions=(_B + r"ttc" + _E, _B + r"(remise|rabais)" + _E),
    ),
    Libelle("fodec", (_B + r"f\s?o\s?d\s?e\s?c" + _E, r"صندوق\s+تنمية\s+القدره\s+التنافسيه")),
    Libelle(
        "timbre_fiscal",
        (_B + r"(droit\s+de\s+)?timbre", r"الطابع\s+الجبائي", r"معلوم\s+الطابع"),
    ),
    Libelle(
        "droit_consommation",
        (_B + r"droits?\s+(de\s+)?consommation", _B + r"d\s?c" + _E),
    ),
    Libelle(
        "retenue_source",
        (_B + r"retenue\s+(a\s+la\s+)?source", _B + r"r\s?a\s?s" + _E, r"الخصم\s+من\s+المورد"),
    ),
    Libelle(
        "net_a_payer",
        (_B + r"net\s+a\s+(payer|regler)", _B + r"montant\s+a\s+payer", r"الصافي\s+للدفع"),
    ),
    # « Base TVA » / « Assiette TVA » : montant de l'assiette, PAS le total TVA
    # (tableau de totaux en colonnes : TOTAL HT | FODEC | BASE TVA | TOTAL TVA 19%).
    Libelle(
        "base_tva",
        (_B + r"(base|assiette)\s+(de\s+(la\s+)?)?(t\s?v\s?a|imposable)" + _E, r"قاعده\s+الاداء"),
    ),
    Libelle(
        "total_tva",
        (
            _B + r"(total|montant|mt)\s*(de\s+la\s+)?t\s?v\s?a" + _E,
            _B + r"t\s?v\s?a" + _E,
            r"الاداء\s+علي\s+القيمه\s+المضافه",
        ),
        exclusions=(
            _B + r"t\s?t\s?c" + _E,
            _B + r"hors\s+tax",
            _B + r"(code|n|num|numero|matricule|id)\s+t\s?v\s?a" + _E,
            _B + r"assujetti",
            _B + r"(base|assiette)\s+(de\s+(la\s+)?)?t\s?v\s?a" + _E,
            r"قاعده\s+الاداء",
        ),
    ),
    Libelle(
        "matricule",
        (
            _B + r"m\s?f" + _E,
            _B + r"mat(ricule)?\s*(fiscal|fisc|f)" + _E,
            _B + r"matricule" + _E,
            _B + r"(identifiant|id|code)\s+(fiscal|tva)",
            _B + r"code\s+tva",
            r"المعرف\s+الجبائي",
            r"المعرف",
        ),
    ),
    Libelle(
        "client",
        (
            _B + r"(client|doit|destinataire|facture\s+a|adresse\s+de\s+facturation)" + _E,
            r"الحريف",
        ),
    ),
    Libelle(
        "numero_facture",
        (
            _B + r"(facture|avoir|invoice)\s*(n|no|num|numero|nr)" + _E,
            _B + r"(n|no|num|numero)\s*(de\s+)?(la\s+)?(facture|piece|avoir)" + _E,
            r"(رقم|عدد)\s+(ال)?فاتوره",
            r"فاتوره\s+(رقم|عدد)",
        ),
    ),
    Libelle(
        "date_echeance",
        (_B + r"(date\s+(d\s+)?)?(echeance|limite\s+de\s+paiement)", r"تاريخ\s+الاستحقاق"),
    ),
    Libelle(
        "date_facture",
        (
            _B + r"date(\s+(de\s+)?(la\s+)?(facture|facturation|emission))?" + _E,
            # « Tunis, le 30/11/2026 » / « Ariana , Le » (date dans le bloc ou à sa droite)
            _B + r"[a-z]{3,}\s+le(?=\s*$|\s+\d)",
            r"التاريخ",
            r"تاريخ",
        ),
        exclusions=(
            _B + r"echeance", r"الاستحقاق", _B + r"livraison",
            _B + r"(livre|livree|livres|livrees|commande|commandee|imprime|edite|expedie)\s+le" + _E,
        ),
    ),
    Libelle(
        "rne",
        (
            _B + r"r\s?n\s?e" + _E,
            _B + r"registre\s+(national\s+des\s+entreprises|(de|du)\s+commerce)",
            _B + r"r\s?c" + _E,
            _B + r"identifiant\s+unique",
            r"السجل\s+(الوطني|التجاري)",
        ),
    ),
    Libelle("avoir", (_B + r"(facture\s+d\s+)?avoir" + _E, _B + r"note\s+de\s+credit", r"فاتوره\s+تعديليه")),
)

PAR_CLE: Final = {lib.cle: lib for lib in LIBELLES}

# Libellés dont la valeur est un montant (servent à la fois à la recherche
# spatiale et à arrêter la recherche « à droite » sur le libellé suivant).
LIBELLES_MONTANT: Final = (
    "total_ht", "fodec", "base_tva", "total_tva", "droit_consommation", "timbre_fiscal",
    "total_ttc", "retenue_source", "net_a_payer",
)


def libelles_presents(norm: str) -> list[tuple[str, re.Match[str]]]:
    """Libellés trouvés dans un texte normalisé, ordre de `LIBELLES`."""
    trouves = []
    for lib in LIBELLES:
        if m := lib.chercher(norm):
            trouves.append((lib.cle, m))
    return trouves
