"""OCR réel avec les modèles PaddleOCR (ignoré si les modèles sont absents).

Lancé par l'étape `test` du Dockerfile (modèles intégrés) :
    docker build -f docker/ocr-worker.Dockerfile --target test -t ocr-worker:test .
    docker run --rm ocr-worker:test
"""

import os
from pathlib import Path

import pytest
import synthetique as s

from ocr_worker.config import Settings

MODELES = Path(os.environ.get("PADDLE_PDX_CACHE_HOME", Settings().models_dir)) / "official_models"
pytestmark = pytest.mark.skipif(
    not (MODELES / "PP-OCRv6_medium_rec").exists(), reason="modèles PaddleOCR absents"
)


def test_lecture_reelle_photo_avec_cachet(rendu):
    from ocr_worker.lecture import lire_document

    img, _ = s.cachet(rendu, (200, 80, 20))
    photo, _ = s.photo_perspective(s.ombre(s.incliner(img, 2.0), 0.4))
    lecture = lire_document(s.jpeg(photo, 85), "image/jpeg", Settings())
    textes = " | ".join(b.texte for b in lecture.resultat.pages[0].blocs)
    for attendu in ("1 190,780", "172,710", "10,000", "1234567/A/P/M/000"):
        assert attendu.replace(" ", "") in textes.replace(" ", ""), textes
