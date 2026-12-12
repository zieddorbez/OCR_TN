"""Logique du moteur bilingue, testée avec un faux backend (sans modèles)."""

import numpy as np
import pytest
from ocr_contracts.enums import Ecriture

from ocr_worker.ocr.engine import LigneBrute, MoteurOCR
from ocr_worker.ocr.geometrie import decouper_ligne, polygone_vers_bbox
from ocr_worker.ocr.layout import ordonner_en_lignes
from ocr_worker.ocr.texte import chiffres_ascii, ecriture, proportion_arabe
from ocr_worker.preprocessing.pipeline import PagePretraitee
from ocr_worker.preprocessing.source import Origine


def poly(x0, y0, x1, y1):
    return np.array([[x0, y0], [x1, y0], [x1, y1], [x0, y1]], dtype=np.float32)


class FauxBackend:
    def __init__(self, lignes, arabe=None, orientation=(0, 0.99)):
        self.lignes, self.arabe, self._orientation = lignes, arabe or {}, orientation
        self.decoupes = []

    def orientation(self, image):
        return self._orientation

    def lire_latin(self, image):
        return self.lignes

    def reconnaitre_arabe(self, decoupes):
        self.decoupes.extend(decoupes)
        return [self.arabe.get(i, ("", 0.0)) for i in range(len(decoupes))]

    def info(self):
        return {"paddleocr": "faux"}


def page(h=1000, w=800, origine=Origine.PHOTO):
    img = np.full((h, w, 3), 255, np.uint8)
    return PagePretraitee(
        numero=1, origine=origine, dpi=300, image_affichage=img.copy(), image_ocr=img
    )


@pytest.fixture
def moteur_factory(settings):
    return lambda backend: MoteurOCR(backend, settings)


def test_lignes_latines_conservees(moteur_factory):
    b = FauxBackend(
        [
            LigneBrute(poly(400, 500, 600, 530), "1 190,780", 0.97),
            LigneBrute(poly(100, 505, 300, 528), "Total TTC", 0.99),
        ]
    )
    blocs = moteur_factory(b).lire(page())
    assert [x.texte for x in blocs] == ["Total TTC", "1 190,780"]  # ordre de lecture
    assert blocs[0].ligne == blocs[1].ligne == 0
    assert blocs[1].bbox.x0 == pytest.approx(0.5) and blocs[1].bbox.y1 == pytest.approx(0.53)
    assert b.decoupes == []  # aucun essai arabe pour des lignes sûres


def test_repli_arabe_si_meilleur(moteur_factory):
    b = FauxBackend(
        [LigneBrute(poly(100, 100, 500, 140), "Jl*;C ]sp", 0.41)],
        arabe={0: ("شركة المثال للتوريدات", 0.93)},
    )
    bloc = moteur_factory(b).lire(page())[0]
    assert bloc.ecriture is Ecriture.ARABE and bloc.texte == "شركة المثال للتوريدات"
    assert bloc.confiance == pytest.approx(0.93)
    assert b.decoupes[0].shape[:2] == (40, 400)


def test_repli_arabe_refuse_si_pas_mieux_ou_pas_arabe(moteur_factory):
    b = FauxBackend(
        [
            LigneBrute(poly(0, 0, 100, 20), "1 OOO,OOO", 0.70),
            LigneBrute(poly(0, 40, 100, 60), "Tota1", 0.60),
        ],
        arabe={0: ("١٠٠٠", 0.72), 1: ("abc", 0.95)},
    )
    blocs = moteur_factory(b).lire(page())
    assert [x.texte for x in blocs] == ["1 OOO,OOO", "Tota1"]
    assert all(x.ecriture is Ecriture.LATIN for x in blocs)


def test_ligne_retournee_relue_a_l_endroit(moteur_factory):
    img_page = page()
    img_page.image_ocr[100:140, 100:300] = 0
    img_page.image_ocr[100:140, 300:500] = 128
    b = FauxBackend([LigneBrute(poly(100, 100, 500, 140), "??", 0.2, retournee=True)])
    moteur_factory(b).lire(img_page)
    crop = b.decoupes[0]
    assert crop[:, :10].mean() > crop[:, -10:].mean()  # gauche/droite inversés


def test_orientation_appliquee_si_sure(moteur_factory):
    p = page(1000, 800)
    assert moteur_factory(FauxBackend([], orientation=(90, 0.97))).orienter(p) == 90
    assert p.image_ocr.shape[:2] == (800, 1000) and p.image_affichage.shape[:2] == (800, 1000)
    p2 = page(1000, 800)
    assert moteur_factory(FauxBackend([], orientation=(180, 0.6))).orienter(p2) == 0
    p3 = page(origine=Origine.PDF_NATIF)
    assert moteur_factory(FauxBackend([], orientation=(90, 0.99))).orienter(p3) == 0


def test_textes_vides_ignores(moteur_factory):
    assert (
        moteur_factory(FauxBackend([LigneBrute(poly(0, 0, 10, 10), "  ", 0.99)])).lire(page()) == []
    )


def test_bbox_bornee_et_non_vide():
    bbox, rel = polygone_vers_bbox(1, [[-5, 10], [810, 10], [810, 10], [-5, 10]], 800, 1000)
    assert 0 <= bbox.x0 < bbox.x1 <= 1 and bbox.y1 > bbox.y0
    assert len(rel) == 4


def test_decoupe_verticale_remise_a_plat():
    img = np.zeros((500, 500, 3), np.uint8)
    assert decouper_ligne(img, poly(10, 10, 40, 300)).shape[:2] == (30, 290)


def test_regroupement_en_lignes():
    from ocr_contracts.schemas import BBox, BlocOCR

    def bloc(t, x0, y0, x1, y1):
        return BlocOCR(texte=t, confiance=1, bbox=BBox(page=1, x0=x0, y0=y0, x1=x1, y1=y1))

    blocs = ordonner_en_lignes(
        [
            bloc("b", 0.6, 0.101, 0.7, 0.121),
            bloc("a", 0.1, 0.1, 0.2, 0.12),
            bloc("c", 0.1, 0.2, 0.2, 0.22),
        ]
    )
    assert [(b.texte, b.ligne) for b in blocs] == [("a", 0), ("b", 0), ("c", 1)]


def test_outils_texte():
    assert ecriture("الشركة التونسية") is Ecriture.ARABE
    assert ecriture("Total TTC 1 190,780") is Ecriture.LATIN
    assert proportion_arabe("123") == 0.0
    assert chiffres_ascii("١٢٣٫٤ ۵۶") == "123٫4 56"


def test_onednn_desactive_par_defaut_et_transmis(monkeypatch):
    """oneDNN plante avec paddlepaddle 3.3 sur certains CPU : désactivé sauf OCR_MKLDNN=true,
    et transmis aux trois modèles PaddleOCR."""
    import sys
    import types

    from ocr_worker.config import Settings
    from ocr_worker.ocr.engine import PaddleBackends

    vus: list[tuple[str, object]] = []

    def faux(nom):
        return lambda **kw: vus.append((nom, kw.get("enable_mkldnn")))

    module = types.SimpleNamespace(
        PaddleOCR=faux("PaddleOCR"), TextRecognition=faux("TextRecognition"),
        DocImgOrientationClassification=faux("DocImgOrientationClassification"),
    )
    monkeypatch.setitem(sys.modules, "paddleocr", module)
    monkeypatch.delenv("OCR_MKLDNN", raising=False)
    PaddleBackends(Settings())
    assert [m for _, m in vus] == [False, False, False]
    vus.clear()
    monkeypatch.setenv("OCR_MKLDNN", "true")
    PaddleBackends(Settings())
    assert sorted(n for n, _ in vus) == ["DocImgOrientationClassification", "PaddleOCR", "TextRecognition"]
    assert [m for _, m in vus] == [True, True, True]
