#!/usr/bin/env node
/**
 * Offline Headless Chromium + Three.js r187 Studio Batch/Single Floor Plan Renderer.
 *
 * Serves `kit/3d/` and `kit/vendor/three-studio/` over an ephemeral loopback port (zero CDN,
 * zero external network), renders 48-sample Studio GI + N8AO 2.1 + Blender AgX PNGs, and exports
 * validated glTF 2.0 `.glb` files.
 *
 * Usage: node three_runner.mjs <jobs_manifest.json>
 */
import fs from "node:fs";
import http from "node:http";
import path from "node:path";
import { createRequire } from "node:module";
import { performance } from "node:perf_hooks";

const manifestPath = process.argv[2];
if (!manifestPath || !fs.existsSync(manifestPath)) {
  console.error("Usage: node three_runner.mjs <jobs_manifest.json>");
  process.exit(2);
}

const manifest = JSON.parse(fs.readFileSync(manifestPath, "utf8"));
const kit3dDir = path.resolve(manifest.kit3d_dir);
const vendorDir = path.resolve(manifest.vendor_dir);
const chromePath = manifest.chrome_path;
const puppeteerPath = manifest.puppeteer_path;

const require = createRequire(import.meta.url);
const puppeteer = require(puppeteerPath);

const MIME = {
  ".html": "text/html; charset=utf-8",
  ".js": "application/javascript; charset=utf-8",
  ".mjs": "application/javascript; charset=utf-8",
  ".json": "application/json; charset=utf-8",
  ".txt": "text/plain; charset=utf-8",
};

function startLoopbackServer() {
  return new Promise((resolve) => {
    const srv = http.createServer((req, res) => {
      const clean = decodeURIComponent((req.url || "/").split("?")[0]);
      if (clean === "/favicon.ico") { res.writeHead(204); res.end(); return; }
      let fp;
      if (clean.startsWith("/vendor/")) {
        fp = path.join(vendorDir, clean.slice("/vendor/".length));
      } else {
        fp = path.join(kit3dDir, clean.replace(/^\/+/, ""));
      }
      const norm = path.resolve(fp);
      if (!norm.startsWith(vendorDir) && !norm.startsWith(kit3dDir)) {
        res.writeHead(403); res.end("forbidden"); return;
      }
      if (!fs.existsSync(norm) || fs.statSync(norm).isDirectory()) {
        res.writeHead(404); res.end("not found"); return;
      }
      const ext = path.extname(norm);
      res.writeHead(200, { "Content-Type": MIME[ext] || "application/octet-stream" });
      fs.createReadStream(norm).pipe(res);
    });
    srv.listen(0, "127.0.0.1", () => resolve({ srv, port: srv.address().port }));
  });
}

async function main() {
  const { srv, port } = await startLoopbackServer();
  const baseUrl = `http://127.0.0.1:${port}`;
  const tLaunch = performance.now();
  const browser = await puppeteer.launch({
    executablePath: chromePath,
    headless: "new",
    args: [
      "--no-sandbox",
      "--disable-setuid-sandbox",
      "--use-gl=angle",
      "--enable-webgl",
      "--ignore-gpu-blocklist",
    ],
  });
  const warmLaunchMs = Number((performance.now() - tLaunch).toFixed(2));
  const results = [];

  try {
    for (const job of manifest.jobs) {
      const sceneSpec = JSON.parse(fs.readFileSync(job.scene_path, "utf8"));
      const lookCfg = job.look_cfg;
      const outDir = path.resolve(job.out_dir);
      fs.mkdirSync(outDir, { recursive: true });

      const b = sceneSpec.bounds_m;
      const aspect = ((b.xmax - b.xmin) + 1.2) / ((b.ymax - b.ymin) + 1.2);
      const longEdge = Number(job.long_edge || 1600);
      let rw, rh;
      if (aspect >= 1.0) { rw = longEdge; rh = Math.round(longEdge / aspect / 2) * 2; }
      else { rh = longEdge; rw = Math.round(longEdge * aspect / 2) * 2; }
      rw = Math.max(512, rw);
      rh = Math.max(512, rh);

      const page = await browser.newPage();
      const pageErrors = [];
      page.on("pageerror", (e) => pageErrors.push(e.message));
      await page.setViewport({ width: rw, height: rh, deviceScaleFactor: 1 });

      const t0 = performance.now();
      await page.goto(`${baseUrl}/viewer.html?headless=1`, { waitUntil: "networkidle0" });
      await page.waitForFunction(() => window.__READY__ === true);

      const evalRes = await page.evaluate(({ sceneSpec, lookCfg, rw, rh, preset, samples, doGlb }) => {
        const app = window.__MOUNT_FLOORPLAN__({
          container: document.getElementById("stage"),
          sceneSpec,
          lookCfg,
          width: rw,
          height: rh,
          preset,
          samples,
        });
        let glbB64 = null;
        let glbMs = 0;
        if (doGlb) {
          const tg = performance.now();
          const bytes = app.exportGLB();
          glbMs = performance.now() - tg;
          let bin = "";
          for (let i = 0; i < bytes.length; i += 0x8000) {
            bin += String.fromCharCode.apply(null, bytes.subarray(i, i + 0x8000));
          }
          glbB64 = btoa(bin);
        }
        return {
          buildMs: Number(app.buildMs.toFixed(2)),
          aoMs: Number(app.aoMs.toFixed(2)),
          accumMs: Number(app.accumMs.toFixed(2)),
          totalRenderMs: Number(app.totalRenderMs.toFixed(2)),
          glbMs: Number(glbMs.toFixed(2)),
          glbB64,
        };
      }, {
        sceneSpec,
        lookCfg,
        rw,
        rh,
        preset: job.preset || lookCfg.preset || "emerald_studio",
        samples: Number(job.samples || 48),
        doGlb: job.export_glb !== false,
      });

      if (pageErrors.length) {
        throw new Error(`Three.js pageerror: ${pageErrors.join("; ")}`);
      }

      const tPng = performance.now();
      const pngPath = path.join(outDir, job.png_name || "render_three.png");
      await page.screenshot({ path: pngPath, type: "png" });
      const pngMs = Number((performance.now() - tPng).toFixed(2));

      let glbKb = 0;
      const glbPath = path.join(outDir, job.glb_name || "model_three.glb");
      if (evalRes.glbB64) {
        const buf = Buffer.from(evalRes.glbB64, "base64");
        fs.writeFileSync(glbPath, buf);
        glbKb = Number((buf.length / 1024).toFixed(1));
      }

      const timing = {
        id: sceneSpec.id,
        engine: "three-studio-r187",
        preset: job.preset || lookCfg.preset || "emerald_studio",
        samples: Number(job.samples || 48),
        resolution: [rw, rh],
        warm_chrome_launch_ms: warmLaunchMs,
        build_ms: evalRes.buildMs,
        ao_ms: evalRes.aoMs,
        softbox_accum_ms: evalRes.accumMs,
        gpu_render_ms: evalRes.totalRenderMs,
        png_capture_ms: pngMs,
        glb_export_ms: evalRes.glbMs,
        total_ms: Number((performance.now() - t0).toFixed(2)),
        glb_kb: glbKb,
        png_path: pngPath,
        glb_path: evalRes.glbB64 ? glbPath : null,
      };
      fs.writeFileSync(path.join(outDir, "timing_three.json"), JSON.stringify(timing, null, 2) + "\n");
      results.push(timing);
      await page.close();
    }
  } finally {
    await browser.close();
    srv.close();
  }

  fs.writeFileSync(manifest.result_path, JSON.stringify({ warm_chrome_launch_ms: warmLaunchMs, results }, null, 2) + "\n");
}

main().catch((err) => {
  console.error(err?.stack || String(err));
  process.exit(1);
});
