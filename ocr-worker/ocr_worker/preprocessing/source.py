"""Chargement d'une pièce (PDF, photo, scan) en pages exploitables.

- PDF avec couche texte fiable : on garde les MOTS et leurs coordonnées
  (lecture exacte, aucune OCR) + un rendu 300 DPI pour l'affichage.
- PDF scanné (image pleine page, même avec une couche texte de scanner) et
  images : rendu / décodage, puis OCR.

Protections : nombre de pages, nombre de pixels (bombe de décompression),
PDF chiffré, format inconnu. Les erreurs sont des `DocumentIllisible`, que la
tâche transforme en statut ERREUR avec un message pour l'utilisateur.
"""

from __future__ import annotations

import io
import logging
import unicodedata
from dataclasses import dataclass, field
from enum import StrEnum

import numpy as np
from ocr_contracts.enums import SourceTexte

from ocr_worker.config import Settings

log = logging.getLogger(__name__)

_POUCES_A4_HAUTEUR = 11.69


class DocumentIllisible(Exception):
    """Erreur définitive : inutile de réessayer la tâche."""


class Origine(StrEnum):
    PDF_NATIF = "PDF_NATIF"  # couche texte exploitable
    PDF_SCAN = "PDF_SCAN"  # scanner -> image pleine page
    PHOTO = "PHOTO"  # appareil photo / Capacitor (perspective, ombres)
    IMAGE_SCAN = "IMAGE_SCAN"  # TIFF/PNG issu d'un scanner


@dataclass(frozen=True, slots=True)
class MotNatif:
    """Mot de la couche texte PDF, coordonnées relatives à la page (0..1)."""

    texte: str
    x0: float
    y0: float
    x1: float
    y1: float
    bloc: int
    ligne: int


@dataclass(slots=True)
class PageSource:
    numero: int
    image: np.ndarray  # BGR uint8
    dpi: int
    origine: Origine
    mots_natifs: list[MotNatif] = field(default_factory=list)

    @property
    def source_texte(self) -> SourceTexte:
        return SourceTexte.PDF_NATIF if self.origine is Origine.PDF_NATIF else SourceTexte.OCR


# ---------------------------------------------------------------------------
# PDF
# ---------------------------------------------------------------------------


def _texte_exploitable(mots: list[MotNatif]) -> bool:
    """Rejette les couches texte vides ou « cassées » (polices sans table
    Unicode : caractères privés, U+FFFD, suites de symboles)."""
    if len(mots) < 5:
        return False
    texte = "".join(m.texte for m in mots)
    if not texte:
        return False
    mauvais = sum(1 for c in texte if c == "�" or unicodedata.category(c) in ("Co", "Cn", "Cc"))
    alnum = sum(1 for c in texte if c.isalnum())
    return mauvais / len(texte) < 0.05 and alnum / len(texte) > 0.5


def _couverture_image(page) -> float:  # type: ignore[no-untyped-def]
    aire_page = abs(page.rect)
    if aire_page <= 0:
        return 0.0
    couverture = 0.0
    for info in page.get_image_info():
        r = page.rect & info["bbox"]  # intersection avec la page
        couverture = max(couverture, abs(r) / aire_page)
    return couverture


def _charger_pdf(data: bytes, settings: Settings) -> list[PageSource]:
    import pymupdf

    try:
        doc = pymupdf.open(stream=data, filetype="pdf")
    except Exception as exc:  # pymupdf lève des types variés selon la corruption
        raise DocumentIllisible(f"PDF illisible : {exc}") from exc
    with doc:
        if doc.needs_pass:
            raise DocumentIllisible("PDF protégé par mot de passe")
        if doc.page_count == 0:
            raise DocumentIllisible("PDF sans page")
        if doc.page_count > settings.max_pages:
            raise DocumentIllisible(
                f"{doc.page_count} pages : maximum {settings.max_pages} par pièce"
            )
        pages: list[PageSource] = []
        for index, page in enumerate(doc):
            largeur, hauteur = page.rect.width, page.rect.height
            if largeur * hauteur * (settings.render_dpi / 72) ** 2 > settings.max_pixels_image:
                raise DocumentIllisible(f"page {index + 1} trop grande")
            mots = [
                MotNatif(
                    texte=w[4],
                    x0=max(0.0, w[0] / largeur),
                    y0=max(0.0, w[1] / hauteur),
                    x1=min(1.0, w[2] / largeur),
                    y1=min(1.0, w[3] / hauteur),
                    bloc=int(w[5]),
                    ligne=int(w[6]),
                )
                for w in page.get_text("words", sort=True)
                if w[4].strip() and w[2] > w[0] and w[3] > w[1]
            ]
            natif = _texte_exploitable(mots) and (
                _couverture_image(page) < settings.seuil_couverture_scan
            )
            pix = page.get_pixmap(dpi=settings.render_dpi, alpha=False, colorspace=pymupdf.csRGB)
            rgb = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, 3)
            pages.append(
                PageSource(
                    numero=index + 1,
                    image=np.ascontiguousarray(rgb[:, :, ::-1]),  # RGB -> BGR
                    dpi=settings.render_dpi,
                    origine=Origine.PDF_NATIF if natif else Origine.PDF_SCAN,
                    mots_natifs=mots if natif else [],
                )
            )
        return pages


# ---------------------------------------------------------------------------
# Images
# ---------------------------------------------------------------------------


def _charger_image(data: bytes, mime_type: str, settings: Settings) -> list[PageSource]:
    from PIL import Image, ImageOps, UnidentifiedImageError

    if mime_type == "image/heic":
        import pillow_heif

        pillow_heif.register_heif_opener()

    Image.MAX_IMAGE_PIXELS = settings.max_pixels_image
    try:
        img = Image.open(io.BytesIO(data))
        img.load()
    except (UnidentifiedImageError, Image.DecompressionBombError, OSError) as exc:
        raise DocumentIllisible(f"image illisible : {exc}") from exc

    nb_frames = getattr(img, "n_frames", 1)
    if nb_frames > settings.max_pages:
        raise DocumentIllisible(f"{nb_frames} pages : maximum {settings.max_pages} par pièce")

    # Une photo (JPEG/HEIC/WebP d'appareil) subit perspective + ombres ;
    # un TIFF/PNG est supposé venir d'un scanner.
    origine = (
        Origine.PHOTO
        if mime_type in ("image/jpeg", "image/heic", "image/webp")
        else (Origine.IMAGE_SCAN)
    )
    dpi_declare = img.info.get("dpi", (0, 0))[0] or 0

    pages: list[PageSource] = []
    for index in range(nb_frames):
        img.seek(index)
        # Orientation EXIF (photo prise en portrait sur mobile).
        cadre = ImageOps.exif_transpose(img.copy()).convert("RGB")
        cote = max(cadre.size)
        if cote > settings.max_cote_px:
            echelle = settings.max_cote_px / cote
            cadre = cadre.resize(
                (round(cadre.width * echelle), round(cadre.height * echelle)),
                Image.Resampling.LANCZOS,
            )
        bgr = np.asarray(cadre)[:, :, ::-1].copy()
        # DPI : déclaré par le scanner, sinon estimé en supposant un A4.
        dpi = (
            int(dpi_declare)
            if origine is Origine.IMAGE_SCAN and dpi_declare >= 100
            else round(max(bgr.shape[:2]) / _POUCES_A4_HAUTEUR)
        )
        pages.append(PageSource(numero=index + 1, image=bgr, dpi=max(dpi, 72), origine=origine))
    return pages


def charger_document(data: bytes, mime_type: str, settings: Settings) -> list[PageSource]:
    if not data:
        raise DocumentIllisible("fichier vide")
    if mime_type == "application/pdf":
        if not data.lstrip()[:5].startswith(b"%PDF"):
            raise DocumentIllisible("le fichier n'est pas un PDF")
        return _charger_pdf(data, settings)
    if mime_type.startswith("image/"):
        return _charger_image(data, mime_type, settings)
    raise DocumentIllisible(f"type de fichier non pris en charge : {mime_type}")
