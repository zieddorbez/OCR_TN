import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { ErreurAPI, type ClientOCR } from "../src/api/client";
import type { DocumentDetail } from "../src/api/types";
import { EcranValidation } from "../src/validation/EcranValidation";
import { documentDetail } from "./fixtures";

function clientFactice(doc: DocumentDetail) {
  return {
    lire: vi.fn(async () => doc),
    texteOcr: vi.fn(async () => ({ blocs: [] })),
    urlAffichable: vi.fn(async (u: string) => u),
    corriger: vi.fn(async (_id: string, version: number) => ({ statut: "A_VERIFIER", anomalies: [], ecart_ttc: "0.000", version: version + 1 })),
    valider: vi.fn(async () => ({ ...doc, statut: "VALIDE" as const, version: doc.version + 2 })),
    rouvrir: vi.fn(),
    relancer: vi.fn(),
  };
}

const rendu = (doc = documentDetail()) => {
  const c = clientFactice(doc);
  render(<EcranValidation client={c as unknown as ClientOCR} documentId={doc.id} />);
  return c;
};

const cadre = (chemin: string) => document.querySelector(`rect[data-chemin="${chemin}"]`);

it("cadres rouges sous le seuil, verts au-dessus ; confirmer passe au vert", async () => {
  rendu();
  await screen.findByDisplayValue("1 191,000");
  expect(cadre("total_ttc")).toHaveAttribute("data-etat", "valide");
  expect(cadre("lignes_tva.19.montant_tva")).toHaveAttribute("data-etat", "doute");
  await userEvent.click(screen.getByRole("button", { name: /Confirmer Montant TVA/ }));
  expect(cadre("lignes_tva.19.montant_tva")).toHaveAttribute("data-etat", "valide");
});

it("clic sur un cadre : le champ correspondant reçoit le focus", async () => {
  rendu();
  await screen.findByDisplayValue("1 191,000");
  fireEvent.click(cadre("total_ttc")!);
  await waitFor(() => expect(screen.getByLabelText(/^Total TTC/)).toHaveFocus());
});

it("équilibre recalculé en direct et correction verte", async () => {
  rendu();
  const ttc = await screen.findByDisplayValue("1 191,000");
  expect(screen.getAllByRole("status").some((s) => s.dataset.ok === "true")).toBe(true);
  await userEvent.clear(ttc);
  await userEvent.type(ttc, "1200");
  expect(await screen.findByText(/Écart : −9,000 DT/)).toBeInTheDocument();
  expect(cadre("total_ttc")).toHaveAttribute("data-etat", "valide"); // corrigé par le comptable
});

it("422 anomalies bloquantes : dialogue de forçage avec motif", async () => {
  const doc = documentDetail();
  const c = rendu(doc);
  const bloquante = { code: "EQUILIBRE_TTC", severite: "BLOQUANTE", champ: "total_ttc", message: "Écart TTC", attendu: null, lu: null };
  c.valider
    .mockRejectedValueOnce(new ErreurAPI(422, "ANOMALIES_BLOQUANTES", "Anomalies", { anomalies: [bloquante] }))
    .mockResolvedValueOnce({ ...doc, statut: "VALIDE", validation_forcee: true, motif_forcage: "Accord fournisseur" });
  await screen.findByDisplayValue("1 191,000");
  await userEvent.click(screen.getByRole("button", { name: "Valider la facture" }));
  const dialogue = await screen.findByRole("dialog");
  const bouton = within(dialogue).getByRole("button", { name: "Valider quand même" });
  expect(bouton).toBeDisabled();
  await userEvent.type(within(dialogue).getByLabelText(/Motif/), "Accord fournisseur");
  await userEvent.click(bouton);
  await waitFor(() => expect(c.valider).toHaveBeenCalledTimes(2));
  expect((c.valider.mock.calls as unknown[][])[1]).toEqual([doc.id, 4, expect.objectContaining({ forcer: true, motif: "Accord fournisseur" })]);
  expect(await screen.findByText("Facture validée.")).toBeInTheDocument();
});

it("valider envoie la correction puis les zones avec la nouvelle version", async () => {
  const doc = documentDetail();
  const c = rendu(doc);
  await screen.findByDisplayValue("1 191,000");
  await userEvent.click(screen.getByRole("button", { name: "Valider la facture" }));
  await waitFor(() => expect(c.valider).toHaveBeenCalled());
  expect(c.corriger).toHaveBeenCalledWith(doc.id, 3, doc.valeurs);
  expect((c.valider.mock.calls as unknown[][])[0]![1]).toBe(4);
});

it("lecture seule quand le document est validé", async () => {
  rendu(documentDetail({ statut: "VALIDE" }));
  expect(await screen.findByDisplayValue("1 191,000")).toHaveAttribute("readonly");
  expect(screen.queryByRole("button", { name: "Valider la facture" })).toBeNull();
  expect(screen.getByRole("button", { name: "Rouvrir" })).toBeInTheDocument();
});

it("sonde tant que la lecture est en cours", async () => {
  const enCours = documentDetail({ statut: "EN_COURS", pages: [], extraction: null, valeurs: null, anomalies: [] });
  const c = clientFactice(enCours);
  c.lire.mockResolvedValueOnce(enCours).mockResolvedValue(documentDetail());
  render(<EcranValidation client={c as unknown as ClientOCR} documentId={enCours.id} intervalleSondageMs={10} />);
  expect(await screen.findByText(/Lecture de la facture en cours/)).toBeInTheDocument();
  expect(await screen.findByDisplayValue("1 191,000")).toBeInTheDocument();
});
