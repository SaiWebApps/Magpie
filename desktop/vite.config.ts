import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// Tauri loads the dev server from this fixed port (src-tauri/tauri.conf.json).
export default defineConfig({
  plugins: [react()],
  clearScreen: false,
  server: { port: 1420, strictPort: true },
  build: { target: "safari16", outDir: "dist" },
});
