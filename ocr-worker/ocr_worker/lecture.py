"""Orchestration étapes 1 + 2 : fichier -> pages pré-traitées -> texte + boîtes.

    lecture = lire_document(octets, "application/pdf", settings)
    lecture.resultat       # ResultatOCRBrut (colonne JSONB raw_ocr)
    lecture.pages[0].jpeg  # image affichée dans l'écran de validation

Pur calcul : aucun accès à la base ni au stockage (la tâche Celery de
l'étape 4 s'en charge), donc testable et réutilisable.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass

import cv2
import numpy as np
from ocr_contracts.enums import Ecriture, SourceTexte
from ocr_contracts.schemas import BlocOCR, InfoMoteur, PageOCR, ResultatOCRBrut
from ocr_contracts.tasks import PIPELINE_VERSION

from ocr_worker.config import Settings
from ocr_worker.ocr.geometrie import bbox_relative
from ocr_worker.ocr.layout import ordonner_en_lignes
from ocr_worker.ocr.texte import ecriture
from ocr_worker.preprocessing.pipeline import PagePretraitee, pretraiter
from ocr_worker.preprocessing.source import MotNatif, charger_document

log = logging.getLogger(__name__)

COTE_AFFICHAGE = 2400  # px : net à l'écran, ~400-700 Ko en JPEG
QUALITE_JPEG = 85


@dataclass(slots=True)
class PageLue:
    numero: int
    largeur_px: int
    hauteur_px: int
    dpi: int
    angle_redressement: float
    source_texte: SourceTexte
    jpeg: bytes


@dataclass(slots=True)
class LectureDocument:
    resultat: ResultatOCRBrut
    pages: list[PageLue]


def blocs_depuis_pdf(mots: list[MotNatif], page: int, hauteur_sur_largeur: float) -> list[BlocOCR]:
    """Regroupe les mots de la couche PDF en segments, comme l'OCR découpe
    ses lignes : mêmes (bloc, ligne) et espace < 1,2 × hauteur du texte.

    Les coordonnées étant relatives (x à la largeur, y à la hauteur), une
    hauteur relative se convertit en unités de largeur par `hauteur_sur_largeur`.
    """
    segments: list[list[MotNatif]] = []
    for mot in mots:
        precedent = segments[-1][-1] if segments else None
        if (
            precedent is not None
            and (precedent.bloc, precedent.ligne) == (mot.bloc, mot.ligne)
            and 0 <= mot.x0 - precedent.x1 < 1.2 * (mot.y1 - mot.y0) * hauteur_sur_largeur
        ):
            segments[-1].append(mot)
        else:
            segments.append([mot])

    blocs = []
    for seg in segments:
        texte = " ".join(m.texte for m in seg)
        blocs.append(
            BlocOCR(
                texte=texte,
                confiance=1.0,
                bbox=bbox_relative(
                    page,
                    min(m.x0 for m in seg),
                    min(m.y0 for m in seg),
                    max(m.x1 for m in seg),
                    max(m.y1 for m in seg),
                    1,
                    1,
                ),
                ecriture=ecriture(texte),
            )
        )
    return ordonner_en_lignes(blocs)


def _jpeg_affichage(image: np.ndarray) -> bytes:
    h, w = image.shape[:2]
    echelle = min(1.0, COTE_AFFICHAGE / max(h, w))
    if echelle < 1.0:
        image = cv2.resize(
            image, (round(w * echelle), round(h * echelle)), interpolation=cv2.INTER_AREA
        )
    ok, data = cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, QUALITE_JPEG])
    if not ok:
        raise RuntimeError("encodage JPEG impossible")
    return data.tobytes()


def lire_document(
    data: bytes,
    mime_type: str,
    settings: Settings,
    moteur=None,  # type: ignore[no-untyped-def]
) -> LectureDocument:
    debut = time.perf_counter()
    sources = charger_document(data, mime_type, settings)

    pages_ocr: list[PageOCR] = []
    pages_lues: list[PageLue] = []
    operations: list[str] = []
    for source in sources:
        page: PagePretraitee = pretraiter(source)
        if page.mots_natifs:
            blocs = blocs_depuis_pdf(page.mots_natifs, page.numero, page.hauteur / page.largeur)
        else:
            if moteur is None:
                from ocr_worker.ocr.engine import obtenir_moteur

                moteur = obtenir_moteur(settings)
            moteur.orienter(page)
            blocs = moteur.lire(page)
        operations.extend(f"p{page.numero}:{op}" for op in page.operations)

        pages_ocr.append(
            PageOCR(
                numero=page.numero,
                largeur_px=page.largeur,
                hauteur_px=page.hauteur,
                dpi=page.dpi,
                angle_redressement=page.angle_redressement,
                source=source.source_texte,
                blocs=blocs,
            )
        )
        pages_lues.append(
            PageLue(
                numero=page.numero,
                largeur_px=page.largeur,
                hauteur_px=page.hauteur,
                dpi=page.dpi,
                angle_redressement=page.angle_redressement,
                source_texte=source.source_texte,
                jpeg=_jpeg_affichage(page.image_affichage),
            )
        )

    info = moteur.info() if moteur is not None else {}
    resultat = ResultatOCRBrut(
        pipeline_version=PIPELINE_VERSION,
        pages=pages_ocr,
        duree_ms=int((time.perf_counter() - debut) * 1000),
        moteur=InfoMoteur(
            paddleocr=info.get("paddleocr"),
            modeles=info.get("modeles", {}),
            pretraitements=operations,
        ),
    )
    nb_arabe = sum(1 for p in pages_ocr for b in p.blocs if b.ecriture is Ecriture.ARABE)
    log.info(
        "document lu",
        extra={
            "pages": len(pages_ocr),
            "blocs": sum(len(p.blocs) for p in pages_ocr),
            "blocs_arabes": nb_arabe,
            "duree_ms": resultat.duree_ms,
        },
    )
    return LectureDocument(resultat=resultat, pages=pages_lues)
