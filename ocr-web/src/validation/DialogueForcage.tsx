import { useEffect, useRef, useState } from "react";
import type { Anomalie } from "../api/types";

interface Props {
  anomalies: readonly Anomalie[];
  onConfirmer: (motif: string) => void;
  onAnnuler: () => void;
  enCours: boolean;
}

/** Validation malgré des anomalies bloquantes : motif obligatoire (tracé, audit). */
export function DialogueForcage({ anomalies, onConfirmer, onAnnuler, enCours }: Props) {
  const [motif, setMotif] = useState("");
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const d = ref.current;
    if (d && !d.open) d.showModal?.();
    if (d && !d.showModal) d.setAttribute("open", "");
  }, []);
  const valide = motif.trim().length >= 5;
  return (
    <dialog ref={ref} className="ocr-dialogue" aria-labelledby="ocr-forcage-titre" onCancel={(e) => { e.preventDefault(); onAnnuler(); }}>
      <form method="dialog" onSubmit={(e) => { e.preventDefault(); if (valide) onConfirmer(motif.trim()); }}>
        <h3 id="ocr-forcage-titre">Valider malgré les anomalies ?</h3>
        <ul>
          {anomalies.filter((a) => a.severite === "BLOQUANTE").map((a, i) => <li key={i}>{a.message}</li>)}
        </ul>
        <label htmlFor="ocr-motif">Motif (obligatoire, conservé pour l'audit)</label>
        <textarea id="ocr-motif" value={motif} onChange={(e) => setMotif(e.target.value)} rows={3} minLength={5} required />
        <div className="ocr-actions">
          <button type="button" onClick={onAnnuler}>Annuler</button>
          <button type="submit" className="ocr-danger" disabled={!valide || enCours}>Valider quand même</button>
        </div>
      </form>
    </dialog>
  );
}
