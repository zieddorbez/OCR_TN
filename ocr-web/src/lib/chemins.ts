/**
 * Modèle du formulaire de validation et conversions avec l'API.
 * Chemins de champ identiques au serveur : « total_ttc »,
 * « lignes_tva.19.montant_tva » (taux normalisé : 19.00 -> « 19 »).
 */
import type { Anomalie, BBox, ChampAPI, FactureExtraite, FactureValeurs, SourceChamp } from "../api/types";
import { appliquerTaux, formaterDT, somme, tauxEnCentiemes, versChaineAPI, versMillimes, type Millimes } from "./montants";

export const CHAMPS_MONTANT = [
  "total_ht", "fodec", "total_tva", "droit_consommation", "timbre_fiscal",
  "total_ttc", "retenue_source_montant", "net_a_payer",
] as const;
export const CHAMPS_TEXTE = [
  "fournisseur_raison_sociale", "fournisseur_matricule", "fournisseur_rne",
  "client_matricule", "numero_facture",
] as const;
export const CHAMPS_DATE = ["date_facture", "date_echeance"] as const;

export type ChampMontant = (typeof CHAMPS_MONTANT)[number];
export type ChampSimple =
  | ChampMontant | (typeof CHAMPS_TEXTE)[number] | (typeof CHAMPS_DATE)[number] | "retenue_source_taux";
export type AttributLigne = "taux" | "base_ht" | "montant_tva";

export const LIBELLES: Record<ChampSimple, string> = {
  fournisseur_raison_sociale: "Fournisseur",
  fournisseur_matricule: "Matricule fiscal fournisseur",
  fournisseur_rne: "RNE",
  client_matricule: "Matricule fiscal client",
  numero_facture: "N° de facture",
  date_facture: "Date de facture",
  date_echeance: "Échéance",
  total_ht: "Total HT",
  fodec: "FODEC (1 %)",
  total_tva: "Total TVA",
  droit_consommation: "Droit de consommation",
  timbre_fiscal: "Timbre fiscal",
  total_ttc: "Total TTC",
  retenue_source_taux: "Taux RS (%)",
  retenue_source_montant: "Retenue à la source",
  net_a_payer: "Net à payer",
};

export const LIBELLES_LIGNE: Record<AttributLigne, string> = {
  taux: "Taux TVA", base_ht: "Base HT", montant_tva: "Montant TVA",
};

/** Provenance d'un champ extrait (pour la couleur des cadres). */
export interface Meta {
  confiance: number;
  source: SourceChamp;
  bbox: BBox | null;
  /** Valeur extraite, au format du formulaire (pour savoir si elle a été modifiée). */
  valeurInitiale: string;
}

export interface LigneFormulaire {
  id: string;
  taux: string;
  base_ht: string;
  montant_tva: string;
}

export interface Formulaire {
  type_document: "FACTURE" | "AVOIR";
  simples: Record<ChampSimple, string>;
  lignes: LigneFormulaire[];
}

/** « 19.00 » / « 19 » / « 7,50 » -> « 19 » / « 7.5 » (comme `cle_taux`). */
export function cleTaux(taux: string): string | null {
  const c = tauxEnCentiemes(taux);
  if (c == null) return null;
  const e = Math.trunc(c / 100);
  const d = c % 100;
  return d === 0 ? String(e) : `${e}.${String(d).padStart(2, "0").replace(/0$/, "")}`;
}

export const cheminLigne = (taux: string, attribut: AttributLigne) =>
  `lignes_tva.${cleTaux(taux) ?? taux}.${attribut}`;

let compteur = 0;
const nouvelId = () => `l${++compteur}`;
export const ligneVide = (): LigneFormulaire => ({ id: nouvelId(), taux: "", base_ht: "", montant_tva: "" });

function enTexteFormulaire(chemin: string, valeur: unknown): string {
  if (valeur == null) return "";
  const s = String(valeur);
  if ((CHAMPS_MONTANT as readonly string[]).includes(chemin) || /\.(base_ht|montant_tva)$/.test(chemin)) {
    const m = versMillimes(s);
    return m == null ? s : formaterDT(m).replace(/\u202f/g, " ");
  }
  if (chemin === "retenue_source_taux" || chemin.endsWith(".taux")) return cleTaux(s)?.replace(".", ",") ?? s;
  return s;
}

const simplesVides = (): Record<ChampSimple, string> =>
  Object.fromEntries(Object.keys(LIBELLES).map((k) => [k, ""])) as Record<ChampSimple, string>;

/** Valeurs de l'API (correction ou extraction aplatie) -> formulaire. */
export function formulaireDepuisValeurs(v: FactureValeurs | null | undefined): Formulaire {
  const simples = simplesVides();
  for (const k of Object.keys(simples) as ChampSimple[]) {
    simples[k] = enTexteFormulaire(k, v?.[k]);
  }
  return {
    type_document: v?.type_document ?? "FACTURE",
    simples,
    lignes: (v?.lignes_tva ?? []).map((l) => ({
      id: nouvelId(),
      taux: enTexteFormulaire("x.taux", l.taux),
      base_ht: enTexteFormulaire("x.base_ht", l.base_ht),
      montant_tva: enTexteFormulaire("x.montant_tva", l.montant_tva),
    })),
  };
}

/** Champs extraits, par chemin. */
export function champsExtraits(e: FactureExtraite | null | undefined): Map<string, ChampAPI> {
  const r = new Map<string, ChampAPI>();
  if (!e) return r;
  const brut = e as unknown as Record<string, unknown>;
  for (const k of [...Object.keys(LIBELLES), "type_document"]) {
    const c = brut[k] as ChampAPI | null | undefined;
    if (c && typeof c === "object" && "confiance" in c) r.set(k, c);
  }
  for (const ligne of e.lignes_tva ?? []) {
    const l = ligne as unknown as Record<AttributLigne, ChampAPI | null>;
    const taux = l.taux?.valeur;
    if (taux == null) continue;
    for (const a of ["taux", "base_ht", "montant_tva"] as const) {
      const c = l[a];
      if (c) r.set(cheminLigne(String(taux), a), c);
    }
  }
  return r;
}

export function metasDepuisExtraction(e: FactureExtraite | null | undefined): Map<string, Meta> {
  const r = new Map<string, Meta>();
  for (const [chemin, c] of champsExtraits(e)) {
    r.set(chemin, {
      confiance: c.confiance, source: c.source, bbox: c.bbox ?? null,
      valeurInitiale: enTexteFormulaire(chemin, c.valeur),
    });
  }
  return r;
}

export interface ResultatConversion {
  valeurs: FactureValeurs;
  erreurs: Record<string, string>;
}

const MATRICULE = /^\d{7}[A-Z][ABDNP][CMNPE]\d{3}$/;

/** Formulaire -> corps de l'API, avec les erreurs de saisie par chemin. */
export function valeursDepuisFormulaire(f: Formulaire): ResultatConversion {
  const erreurs: Record<string, string> = {};
  const s = f.simples;
  const montant = (chemin: string, texte: string): string | null => {
    if (!texte.trim()) return null;
    const m = versMillimes(texte);
    if (m == null) {
      erreurs[chemin] = "Montant illisible (ex. 1 190,780)";
      return null;
    }
    if (m < 0) erreurs[chemin] = "Montant négatif : utiliser le type « avoir »";
    return versChaineAPI(m);
  };
  const taux = (chemin: string, texte: string): string | null => {
    if (!texte.trim()) return null;
    const c = tauxEnCentiemes(texte);
    if (c == null) {
      erreurs[chemin] = "Taux invalide (ex. 19 ou 7,5)";
      return null;
    }
    return `${Math.trunc(c / 100)}.${String(c % 100).padStart(2, "0")}`;
  };
  const texte = (v: string) => v.trim() || null;
  const matricule = (chemin: string, v: string) => {
    let t = v.replace(/[\s/.-]/g, "").toUpperCase();
    if (!t) return null;
    // Zéro de tête omis à l'impression (« 012325J/A/M/000 ») : complété à 7 chiffres.
    if (/^\d{6}[A-Z]{3}\d{3}$/.test(t)) t = `0${t}`;
    if (!MATRICULE.test(t)) erreurs[chemin] = "Format attendu : 1234567A/A/M/000";
    return t;
  };
  const date = (chemin: string, v: string) => {
    if (!v) return null;
    if (!/^\d{4}-\d{2}-\d{2}$/.test(v)) erreurs[chemin] = "Date invalide";
    return v;
  };

  const vus = new Set<string>();
  const lignes = f.lignes
    .filter((l) => l.taux.trim() || l.base_ht.trim() || l.montant_tva.trim())
    .map((l) => {
      const t = taux(cheminLigne(l.taux, "taux"), l.taux);
      const cle = cleTaux(l.taux) ?? l.id;
      if (t == null && !erreurs[cheminLigne(l.taux, "taux")]) erreurs[`lignes_tva.${l.id}.taux`] = "Taux requis";
      if (vus.has(cle)) erreurs[cheminLigne(l.taux, "taux")] = "Taux en double";
      vus.add(cle);
      return {
        taux: t ?? "0.00",
        base_ht: montant(cheminLigne(l.taux, "base_ht"), l.base_ht),
        montant_tva: montant(cheminLigne(l.taux, "montant_tva"), l.montant_tva),
      };
    });

  const valeurs: FactureValeurs = {
    type_document: f.type_document,
    devise: "TND",
    fournisseur_raison_sociale: texte(s.fournisseur_raison_sociale),
    fournisseur_matricule: matricule("fournisseur_matricule", s.fournisseur_matricule),
    fournisseur_rne: texte(s.fournisseur_rne),
    client_matricule: matricule("client_matricule", s.client_matricule),
    numero_facture: texte(s.numero_facture),
    date_facture: date("date_facture", s.date_facture),
    date_echeance: date("date_echeance", s.date_echeance),
    lignes_tva: lignes,
    total_ht: montant("total_ht", s.total_ht),
    fodec: montant("fodec", s.fodec),
    total_tva: montant("total_tva", s.total_tva),
    droit_consommation: montant("droit_consommation", s.droit_consommation),
    timbre_fiscal: montant("timbre_fiscal", s.timbre_fiscal),
    total_ttc: montant("total_ttc", s.total_ttc),
    retenue_source_taux: taux("retenue_source_taux", s.retenue_source_taux),
    retenue_source_montant: montant("retenue_source_montant", s.retenue_source_montant),
    net_a_payer: montant("net_a_payer", s.net_a_payer),
  };
  return { valeurs, erreurs };
}

/** Équation en direct : HT + FODEC + ΣTVA + droits + timbre = TTC (comme le serveur). */
export interface Equilibre {
  calcule: Millimes | null;
  ttc: Millimes | null;
  ecart: Millimes | null;
  ok: boolean;
  lignesIncoherentes: string[];
}

export function equilibre(f: Formulaire, tolerance = 5): Equilibre {
  const m = (k: ChampSimple) => versMillimes(f.simples[k]);
  const lignesTva = f.lignes.map((l) => versMillimes(l.montant_tva));
  const sommeTva = lignesTva.some((v) => v != null) ? somme(lignesTva) : m("total_tva");
  const ht = m("total_ht");
  const ttc = m("total_ttc");
  const lignesIncoherentes = f.lignes
    .filter((l) => {
      const base = versMillimes(l.base_ht);
      const tva = versMillimes(l.montant_tva);
      const c = tauxEnCentiemes(l.taux);
      return base != null && tva != null && c != null && Math.abs(appliquerTaux(base, c) - tva) > 10;
    })
    .map((l) => l.id);
  if (ht == null || ttc == null || sommeTva == null) {
    return { calcule: null, ttc, ecart: null, ok: false, lignesIncoherentes };
  }
  const calcule = somme([ht, m("fodec"), sommeTva, m("droit_consommation"), m("timbre_fiscal")]);
  const ecart = calcule - ttc;
  return { calcule, ttc, ecart, ok: Math.abs(ecart) <= tolerance, lignesIncoherentes };
}

/** Anomalies indexées par chemin (une anomalie sans champ va sous « _ »). */
export function anomaliesParChemin(anomalies: readonly Anomalie[]): Map<string, Anomalie[]> {
  const r = new Map<string, Anomalie[]>();
  for (const a of anomalies) {
    const k = a.champ ?? "_";
    r.set(k, [...(r.get(k) ?? []), a]);
  }
  return r;
}

/** Chemins de tous les champs du formulaire, dans l'ordre d'affichage. */
export function cheminsFormulaire(f: Formulaire): string[] {
  const lignes = f.lignes.flatMap((l) =>
    (["taux", "base_ht", "montant_tva"] as const).map((a) => cheminLigne(l.taux, a)));
  return [...(Object.keys(LIBELLES) as ChampSimple[]), ...lignes];
}

/** Lecture / écriture d'un champ du formulaire par chemin. */
export function lireChemin(f: Formulaire, chemin: string): string {
  if (chemin in f.simples) return f.simples[chemin as ChampSimple];
  const m = /^lignes_tva\.(.+)\.(taux|base_ht|montant_tva)$/.exec(chemin);
  if (!m) return "";
  const l = f.lignes.find((x) => (cleTaux(x.taux) ?? x.taux) === m[1]);
  return l ? l[m[2] as AttributLigne] : "";
}

export function ecrireChemin(f: Formulaire, chemin: string, valeur: string): Formulaire {
  if (chemin in f.simples) return { ...f, simples: { ...f.simples, [chemin]: valeur } };
  const m = /^lignes_tva\.(.+)\.(taux|base_ht|montant_tva)$/.exec(chemin);
  if (!m) return f;
  return {
    ...f,
    lignes: f.lignes.map((l) => ((cleTaux(l.taux) ?? l.taux) === m[1] ? { ...l, [m[2] as AttributLigne]: valeur } : l)),
  };
}

export function libelleChemin(chemin: string): string {
  if (chemin in LIBELLES) return LIBELLES[chemin as ChampSimple];
  const m = /^lignes_tva\.(.+)\.(taux|base_ht|montant_tva)$/.exec(chemin);
  if (m) return `${LIBELLES_LIGNE[m[2] as AttributLigne]} ${m[1]!.replace(".", ",")} %`;
  if (chemin === "type_document") return "Type de document";
  return chemin;
}
