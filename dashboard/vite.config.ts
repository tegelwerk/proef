import { execFileSync } from "node:child_process";
import { existsSync } from "node:fs";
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
// stem's browser clients: STEM_CLIENTS, else a stem checkout next to this repo (../stem),
// else the copy inside the installed stem package (pip install proefwerk brings stem).
function stemClients(): string {
  if (process.env.STEM_CLIENTS) return process.env.STEM_CLIENTS;
  const nextDoor = fileURLToPath(new URL("../../stem/clients/js", import.meta.url));
  if (existsSync(`${nextDoor}/recorder.js`)) return nextDoor;
  try {
    const code = "import pathlib, tegel_stem; print(pathlib.Path(tegel_stem.__file__).parent / 'static/clients/js')";
    return execFileSync(process.env.PYTHON || "python", ["-c", code], { encoding: "utf8" }).trim();
  } catch {
    return nextDoor; // the build then says what is missing
  }
}
const clients = stemClients();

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
