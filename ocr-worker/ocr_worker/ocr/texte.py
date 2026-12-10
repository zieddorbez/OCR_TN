"""Outils texte : écriture (latin / arabe) et chiffres."""

from __future__ import annotations

import re

from ocr_contracts.enums import Ecriture

_ARABE = re.compile(r"[؀-ۿݐ-ݿࢠ-ࣿﭐ-﷿ﹰ-﻿]")
_LETTRE = re.compile(r"[^\W\d_]", re.UNICODE)

# Chiffres arabo-indiens (٠١٢…) et persans (۰۱۲…) -> ASCII.
_CHIFFRES = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")


def proportion_arabe(texte: str) -> float:
    lettres = _LETTRE.findall(texte)
    if not lettres:
        return 0.0
    return sum(1 for c in lettres if _ARABE.match(c)) / len(lettres)


def ecriture(texte: str) -> Ecriture:
    return Ecriture.ARABE if proportion_arabe(texte) >= 0.5 else Ecriture.LATIN


def chiffres_ascii(texte: str) -> str:
    return texte.translate(_CHIFFRES)
