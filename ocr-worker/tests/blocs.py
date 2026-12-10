"""Construction de résultats OCR à la main (texte + position), pour tester
l'extraction sans moteur OCR."""

from __future__ import annotations

from ocr_contracts.enums import SourceTexte
from ocr_contracts.schemas import BBox, BlocOCR, InfoMoteur, PageOCR, ResultatOCRBrut

from ocr_worker.ocr.texte import ecriture

HAUTEUR_LIGNE = 0.018


def page(lignes: list[tuple[float, list[tuple[str, float, float]]]], conf: float = 0.97,
         numero: int = 1, source: SourceTexte = SourceTexte.OCR) -> PageOCR:
    """lignes = [(y0, [(texte, x0, x1), …]), …] ; confiance commune ou par
    bloc via le suffixe « @0.62 » dans le texte."""
    blocs = []
    for i, (y0, segments) in enumerate(lignes):
        for texte, x0, x1 in segments:
            c = conf
            if "@" in texte:
                texte, c_txt = texte.rsplit("@", 1)
                c = float(c_txt)
            blocs.append(
                BlocOCR(
                    texte=texte, confiance=c, ecriture=ecriture(texte), ligne=i,
                    bbox=BBox(page=numero, x0=x0, y0=y0, x1=x1, y1=y0 + HAUTEUR_LIGNE),
                )
            )
    return PageOCR(numero=numero, largeur_px=2480, hauteur_px=3508, dpi=300,
                   angle_redressement=0.0, source=source, blocs=blocs)


def resultat(*pages: PageOCR) -> ResultatOCRBrut:
    return ResultatOCRBrut(pipeline_version=1, pages=list(pages), duree_ms=1, moteur=InfoMoteur())


ENTETE = [
    (0.05, [("STE BATIMENT DU SAHEL SARL", 0.08, 0.5)]),
    (0.08, [("M.F : 1234567/A/P/M/000", 0.08, 0.4)]),
    (0.14, [("Client : CABINET TEST", 0.08, 0.3), ("Facture N° 2026-117", 0.6, 0.85)]),
    (0.16, [("MF : 7654321/B/A/M/000", 0.08, 0.35), ("Date : 02/12/2026", 0.6, 0.8)]),
]
