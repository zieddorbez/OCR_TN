"""API du module OCR. Intégration dans l'API comptable :

    from ocr_api import routeur, demarrer_ocr, contexte_requete, ContexteRequete

    app.include_router(routeur, prefix="/ocr/v1")
    app.dependency_overrides[contexte_requete] = contexte_depuis_mon_jwt
"""

__version__ = "0.1.0"

from ocr_api.dependances import ContexteRequete, contexte_requete, get_session
from ocr_api.etat import demarrer_ocr
from ocr_api.routes import routeur

__all__ = ["ContexteRequete", "__version__", "contexte_requete", "demarrer_ocr", "get_session", "routeur"]
