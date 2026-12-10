/** SHA-256 hexadécimal d'un fichier (Web Crypto, disponible en WebView Capacitor). */
export async function sha256Hex(donnees: Blob): Promise<string> {
  const empreinte = await crypto.subtle.digest("SHA-256", await donnees.arrayBuffer());
  return Array.from(new Uint8Array(empreinte), (o) => o.toString(16).padStart(2, "0")).join("");
}
