import { svelte } from "@sveltejs/vite-plugin-svelte";
import { defineConfig } from "vitest/config";

const core = "http://127.0.0.1:8090";

export default defineConfig({
  plugins: [svelte()],
  server: {
    // `npm run dev` against a core on this machine (Task 26)
    proxy: {
      "/sessions": core,
      "/exercises": core,
      "/internal": core,
      "/healthz": core,
      "/live": { target: "ws://127.0.0.1:8090", ws: true },
    },
  },
  build: { outDir: "dist", emptyOutDir: true, assetsDir: "assets" },
  test: { include: ["tests/**/*.test.ts"], environment: "node" },
});
