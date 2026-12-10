"""Migrations du schéma `ocr`, sans fichier alembic.ini.

    python -m ocr_contracts.db.migrate upgrade head
    python -m ocr_contracts.db.migrate current
    python -m ocr_contracts.db.migrate check            # échoue si modèles != base
    python -m ocr_contracts.db.migrate revision -m "…"  # (dev) autogénère une révision

URL : --url, sinon OCR_DATABASE_URL. Driver synchrone attendu
(postgresql+psycopg://…). En cloud : à lancer comme job / init container
avant le déploiement ; un verrou consultatif PostgreSQL empêche deux
exécutions simultanées.
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from alembic import command
from alembic.config import Config

MIGRATIONS_DIR = Path(__file__).parent / "migrations"


def make_config(url: str) -> Config:
    cfg = Config()
    cfg.set_main_option("script_location", str(MIGRATIONS_DIR))
    cfg.set_main_option("sqlalchemy.url", url.replace("%", "%%"))
    return cfg


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="ocr-migrate")
    parser.add_argument("--url", default=os.environ.get("OCR_DATABASE_URL"))
    sub = parser.add_subparsers(dest="cmd", required=True)
    up = sub.add_parser("upgrade")
    up.add_argument("revision", nargs="?", default="head")
    down = sub.add_parser("downgrade")
    down.add_argument("revision")
    sub.add_parser("current")
    sub.add_parser("check")
    rev = sub.add_parser("revision")
    rev.add_argument("-m", "--message", required=True)
    args = parser.parse_args(argv)

    if not args.url:
        parser.error("fournir --url ou OCR_DATABASE_URL")
    cfg = make_config(args.url)
    if args.cmd == "upgrade":
        command.upgrade(cfg, args.revision)
    elif args.cmd == "downgrade":
        command.downgrade(cfg, args.revision)
    elif args.cmd == "current":
        command.current(cfg, verbose=True)
    elif args.cmd == "check":
        command.check(cfg)
    else:
        command.revision(cfg, message=args.message, autogenerate=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
