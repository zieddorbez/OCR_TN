import { appliquerTaux, formaterDT, tauxEnCentiemes, versChaineAPI, versMillimes } from "../src/lib/montants";

describe("versMillimes (formats tunisiens, mêmes règles que le serveur)", () => {
  it.each([
    ["1 190,780", 1190780],
    ["1.190,780", 1190780],
    ["1,190.780", 1190780],
    ["1190,78", 1190780],
    ["1190", 1190000],
    ["1,000", 1000], // « 1,000 » = 1 DT (3 décimales tunisiennes)
    ["1.190.780", 1190780],
    ["0,600", 600],
    ["1 000,000 DT", 1000000],
    ["-12,5", -12500],
    ["\u2212600,000", -600000],
  ])("%s -> %i", (s, m) => expect(versMillimes(s)).toBe(m));

  it.each(["", "abc", "1,2,3,4", "1,190,78", "12.3456"])("refuse %s", (s) => expect(versMillimes(s)).toBeNull());
});

it("formate pour l'API et l'affichage", () => {
  expect(versChaineAPI(1190780)).toBe("1190.780");
  expect(versChaineAPI(5)).toBe("0.005");
  expect(versChaineAPI(-600)).toBe("-0.600");
  expect(formaterDT(1190780)).toBe("1 190,780");
  expect(formaterDT(null)).toBe("—");
});

it("taux et arrondi au millime half-up, exact (BigInt)", () => {
  expect(tauxEnCentiemes("19")).toBe(1900);
  expect(tauxEnCentiemes("7,5")).toBe(750);
  expect(tauxEnCentiemes("19.00 %")).toBe(1900);
  expect(tauxEnCentiemes("101")).toBeNull();
  expect(appliquerTaux(1000000, 1900)).toBe(190000);
  expect(appliquerTaux(2500, 1900)).toBe(475); // 0,475 exact
  expect(appliquerTaux(1, 5000)).toBe(1); // 0,0005 -> 0,001 (half-up)
  expect(appliquerTaux(999_999_999_999, 1900)).toBe(190_000_000_000); // pas de perte flottante
});
