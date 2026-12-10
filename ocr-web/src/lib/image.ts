/** Recadrage / rotation / réduction d'une photo avant envoi (canvas, sans dépendance). */

export interface Rect {
  x: number; // pixels de l'image source (orientation EXIF appliquée)
  y: number;
  l: number;
  h: number;
}

/** Côté maximal envoyé : ~A4 à 300 DPI, comme la limite du worker. */
export const COTE_MAX = 3508;

export async function decoderImage(fichier: Blob): Promise<ImageBitmap> {
  // `from-image` applique l'orientation EXIF (photos de téléphone).
  return createImageBitmap(fichier, { imageOrientation: "from-image" });
}

export function dimensionsSortie(rect: Rect, rotation: number, coteMax = COTE_MAX) {
  const tourne = rotation % 180 !== 0;
  const l = tourne ? rect.h : rect.l;
  const h = tourne ? rect.l : rect.h;
  const echelle = Math.min(1, coteMax / Math.max(l, h));
  return { largeur: Math.round(l * echelle), hauteur: Math.round(h * echelle), echelle };
}

export async function recadrer(
  image: ImageBitmap,
  rect: Rect,
  rotation: 0 | 90 | 180 | 270,
  qualite = 0.9,
): Promise<Blob> {
  const { largeur, hauteur, echelle } = dimensionsSortie(rect, rotation);
  const canvas = document.createElement("canvas");
  canvas.width = largeur;
  canvas.height = hauteur;
  const ctx = canvas.getContext("2d");
  if (!ctx) throw new Error("Canvas indisponible");
  ctx.fillStyle = "#fff";
  ctx.fillRect(0, 0, largeur, hauteur);
  ctx.imageSmoothingQuality = "high";
  ctx.translate(largeur / 2, hauteur / 2);
  ctx.rotate((rotation * Math.PI) / 180);
  const l = rect.l * echelle;
  const h = rect.h * echelle;
  ctx.drawImage(image, rect.x, rect.y, rect.l, rect.h, -l / 2, -h / 2, l, h);
  return new Promise((resolve, reject) =>
    canvas.toBlob((b) => (b ? resolve(b) : reject(new Error("Encodage JPEG impossible"))), "image/jpeg", qualite),
  );
}

export type Rotation = 0 | 90 | 180 | 270;

/** Rectangle relatif tracé sur l'aperçu TOURNÉ -> rectangle en pixels de la source. */
export function rectSource(
  r: { x0: number; y0: number; x1: number; y1: number },
  rotation: Rotation,
  largeur: number,
  hauteur: number,
): Rect {
  const { x0, y0, x1, y1 } = r;
  const [a, b, c, d] =
    rotation === 0 ? [x0, y0, x1, y1]
      : rotation === 90 ? [y0, 1 - x1, y1, 1 - x0]
        : rotation === 180 ? [1 - x1, 1 - y1, 1 - x0, 1 - y0]
          : [1 - y1, x0, 1 - y0, x1];
  return { x: a * largeur, y: b * hauteur, l: (c - a) * largeur, h: (d - b) * hauteur };
}
