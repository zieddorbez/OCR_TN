import type { Anomalie } from "../api/types";
import {
  cheminLigne, ligneVide, LIBELLES, LIBELLES_LIGNE,
  type AttributLigne, type ChampSimple, type Formulaire, type Meta,
} from "../lib/chemins";
import type { EtatChamp } from "./etatChamps";

interface Props {
  formulaire: Formulaire;
  onChange: (f: Formulaire) => void;
  metas: ReadonlyMap<string, Meta>;
  anomalies: ReadonlyMap<string, Anomalie[]>;
  erreurs: Readonly<Record<string, string>>;
  etat: (chemin: string) => EtatChamp;
  actif: string | null;
  onFocus: (chemin: string) => void;
  onConfirmer: (chemin: string) => void;
  onDesigner: (chemin: string) => void;
  designation: string | null;
  lectureSeule: boolean;
  lignesIncoherentes: readonly string[];
}

const GROUPES: { titre: string; champs: ChampSimple[] }[] = [
  { titre: "Fournisseur", champs: ["fournisseur_raison_sociale", "fournisseur_matricule", "fournisseur_rne", "client_matricule"] },
  { titre: "Facture", champs: ["numero_facture", "date_facture", "date_echeance"] },
  { titre: "Totaux", champs: ["total_ht", "fodec", "total_tva", "droit_consommation", "timbre_fiscal", "total_ttc"] },
  { titre: "Règlement", champs: ["retenue_source_taux", "retenue_source_montant", "net_a_payer"] },
];

const MONTANTS = new Set<string>([
  "total_ht", "fodec", "total_tva", "droit_consommation", "timbre_fiscal", "total_ttc", "retenue_source_montant", "net_a_payer",
]);

export const idChamp = (chemin: string) => `ocr-champ-${chemin}`;

export function FormulaireFacture(p: Props) {
  const f = p.formulaire;
  const majSimple = (k: ChampSimple, v: string) => p.onChange({ ...f, simples: { ...f.simples, [k]: v } });
  const majLigne = (id: string, a: AttributLigne, v: string) =>
    p.onChange({ ...f, lignes: f.lignes.map((l) => (l.id === id ? { ...l, [a]: v } : l)) });

  const champ = (chemin: string, libelle: string, valeur: string, maj: (v: string) => void, type: "texte" | "montant" | "date" | "taux", cleReact?: string) => {
    const meta = p.metas.get(chemin);
    const etat = p.etat(chemin);
    const anomalies = p.anomalies.get(chemin) ?? [];
    const erreur = p.erreurs[chemin];
    const aide = erreur ?? anomalies[0]?.message;
    const idAide = `${idChamp(chemin)}-aide`;
    return (
      <div key={cleReact ?? chemin} className={`ocr-champ ocr-${etat}${p.actif === chemin ? " ocr-actif" : ""}`} data-chemin={chemin}>
        <label htmlFor={idChamp(chemin)}>
          {libelle}
          {meta && (
            <span className="ocr-confiance" title={`Source : ${meta.source}`}>
              {Math.round(meta.confiance * 100)} %
            </span>
          )}
        </label>
        <div className="ocr-saisie">
          <input
            id={idChamp(chemin)}
            value={valeur}
            type={type === "date" ? "date" : "text"}
            inputMode={type === "montant" || type === "taux" ? "decimal" : undefined}
            dir={type === "texte" ? "auto" : "ltr"}
            readOnly={p.lectureSeule}
            aria-invalid={Boolean(erreur) || anomalies.some((a) => a.severite === "BLOQUANTE")}
            aria-describedby={aide ? idAide : undefined}
            onFocus={() => p.onFocus(chemin)}
            onChange={(e) => maj(e.target.value)}
          />
          {!p.lectureSeule && (
            <>
              {etat === "doute" && (
                <button type="button" className="ocr-icone" title="Confirmer la valeur lue" aria-label={`Confirmer ${libelle}`} onClick={() => p.onConfirmer(chemin)}>✓</button>
              )}
              <button
                type="button"
                className="ocr-icone"
                aria-pressed={p.designation === chemin}
                title="Désigner la zone sur l'image"
                aria-label={`Désigner la zone de ${libelle}`}
                onClick={() => p.onDesigner(chemin)}
              >⌖</button>
            </>
          )}
        </div>
        {aide && <small id={idAide} className={erreur ? "ocr-erreur" : "ocr-aide"}>{aide}</small>}
      </div>
    );
  };

  return (
    <form className="ocr-formulaire" onSubmit={(e) => e.preventDefault()} noValidate>
      <fieldset disabled={p.lectureSeule} className="ocr-groupe">
        <legend>Type</legend>
        <select
          aria-label="Type de document"
          value={f.type_document}
          onChange={(e) => p.onChange({ ...f, type_document: e.target.value as Formulaire["type_document"] })}
        >
          <option value="FACTURE">Facture</option>
          <option value="AVOIR">Avoir</option>
        </select>
      </fieldset>
      {GROUPES.map((g) => (
        <fieldset key={g.titre} className="ocr-groupe">
          <legend>{g.titre}</legend>
          <div className="ocr-grille">
          {g.champs.map((k) =>
            champ(k, LIBELLES[k], f.simples[k], (v) => majSimple(k, v),
              MONTANTS.has(k) ? "montant" : k.startsWith("date") ? "date" : k === "retenue_source_taux" ? "taux" : "texte"))}
          {g.titre === "Totaux" && (
            <div className="ocr-lignes-tva">
              <div className="ocr-lignes-titre">Récapitulatif TVA</div>
              {f.lignes.map((l) => (
                <div key={l.id} className={`ocr-ligne-tva${p.lignesIncoherentes.includes(l.id) ? " ocr-incoherente" : ""}`}>
                  {(["taux", "base_ht", "montant_tva"] as const).map((a) =>
                    champ(cheminLigne(l.taux, a), LIBELLES_LIGNE[a], l[a], (v) => majLigne(l.id, a, v), a === "taux" ? "taux" : "montant", `${l.id}-${a}`))}
                  {!p.lectureSeule && (
                    <button type="button" className="ocr-icone" aria-label="Supprimer la ligne" onClick={() => p.onChange({ ...f, lignes: f.lignes.filter((x) => x.id !== l.id) })}>✕</button>
                  )}
                  {p.lignesIncoherentes.includes(l.id) && <small className="ocr-erreur">Base × taux ≠ montant TVA</small>}
                </div>
              ))}
              {!p.lectureSeule && f.lignes.length < 10 && (
                <button type="button" className="ocr-lien" onClick={() => p.onChange({ ...f, lignes: [...f.lignes, ligneVide()] })}>
                  + Ajouter un taux
                </button>
              )}
            </div>
          )}
          </div>
        </fieldset>
      ))}
    </form>
  );
}
