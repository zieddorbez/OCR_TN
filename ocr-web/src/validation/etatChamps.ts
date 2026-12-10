import type { Anomalie, BBox } from "../api/types";
import { cheminLigne, lireChemin, type Formulaire, type Meta } from "../lib/chemins";

/** Rouge : à vérifier ; vert : sûr, confirmé ou corrigé par le comptable. */
export type EtatChamp = "doute" | "valide" | "absent";

export interface Cadre {
  chemin: string;
  bbox: BBox;
  etat: EtatChamp;
}

export interface Suivi {
  confirmes: ReadonlySet<string>;
  zones: Readonly<Record<string, BBox>>;
}

export function etatChamp(
  chemin: string,
  f: Formulaire,
  metas: ReadonlyMap<string, Meta>,
  anomalies: ReadonlyMap<string, Anomalie[]>,
  suivi: Suivi,
  seuil: number,
): EtatChamp {
  const valeur = lireChemin(f, chemin);
  const meta = metas.get(chemin);
  if (suivi.confirmes.has(chemin) || suivi.zones[chemin]) return "valide";
  if (meta && valeur !== meta.valeurInitiale) return valeur ? "valide" : "absent"; // corrigé
  if (!valeur) return anomalies.has(chemin) ? "doute" : "absent";
  if (anomalies.has(chemin)) return "doute";
  if (!meta) return "valide"; // saisi à la main
  return meta.confiance >= seuil ? "valide" : "doute";
}

export function cadres(
  f: Formulaire,
  metas: ReadonlyMap<string, Meta>,
  anomalies: ReadonlyMap<string, Anomalie[]>,
  suivi: Suivi,
  seuil: number,
): Cadre[] {
  const chemins = new Set<string>([
    ...metas.keys(),
    ...Object.keys(suivi.zones),
    ...f.lignes.flatMap((l) => (["taux", "base_ht", "montant_tva"] as const).map((a) => cheminLigne(l.taux, a))),
  ]);
  const r: Cadre[] = [];
  for (const chemin of chemins) {
    const bbox = suivi.zones[chemin] ?? metas.get(chemin)?.bbox;
    if (!bbox) continue;
    const etat = etatChamp(chemin, f, metas, anomalies, suivi, seuil);
    if (etat !== "absent") r.push({ chemin, bbox, etat });
  }
  return r;
}
