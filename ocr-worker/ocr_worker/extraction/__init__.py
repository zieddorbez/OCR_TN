"""Étape 3 : texte + boîtes -> champs structurés d'une facture tunisienne.

Pur calcul (pas de base, pas de stockage) : la tâche Celery fournit les
modèles fournisseur et le contexte fiscal, puis enregistre le résultat.
"""

from ocr_worker.extraction.extracteur import ContexteExtraction, ResultatExtraction, extraire

__all__ = ["ContexteExtraction", "ResultatExtraction", "extraire"]
