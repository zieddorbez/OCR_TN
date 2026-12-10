/// <reference types="vitest/config" />
import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// Démo autonome : `npm run dev` (API sur http://localhost:8000 par défaut).
// En intégration, l'application comptable importe `@compta/ocr-web` directement.
export default defineConfig({
  plugins: [react()],
  server: { host: "127.0.0.1", port: 5173 },
  build: { outDir: "dist-demo", sourcemap: true },
  test: {
    environment: "jsdom",
    globals: true,
    setupFiles: ["tests/setup.ts"],
    css: false,
  },
});
