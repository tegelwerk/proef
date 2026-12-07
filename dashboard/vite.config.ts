import { fileURLToPath } from "node:url";
import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// The browser talks to one origin: /api goes to the editor's control API
// (glossy-tex serve), /glossy to the GLOSSY server for push-to-talk.
const API = process.env.GLOSSY_TEX_API || "http://127.0.0.1:8020";
const GLOSSY = process.env.GLOSSY_URL || "http://127.0.0.1:8443";
// Keys starting with "^" are regular expressions: match whole path segments,
// so /glossy-tex.svg is not sent to the GLOSSY server.
const proxy = {
  "^/api(/|$)": { target: API, rewrite: (p: string) => p.replace(/^\/api/, "") },
  "^/glossy(/|$)": { target: GLOSSY, ws: true, secure: false, rewrite: (p: string) => p.replace(/^\/glossy/, "") },
};
const clients = fileURLToPath(new URL("../../clients/js", import.meta.url));

export default defineConfig({
  plugins: [react()],
  resolve: { alias: { "@glossy/clients": clients } },
  server: {
    port: 5180,
    proxy,
    fs: { allow: [fileURLToPath(new URL("..", import.meta.url)), clients] },
  },
  preview: { port: 5180, proxy },
});
