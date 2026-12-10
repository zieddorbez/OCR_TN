"""Factures synthétiques pour les tests (aucune donnée réelle).

Une facture tunisienne type est générée en PDF natif (PyMuPDF), puis dégradée
de façon contrôlée : inclinaison, cachet humide, ombre, perspective, JPEG.
Les paramètres de dégradation étant connus, les tests mesurent précisément ce
que le pré-traitement récupère.
"""

from __future__ import annotations

import io

import cv2
import numpy as np
import pymupdf
from PIL import Image

LIGNES = [
    ((50, 60), 16, "SOCIETE EXEMPLE DE FOURNITURES SARL"),
    ((50, 82), 10, "Zone industrielle, 2013 Ben Arous - Tunisie"),
    ((50, 98), 10, "MF : 1234567/A/P/M/000    RNE : B0123456789"),
    ((360, 140), 14, "FACTURE N° FA-2026/0042"),
    ((360, 160), 10, "Date : 30/11/2026"),
    ((50, 140), 10, "Client : CABINET TEST"),
    ((50, 156), 10, "MF client : 7654321/B/A/M/000"),
    ((50, 220), 10, "Désignation                     Qté     P.U. HT      Total HT"),
    ((50, 240), 10, "Ramette papier A4 80g             50      9,000        450,000"),
    ((50, 256), 10, "Toner imprimante laser             3    150,000        450,000"),
    ((50, 272), 10, "Classeurs à levier (TVA 7%)      20      5,000        100,000"),
    ((330, 340), 11, "Total HT          1 000,000"),
    ((330, 358), 11, "FODEC 1%             10,000"),
    ((330, 376), 11, "TVA 19%             172,710"),
    ((330, 394), 11, "TVA 7%                7,070"),
    ((330, 412), 11, "Timbre fiscal         1,000"),
    ((330, 434), 13, "Total TTC         1 190,780"),
    ((50, 500), 9, "Arrêtée la présente facture à la somme de mille cent quatre-vingt-dix dinars"),
]


def facture_pdf() -> bytes:
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)  # A4 en points
    for (x, y), taille, texte in LIGNES:
        page.insert_text((x, y), texte, fontsize=taille, fontname="helv")
    page.draw_line((50, 228), (545, 228))
    page.draw_rect(pymupdf.Rect(320, 322, 545, 445))
    data = doc.tobytes()
    doc.close()
    return data


def pdf_scanne(image_bgr: np.ndarray) -> bytes:
    """PDF ne contenant qu'une image pleine page (comme un scanner)."""
    ok, png = cv2.imencode(".png", image_bgr)
    assert ok
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    page.insert_image(page.rect, stream=png.tobytes())
    data = doc.tobytes()
    doc.close()
    return data


def rendu(dpi: int = 300) -> np.ndarray:
    doc = pymupdf.open(stream=facture_pdf(), filetype="pdf")
    pix = doc[0].get_pixmap(dpi=dpi, alpha=False)
    img = np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.width, 3)[:, :, ::-1]
    return np.ascontiguousarray(img)


def incliner(img: np.ndarray, angle: float) -> np.ndarray:
    from ocr_worker.preprocessing.geometrie import pivoter

    return pivoter(img, angle)


def zone_montants(img: np.ndarray) -> tuple[int, int, int, int]:
    """Rectangle (x0, y0, x1, y1) en pixels du bloc des totaux."""
    h, w = img.shape[:2]
    sx, sy = w / 595, h / 842
    return int(320 * sx), int(322 * sy), int(545 * sx), int(445 * sy)


def cachet(
    img: np.ndarray, couleur_bgr=(200, 80, 20), centre=None, rayon=None
) -> tuple[np.ndarray, np.ndarray]:
    """Ajoute un cachet rond (anneau + texte) par-dessus les montants.
    Renvoie (image, masque du cachet). Mélange « multiply » comme l'encre."""
    w = img.shape[1]
    x0, y0, x1, y1 = zone_montants(img)
    centre = centre or ((x0 + x1) // 2 + 60, (y0 + y1) // 2)
    rayon = rayon or int(0.07 * w)
    calque = np.full_like(img, 255)
    cv2.circle(calque, centre, rayon, couleur_bgr, thickness=max(4, rayon // 12))
    cv2.circle(calque, centre, int(rayon * 0.72), couleur_bgr, thickness=max(2, rayon // 25))
    cv2.putText(
        calque,
        "PAYE",
        (centre[0] - rayon // 2, centre[1] + rayon // 8),
        cv2.FONT_HERSHEY_SIMPLEX,
        rayon / 90,
        couleur_bgr,
        max(3, rayon // 20),
    )
    masque = (calque != 255).any(axis=2)
    melange = (img.astype(np.float32) * calque.astype(np.float32) / 255).astype(np.uint8)
    return melange, masque


def ombre(img: np.ndarray, force: float = 0.55) -> np.ndarray:
    """Dégradé d'éclairage diagonal (photo sous une lampe)."""
    h, w = img.shape[:2]
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    gradient = 1 - force * ((xx / w + yy / h) / 2)
    return (img.astype(np.float32) * gradient[..., None]).clip(0, 255).astype(np.uint8)


def photo_perspective(img: np.ndarray, fond=(60, 70, 80)) -> tuple[np.ndarray, np.ndarray]:
    """Pose la feuille en perspective sur un fond sombre. Renvoie (photo, coins)."""
    h, w = img.shape[:2]
    W, H = int(w * 1.35), int(h * 1.25)
    coins = np.array(
        [[0.14 * W, 0.08 * H], [0.86 * W, 0.12 * H], [0.90 * W, 0.93 * H], [0.10 * W, 0.90 * H]],
        dtype=np.float32,
    )
    src = np.array([[0, 0], [w - 1, 0], [w - 1, h - 1], [0, h - 1]], dtype=np.float32)
    mat = cv2.getPerspectiveTransform(src, coins)
    photo = cv2.warpPerspective(img, mat, (W, H), borderValue=fond)
    return photo, coins


def jpeg(img: np.ndarray, qualite: int = 80) -> bytes:
    rgb = Image.fromarray(img[:, :, ::-1])
    buf = io.BytesIO()
    rgb.save(buf, format="JPEG", quality=qualite)
    return buf.getvalue()
