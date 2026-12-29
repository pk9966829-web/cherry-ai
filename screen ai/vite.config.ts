import { defineConfig } from "vite";
// @ts-expect-error type error without @types/node package
import process from "node:process";
import { resolve } from "node:path";

const host = process.env.TAURI_DEV_HOST;

// https://vite.dev/config/
export default defineConfig(() => ({
  // Vite options tailored for Tauri development and only applied in `tauri dev` or `tauri build`
  clearScreen: false,
  server: {
    port: 1420,
    strictPort: true,
    host: host || "0.0.0.0",
    hmr: host
      ? {
          protocol: "ws",
          host,
          port: 1421,
        }
      : undefined,
    watch: {
      ignored: ["**/src-tauri/**"],
    },
  },
  build: {
    rollupOptions: {
      input: {
        main: resolve(__dirname, "index.html"),
        companion: resolve(__dirname, "companion.html"),
        screenGuide: resolve(__dirname, "screen-guide.html"),
        cursorFeedback: resolve(__dirname, "cursor-feedback.html"),
        voiceCompanion: resolve(__dirname, "voice-companion.html"),
        island: resolve(__dirname, "island.html"),
        selftest: resolve(__dirname, "selftest.html"),
        livePanel: resolve(__dirname, "live-panel.html"),
        liveOverlay: resolve(__dirname, "live-overlay.html"),
      },
    },
  },
}));
