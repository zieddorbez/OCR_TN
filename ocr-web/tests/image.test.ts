import { dimensionsSortie, rectSource } from "../src/lib/image";
const arrondi = (o: object) => Object.fromEntries(Object.entries(o).map(([k, v]) => [k, Math.round(v as number)]));

describe("rectSource : le cadre tracé sur l'aperçu tourné désigne la bonne zone source", () => {
  const r = { x0: 0.1, y0: 0.2, x1: 0.5, y1: 0.6 };
  it("0°", () => expect(arrondi(rectSource(r, 0, 1000, 2000))).toEqual({ x: 100, y: 400, l: 400, h: 800 }));
  it("90° (horaire) : coin haut-gauche affiché = coin bas-gauche source", () => {
    const s = rectSource({ x0: 0, y0: 0, x1: 0.25, y1: 0.5 }, 90, 1000, 2000);
    expect(s).toEqual({ x: 0, y: 1500, l: 500, h: 500 });
  });
  it("180°", () => expect(rectSource({ x0: 0, y0: 0, x1: 0.5, y1: 0.5 }, 180, 1000, 2000)).toEqual({ x: 500, y: 1000, l: 500, h: 1000 }));
  it("270°", () => expect(rectSource({ x0: 0, y0: 0, x1: 0.25, y1: 0.5 }, 270, 1000, 2000)).toEqual({ x: 500, y: 0, l: 500, h: 500 }));
});

it("sortie limitée à ~A4 300 DPI, dimensions permutées à 90°", () => {
  expect(dimensionsSortie({ x: 0, y: 0, l: 4000, h: 3000 }, 90)).toMatchObject({ largeur: 2631, hauteur: 3508 });
  expect(dimensionsSortie({ x: 0, y: 0, l: 1000, h: 500 }, 0)).toMatchObject({ largeur: 1000, hauteur: 500, echelle: 1 });
});
