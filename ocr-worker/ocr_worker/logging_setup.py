"""Journalisation sur stdout (JSON en cloud) : collectée par la plateforme
(CloudWatch, Cloud Logging, Loki…). Aucun fichier de log dans le conteneur."""

from __future__ import annotations

import logging
import sys

from pythonjsonlogger.json import JsonFormatter

from ocr_worker.config import Settings


def configure_logging(settings: Settings) -> None:
    handler = logging.StreamHandler(sys.stdout)
    if settings.log_json:
        handler.setFormatter(
            JsonFormatter(
                "%(asctime)s %(levelname)s %(name)s %(processName)s %(message)s",
                rename_fields={"asctime": "ts", "levelname": "level", "name": "logger"},
                json_ensure_ascii=False,
            )
        )
    else:
        handler.setFormatter(
            logging.Formatter("%(asctime)s %(levelname)-7s %(processName)s %(name)s: %(message)s")
        )
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(settings.log_level)
    # Bibliothèques bavardes.
    for noisy in ("botocore", "urllib3", "paddlex", "ppocr", "PIL"):
        logging.getLogger(noisy).setLevel(max(logging.WARNING, root.level))
