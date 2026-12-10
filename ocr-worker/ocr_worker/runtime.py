"""Initialisation par process worker.

PaddlePaddle n'est pas sûr après un `fork()` : les moteurs OCR sont donc chargés
dans chaque process enfant (signal `worker_process_init`), jamais dans le
process maître. Les modules qui ont besoin d'un pré-chargement s'enregistrent
via `@register_warmup` (le moteur PaddleOCR le fera à l'étape 3).
"""

from __future__ import annotations

import logging
import os
import time
from collections.abc import Callable

from ocr_worker.config import Settings

log = logging.getLogger(__name__)

_warmup_hooks: list[Callable[[Settings], None]] = []

_THREAD_ENV_VARS = (
    "OMP_NUM_THREADS",
    "MKL_NUM_THREADS",
    "OPENBLAS_NUM_THREADS",
    "NUMEXPR_NUM_THREADS",
)


def register_warmup(fn: Callable[[Settings], None]) -> Callable[[Settings], None]:
    _warmup_hooks.append(fn)
    return fn


def configure_threads(settings: Settings) -> None:
    """À appeler AVANT tout import de paddle / cv2 / numpy lourd dans le process."""
    for var in _THREAD_ENV_VARS:
        os.environ[var] = str(settings.cpu_threads)
    os.environ.setdefault("PADDLE_PDX_CACHE_HOME", str(settings.models_dir))
    # Modèles intégrés à l'image : aucun accès réseau au démarrage.
    os.environ.setdefault("PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK", "True")


def init_process(settings: Settings) -> None:
    configure_threads(settings)
    started = time.perf_counter()
    for hook in _warmup_hooks:
        hook(settings)
    log.info(
        "process worker initialisé",
        extra={
            "warmup_hooks": len(_warmup_hooks),
            "duration_s": round(time.perf_counter() - started, 2),
        },
    )
