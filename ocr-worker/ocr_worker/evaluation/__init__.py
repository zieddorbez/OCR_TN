"""Banc d'évaluation de la chaîne OCR -> extraction -> validation.

    python -m ocr_worker.evaluation generer /tmp/corpus          # corpus synthétique
    python -m ocr_worker.evaluation evaluer /chemin/corpus -o rapport.json --markdown rapport.md

Corpus : un dossier de factures (PDF, JPEG, PNG, HEIC, WebP, TIFF), chacune
accompagnée de `<fichier>.attendu.json` (voir docs/evaluation.md).
"""
