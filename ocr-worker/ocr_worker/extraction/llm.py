"""Repli LLM local (Ollama + Qwen2.5-7B), contraint par un schéma JSON.

Appelé seulement quand les règles n'ont pas suffi (champ critique absent ou
facture déséquilibrée) et si `OCR_LLM_ENABLED=true` ET `use_llm` sur la tâche.

Garde-fous :
- le LLM ne voit que le texte OCR (aucune image, aucun identifiant interne) ;
  il tourne dans le réseau privé (service `ollama`) : rien ne sort ;
- sortie contrainte par un schéma JSON plat (tout en chaînes, "" = absent),
  puis RE-PARSÉE par nos propres normaliseurs : un « montant » inventé qui ne
  respecte pas le format est ignoré ;
- confiance plafonnée à 0,5 et source LLM : la validation force A_VERIFIER.
"""

from __future__ import annotations

import json
import logging
from typing import Any, Final

import httpx

from ocr_worker.extraction.document import DocumentIndex

log = logging.getLogger(__name__)

TAUX_LLM: Final = ("19", "13", "7", "0")
CHAMPS_LLM: Final = (
    "fournisseur_raison_sociale", "fournisseur_matricule", "client_matricule",
    "numero_facture", "date_facture", "total_ht", "fodec", "total_tva",
    "timbre_fiscal", "total_ttc", "retenue_source_montant", "net_a_payer",
    *(f"tva_{t}_{a}" for t in TAUX_LLM for a in ("base", "montant")),
)
MAX_CARACTERES = 12_000  # ~4k jetons : une facture tient largement

SCHEMA: Final = {
    "type": "object",
    "properties": {c: {"type": "string"} for c in CHAMPS_LLM},
    "required": list(CHAMPS_LLM),
}

CONSIGNE: Final = (
    "Tu extrais les champs d'une facture fournisseur tunisienne à partir de son texte OCR "
    "(français et/ou arabe). Recopie les valeurs telles qu'elles sont écrites, sans calcul "
    "ni invention. Chaîne vide si le champ n'apparaît pas. Montants en dinars avec 3 "
    "décimales (ex. 1 190,780). Matricule fiscal au format 1234567/A/P/M/000. "
    "fournisseur_matricule = celui de l'émetteur ; client_matricule = celui du destinataire. "
    "tva_19_base / tva_19_montant : base et montant de TVA à 19 % (idem 13, 7, 0)."
)


def texte_pour_llm(index: DocumentIndex) -> str:
    lignes: list[str] = []
    for page in index.pages():
        lignes.append(f"--- page {page} ---")
        courante, morceaux = None, []
        for b in sorted(index.blocs_page(page), key=lambda b: (b.ligne, b.bbox.x0)):
            if b.ligne != courante and morceaux:
                lignes.append("   ".join(morceaux))
                morceaux = []
            courante = b.ligne
            morceaux.append(b.texte)
        if morceaux:
            lignes.append("   ".join(morceaux))
    return "\n".join(lignes)[:MAX_CARACTERES]


class ClientOllama:
    def __init__(
        self,
        base_url: str,
        modele: str,
        timeout_s: float = 120.0,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.modele = modele
        self._http = httpx.Client(base_url=base_url, timeout=timeout_s, transport=transport)

    def __call__(self, index: DocumentIndex) -> dict[str, str]:
        """Champs lus par le LLM ({} si indisponible : le repli ne bloque jamais)."""
        corps: dict[str, Any] = {
            "model": self.modele,
            "stream": False,
            "format": SCHEMA,
            "options": {"temperature": 0, "num_ctx": 8192},
            "messages": [
                {"role": "system", "content": CONSIGNE},
                {"role": "user", "content": texte_pour_llm(index)},
            ],
        }
        try:
            reponse = self._http.post("/api/chat", json=corps)
            reponse.raise_for_status()
            contenu = reponse.json()["message"]["content"]
            donnees = json.loads(contenu)
        except (httpx.HTTPError, KeyError, ValueError, TypeError) as exc:
            log.warning("repli LLM indisponible", extra={"erreur": type(exc).__name__})
            return {}
        if not isinstance(donnees, dict):
            return {}
        return {
            k: v.strip()
            for k, v in donnees.items()
            if k in CHAMPS_LLM and isinstance(v, str) and v.strip()
        }

    def close(self) -> None:
        self._http.close()
