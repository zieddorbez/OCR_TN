import { ClientOCR, ErreurAPI, type EnvoiFichier } from "../src/api/client";
import { documentDetail } from "./fixtures";

const json = (status: number, corps: unknown) =>
  new Response(JSON.stringify(corps), { status, headers: { "Content-Type": "application/json" } });

it("dépôt présigné : empreinte, en-têtes signés, confirmation", async () => {
  const appels: [string, RequestInit][] = [];
  const doc = documentDetail({ statut: "EN_FILE" });
  const f = vi.fn(async (url: string, init: RequestInit) => {
    appels.push([url, init]);
    if (url.endsWith("/documents")) {
      return json(201, { document: doc, depot: { url: "https://s3/put", methode: "PUT", entetes: { "x-amz-checksum-sha256": "abc" } }, existant: false });
    }
    return json(202, doc);
  });
  const envoi = vi.fn<EnvoiFichier>(async (r) => {
    r.onProgression?.(0.5);
    return { status: 200, texte: "" };
  });
  const client = new ClientOCR({ baseUrl: "https://api/ocr/v1/", fetch: f as unknown as typeof fetch, entetes: () => ({ Authorization: "Bearer t" }), envoyerFichier: envoi });
  const etapes: string[] = [];
  const r = await client.deposer(new Blob(["abc"]), "f.pdf", "application/pdf", (p) => etapes.push(p.etape));
  expect(r.id).toBe(doc.id);
  const corps = JSON.parse(String(appels[0]![1].body));
  // sha256("abc")
  expect(corps.sha256).toBe("ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad");
  expect(corps.taille_octets).toBe(3);
  expect(appels[0]![1].headers).toMatchObject({ Authorization: "Bearer t" });
  expect(envoi.mock.calls[0]![0].entetes).toEqual({ "x-amz-checksum-sha256": "abc" }); // pas de jeton vers S3
  expect(appels[1]![0]).toBe(`https://api/ocr/v1/documents/${doc.id}/depot-termine`);
  expect(etapes).toEqual(["empreinte", "declaration", "envoi", "confirmation"]);
});

it("stockage local : envoi multipart à l'API avec le jeton", async () => {
  const doc = documentDetail();
  const f = vi.fn(async () => json(201, { document: doc, depot: null, existant: false }));
  const envoi = vi.fn<EnvoiFichier>(async () => ({ status: 200, texte: JSON.stringify(doc) }));
  const client = new ClientOCR({ baseUrl: "/ocr/v1", fetch: f as unknown as typeof fetch, entetes: () => ({ Authorization: "Bearer t" }), envoyerFichier: envoi });
  await client.deposer(new Blob(["x"]), "p.jpg", "image/jpeg");
  const req = envoi.mock.calls[0]![0];
  expect(req.url).toBe(`/ocr/v1/documents/${doc.id}/fichier`);
  expect(req.corps).toBeInstanceOf(FormData);
  expect(req.entetes).toEqual({ Authorization: "Bearer t" });
});

it("erreurs structurées et If-Match", async () => {
  const f = vi.fn(async (_u: string, init: RequestInit) => {
    expect((init.headers as Record<string, string>)["If-Match"]).toBe('"7"');
    return json(412, { detail: { code: "VERSION_PERIMEE", message: "Version périmée" } });
  });
  const client = new ClientOCR({ baseUrl: "/x", fetch: f as unknown as typeof fetch });
  const e = await client.rouvrir("id", 7).catch((x: unknown) => x);
  expect(e).toBeInstanceOf(ErreurAPI);
  expect(e).toMatchObject({ status: 412, code: "VERSION_PERIMEE" });
});

it("doublon : document_id exposé dans les détails", async () => {
  const f = vi.fn(async () => json(409, { detail: { code: "FICHIER_DEJA_DEPOSE", message: "Déjà déposé", document_id: "d1" } }));
  const client = new ClientOCR({ baseUrl: "/x", fetch: f as unknown as typeof fetch });
  const e = (await client.deposer(new Blob(["a"]), "a.pdf", "application/pdf").catch((x: unknown) => x)) as ErreurAPI;
  expect(e.code).toBe("FICHIER_DEJA_DEPOSE");
  expect(e.details.document_id).toBe("d1");
});
