import type { Anomalie } from "../api/types";

interface Props {
  anomalies: readonly Anomalie[];
  libelle: (chemin: string) => string;
  onChoisir: (chemin: string) => void;
}

export function ListeAnomalies({ anomalies, libelle, onChoisir }: Props) {
  if (anomalies.length === 0) return null;
  const triees = [...anomalies].sort((a, b) => (a.severite === b.severite ? 0 : a.severite === "BLOQUANTE" ? -1 : 1));
  return (
    <section className="ocr-anomalies" aria-label="Anomalies">
      <h3>{anomalies.length} point{anomalies.length > 1 ? "s" : ""} à vérifier</h3>
      <ul>
        {triees.map((a, i) => (
          <li key={`${a.code}-${a.champ ?? ""}-${i}`} className={a.severite === "BLOQUANTE" ? "ocr-bloquante" : "ocr-avertissement"}>
            {a.champ ? (
              <button type="button" className="ocr-lien" onClick={() => onChoisir(a.champ!)}>{libelle(a.champ)}</button>
            ) : null}
            <span>{a.message}</span>
            {a.attendu != null && a.lu != null && <small> (attendu {a.attendu}, lu {a.lu})</small>}
          </li>
        ))}
      </ul>
    </section>
  );
}
