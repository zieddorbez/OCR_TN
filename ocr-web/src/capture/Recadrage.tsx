import { useEffect, useRef, useState, type PointerEvent as PE } from "react";
import { recadrer, rectSource, type Rotation } from "../lib/image";

interface Props {
  image: ImageBitmap;
  onValider: (jpeg: Blob) => void;
  onAnnuler: () => void;
}

type Poignee = "deplacer" | "no" | "ne" | "so" | "se";
const MARGE = 0.03;
const MIN = 0.08;

/**
 * Recadrage avant envoi : rectangle (coordonnées relatives 0..1) à quatre
 * poignées, déplaçable ; rotation par quarts de tour. Pointer Events :
 * souris, doigt et stylet (WebView Android).
 */
export function Recadrage({ image, onValider, onAnnuler }: Props) {
  const [rect, setRect] = useState({ x0: MARGE, y0: MARGE, x1: 1 - MARGE, y1: 1 - MARGE });
  const [rotation, setRotation] = useState<Rotation>(0);
  const [enCours, setEnCours] = useState(false);
  const canvas = useRef<HTMLCanvasElement>(null);
  const glisse = useRef<{ poignee: Poignee; x: number; y: number; depart: typeof rect } | null>(null);

  // Aperçu tourné dans un canvas (l'image source n'est jamais modifiée).
  useEffect(() => {
    const c = canvas.current;
    if (!c) return;
    const tourne = rotation % 180 !== 0;
    const echelle = Math.min(1, 1600 / Math.max(image.width, image.height));
    const l = image.width * echelle;
    const h = image.height * echelle;
    c.width = tourne ? h : l;
    c.height = tourne ? l : h;
    const ctx = c.getContext("2d");
    if (!ctx) return;
    ctx.save();
    ctx.translate(c.width / 2, c.height / 2);
    ctx.rotate((rotation * Math.PI) / 180);
    ctx.drawImage(image, -l / 2, -h / 2, l, h);
    ctx.restore();
  }, [image, rotation]);

  const position = (e: PE) => {
    const r = canvas.current!.getBoundingClientRect();
    return { x: (e.clientX - r.left) / r.width, y: (e.clientY - r.top) / r.height };
  };

  const debut = (poignee: Poignee) => (e: PE) => {
    e.stopPropagation();
    (e.currentTarget as Element).setPointerCapture?.(e.pointerId);
    glisse.current = { poignee, ...position(e), depart: rect };
  };

  const mouvement = (e: PE) => {
    const g = glisse.current;
    if (!g) return;
    const p = position(e);
    const dx = p.x - g.x;
    const dy = p.y - g.y;
    const d = g.depart;
    const c = (v: number) => Math.min(1, Math.max(0, v));
    let n = { ...d };
    if (g.poignee === "deplacer") {
      const ddx = Math.min(1 - d.x1, Math.max(-d.x0, dx));
      const ddy = Math.min(1 - d.y1, Math.max(-d.y0, dy));
      n = { x0: d.x0 + ddx, x1: d.x1 + ddx, y0: d.y0 + ddy, y1: d.y1 + ddy };
    } else {
      if (g.poignee.includes("o")) n.x0 = Math.min(c(d.x0 + dx), d.x1 - MIN);
      if (g.poignee.includes("e")) n.x1 = Math.max(c(d.x1 + dx), d.x0 + MIN);
      if (g.poignee.startsWith("n")) n.y0 = Math.min(c(d.y0 + dy), d.y1 - MIN);
      if (g.poignee.startsWith("s")) n.y1 = Math.max(c(d.y1 + dy), d.y0 + MIN);
    }
    setRect(n);
  };

  const valider = async () => {
    setEnCours(true);
    try {
      onValider(await recadrer(image, rectSource(rect, rotation, image.width, image.height), rotation));
    } finally {
      setEnCours(false);
    }
  };

  const pct = (v: number) => `${v * 100}%`;
  return (
    <div className="ocr-recadrage">
      <div className="ocr-recadrage-zone" onPointerMove={mouvement} onPointerUp={() => (glisse.current = null)} onPointerCancel={() => (glisse.current = null)}>
        <div className="ocr-recadrage-photo">
        <canvas ref={canvas} aria-label="Photo à recadrer" />
        <div
          className="ocr-recadrage-cadre"
          style={{ left: pct(rect.x0), top: pct(rect.y0), width: pct(rect.x1 - rect.x0), height: pct(rect.y1 - rect.y0) }}
          onPointerDown={debut("deplacer")}
        >
          {(["no", "ne", "so", "se"] as const).map((p) => (
            <span key={p} className={`ocr-poignee ocr-poignee-${p}`} onPointerDown={debut(p)} />
          ))}
        </div>
        </div>
      </div>
      <div className="ocr-actions">
        <button type="button" onClick={onAnnuler}>Reprendre</button>
        <button type="button" aria-label="Pivoter à gauche" onClick={() => setRotation((r) => ((r + 270) % 360) as Rotation)}>⟲</button>
        <button type="button" aria-label="Pivoter à droite" onClick={() => setRotation((r) => ((r + 90) % 360) as Rotation)}>⟳</button>
        <button type="button" onClick={() => setRect({ x0: 0, y0: 0, x1: 1, y1: 1 })}>Tout</button>
        <button type="button" className="ocr-principal" disabled={enCours} onClick={() => void valider()}>Utiliser cette photo</button>
      </div>
    </div>
  );
}
