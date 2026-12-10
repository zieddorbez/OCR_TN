"""Sondes de santé du conteneur.

    python -m ocr_worker.healthcheck --liveness    # le worker n'est pas bloqué
    python -m ocr_worker.healthcheck --readiness   # prêt à consommer la file

Docker HEALTHCHECK et Kubernetes livenessProbe/readinessProbe (exec) utilisent
ce script. Il n'importe ni Celery ni Paddle : réponse en quelques ms.
"""

from __future__ import annotations

import argparse
import sys

from ocr_worker import probes
from ocr_worker.config import get_settings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--liveness", action="store_true")
    mode.add_argument("--readiness", action="store_true")
    args = parser.parse_args(argv)

    settings = get_settings()
    age = probes.age_seconds(settings.heartbeat_file)
    if age is None:
        print("KO : aucun battement (worker pas encore démarré)")
        return 1
    if age > settings.heartbeat_max_age_s:
        print(f"KO : dernier battement il y a {age:.0f}s")
        return 1
    if args.readiness and probes.age_seconds(settings.ready_file) is None:
        print("KO : worker non prêt (démarrage ou arrêt en cours)")
        return 1
    print(f"OK (battement il y a {age:.0f}s)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
