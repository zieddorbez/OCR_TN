"""Télécharge les modèles PaddleOCR dans PADDLE_PDX_CACHE_HOME (exécuté au build).

Les modèles sont intégrés à l'image : démarrage rapide (autoscaling), aucune
dépendance réseau vers Hugging Face / Baidu en production, version figée.

On instancie EXACTEMENT les backends du moteur (ocr_worker.ocr.engine) :
impossible d'oublier un modèle ou d'en télécharger un inutile.
"""

from __future__ import annotations

import os
import sys


def main() -> int:
    from ocr_worker.config import Settings
    from ocr_worker.ocr.engine import PaddleBackends

    backends = PaddleBackends(Settings())
    print(
        f"[modèles] OK : {backends.info()} dans {os.environ['PADDLE_PDX_CACHE_HOME']}", flush=True
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
