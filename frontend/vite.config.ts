import { defineConfig } from "vitest/config";
import react from "@vitejs/plugin-react";

const backend = process.env.BACKEND_URL ?? "http://127.0.0.1:8000";

// Proxying keeps the SPA and API on one origin, so Django's session cookie
// and CSRF checks work without CORS. changeOrigin stays false: Django's CSRF
// Origin check compares against the Host header the browser sent.
const proxy = { target: backend, changeOrigin: false };

export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: { "/api": proxy, "/admin": proxy, "/static": proxy },
  },
  test: {
    environment: "jsdom",
    globals: true,
    setupFiles: ["./src/test/setup.ts"],
    css: false,
  },
});
