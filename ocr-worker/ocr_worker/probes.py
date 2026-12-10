"""Fichiers de sonde partagés entre le worker et `healthcheck.py`.

Pourquoi des fichiers plutôt que `celery inspect ping` ? `inspect ping` passe
par le broker, prend plusieurs secondes et charge Redis à chaque sonde ; avec
N réplicas et une sonde toutes les 15 s, c'est du bruit inutile. Le battement
est émis par le timer de la boucle principale : s'il s'arrête, le worker est
bloqué et doit être redémarré.
"""

from __future__ import annotations

import time
from pathlib import Path


def touch(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(str(time.time()))
    tmp.replace(path)


def age_seconds(path: Path) -> float | None:
    try:
        return time.time() - path.stat().st_mtime
    except FileNotFoundError:
        return None


def remove(path: Path) -> None:
    path.unlink(missing_ok=True)
