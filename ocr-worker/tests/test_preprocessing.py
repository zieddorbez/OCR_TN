import io

import cv2
import numpy as np
import pymupdf
import pytest
import synthetique as s
from PIL import Image

from ocr_worker.preprocessing.deskew import estimer_inclinaison
from ocr_worker.preprocessing.perspective import corriger_perspective, detecter_feuille
from ocr_worker.preprocessing.pipeline import pretraiter
from ocr_worker.preprocessing.source import (
    DocumentIllisible,
    Origine,
    PageSource,
    charger_document,
)
from ocr_worker.preprocessing.stamps import attenuer_tampons


def gris(img):
    return cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)


# --- Redressement ------------------------------------------------------------


@pytest.mark.parametrize("angle", [0.0, 0.4, -1.2, 3.0, -7.3, 12.0])
def test_deskew_precis_a_0_1_degre(rendu, angle):
    estime = estimer_inclinaison(gris(s.incliner(rendu, angle)))
    assert abs(estime + angle) <= 0.1


def test_deskew_page_blanche():
    assert estimer_inclinaison(np.full((1000, 800), 255, np.uint8)) == 0.0


# --- Cachets -----------------------------------------------------------------


@pytest.mark.parametrize(
    "couleur",
    [(200, 80, 20), (130, 40, 10), (40, 40, 210), (170, 40, 140)],
    ids=["bleu", "bleu-fonce", "rouge", "violet"],
)
def test_cachet_efface_texte_conserve(rendu, couleur):
    texte = gris(rendu) < 128
    img, cachet = s.cachet(rendu, couleur)
    sortie, rapport = attenuer_tampons(img, 300)
    assert rapport.applique
    assert sortie[cachet & ~texte].mean() > 235  # encre du cachet -> papier
    assert sortie[cachet & texte].mean() < 40  # chiffres noirs sous le cachet intacts


def test_texte_imprime_en_couleur_conserve(rendu):
    img = rendu.copy()
    cv2.putText(
        img, "SOCIETE EN BLEU IMPRIME", (150, 140), cv2.FONT_HERSHEY_SIMPLEX, 2.2, (170, 60, 10), 5
    )
    bleu = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)[..., 1] > 60
    img, _ = s.cachet(img, (200, 80, 20))
    sortie, _ = attenuer_tampons(img, 300)
    assert sortie[bleu].mean() < 100  # la ligne bleue reste sombre (lisible)


def test_sans_cachet_rien_a_faire(rendu):
    sortie, rapport = attenuer_tampons(rendu, 300)
    assert not rapport.applique
    assert np.array_equal(sortie, gris(rendu))


# --- Perspective / éclairage ---------------------------------------------------


def test_perspective_detectee_et_corrigee(rendu):
    photo, coins = s.photo_perspective(rendu)
    quad = detecter_feuille(photo)
    assert quad is not None
    assert np.abs(np.sort(quad, axis=0) - np.sort(coins, axis=0)).max() < 25
    corrigee, ok = corriger_perspective(photo)
    assert ok
    ratio = corrigee.shape[0] / corrigee.shape[1]
    assert abs(ratio - rendu.shape[0] / rendu.shape[1]) < 0.05


def test_image_deja_recadree_non_modifiee(rendu):
    image, ok = corriger_perspective(rendu)
    assert not ok and image is rendu


def test_photo_complete(rendu):
    img, _ = s.cachet(rendu, (200, 80, 20))
    photo, _ = s.photo_perspective(s.ombre(s.incliner(img, 2.0), 0.5))
    page = charger_document(
        s.jpeg(photo, 85), "image/jpeg", __import__("ocr_worker.config").config.Settings()
    )[0]
    resultat = pretraiter(page)
    assert {"perspective", "tampons:1", "eclairage"} <= {
        op.split(":")[0] if op.startswith("deskew") else op for op in resultat.operations
    }
    g = gris(resultat.image_ocr)
    h, w = g.shape
    fond = g[int(0.6 * h) : int(0.9 * h), int(0.2 * w) : int(0.8 * w)]
    assert fond.std() < 3 and fond.min() > 200  # ombre supprimée, pas de bruit amplifié
    assert resultat.image_affichage.shape == resultat.image_ocr.shape  # même géométrie


def test_scan_delave_rehausse(rendu):
    pale = (255 - (255 - rendu.astype(np.int16)) * 0.35).astype(np.uint8)
    r = pretraiter(PageSource(1, pale, 300, Origine.IMAGE_SCAN))
    assert "contraste+clahe" in r.operations
    assert np.percentile(gris(r.image_ocr), 1) < 60


def test_scan_propre_non_retouche(rendu):
    assert pretraiter(PageSource(1, rendu, 300, Origine.IMAGE_SCAN)).operations == []


# --- Chargement ---------------------------------------------------------------


def test_pdf_natif(settings):
    page = charger_document(s.facture_pdf(), "application/pdf", settings)[0]
    assert page.origine is Origine.PDF_NATIF
    assert any(m.texte == "TTC" for m in page.mots_natifs)
    assert page.image.shape[:2] == (3509, 2480)


def test_pdf_scanne(settings, rendu):
    page = charger_document(s.pdf_scanne(rendu), "application/pdf", settings)[0]
    assert page.origine is Origine.PDF_SCAN and page.mots_natifs == []


def test_pdf_chiffre_refuse(settings):
    doc = pymupdf.open(stream=s.facture_pdf(), filetype="pdf")
    data = doc.tobytes(encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw="secret", owner_pw="o")
    with pytest.raises(DocumentIllisible, match="mot de passe"):
        charger_document(data, "application/pdf", settings)


def test_trop_de_pages(settings):
    doc = pymupdf.open()
    for _ in range(settings.max_pages + 1):
        doc.new_page()
    with pytest.raises(DocumentIllisible, match="pages"):
        charger_document(doc.tobytes(), "application/pdf", settings)


@pytest.mark.parametrize(
    ("data", "mime"),
    [
        (b"", "application/pdf"),
        (b"pas un pdf", "application/pdf"),
        (b"\x89PNG corrompu", "image/png"),
        (b"x", "text/plain"),
    ],
)
def test_fichiers_illisibles(settings, data, mime):
    with pytest.raises(DocumentIllisible):
        charger_document(data, mime, settings)


def test_tiff_multipage(settings, rendu):
    rgb = Image.fromarray(rendu[:, :, ::-1])
    buf = io.BytesIO()
    rgb.save(buf, format="TIFF", save_all=True, append_images=[rgb.rotate(0)], dpi=(300, 300))
    pages = charger_document(buf.getvalue(), "image/tiff", settings)
    assert [p.numero for p in pages] == [1, 2]
    assert pages[0].origine is Origine.IMAGE_SCAN and pages[0].dpi == 300


def test_orientation_exif_appliquee(settings):
    img = Image.new("RGB", (400, 200), "white")
    exif = Image.Exif()
    exif[0x0112] = 6  # « tourner de 90° » : appareil tenu en portrait
    buf = io.BytesIO()
    img.save(buf, format="JPEG", exif=exif)
    page = charger_document(buf.getvalue(), "image/jpeg", settings)[0]
    assert page.image.shape[:2] == (400, 200)


def test_photo_redimensionnee(settings):
    img = Image.new("RGB", (6000, 4000), "white")
    buf = io.BytesIO()
    img.save(buf, format="JPEG")
    page = charger_document(buf.getvalue(), "image/jpeg", settings)[0]
    assert max(page.image.shape[:2]) == settings.max_cote_px
