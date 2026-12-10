import type { BBox, BlocTexte } from "../api/types";

/** Texte OCR contenu dans une zone tracée (centre des blocs), dans l'ordre de lecture. */
export function texteDansZone(blocs: readonly BlocTexte[], zone: BBox): string {
  return blocs
    .filter((b) => {
      if (b.page !== zone.page) return false;
      const cx = (b.bbox.x0 + b.bbox.x1) / 2;
      const cy = (b.bbox.y0 + b.bbox.y1) / 2;
      return cx >= zone.x0 && cx <= zone.x1 && cy >= zone.y0 && cy <= zone.y1;
    })
    .sort((a, b) => (Math.abs(a.bbox.y0 - b.bbox.y0) > 0.01 ? a.bbox.y0 - b.bbox.y0 : a.bbox.x0 - b.bbox.x0))
    .map((b) => b.texte.trim())
    .join(" ")
    .trim();
}
