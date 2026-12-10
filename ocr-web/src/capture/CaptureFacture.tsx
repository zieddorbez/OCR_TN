import { useEffect, useRef, useState } from "react";
import { ErreurAPI, type ClientOCR, type ProgressionDepot } from "../api/client";
import type { DocumentDetail } from "../api/types";
import { decoderImage } from "../lib/image";
import { Recadrage } from "./Recadrage";
import { estNatif, mimeAccepte, photographier, type FichierChoisi } from "./sources";

interface Props {
  client: ClientOCR;
  /** Taille maximale acceptée par l'API (OCR_TAILLE_MAX_MO). */
  tailleMaxMo?: number;
  onDepose: (doc: DocumentDetail) => void;
  /** Fichier déjà déposé (même empreinte) : ouvrir le document existant. */
  onDoublon?: (documentId: string) => void;
}

const ETAPES: Record<ProgressionDepot["etape"], string> = {
  empreinte: "Préparation…",
  declaration: "Déclaration…",
  envoi: "Envoi",
  confirmation: "Mise en file de lecture…",
};

export function CaptureFacture({ client, tailleMaxMo = 20, onDepose, onDoublon }: Props) {
  const [natif, setNatif] = useState(false);
  const [aRecadrer, setARecadrer] = useState<{ image: ImageBitmap; nom: string } | null>(null);
  const [progression, setProgression] = useState<ProgressionDepot | null>(null);
  const [erreur, setErreur] = useState<string | null>(null);
  const [doublon, setDoublon] = useState<string | null>(null);
  const entree = useRef<HTMLInputElement>(null);

  useEffect(() => {
    void estNatif().then(setNatif);
  }, []);
  useEffect(() => () => aRecadrer?.image.close(), [aRecadrer]);

  const envoyer = async (f: FichierChoisi) => {
    setErreur(null);
    setDoublon(null);
    const mime = mimeAccepte({ type: f.mime, name: f.nom });
    if (!mime) {
      setErreur("Format non accepté : PDF, JPEG, PNG, HEIC, WebP ou TIFF.");
      return;
    }
    if (f.blob.size > tailleMaxMo * 1024 * 1024) {
      setErreur(`Fichier trop volumineux (maximum ${tailleMaxMo} Mo).`);
      return;
    }
    try {
      const doc = await client.deposer(f.blob, f.nom, mime, setProgression);
      onDepose(doc);
    } catch (e) {
      if (e instanceof ErreurAPI && e.code === "FICHIER_DEJA_DEPOSE") {
        const id = String(e.details.document_id ?? "");
        setDoublon(id || null);
        setErreur("Cette facture a déjà été déposée.");
      } else {
        setErreur(e instanceof ErreurAPI ? e.message : "Envoi impossible, vérifiez la connexion.");
      }
    } finally {
      setProgression(null);
    }
  };

  /** Image : recadrage d'abord ; PDF (ou image non décodable, ex. HEIC) : envoi direct. */
  const traiter = async (f: FichierChoisi) => {
    if (f.mime === "application/pdf" || f.nom.toLowerCase().endsWith(".pdf")) return envoyer(f);
    try {
      setARecadrer({ image: await decoderImage(f.blob), nom: f.nom });
    } catch {
      await envoyer(f); // HEIC sur un navigateur qui ne le décode pas : le serveur le lit.
    }
  };

  const natifPhoto = async (source: "camera" | "galerie") => {
    setErreur(null);
    try {
      const f = await photographier(source);
      if (f) await traiter(f);
    } catch (e) {
      setErreur((e as Error).message);
    }
  };

  if (aRecadrer) {
    return (
      <Recadrage
        image={aRecadrer.image}
        onAnnuler={() => setARecadrer(null)}
        onValider={(jpeg) => {
          const nom = aRecadrer.nom.replace(/\.[^.]+$/, "") + ".jpg";
          setARecadrer(null);
          void envoyer({ blob: jpeg, nom, mime: "image/jpeg" });
        }}
      />
    );
  }

  const occupe = progression !== null;
  return (
    <div className="ocr-capture">
      <div className="ocr-actions">
        {natif ? (
          <>
            <button type="button" className="ocr-principal" disabled={occupe} onClick={() => void natifPhoto("camera")}>📷 Photographier</button>
            <button type="button" disabled={occupe} onClick={() => void natifPhoto("galerie")}>Galerie</button>
            <button type="button" disabled={occupe} onClick={() => entree.current?.click()}>PDF…</button>
          </>
        ) : (
          <button type="button" className="ocr-principal" disabled={occupe} onClick={() => entree.current?.click()}>
            Choisir une facture (PDF ou photo)
          </button>
        )}
      </div>
      <input
        ref={entree}
        type="file"
        hidden
        data-testid="ocr-fichier"
        accept={natif ? "application/pdf" : "application/pdf,image/*"}
        capture={natif ? undefined : "environment"}
        onChange={(e) => {
          const f = e.target.files?.[0];
          e.target.value = "";
          if (f) void traiter({ blob: f, nom: f.name, mime: f.type });
        }}
      />
      {progression && (
        <div className="ocr-progression" role="status">
          <span>{ETAPES[progression.etape]}{progression.etape === "envoi" ? ` ${Math.round(progression.fraction * 100)} %` : ""}</span>
          <progress max={1} value={progression.etape === "envoi" ? progression.fraction : undefined} />
        </div>
      )}
      {erreur && (
        <p className="ocr-erreur" role="alert">
          {erreur}{" "}
          {doublon && onDoublon && <button type="button" className="ocr-lien" onClick={() => onDoublon(doublon)}>Ouvrir la facture existante</button>}
        </p>
      )}
    </div>
  );
}
