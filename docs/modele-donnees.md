# Modèle de données du module OCR

Tout est dans le schéma PostgreSQL `ocr`, avec sa propre table de version Alembic (`ocr.alembic_version`). Le module se migre donc sans toucher à la base de l'application.

```
ocr.document ──< ocr.page
     │
     └──> ocr.fournisseur_modele     (mémoire fournisseur, par société)

ocr.parametre_fiscal                 (TVA, FODEC, timbre datés ; global)
```

## Tables

| Table | Rôle | Points clés |
|---|---|---|
| `document` | Une pièce et tout son cycle | JSONB : `raw_ocr`, `extraction`, `correction`, `anomalies`. Colonnes dénormalisées (`fournisseur_matricule`, `numero_facture`, `date_facture`, `total_ttc`) pour les listes et les doublons. Verrou optimiste `version`. `UNIQUE (societe_id, sha256)`. |
| `page` | Dimensions et image redressée affichée | Supprimée en cascade avec le document. |
| `fournisseur_modele` | Zones apprises pour (société, matricule, empreinte de mise en page) | `zones` (chemin de champ → bbox relative + ancre), `profil` (FODEC habituel, taux habituels, RS). |
| `parametre_fiscal` | Taux et montants légaux avec dates d'effet | Une ligne par taux de TVA. Une évolution de loi de finances = clôturer la ligne (`date_fin`) et en insérer une nouvelle, sans migration. |

## Garde-fous en base (en plus de Pydantic)

- `NUMERIC(15,3)` pour les montants.
- Contrainte CHECK sur le format canonique du matricule (`^[0-9]{7}[A-Z][ABDNP][CEMNP][0-9]{3}$`) et sur le SHA-256.
- Contrainte CHECK sur les énumérations (`VARCHAR` + `CHECK` plutôt qu'un `ENUM` natif : on peut ajouter une valeur sans `ALTER TYPE`).
- Noms de contraintes déterministes, ce qui garantit des migrations reproductibles.
- `alembic check` est intégré aux tests : toute dérive entre les modèles et les migrations fait échouer la CI.

## Cycle de vie (`StatutDocument`)

```
EN_ATTENTE_FICHIER → EN_FILE → EN_COURS → VALIDE_AUTO ─┐
                                   │    → A_VERIFIER ──┴→ VALIDE
                                   └──→ ERREUR → EN_FILE (relance)
```

Les transitions autorisées sont dans `ocr_contracts.enums.TRANSITIONS`. `EN_COURS → EN_COURS` correspond à la reprise après la mort d'un worker, en cloud.

## Montants

- Python : type `Montant` / `MontantPositif` (`Decimal`, 3 décimales). Un `float` est refusé, et un montant à plus de 3 décimales aussi : jamais d'arrondi silencieux.
- JSONB, API, TypeScript : chaîne `"1234.567"`.
- Un avoir se saisit en montants positifs avec `type_document = AVOIR`.
- La retenue à la source est hors TTC : `net_a_payer = total_ttc − retenue_source_montant`.

## Utilisation depuis l'API FastAPI (async)

```python
# pip install "ocr-contracts[db]" asyncpg
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from ocr_contracts.db import OcrDocument

engine = create_async_engine("postgresql+asyncpg://…")   # cloud : ?ssl=require
Session = async_sessionmaker(engine, expire_on_commit=False)

async with Session() as s:
    doc = await s.get(OcrDocument, document_id)   # pages chargées (selectin)
    if doc is None or doc.societe_id != societe_courante:   # isolation obligatoire
        raise HTTPException(404)
```

**Règle sur les colonnes JSONB typées :** il faut réaffecter un nouvel objet. Une modification en place n'est pas détectée.

```python
doc.correction = valeurs_corrigees            # OK
doc.correction.total_ttc = Decimal("1")       # NON : changement perdu
```

## Commandes

```bash
python -m ocr_contracts.db.migrate upgrade head      # aussi : service compose `ocr-migrate`
python -m ocr_contracts.db.migrate check             # dérive modèles / base
python -m ocr_contracts.db.migrate revision -m "…"   # dev : nouvelle révision autogénérée
OCR_TEST_DATABASE_URL=postgresql+psycopg://… pytest packages/ocr_contracts
```

## À confirmer par un expert-comptable

Les lignes marquées `a_confirmer = true` dans `parametre_fiscal` :
- **timbre fiscal à 1,000 DT**, date d'effet saisie au 2022-01-01 ;
- **FODEC à 1 %**, date d'effet générique.

Les taux de TVA 19 / 13 / 7 % sont saisis comme en vigueur depuis la loi de finances 2018.
