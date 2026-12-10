# Frontend OCR (`ocr-web`) — React + TypeScript, web et Android (Capacitor)

Paquet `@compta/ocr-web` à intégrer dans l'application comptable. Aucune
dépendance d'interface : React 18.3+/19, CSS fourni (`@compta/ocr-web/styles.css`,
variables `--ocr-*` surchargeables). Capacitor est **optionnel** (chargé
dynamiquement) : le même code tourne dans un navigateur.

## Intégration

```tsx
import { ClientOCR, CaptureFacture, EcranValidation, ListeDocuments } from "@compta/ocr-web";
import "@compta/ocr-web/styles.css";

const client = new ClientOCR({
  baseUrl: "https://compta.example.tn/ocr/v1",
  entetes: async () => ({ Authorization: `Bearer ${await jeton()}` }), // l'auth de l'application
});

<CaptureFacture client={client} onDepose={(d) => ouvrir(d.id)} onDoublon={ouvrir} />
<EcranValidation client={client} documentId={id} onValide={(d) => comptabiliser(d)} />
```

Côté API, l'application surcharge la dépendance `contexte_requete`
(voir `docs/api.md`) : les en-têtes `X-Societe-Id` ne servent qu'en développement.

## Parcours

1. **Capture** — natif : `Camera.takePhoto` / `chooseFromGallery` (API Capacitor
   Camera v8+, `getPhoto` est dépréciée) ; web : `<input type=file capture>`.
   Les PDF partent tels quels. Les photos passent par le **recadrage** (quatre poignées,
   rotation par quarts de tour, orientation EXIF appliquée, JPEG ≤ 3508 px). Un HEIC
   que la WebView ne sait pas décoder est envoyé brut (le worker le lit).
2. **Dépôt** — SHA-256 (Web Crypto) → `POST /documents` → `PUT` direct vers le
   stockage S3 avec la somme signée (aucun jeton envoyé au stockage) ou multipart vers
   l'API en stockage local → `depot-termine`. Progression affichée. Un fichier déjà
   déposé propose d'ouvrir la facture existante.
3. **Validation** — sondage toutes les 2 s pendant la lecture ; puis :
   - image de la page avec un cadre par champ lu : **rouge** si confiance < 85 % ou
     anomalie, **vert** si sûr, confirmé (✓) ou corrigé ; clic sur un cadre → le champ
     prend le focus, et inversement ;
   - « ⌖ désigner la zone » : on trace un rectangle, le texte OCR qu'il contient
     (`GET /documents/{id}/ocr`) remplit le champ ; la zone est envoyée à la validation
     et alimente la **mémoire fournisseur** ;
   - équilibre `HT + FODEC + ΣTVA + droits + timbre = TTC` recalculé à chaque frappe
     (millimes entiers, tolérance 0,005 DT, mêmes règles d'arrondi que le serveur) ;
   - « Valider » enregistre d'abord la correction ; si le serveur répond 422
     `ANOMALIES_BLOQUANTES`, un dialogue demande un **motif** (≥ 5 caractères,
     conservé pour l'audit) ; 412 → « rechargez » (verrou optimiste `If-Match`).
   - Côte à côte à partir de 900 px, onglets Image / Saisie sur téléphone.

Montants : jamais de `number` à virgule pour de l'argent — millimes entiers, `BigInt`
pour les produits base × taux, chaînes `"1190.780"` avec l'API.

## Android (Capacitor)

```bash
npm i @capacitor/core @capacitor/camera && npx cap sync android
```

`android/app/src/main/AndroidManifest.xml` :

```xml
<uses-permission android:name="android.permission.CAMERA" />
<!-- galerie : Android 13+ ; le sélecteur système n'en a pas besoin sur les versions récentes -->
<uses-permission android:name="android.permission.READ_MEDIA_IMAGES" />
<uses-permission android:name="android.permission.READ_EXTERNAL_STORAGE" android:maxSdkVersion="32" />
```

Les permissions sont demandées à la première utilisation (`requestPermissions`).

**CORS** : l'origine de la WebView est `https://localhost` (Android) et
`capacitor://localhost` (iOS). À ajouter à `OCR_CORS_ORIGINES` **et** à la règle CORS
du bucket S3 (PUT présigné direct, en-têtes signés `content-type`, `x-amz-checksum-sha256`
et SSE le cas échéant) — voir `docs/api.md`.

## Développement

| Commande | Rôle |
|---|---|
| `npm run typecheck` | TypeScript strict (`noUncheckedIndexedAccess`) |
| `npm test` | Vitest + jsdom : montants, chemins, client, écran (couleurs, équilibre, forçage) |
| `npm run gen:api` | Régénère `src/api/schema.gen.ts` depuis `openapi.json` |
| `npm run dev` | Démo (dépôt, liste, validation) — réglages API/société dans la page |

Captures (pile réelle, facture PDF de test) : `docs/captures/`.
