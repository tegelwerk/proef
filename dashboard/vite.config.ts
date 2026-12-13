import { fileURLToPath } from "node:url";
import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// The browser talks to one origin: /api goes to the editor's control API
// (proef serve), /stem to the stem server for push-to-talk.
const API = process.env.PROEF_API || "http://127.0.0.1:8020";
const stem = process.env.STEM_URL || "http://127.0.0.1:8443";
// Keys starting with "^" are regular expressions: match whole path segments,
// so /proef.svg is not sent to the stem server.
const proxy = {
  "^/api(/|$)": { target: API, rewrite: (p: string) => p.replace(/^\/api/, "") },
  "^/stem(/|$)": { target: stem, ws: true, secure: false, rewrite: (p: string) => p.replace(/^\/stem/, "") },
};
// stem's browser clients: STEM_CLIENTS, else a stem checkout next to this repo (../stem).
const clients = process.env.STEM_CLIENTS || fileURLToPath(new URL("../../stem/clients/js", import.meta.url));

export default defineConfig({
  plugins: [react()],
  resolve: { alias: { "@stem/clients": clients } },
  server: {
    port: 5180,
    proxy,
    fs: { allow: [fileURLToPath(new URL("..", import.meta.url)), clients] },
  },
  preview: { port: 5180, proxy },
});
