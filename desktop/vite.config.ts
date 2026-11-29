import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// Tauri loads the dev server from this fixed port (src-tauri/tauri.conf.json).
// Images stay files rather than data: URLs, which the window's security
// policy (default-src 'self') would block. The Stash form lives one level up,
// shared with the YouTube script.
export default defineConfig({
  plugins: [react()],
  clearScreen: false,
  server: { port: 1420, strictPort: true, fs: { allow: [".."] } },
  build: { target: "safari16", outDir: "dist", assetsInlineLimit: 0 },
});
