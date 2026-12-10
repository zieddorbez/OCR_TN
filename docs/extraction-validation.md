# Extraction et validation (livrable 4)

## Où se trouve quoi

| Brique | Emplacement | Pourquoi là |
|---|---|---|
| Moteur de validation | `ocr_contracts/validation.py` | Python pur : l'API revalidera une correction du comptable sans OpenCV ni Paddle |
| Requêtes partagées | `ocr_contracts/db/requetes.py` | Mêmes requêtes en sync (worker) et async (API) |
| Extraction | `ocr_worker/extraction/` | Dépend de la sortie OCR, tourne dans le worker |
| Orchestration | `ocr_worker/traitement.py` (testable), `tasks.py` (Celery) | |

## Déroulé d'une tâche `ocr.process_document`

1. **Réservation** (transaction courte, verrou de ligne) : `EN_FILE|EN_COURS → EN_COURS`, `tentatives + 1`. Un document déjà traité est ignoré : un message re-livré ne refait rien.
2. **Calcul hors transaction** : lecture S3, pré-traitement + OCR (livrable 3), dépôt des images de pages, extraction, validation.
3. **Enregistrement** (transaction courte, verrou) : vérifie que le document est toujours `EN_COURS`, écrit `raw_ocr`, `extraction`, `anomalies`, `confiance_min`, colonnes dénormalisées, pages, statut final ; incrémente l'usage du modèle fournisseur.

| Erreur | Effet |
|---|---|
| Fichier illisible, chiffré, trop de pages | `ERREUR`, sans nouvel essai |
| Délai dépassé (soft time limit) | `ERREUR`, sans nouvel essai |
| Stockage / base / conflit de version (transitoire) | Nouvel essai après 15 s, 30 s puis 60 s, puis `ERREUR` |
| Bug inattendu | `ERREUR` avec un message neutre ; la trace part dans les logs |

Les résultats Celery sont ignorés (`task_ignore_result`). L'API suit le **statut en base**.

## Extraction

1. **Normalisation** (`normalize.py`)
   - Montants tunisiens : `1 190,780`, `1.190,780`, `1,190.780`, `1190,78`. Le dernier `.` ou `,` suivi de 1 à 3 chiffres est décimal (`1,000` = 1 DT, pas 1000).
   - Confusions OCR corrigées uniquement dans les mots numériques (`1O0,5OO` → 100,500).
   - Chiffres et séparateurs arabes ; dates `jj/mm/aaaa`, ISO, mois en français ou en arabe tunisien (`جانفي`…).
2. **Lexique FR/AR** (`lexique.py`) : libellés de chaque champ, avec exclusions (« TVA » ne capte pas « Total TTC »).
3. **Logique spatiale** (`document.py`) : la valeur est cherchée par ordre de fiabilité.

   | Position de la valeur | Score |
   |---|---|
   | Dans le même bloc que le libellé | 0,96 |
   | À droite sur la même ligne (à **gauche** si le libellé est en arabe) | 0,93 |
   | Dessous | 0,78 |

   Chaque score est multiplié par la confiance OCR du bloc de la valeur. Un nombre sans décimales est décoté (c'est souvent une quantité).
4. **Récapitulatif TVA** (`montants.py`) : une ligne est retenue si elle porte un taux en vigueur et :
   - soit un couple (base, TVA) cohérent, `base × t` ou `base × 1,01 × t` (base incluant le FODEC) ;
   - soit un seul montant sur une ligne libellée « TVA ».

   Les lignes d'articles, avec plus de deux montants et sans couple cohérent, sont écartées.
5. **Réconciliation** : 3 candidats par total, plus « absent » pour FODEC, timbre et total TVA. On cherche la combinaison qui vérifie l'équation. Elle départage par exemple « Total HT » en en-tête de colonne et le vrai total, **sans augmenter la confiance** : un montant mal lu reste signalé.
6. **Mémoire fournisseur** (`memoire.py`)
   - Les zones validées par le comptable sont mémorisées par matricule et par empreinte de mise en page.
   - Chaque zone a une ancre, le libellé voisin. À la lecture, la zone est recalée sur l'ancre, ce qui tolère un nombre variable de lignes d'articles.
   - Une zone contredite plus souvent que confirmée n'est plus lue.
7. **Repli LLM** (`llm.py`, optionnel)
   - Appelé seulement si un champ critique manque ou si rien ne s'équilibre, et si `OCR_LLM_ENABLED=true` et `use_llm`.
   - Ollama reçoit le texte seul, sur le réseau privé ; sa sortie est contrainte par un schéma JSON.
   - Chaque valeur est re-parsée par nos normaliseurs et doit être **retrouvée dans le document**, sinon elle est ignorée.
   - Confiance 0,5 et source `LLM` : l'anomalie `EXTRACTION_LLM` impose une relecture.

## Validation

`VALIDE_AUTO` exige deux conditions :
- aucune anomalie bloquante, avec l'équation `HT + FODEC + Σ TVA + droits + timbre = TTC` vérifiée à 0,005 DT près ;
- une confiance d'au moins 85 % sur chaque champ critique et chaque ligne de TVA.

Sinon le statut est `A_VERIFIER`, avec la liste des anomalies (code, champ, attendu, lu).

| Bloquantes | Avertissements (n'empêchent pas `VALIDE_AUTO`) |
|---|---|
| Champ obligatoire absent, équilibre TTC, ligne TVA, total TVA, total HT ≠ Σ bases, taux non en vigueur, net à payer ≠ TTC − RS, matricule client ≠ société, date future, doublon, devise étrangère, confiance faible, extraction LLM | FODEC ≠ 1 % du HT (produits partiellement soumis), timbre absent ou inattendu, montant de RS, échéance antérieure à la date |

Les taux et le timbre viennent de la table `ocr.parametre_fiscal`, **à la date de la facture**.

## Calibrage à faire sur de vraies factures

Les seuils ont été fixés sur des factures synthétiques :
- scores spatiaux ;
- écart maximal entre cellules (0,4) ;
- décote des nombres sans décimales ;
- seuil 0,85.

Il faudra les mesurer sur un échantillon anonymisé de vraies factures, en comptant les faux `VALIDE_AUTO`, qui doivent tendre vers 0, et le taux de `VALIDE_AUTO`.
