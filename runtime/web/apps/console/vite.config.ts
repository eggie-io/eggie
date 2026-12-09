import { createReadStream, statSync } from "node:fs";
import { extname, join, normalize, sep } from "node:path";
import { fileURLToPath } from "node:url";
import { defineConfig, type Plugin } from "vite";
import react from "@vitejs/plugin-react";

const AGENTS = fileURLToPath(new URL("../../../agents", import.meta.url));
const TYPES: Record<string, string> = {
  ".json": "application/json", ".svg": "image/svg+xml", ".webp": "image/webp", ".png": "image/png",
  ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif", ".avif": "image/avif",
  ".mp4": "video/mp4", ".webm": "video/webm",
};

// Dev only: production gets the same folder from the Dockerfile.
function agentGuides(): Plugin {
  return {
    name: "agent-guides",
    configureServer(server) {
      server.middlewares.use("/agent-guides", (req, res) => {
        let file = "";
        let size = -1;
        try {
          file = normalize(join(AGENTS, decodeURIComponent((req.url ?? "/").split("?")[0])));
          const stat = statSync(file);
          if (file.startsWith(AGENTS + sep) && stat.isFile()) size = stat.size;
        } catch {
          size = -1;
        }
        if (size < 0) {
          res.statusCode = 404;
          res.end();
          return;
        }
        res.setHeader("Content-Type", TYPES[extname(file)] ?? "application/octet-stream");
        // A video seeks only when the server answers byte ranges, as nginx does in the image.
        res.setHeader("Accept-Ranges", "bytes");
        const range = /^bytes=(\d+)-(\d*)$/.exec(req.headers.range ?? "");
        const start = range ? Number(range[1]) : 0;
        const end = range?.[2] ? Math.min(Number(range[2]), size - 1) : size - 1;
        if (start > end) {
          // An empty file, or a range that starts past the end: nothing to stream.
          if (range) {
            res.statusCode = 416;
            res.setHeader("Content-Range", `bytes */${size}`);
          }
          res.end();
          return;
        }
        if (range) {
          res.statusCode = 206;
          res.setHeader("Content-Range", `bytes ${start}-${end}/${size}`);
        }
        res.setHeader("Content-Length", end - start + 1);
        createReadStream(file, { start, end }).pipe(res);
      });
    },
  };
}

export default defineConfig(({ command }) => ({
  plugins: [react(), agentGuides()],
  // The MSW worker lives in dev-public/, so a production build never ships it.
  publicDir: command === "serve" ? "dev-public" : false,
  // The page's CSP refuses data: fonts, so every asset ships as a file.
  build: { assetsInlineLimit: 0 },
}));
