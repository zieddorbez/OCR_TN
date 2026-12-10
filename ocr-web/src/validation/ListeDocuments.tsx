import { useCallback, useEffect, useState } from "react";
import type { ClientOCR } from "../api/client";
import type { DocumentResume, StatutDocument } from "../api/types";
import { formaterDT, versMillimes } from "../lib/montants";

const FILTRES: { libelle: string; statuts: StatutDocument[] }[] = [
  { libelle: "À traiter", statuts: ["A_VERIFIER", "VALIDE_AUTO"] },
  { libelle: "En cours", statuts: ["EN_FILE", "EN_COURS"] },
  { libelle: "Validées", statuts: ["VALIDE"] },
  { libelle: "Erreurs", statuts: ["ERREUR"] },
];

export function ListeDocuments({ client, onOuvrir }: { client: ClientOCR; onOuvrir: (id: string) => void }) {
  const [filtre, setFiltre] = useState(0);
  const [docs, setDocs] = useState<DocumentResume[]>([]);
  const [curseur, setCurseur] = useState<string | null>(null);
  const [compteurs, setCompteurs] = useState<Partial<Record<StatutDocument, number>>>({});
  const [erreur, setErreur] = useState<string | null>(null);
  const statuts = FILTRES[filtre]!.statuts;

  const charger = useCallback(async (suite: string | null) => {
    try {
      const page = await client.lister({ statut: statuts, limite: 30, curseur: suite });
      setDocs((d) => (suite ? [...d, ...page.elements] : page.elements));
      setCurseur(page.curseur_suivant ?? null);
      setErreur(null);
    } catch (e) {
      setErreur((e as Error).message);
    }
  }, [client, statuts]);

  useEffect(() => {
    void charger(null);
    void client.compteurs().then(setCompteurs, () => undefined);
  }, [charger, client]);

  return (
    <div className="ocr-liste">
      <div className="ocr-onglets" role="tablist">
        {FILTRES.map((f, i) => (
          <button key={f.libelle} type="button" role="tab" aria-selected={i === filtre} onClick={() => setFiltre(i)}>
            {f.libelle} ({f.statuts.reduce((n, s) => n + (compteurs[s] ?? 0), 0)})
          </button>
        ))}
      </div>
      {erreur && <p className="ocr-erreur">{erreur}</p>}
      <table>
        <thead><tr><th>Fichier</th><th>Fournisseur</th><th>N°</th><th>Date</th><th className="ocr-num">TTC</th><th>Points</th></tr></thead>
        <tbody>
          {docs.map((d) => (
            <tr key={d.id} onClick={() => onOuvrir(d.id)} tabIndex={0} onKeyDown={(e) => e.key === "Enter" && onOuvrir(d.id)}>
              <td>{d.nom_fichier}</td>
              <td>{d.fournisseur_matricule ?? "—"}</td>
              <td>{d.numero_facture ?? "—"}</td>
              <td>{d.date_facture ?? "—"}</td>
              <td className="ocr-num">{formaterDT(versMillimes(d.total_ttc))}</td>
              <td>{d.nb_anomalies || ""}</td>
            </tr>
          ))}
          {docs.length === 0 && <tr><td colSpan={6} className="ocr-vide">Aucune facture</td></tr>}
        </tbody>
      </table>
      {curseur && <button type="button" className="ocr-lien" onClick={() => void charger(curseur)}>Afficher plus</button>}
    </div>
  );
}
