import { formaterDT } from "../lib/montants";
import type { Equilibre } from "../lib/chemins";

export function BandeauEquilibre({ e }: { e: Equilibre }) {
  if (e.calcule == null) {
    return (
      <div className="ocr-equilibre ocr-doute" role="status">
        Équilibre incalculable : Total HT, TVA et Total TTC sont nécessaires.
      </div>
    );
  }
  return (
    <div className={`ocr-equilibre ${e.ok ? "ocr-valide" : "ocr-doute"}`} role="status" data-ok={e.ok}>
      <span>HT + FODEC + TVA + droits + timbre = <strong>{formaterDT(e.calcule)}</strong></span>
      <span>TTC lu : <strong>{formaterDT(e.ttc)}</strong></span>
      <span>{e.ok ? "✓ équilibrée" : `Écart : ${formaterDT(e.ecart)} DT`}</span>
    </div>
  );
}
