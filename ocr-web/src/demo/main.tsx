/** Application de démonstration (développement) : `npm run dev`. */
import { StrictMode, useMemo, useState } from "react";
import { createRoot } from "react-dom/client";
import { ClientOCR } from "../api/client";
import { CaptureFacture } from "../capture/CaptureFacture";
import { EcranValidation } from "../validation/EcranValidation";
import { ListeDocuments } from "../validation/ListeDocuments";
import "../styles.css";

interface Reglages { api: string; societe: string; matricule: string }
const CLE = "ocr-demo-reglages";
const defaut: Reglages = { api: "http://127.0.0.1:8000/ocr/v1", societe: "", matricule: "" };

function App() {
  const [r, setR] = useState<Reglages>(() => ({ ...defaut, ...JSON.parse(localStorage.getItem(CLE) ?? "{}") }));
  const [vue, setVue] = useState<"deposer" | "liste" | { id: string }>("deposer");
  const client = useMemo(() => new ClientOCR({
    baseUrl: r.api,
    // Développement seulement (OCR_AUTH=entetes). En production : le jeton de l'application.
    entetes: () => ({ "X-Societe-Id": r.societe, ...(r.matricule ? { "X-Societe-Matricule": r.matricule } : {}) }),
  }), [r]);
  const maj = (k: keyof Reglages, v: string) => {
    const n = { ...r, [k]: v };
    setR(n);
    localStorage.setItem(CLE, JSON.stringify(n));
  };
  return (
    <div style={{ padding: 16, height: "100vh", display: "flex", flexDirection: "column", gap: 12, fontFamily: "system-ui" }}>
      <details>
        <summary>Réglages (démo)</summary>
        {(["api", "societe", "matricule"] as const).map((k) => (
          <label key={k} style={{ display: "block" }}>{k} <input value={r[k]} onChange={(e) => maj(k, e.target.value)} size={50} /></label>
        ))}
      </details>
      <nav style={{ display: "flex", gap: 8 }}>
        <button type="button" onClick={() => setVue("deposer")}>Déposer</button>
        <button type="button" onClick={() => setVue("liste")}>Factures</button>
      </nav>
      <main style={{ flex: 1, minHeight: 0 }}>
        {vue === "deposer" && <CaptureFacture client={client} onDepose={(d) => setVue({ id: d.id })} onDoublon={(id) => setVue({ id })} />}
        {vue === "liste" && <ListeDocuments client={client} onOuvrir={(id) => setVue({ id })} />}
        {typeof vue === "object" && <EcranValidation key={vue.id} client={client} documentId={vue.id} onFermer={() => setVue("liste")} />}
      </main>
    </div>
  );
}

createRoot(document.getElementById("racine")!).render(<StrictMode><App /></StrictMode>);
