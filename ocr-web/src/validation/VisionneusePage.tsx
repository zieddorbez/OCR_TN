import { useEffect, useRef, useState, type PointerEvent as PE } from "react";
import type { BBox } from "../api/types";
import type { Cadre } from "./etatChamps";

export interface PageAffichee {
  numero: number;
  largeur_px: number;
  hauteur_px: number;
  url_image: string;
}

interface Props {
  pages: readonly PageAffichee[];
  page: number;
  onPage: (n: number) => void;
  cadres: readonly Cadre[];
  actif: string | null;
  onCadre: (chemin: string) => void;
  /** Résout l'URL affichable (blob authentifié ou URL présignée). */
  urlAffichable: (url: string) => Promise<string>;
  /** Mode « désigner la zone » : le prochain rectangle tracé est renvoyé. */
  designation: string | null;
  onZone: (bbox: BBox) => void;
  libelle: (chemin: string) => string;
}

const ZOOMS = [1, 1.5, 2, 3] as const;

export function VisionneusePage(p: Props) {
  const page = p.pages.find((x) => x.numero === p.page) ?? p.pages[0];
  const [src, setSrc] = useState<string | null>(null);
  const [erreur, setErreur] = useState<string | null>(null);
  const [zoom, setZoom] = useState(0);
  const [trace, setTrace] = useState<{ x0: number; y0: number; x1: number; y1: number } | null>(null);
  const svg = useRef<SVGSVGElement>(null);
  const conteneur = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!page) return;
    let annule = false;
    let objet: string | null = null;
    setSrc(null);
    setErreur(null);
    p.urlAffichable(page.url_image).then(
      (u) => {
        if (u.startsWith("blob:")) objet = u;
        if (annule) {
          if (objet) URL.revokeObjectURL(objet);
        } else setSrc(u);
      },
      () => !annule && setErreur("Image indisponible"),
    );
    return () => {
      annule = true;
      if (objet) URL.revokeObjectURL(objet);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [page?.url_image]);

  // Champ actif : faire défiler jusqu'à son cadre.
  useEffect(() => {
    if (!p.actif) return;
    const c = p.cadres.find((x) => x.chemin === p.actif);
    if (!c) return;
    if (c.bbox.page !== p.page) {
      p.onPage(c.bbox.page);
      return;
    }
    const el = conteneur.current;
    if (!el) return;
    const zone = el.firstElementChild as HTMLElement | null;
    if (!zone) return;
    const cx = ((c.bbox.x0 + c.bbox.x1) / 2) * zone.clientWidth - el.clientWidth / 2;
    const cy = ((c.bbox.y0 + c.bbox.y1) / 2) * zone.clientHeight - el.clientHeight / 2;
    el.scrollTo?.({ left: Math.max(0, cx), top: Math.max(0, cy), behavior: "smooth" });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [p.actif, p.page]);

  if (!page) return <div className="ocr-visionneuse ocr-vide">Aucune page</div>;

  const relatif = (e: PE<SVGSVGElement>) => {
    const r = svg.current!.getBoundingClientRect();
    const clamp = (v: number) => Math.min(1, Math.max(0, v));
    return { x: clamp((e.clientX - r.left) / r.width), y: clamp((e.clientY - r.top) / r.height) };
  };
  const debut = (e: PE<SVGSVGElement>) => {
    if (!p.designation) return;
    e.currentTarget.setPointerCapture?.(e.pointerId);
    const { x, y } = relatif(e);
    setTrace({ x0: x, y0: y, x1: x, y1: y });
  };
  const deplacement = (e: PE<SVGSVGElement>) => {
    if (!trace) return;
    const { x, y } = relatif(e);
    setTrace({ ...trace, x1: x, y1: y });
  };
  const fin = () => {
    if (!trace) return;
    const b = {
      page: page.numero,
      x0: Math.min(trace.x0, trace.x1), y0: Math.min(trace.y0, trace.y1),
      x1: Math.max(trace.x0, trace.x1), y1: Math.max(trace.y0, trace.y1),
    };
    setTrace(null);
    if (b.x1 - b.x0 > 0.005 && b.y1 - b.y0 > 0.003) p.onZone(b);
  };

  const echelle = ZOOMS[zoom] ?? 1;
  const visibles = p.cadres.filter((c) => c.bbox.page === page.numero);

  return (
    <div className="ocr-visionneuse">
      <div className="ocr-barre">
        {p.pages.length > 1 && (
          <span className="ocr-pages" role="group" aria-label="Pages">
            {p.pages.map((x) => (
              <button key={x.numero} type="button" aria-pressed={x.numero === page.numero} onClick={() => p.onPage(x.numero)}>
                {x.numero}
              </button>
            ))}
          </span>
        )}
        <button type="button" onClick={() => setZoom((z) => Math.max(0, z - 1))} disabled={zoom === 0} aria-label="Dézoomer">−</button>
        <span className="ocr-zoom">{Math.round(echelle * 100)} %</span>
        <button type="button" onClick={() => setZoom((z) => Math.min(ZOOMS.length - 1, z + 1))} disabled={zoom === ZOOMS.length - 1} aria-label="Zoomer">+</button>
        {p.designation && <span className="ocr-consigne">Tracez la zone de « {p.libelle(p.designation)} »</span>}
      </div>
      <div className="ocr-defilement" ref={conteneur}>
        <div className="ocr-feuille" style={{ width: `${echelle * 100}%`, aspectRatio: `${page.largeur_px} / ${page.hauteur_px}` }}>
          {src && <img src={src} alt={`Page ${page.numero}`} draggable={false} />}
          {!src && <div className="ocr-chargement">{erreur ?? "Chargement…"}</div>}
          <svg
            ref={svg}
            viewBox="0 0 1000 1000"
            preserveAspectRatio="none"
            className={p.designation ? "ocr-calque ocr-trace" : "ocr-calque"}
            onPointerDown={debut}
            onPointerMove={deplacement}
            onPointerUp={fin}
            onPointerCancel={() => setTrace(null)}
          >
            {visibles.map((c) => (
              <rect
                key={c.chemin}
                data-chemin={c.chemin}
                data-etat={c.etat}
                className={`ocr-cadre ocr-${c.etat}${c.chemin === p.actif ? " ocr-actif" : ""}`}
                x={c.bbox.x0 * 1000} y={c.bbox.y0 * 1000}
                width={(c.bbox.x1 - c.bbox.x0) * 1000} height={(c.bbox.y1 - c.bbox.y0) * 1000}
                vectorEffect="non-scaling-stroke"
                onClick={() => !p.designation && p.onCadre(c.chemin)}
              >
                <title>{p.libelle(c.chemin)}</title>
              </rect>
            ))}
            {trace && (
              <rect className="ocr-cadre ocr-trace-en-cours" vectorEffect="non-scaling-stroke"
                x={Math.min(trace.x0, trace.x1) * 1000} y={Math.min(trace.y0, trace.y1) * 1000}
                width={Math.abs(trace.x1 - trace.x0) * 1000} height={Math.abs(trace.y1 - trace.y0) * 1000} />
            )}
          </svg>
        </div>
      </div>
    </div>
  );
}
