import {
  cleTaux, equilibre, formulaireDepuisValeurs, lireChemin, metasDepuisExtraction, valeursDepuisFormulaire,
} from "../src/lib/chemins";
import { documentDetail, extraction } from "./fixtures";

it("cleTaux suit la convention serveur", () => {
  expect(cleTaux("19.00")).toBe("19");
  expect(cleTaux("7,50")).toBe("7.5");
  expect(cleTaux("0")).toBe("0");
  expect(cleTaux("12.25")).toBe("12.25");
});

it("aller-retour API -> formulaire -> API sans perte", () => {
  const v = documentDetail().valeurs!;
  const f = formulaireDepuisValeurs(v);
  expect(f.simples.total_ttc).toBe("1 191,000");
  expect(lireChemin(f, "lignes_tva.19.montant_tva")).toBe("190,000");
  const { valeurs, erreurs } = valeursDepuisFormulaire(f);
  expect(erreurs).toEqual({});
  expect(valeurs).toEqual(v);
});

it("signale les saisies invalides par chemin", () => {
  const f = formulaireDepuisValeurs(documentDetail().valeurs);
  f.simples.total_ttc = "12x";
  f.simples.fournisseur_matricule = "123";
  f.simples.retenue_source_taux = "150";
  const { erreurs } = valeursDepuisFormulaire(f);
  expect(Object.keys(erreurs).sort()).toEqual(["fournisseur_matricule", "retenue_source_taux", "total_ttc"]);
});

it("normalise le matricule saisi avec séparateurs", () => {
  const f = formulaireDepuisValeurs(documentDetail().valeurs);
  f.simples.fournisseur_matricule = "1234567/a/b/m/000";
  expect(valeursDepuisFormulaire(f).valeurs.fournisseur_matricule).toBe("1234567ABM000");
  f.simples.fournisseur_matricule = "012325J/A/M/000";
  expect(valeursDepuisFormulaire(f).valeurs.fournisseur_matricule).toBe("0012325JAM000");
});

it("équilibre en direct avec tolérance de 5 millimes", () => {
  const f = formulaireDepuisValeurs(documentDetail().valeurs);
  expect(equilibre(f)).toMatchObject({ ok: true, ecart: 0, calcule: 1191000 });
  f.simples.total_ttc = "1191,004";
  expect(equilibre(f).ok).toBe(true);
  f.simples.total_ttc = "1191,010";
  expect(equilibre(f)).toMatchObject({ ok: false, ecart: -10 });
  f.lignes[0]!.montant_tva = "180,000";
  expect(equilibre(f).lignesIncoherentes).toEqual([f.lignes[0]!.id]);
});

it("métadonnées d'extraction indexées par chemin", () => {
  const m = metasDepuisExtraction(extraction());
  expect(m.get("lignes_tva.19.montant_tva")).toMatchObject({ confiance: 0.6, valeurInitiale: "190,000" });
  expect(m.get("total_ttc")?.bbox?.y0).toBe(0.79);
});
