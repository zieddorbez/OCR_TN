/** Types de l'API OCR, dérivés du schéma OpenAPI généré (`npm run gen:api`). */
import type { components } from "./schema.gen";

type S = components["schemas"];

export type StatutDocument = S["StatutDocument"];
export type SourceChamp = S["SourceChamp"];
export type BBox = S["BBox"];
export type Anomalie = S["Anomalie"];
export type FactureValeurs = S["FactureValeurs"];
export type LigneTVA = S["LigneTVA"];
export type FactureExtraite = S["FactureExtraite"];
export type DocumentDetail = S["DocumentDetail"];
export type DocumentResume = S["DocumentResume"];
export type PageDocuments = S["PageDocuments"];
export type CreationReponse = S["CreationReponse"];
export type ResultatRevalidation = S["ResultatRevalidation"];
export type BlocTexte = S["BlocTexte"];
export type CorpsValidation = S["Validation"];
export type MimeAccepte = S["CreationDocument"]["mime_type"];

/** Un champ extrait : valeur + provenance (forme commune à tous les `Champ_*`). */
export interface ChampAPI {
  valeur: unknown;
  confiance: number;
  source: SourceChamp;
  bbox?: BBox | null;
  texte_brut?: string | null;
}

export const STATUTS_EN_TRAITEMENT: readonly StatutDocument[] = ["EN_FILE", "EN_COURS"];
