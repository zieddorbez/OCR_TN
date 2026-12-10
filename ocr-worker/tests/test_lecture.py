import cv2
import numpy as np
import synthetique as s
from ocr_contracts.enums import SourceTexte
from ocr_contracts.schemas import ResultatOCRBrut

from ocr_worker.lecture import lire_document
from ocr_worker.ocr.engine import LigneBrute, MoteurOCR


def test_pdf_natif_sans_ocr(settings):
    lecture = lire_document(s.facture_pdf(), "application/pdf", settings)
    page = lecture.resultat.pages[0]
    assert page.source is SourceTexte.PDF_NATIF
    textes = [b.texte for b in page.blocs]
    assert "Total TTC" in textes and "1 190,780" in textes
    ttc = next(b for b in page.blocs if b.texte == "Total TTC")
    montant = next(b for b in page.blocs if b.texte == "1 190,780")
    assert ttc.ligne == montant.ligne and montant.bbox.x0 > ttc.bbox.x1
    assert all(b.confiance == 1.0 for b in page.blocs)
    # Sérialisable tel quel dans la colonne JSONB raw_ocr.
    ResultatOCRBrut.model_validate_json(lecture.resultat.model_dump_json())
    jpeg = cv2.imdecode(np.frombuffer(lecture.pages[0].jpeg, np.uint8), cv2.IMREAD_COLOR)
    assert max(jpeg.shape[:2]) == 2400


def test_photo_passe_par_le_moteur(settings, rendu):
    class Faux:
        def orientation(self, image):
            return 0, 0.99

        def lire_latin(self, image):
            h, w = image.shape[:2]
            return [
                LigneBrute(
                    np.array(
                        [
                            [w * 0.5, h * 0.5],
                            [w * 0.7, h * 0.5],
                            [w * 0.7, h * 0.52],
                            [w * 0.5, h * 0.52],
                        ]
                    ),
                    "1 190,780",
                    0.95,
                )
            ]

        def reconnaitre_arabe(self, d):
            return []

        def info(self):
            return {"paddleocr": "faux", "modeles": {"fr": "x"}}

    photo, _ = s.photo_perspective(rendu)
    lecture = lire_document(
        s.jpeg(photo), "image/jpeg", settings, moteur=MoteurOCR(Faux(), settings)
    )
    page = lecture.resultat.pages[0]
    assert page.source is SourceTexte.OCR and page.blocs[0].texte == "1 190,780"
    assert any("perspective" in op for op in lecture.resultat.moteur.pretraitements)
    assert lecture.resultat.moteur.paddleocr == "faux"
