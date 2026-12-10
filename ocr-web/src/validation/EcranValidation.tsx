import { useCallback, useEffect, useMemo, useState } from "react";
import { ErreurAPI, type ClientOCR } from "../api/client";
import { STATUTS_EN_TRAITEMENT, type Anomalie, type BBox, type BlocTexte, type DocumentDetail } from "../api/types";
import {
  anomaliesParChemin, ecrireChemin, equilibre, formulaireDepuisValeurs, libelleChemin,
  metasDepuisExtraction, valeursDepuisFormulaire, type Formulaire,
} from "../lib/chemins";
import { formaterDT, versMillimes } from "../lib/montants";
import { BandeauEquilibre } from "./BandeauEquilibre";
import { DialogueForcage } from "./DialogueForcage";
import { cadres as calculerCadres, etatChamp, type Suivi } from "./etatChamps";
import { FormulaireFacture, idChamp } from "./FormulaireFacture";
import { ListeAnomalies } from "./ListeAnomalies";
import { VisionneusePage } from "./VisionneusePage";
import { texteDansZone } from "./zones";

export interface PropsEcranValidation {
  client: ClientOCR;
  documentId: string;
  /** Seuil de confiance sous lequel un champ est rouge (identique au serveur). */
  seuil?: number;
  intervalleSondageMs?: number;
  onValide?: (doc: DocumentDetail) => void;
  onFermer?: () => void;
}

const LIBELLES_STATUT: Record<DocumentDetail["statut"], string> = {
  EN_ATTENTE_FICHIER: "Fichier attendu",
  EN_FILE: "En file d'attente",
  EN_COURS: "Lecture en cours",
  VALIDE_AUTO: "Lu automatiquement — à confirmer",
  A_VERIFIER: "À vérifier",
  VALIDE: "Validée",
  ERREUR: "Erreur de lecture",
};

const EDITABLES = new Set<DocumentDetail["statut"]>(["VALIDE_AUTO", "A_VERIFIER"]);

function message(e: unknown): string {
  if (e instanceof ErreurAPI) {
    if (e.status === 412) return "La facture a été modifiée par ailleurs : rechargez-la avant de continuer.";
    return e.message;
  }
  return "Erreur inattendue";
}

export function EcranValidation({
  client, documentId, seuil = 0.85, intervalleSondageMs = 2000, onValide, onFermer,
}: PropsEcranValidation) {
  const [doc, setDoc] = useState<DocumentDetail | null>(null);
  const [formulaire, setFormulaire] = useState<Formulaire | null>(null);
  const [anomalies, setAnomalies] = useState<Anomalie[]>([]);
  const [modifie, setModifie] = useState(false);
  const [suivi, setSuivi] = useState<{ confirmes: Set<string>; zones: Record<string, BBox> }>({ confirmes: new Set(), zones: {} });
  const [actif, setActif] = useState<string | null>(null);
  const [designation, setDesignation] = useState<string | null>(null);
  const [page, setPage] = useState(1);
  const [blocs, setBlocs] = useState<BlocTexte[] | null>(null);
  const [onglet, setOnglet] = useState<"image" | "formulaire">("formulaire");
  const [enCours, setEnCours] = useState(false);
  const [info, setInfo] = useState<{ type: "erreur" | "ok"; texte: string } | null>(null);
  const [forcage, setForcage] = useState<Anomalie[] | null>(null);

  const appliquer = useCallback((d: DocumentDetail) => {
    setDoc(d);
    setAnomalies(d.anomalies ?? []);
    setFormulaire(formulaireDepuisValeurs(d.correction ?? d.valeurs));
    setModifie(false);
    setSuivi({ confirmes: new Set(), zones: {} });
  }, []);

  const charger = useCallback(async () => {
    try {
      appliquer(await client.lire(documentId));
      setInfo(null);
    } catch (e) {
      setInfo({ type: "erreur", texte: message(e) });
    }
  }, [client, documentId, appliquer]);

  useEffect(() => {
    void charger();
  }, [charger]);

  // Sondage tant que le worker traite le document.
  useEffect(() => {
    if (!doc || !STATUTS_EN_TRAITEMENT.includes(doc.statut)) return;
    const t = setTimeout(() => void charger(), intervalleSondageMs);
    return () => clearTimeout(t);
  }, [doc, charger, intervalleSondageMs]);

  const metas = useMemo(() => metasDepuisExtraction(doc?.extraction), [doc?.extraction]);
  const parChemin = useMemo(() => anomaliesParChemin(anomalies), [anomalies]);
  const conversion = useMemo(() => (formulaire ? valeursDepuisFormulaire(formulaire) : null), [formulaire]);
  const eq = useMemo(() => (formulaire ? equilibre(formulaire) : null), [formulaire]);
  const suiviLu: Suivi = suivi;
  const listeCadres = useMemo(
    () => (formulaire ? calculerCadres(formulaire, metas, parChemin, suiviLu, seuil) : []),
    [formulaire, metas, parChemin, suiviLu, seuil],
  );

  if (!doc || !formulaire || !conversion || !eq) {
    return (
      <div className="ocr-ecran ocr-vide" aria-busy={!info}>
        {info ? <p className="ocr-erreur">{info.texte}</p> : "Chargement…"}
      </div>
    );
  }

  const editable = EDITABLES.has(doc.statut);
  const enTraitement = STATUTS_EN_TRAITEMENT.includes(doc.statut);

  const majFormulaire = (f: Formulaire) => {
    setFormulaire(f);
    setModifie(true);
  };

  const focaliser = (chemin: string) => {
    setActif(chemin);
    setOnglet("formulaire");
    requestAnimationFrame(() => document.getElementById(idChamp(chemin))?.focus({ preventScroll: false }));
  };

  const designer = async (chemin: string) => {
    if (designation === chemin) {
      setDesignation(null);
      return;
    }
    setDesignation(chemin);
    setActif(chemin);
    setOnglet("image");
    if (blocs == null) {
      try {
        setBlocs((await client.texteOcr(doc.id)).blocs);
      } catch {
        setBlocs([]);
      }
    }
  };

  const zoneTracee = (bbox: BBox) => {
    if (!designation) return;
    const chemin = designation;
    const texte = texteDansZone(blocs ?? [], bbox);
    setSuivi((s) => ({ ...s, zones: { ...s.zones, [chemin]: bbox } }));
    if (texte) {
      const montant = /total|fodec|tva|timbre|droit|retenue_source_montant|net|base_ht/.test(chemin) ? versMillimes(texte) : null;
      majFormulaire(ecrireChemin(formulaire, chemin, montant != null ? formaterDT(montant).replace(/ /g, " ") : texte));
    }
    setDesignation(null);
    focaliser(chemin);
  };

  const confirmer = (chemin: string) =>
    setSuivi((s) => ({ ...s, confirmes: new Set([...s.confirmes, chemin]) }));

  const enregistrer = async (): Promise<number | null> => {
    if (Object.keys(conversion.erreurs).length > 0) {
      setInfo({ type: "erreur", texte: "Corrigez les champs en erreur avant d'enregistrer." });
      const premier = Object.keys(conversion.erreurs)[0];
      if (premier) focaliser(premier);
      return null;
    }
    const r = await client.corriger(doc.id, doc.version, conversion.valeurs);
    setDoc({ ...doc, version: r.version, statut: r.statut, correction: conversion.valeurs });
    setAnomalies(r.anomalies);
    setModifie(false);
    return r.version;
  };

  const action = async (f: () => Promise<void>) => {
    setEnCours(true);
    setInfo(null);
    try {
      await f();
    } catch (e) {
      if (e instanceof ErreurAPI && e.status === 422 && (e.code === "ANOMALIES_BLOQUANTES" || e.code === "MOTIF_REQUIS")) {
        const liste = (e.details.anomalies as Anomalie[] | undefined) ?? anomalies;
        setAnomalies(liste);
        setForcage(liste);
      } else {
        setInfo({ type: "erreur", texte: message(e) });
      }
    } finally {
      setEnCours(false);
    }
  };

  const valider = (forcer = false, motif?: string) =>
    action(async () => {
      const version = modifie || doc.correction == null ? await enregistrer() : doc.version;
      if (version == null) return;
      const d = await client.valider(doc.id, version, { zones: suivi.zones, forcer, motif: motif ?? null });
      appliquer(d);
      setForcage(null);
      setInfo({ type: "ok", texte: "Facture validée." });
      onValide?.(d);
    });

  const bloquantes = anomalies.filter((a) => a.severite === "BLOQUANTE").length;

  return (
    <div className={`ocr-ecran ocr-onglet-${onglet}`}>
      <header className="ocr-entete">
        {onFermer && <button type="button" className="ocr-lien" onClick={onFermer}>← Retour</button>}
        <h2 title={doc.nom_fichier}>{doc.nom_fichier}</h2>
        <span className={`ocr-statut ocr-statut-${doc.statut}`}>{LIBELLES_STATUT[doc.statut]}</span>
        {doc.validation_forcee && <span className="ocr-statut ocr-statut-force" title={doc.motif_forcage ?? ""}>Validation forcée</span>}
      </header>

      <nav className="ocr-onglets" role="tablist">
        <button type="button" role="tab" aria-selected={onglet === "image"} onClick={() => setOnglet("image")}>Image</button>
        <button type="button" role="tab" aria-selected={onglet === "formulaire"} onClick={() => setOnglet("formulaire")}>
          Saisie{bloquantes > 0 ? ` (${bloquantes})` : ""}
        </button>
      </nav>

      {enTraitement && <p className="ocr-info" role="status">Lecture de la facture en cours…</p>}
      {doc.statut === "ERREUR" && <p className="ocr-erreur" role="alert">{doc.erreur ?? "La lecture a échoué."}</p>}
      {info && <p className={info.type === "erreur" ? "ocr-erreur" : "ocr-succes"} role={info.type === "erreur" ? "alert" : "status"}>{info.texte}</p>}

      <div className="ocr-volets">
        <div className="ocr-volet ocr-volet-image">
          {doc.pages.length > 0 ? (
            <VisionneusePage
              pages={doc.pages}
              page={page}
              onPage={setPage}
              cadres={listeCadres}
              actif={actif}
              onCadre={focaliser}
              urlAffichable={(u) => client.urlAffichable(u)}
              designation={designation}
              onZone={zoneTracee}
              libelle={libelleChemin}
            />
          ) : (
            <div className="ocr-vide">{enTraitement ? "Pages en préparation…" : "Aucune image"}</div>
          )}
        </div>
        <div className="ocr-volet ocr-volet-formulaire">
          <BandeauEquilibre e={eq} />
          <ListeAnomalies anomalies={anomalies} libelle={libelleChemin} onChoisir={focaliser} />
          <FormulaireFacture
            formulaire={formulaire}
            onChange={majFormulaire}
            metas={metas}
            anomalies={parChemin}
            erreurs={conversion.erreurs}
            etat={(c) => etatChamp(c, formulaire, metas, parChemin, suivi, seuil)}
            actif={actif}
            onFocus={setActif}
            onConfirmer={confirmer}
            onDesigner={(c) => void designer(c)}
            designation={designation}
            lectureSeule={!editable || enCours}
            lignesIncoherentes={eq.lignesIncoherentes}
          />
        </div>
      </div>

      <footer className="ocr-actions ocr-pied">
        {editable && (
          <>
            <button type="button" disabled={!modifie || enCours} onClick={() => void action(async () => { await enregistrer(); })}>
              Enregistrer
            </button>
            <button type="button" className="ocr-principal" disabled={enCours} onClick={() => void valider()}>
              Valider la facture
            </button>
          </>
        )}
        {doc.statut === "VALIDE" && (
          <button type="button" disabled={enCours} onClick={() => void action(async () => appliquer(await client.rouvrir(doc.id, doc.version)))}>
            Rouvrir
          </button>
        )}
        {(doc.statut === "ERREUR" || editable) && (
          <button type="button" disabled={enCours} onClick={() => void action(async () => appliquer(await client.relancer(doc.id, doc.version)))}>
            Relancer la lecture
          </button>
        )}
        {info?.texte.includes("rechargez") && <button type="button" onClick={() => void charger()}>Recharger</button>}
      </footer>

      {forcage && (
        <DialogueForcage
          anomalies={forcage}
          enCours={enCours}
          onAnnuler={() => setForcage(null)}
          onConfirmer={(motif) => void valider(true, motif)}
        />
      )}
    </div>
  );
}
