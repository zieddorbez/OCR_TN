/**
 * Montants en MILLIMES ENTIERS (1 DT = 1000) : jamais de nombre à virgule
 * flottante pour de l'argent. L'API échange des chaînes « 1190.780 ».
 *
 * Saisie acceptée (formes tunisiennes) : « 1 190,780 », « 1.190,780 »,
 * « 1,190.780 », « 1190,78 », « 1190 ». Comme côté serveur, le dernier « , »
 * ou « . » suivi de 1 à 3 chiffres est décimal : « 1,000 » = 1 DT.
 */

export type Millimes = number; // entier

const SEPARATEURS_ESPACE = /[\s  ']/g;

export function versMillimes(saisie: string | null | undefined): Millimes | null {
  if (saisie == null) return null;
  let s = saisie.trim().replace(/(dt|tnd|د\.ت)$/i, "").trim();
  s = s.replace(SEPARATEURS_ESPACE, "");
  if (!s) return null;
  s = s.replace(/^\u2212/, "-"); // signe moins typographique (affichage)
  const negatif = s.startsWith("-");
  if (negatif) s = s.slice(1);
  const m = /^(\d+(?:[.,]\d{3})*?)(?:([.,])(\d{1,3}))?$/.exec(s);
  if (!m) return null;
  const [, entier = "", sep, dec] = m;
  const groupes: string[] = entier.match(/[.,]/g) ?? [];
  // « 1.190.780 » : séparateur répété, dernier groupe de 3 chiffres = millimes.
  // « 1,190,78 » : ambigu, refusé (comme le serveur).
  if (sep && groupes.includes(sep) && dec?.length !== 3) return null;
  const chiffres = entier.replace(/[.,]/g, "");
  if (chiffres.length > 12) return null;
  const valeur = Number(chiffres) * 1000 + Number((dec ?? "").padEnd(3, "0") || "0");
  return negatif ? -valeur : valeur;
}

/** Format de l'API : « 1190.780 ». */
export function versChaineAPI(m: Millimes): string {
  const signe = m < 0 ? "-" : "";
  const a = Math.abs(m);
  return `${signe}${Math.trunc(a / 1000)}.${String(a % 1000).padStart(3, "0")}`;
}

/** Affichage : « 1 190,780 ». */
export function formaterDT(m: Millimes | null): string {
  if (m == null) return "—";
  const signe = m < 0 ? "−" : "";
  const a = Math.abs(m);
  const entier = String(Math.trunc(a / 1000)).replace(/\B(?=(\d{3})+(?!\d))/g, " ");
  return `${signe}${entier},${String(a % 1000).padStart(3, "0")}`;
}

/** Taux « 19 », « 19.00 », « 7,5 » -> centièmes de point (1900, 750). */
export function tauxEnCentiemes(taux: string | null | undefined): number | null {
  if (taux == null) return null;
  const m = /^\s*(\d{1,3})(?:[.,](\d{1,2}))?\s*%?\s*$/.exec(taux);
  if (!m) return null;
  const v = Number(m[1]) * 100 + Number((m[2] ?? "").padEnd(2, "0") || "0");
  return v <= 10000 ? v : null;
}

/** base × taux, arrondi au millime (half-up, comme le serveur). BigInt : exact. */
export function appliquerTaux(base: Millimes, centiemes: number): Millimes {
  const produit = BigInt(base) * BigInt(centiemes);
  const arrondi = (produit * 2n + (produit >= 0n ? 10000n : -10000n)) / 20000n;
  return Number(arrondi);
}

export const TOLERANCE_EQUILIBRE: Millimes = 5; // 0,005 DT
export const TOLERANCE_LIGNE: Millimes = 10;

export function somme(valeurs: readonly (Millimes | null)[]): Millimes {
  return valeurs.reduce<number>((acc, v) => acc + (v ?? 0), 0);
}
