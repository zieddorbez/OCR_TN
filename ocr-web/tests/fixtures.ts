import type { DocumentDetail, FactureExtraite } from "../src/api/types";

const champ = (valeur: string, confiance: number, y: number, source = "PDF_NATIF" as const) => ({
  valeur, confiance, source, bbox: { page: 1, x0: 0.6, y0: y, x1: 0.8, y1: y + 0.02 }, texte_brut: valeur,
});

export function extraction(): FactureExtraite {
  return {
    type_document: null,
    devise: "TND",
    fournisseur_raison_sociale: champ("STE ALPHA SARL", 0.95, 0.05),
    fournisseur_matricule: champ("1234567ABM000", 0.97, 0.08),
    fournisseur_rne: null,
    client_matricule: null,
    numero_facture: champ("F-2026-001", 0.96, 0.11),
    date_facture: champ("2026-11-15", 0.93, 0.14),
    date_echeance: null,
    lignes_tva: [
      { taux: champ("19.00", 0.95, 0.6), base_ht: champ("1000.000", 0.95, 0.62), montant_tva: champ("190.000", 0.6, 0.64) },
    ],
    total_ht: champ("1000.000", 0.95, 0.7),
    fodec: null,
    total_tva: champ("190.000", 0.94, 0.73),
    droit_consommation: null,
    timbre_fiscal: champ("1.000", 0.92, 0.76),
    total_ttc: champ("1191.000", 0.95, 0.79),
    retenue_source_taux: null,
    retenue_source_montant: null,
    net_a_payer: null,
  } as unknown as FactureExtraite;
}

export function documentDetail(sur: Partial<DocumentDetail> = {}): DocumentDetail {
  const e = extraction();
  return {
    id: "11111111-1111-4111-8111-111111111111",
    statut: "A_VERIFIER",
    nom_fichier: "facture.pdf",
    cree_le: "2026-12-01T10:00:00Z",
    fournisseur_matricule: "1234567ABM000",
    numero_facture: "F-2026-001",
    date_facture: "2026-11-15",
    total_ttc: "1191.000",
    confiance_min: "0.600",
    nb_anomalies: 1,
    version: 3,
    mime_type: "application/pdf",
    taille_octets: 1000,
    nb_pages: 1,
    tentatives: 1,
    erreur: null,
    anomalies: [
      { code: "CONFIANCE_FAIBLE", severite: "AVERTISSEMENT", champ: "lignes_tva.19.montant_tva", message: "Confiance faible", attendu: null, lu: null },
    ],
    extraction: e,
    correction: null,
    valeurs: {
      type_document: "FACTURE", devise: "TND",
      fournisseur_raison_sociale: "STE ALPHA SARL", fournisseur_matricule: "1234567ABM000", fournisseur_rne: null,
      client_matricule: null, numero_facture: "F-2026-001", date_facture: "2026-11-15", date_echeance: null,
      lignes_tva: [{ taux: "19.00", base_ht: "1000.000", montant_tva: "190.000" }],
      total_ht: "1000.000", fodec: null, total_tva: "190.000", droit_consommation: null,
      timbre_fiscal: "1.000", total_ttc: "1191.000", retenue_source_taux: null, retenue_source_montant: null, net_a_payer: null,
    },
    pages: [{ numero: 1, largeur_px: 2480, hauteur_px: 3508, source_texte: "PDF_NATIF", url_image: "https://s3.example/p1.jpg" }],
    url_original: null,
    valide_le: null,
    valide_par: null,
    validation_forcee: false,
    motif_forcage: null,
    ...sur,
  } as DocumentDetail;
}
