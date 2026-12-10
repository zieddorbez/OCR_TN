"""Exporte le schéma OpenAPI de l'API OCR (source des types TypeScript).

    python scripts/exporter_openapi.py > openapi.json && npm run gen:api
"""

import json

from ocr_api.app import create_app
from ocr_api.config import SettingsAPI

print(json.dumps(create_app(SettingsAPI(auth="entetes")).openapi(), ensure_ascii=False, indent=1))
