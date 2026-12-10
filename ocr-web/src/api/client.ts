/**
 * Client de l'API OCR (fetch). L'authentification reste celle de l'application
 * comptable : `entetes()` fournit le jeton (ou X-Societe-Id en développement).
 */
import { sha256Hex } from "../lib/sha256";
import type {
  BlocTexte,
  CorpsValidation,
  CreationReponse,
  DocumentDetail,
  FactureValeurs,
  MimeAccepte,
  PageDocuments,
  ResultatRevalidation,
  StatutDocument,
} from "./types";

export interface OptionsClient {
  /** Ex. "https://compta.example.tn/ocr/v1" */
  baseUrl: string;
  entetes?: () => Record<string, string> | Promise<Record<string, string>>;
  fetch?: typeof fetch;
  /** Envoi du fichier avec progression (remplaçable dans les tests). */
  envoyerFichier?: EnvoiFichier;
}

export type EnvoiFichier = (req: {
  url: string;
  methode: "PUT";
  entetes: Record<string, string>;
  corps: Blob | FormData;
  onProgression?: (fraction: number) => void;
}) => Promise<{ status: number; texte: string }>;

/** Erreur de l'API : `{"detail": {"code", "message", …}}`. */
export class ErreurAPI extends Error {
  constructor(
    readonly status: number,
    readonly code: string,
    message: string,
    readonly details: Record<string, unknown> = {},
  ) {
    super(message);
    this.name = "ErreurAPI";
  }
}

export interface ProgressionDepot {
  etape: "empreinte" | "declaration" | "envoi" | "confirmation";
  fraction: number;
}

export const envoyerParXHR: EnvoiFichier = ({ url, methode, entetes, corps, onProgression }) =>
  new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open(methode, url);
    for (const [k, v] of Object.entries(entetes)) xhr.setRequestHeader(k, v);
    xhr.upload.onprogress = (e) => {
      if (e.lengthComputable) onProgression?.(e.loaded / e.total);
    };
    xhr.onload = () => resolve({ status: xhr.status, texte: xhr.responseText });
    xhr.onerror = () => reject(new ErreurAPI(0, "RESEAU", "Connexion perdue pendant l'envoi"));
    xhr.send(corps);
  });

export class ClientOCR {
  private readonly base: string;
  private readonly f: typeof fetch;
  private readonly envoyer: EnvoiFichier;

  constructor(private readonly options: OptionsClient) {
    this.base = options.baseUrl.replace(/\/$/, "");
    this.f = options.fetch ?? globalThis.fetch.bind(globalThis);
    this.envoyer = options.envoyerFichier ?? envoyerParXHR;
  }

  private async entetes(supplement: Record<string, string> = {}) {
    return { ...(await this.options.entetes?.()), ...supplement };
  }

  private async requete<T>(
    chemin: string,
    init: RequestInit & { version?: number; json?: unknown } = {},
  ): Promise<T> {
    const { version, json, ...reste } = init;
    const supplement: Record<string, string> = {};
    if (version !== undefined) supplement["If-Match"] = `"${version}"`;
    if (json !== undefined) supplement["Content-Type"] = "application/json";
    const reponse = await this.f(`${this.base}${chemin}`, {
      ...reste,
      headers: await this.entetes(supplement),
      body: json !== undefined ? JSON.stringify(json) : reste.body,
    });
    if (!reponse.ok) throw await versErreur(reponse);
    if (reponse.status === 204) return undefined as T;
    return (await reponse.json()) as T;
  }

  // --- lecture ---------------------------------------------------------------------

  lister(params: { statut?: StatutDocument[]; limite?: number; curseur?: string | null } = {}) {
    const q = new URLSearchParams();
    params.statut?.forEach((s) => q.append("statut", s));
    if (params.limite) q.set("limite", String(params.limite));
    if (params.curseur) q.set("curseur", params.curseur);
    return this.requete<PageDocuments>(`/documents?${q}`);
  }

  compteurs() {
    return this.requete<Partial<Record<StatutDocument, number>>>("/documents/compteurs");
  }

  lire(id: string) {
    return this.requete<DocumentDetail>(`/documents/${id}`);
  }

  texteOcr(id: string) {
    return this.requete<{ blocs: BlocTexte[] }>(`/documents/${id}/ocr`);
  }

  /**
   * URL affichable dans <img>. Une URL présignée (S3) s'utilise telle quelle ;
   * une URL de l'API (stockage local) exige nos en-têtes : on la charge en blob.
   */
  async urlAffichable(url: string): Promise<string> {
    if (!url.includes("/ocr/v1/") && !url.startsWith(this.base)) return url;
    const reponse = await this.f(url, { headers: await this.entetes() });
    if (!reponse.ok) throw await versErreur(reponse);
    return URL.createObjectURL(await reponse.blob());
  }

  // --- actions ---------------------------------------------------------------------

  corriger(id: string, version: number, valeurs: FactureValeurs) {
    return this.requete<ResultatRevalidation>(`/documents/${id}/correction`, {
      method: "PUT", version, json: { valeurs },
    });
  }

  valider(id: string, version: number, corps: Partial<CorpsValidation>) {
    return this.requete<DocumentDetail>(`/documents/${id}/valider`, { method: "POST", version, json: corps });
  }

  rouvrir(id: string, version: number) {
    return this.requete<DocumentDetail>(`/documents/${id}/rouvrir`, { method: "POST", version });
  }

  relancer(id: string, version: number, useLlm = false) {
    return this.requete<DocumentDetail>(`/documents/${id}/relancer`, {
      method: "POST", version, json: { use_llm: useLlm },
    });
  }

  supprimer(id: string, version: number) {
    return this.requete<void>(`/documents/${id}`, { method: "DELETE", version });
  }

  /**
   * Dépôt complet : empreinte SHA-256 -> déclaration -> envoi direct au
   * stockage (URL présignée, somme signée) ou via l'API -> confirmation.
   * Un fichier déjà déposé lève ErreurAPI(409, "FICHIER_DEJA_DEPOSE") avec
   * `details.document_id`.
   */
  async deposer(
    fichier: Blob,
    nom: string,
    mime: MimeAccepte,
    onProgression?: (p: ProgressionDepot) => void,
  ): Promise<DocumentDetail> {
    onProgression?.({ etape: "empreinte", fraction: 0 });
    const sha256 = await sha256Hex(fichier);
    onProgression?.({ etape: "declaration", fraction: 0 });
    const creation = await this.requete<CreationReponse>("/documents", {
      method: "POST",
      json: { nom_fichier: nom, mime_type: mime, taille_octets: fichier.size, sha256 },
    });
    const id = creation.document.id;
    const progression = (fraction: number) => onProgression?.({ etape: "envoi", fraction });

    if (creation.depot) {
      const r = await this.envoyer({
        url: creation.depot.url, methode: "PUT", entetes: creation.depot.entetes,
        corps: fichier, onProgression: progression,
      });
      if (r.status >= 300) {
        throw new ErreurAPI(r.status, "DEPOT_REFUSE", "Le stockage a refusé le fichier (altéré ou lien expiré)");
      }
      onProgression?.({ etape: "confirmation", fraction: 1 });
      return this.requete<DocumentDetail>(`/documents/${id}/depot-termine`, { method: "POST" });
    }
    // Stockage sans URL présignée : envoi multipart à l'API.
    const form = new FormData();
    form.append("fichier", fichier, nom);
    const r = await this.envoyer({
      url: `${this.base}/documents/${id}/fichier`, methode: "PUT",
      entetes: await this.entetes(), corps: form, onProgression: progression,
    });
    if (r.status >= 300) throw erreurDepuisTexte(r.status, r.texte);
    onProgression?.({ etape: "confirmation", fraction: 1 });
    return JSON.parse(r.texte) as DocumentDetail;
  }
}

function erreurDepuisTexte(status: number, texte: string): ErreurAPI {
  try {
    const detail = (JSON.parse(texte) as { detail?: unknown }).detail;
    if (detail && typeof detail === "object" && !Array.isArray(detail)) {
      const d = detail as Record<string, unknown>;
      return new ErreurAPI(status, String(d.code ?? "ERREUR"), String(d.message ?? "Erreur"), d);
    }
    if (Array.isArray(detail)) return new ErreurAPI(status, "REQUETE_INVALIDE", "Données refusées par le serveur", { erreurs: detail });
  } catch {
    /* corps non JSON */
  }
  return new ErreurAPI(status, `HTTP_${status}`, status >= 500 ? "Service indisponible, réessayez" : "Requête refusée");
}

async function versErreur(reponse: Response): Promise<ErreurAPI> {
  return erreurDepuisTexte(reponse.status, await reponse.text());
}
