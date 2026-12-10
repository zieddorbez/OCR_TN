/**
 * Sources du fichier : appareil photo natif (Capacitor) ou sélecteur web.
 * Capacitor est OPTIONNEL : chargé dynamiquement, absent en navigateur pur.
 */
export interface FichierChoisi {
  blob: Blob;
  nom: string;
  mime: string;
}

export async function estNatif(): Promise<boolean> {
  try {
    const { Capacitor } = await import("@capacitor/core");
    return Capacitor.isNativePlatform();
  } catch {
    return false;
  }
}

async function versFichier(webPath: string, type: string | undefined, nom: string): Promise<FichierChoisi> {
  const blob = await (await fetch(webPath)).blob();
  const mime = blob.type || (type ? `image/${type}` : "image/jpeg");
  return { blob, nom, mime };
}

/** Photo via l'appareil natif. `null` si l'utilisateur annule. */
export async function photographier(source: "camera" | "galerie"): Promise<FichierChoisi | null> {
  const { Camera } = await import("@capacitor/camera");
  const perm = await Camera.checkPermissions();
  const cle = source === "camera" ? "camera" : "photos";
  if (perm[cle] !== "granted" && perm[cle] !== "limited") {
    const demande = await Camera.requestPermissions({ permissions: [cle] });
    if (demande[cle] !== "granted" && demande[cle] !== "limited") {
      throw new Error(source === "camera" ? "Accès à l'appareil photo refusé" : "Accès aux photos refusé");
    }
  }
  const horodatage = new Date().toISOString().replace(/[:.]/g, "-");
  try {
    if (source === "camera") {
      const r = await Camera.takePhoto({ quality: 90, targetWidth: 3508, targetHeight: 3508, correctOrientation: true });
      if (!r.webPath) return null;
      return versFichier(r.webPath, undefined, `facture-${horodatage}.jpg`);
    }
    const r = await Camera.chooseFromGallery({ quality: 90, targetWidth: 3508, targetHeight: 3508, correctOrientation: true, limit: 1 });
    const m = r.results[0];
    if (!m?.webPath) return null;
    return versFichier(m.webPath, undefined, `facture-${horodatage}.jpg`);
  } catch (e) {
    if (/cancel/i.test(String((e as Error)?.message ?? e))) return null;
    throw e;
  }
}

/** Type MIME accepté par l'API, déduit du type ou de l'extension. */
export function mimeAccepte(f: { type: string; name?: string }): "application/pdf" | "image/jpeg" | "image/png" | "image/heic" | "image/webp" | "image/tiff" | null {
  const t = f.type.toLowerCase();
  const ext = f.name?.split(".").pop()?.toLowerCase() ?? "";
  if (t === "application/pdf" || ext === "pdf") return "application/pdf";
  if (t === "image/jpeg" || ["jpg", "jpeg"].includes(ext)) return "image/jpeg";
  if (t === "image/png" || ext === "png") return "image/png";
  if (t === "image/heic" || t === "image/heif" || ["heic", "heif"].includes(ext)) return "image/heic";
  if (t === "image/webp" || ext === "webp") return "image/webp";
  if (t === "image/tiff" || ["tif", "tiff"].includes(ext)) return "image/tiff";
  return null;
}
