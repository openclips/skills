/**
 * OpenClips Three.js v3 Architectural Studio Renderer (Three.js r187 + N8AO + 28-Sample Softbox Accumulation + AgX + PBR).
 *
 * Synthesizes best practices from:
 *  - Emerald Garden procedural 3D look (73 deg / 70mm architectural cutaway, charcoal walls, honey oak, sage/cream)
 *  - MengTo/Skills (Three.js r169+ linear HDR pipeline, single final tone-map pass, paired PBR bump+roughness+sheen,
 *    explicit material.envMap for r163+ envMapIntensity, practical evening lamp preset)
 *  - N8AO 2.1 (real full-resolution 3D depth+normal screen-space ambient occlusion with denoising)
 *  - Progressive 28-Sample Fibonacci Studio Softbox Shadow Accumulation (real 3D widening penumbra shadows,
 *    crisp contact at chair legs/walls/pillows, silky feathered drop-shadow, ZERO harsh directional sunbeams!)
 */
import * as THREE from "three";
import { N8AOPass } from "n8ao";

// ---- Deterministic PRNG & Color Helpers ----
function seededRng(seed) {
  let a = (seed >>> 0) || 1;
  return function () {
    a |= 0;
    a = (a + 0x6d2b79f5) | 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

function hexToRgb(hex) {
  const h = hex.replace("#", "");
  return [
    parseInt(h.slice(0, 2), 16),
    parseInt(h.slice(2, 4), 16),
    parseInt(h.slice(4, 6), 16),
  ];
}

function lerpColor(a, b, t) {
  return [
    Math.round(a[0] + (b[0] - a[0]) * t),
    Math.round(a[1] + (b[1] - a[1]) * t),
    Math.round(a[2] + (b[2] - a[2]) * t),
  ];
}

function srgb(hex) {
  return new THREE.Color(hex); // Three r187 ColorManagement converts hex sRGB -> linear automatically!
}

// ---- Editorial Studio Palette (Calibrated for Three.js r187 AgX Tone Mapping — Blender 5.3 Parity!) ----
const PALETTE = {
  oak: "#D4AE80",
  oak_dark: "#C19564",
  oak_joint: "#8E663E",
  tile: "#D6D0C4",
  tile_alt: "#CDC6B9",
  tile_joint: "#ABA394",
  stone: "#DBD6CC",
  stone_alt: "#D1CBC0",
  stone_joint: "#B2AA9B",
  paving: "#D5CFC3",
  paving_joint: "#B0A89A",
  deck: "#BC9265",
  deck_dark: "#A67C50",
  deck_joint: "#6F4E2E",
  wall: "#3A3937",
  wall_top: "#333230",
  slab: "#C5BEB3",
  counter: "#F0ECE4",
  vein: "#988F82",
  linen_white: "#F3EFE8",
  fabric_cream: "#E8E1D4",
  fabric_beige: "#D2C3AE",
  fabric_taupe: "#B3A490",
  rug: "#E7E0D4",
  sage: "#93AB8D",
  sage_dark: "#758D6F",
  wood_light: "#CCA070",
  wood_mid: "#AA7D50",
  door: "#C29668",
  cabinet: "#E3DDD1",
  ceramic: "#F4F2ED",
  cavity: "#B4ADA1",
  chrome: "#C8CDD2",
  steel: "#BEC3C8",
  metal_dark: "#2E2D2C",
  frame: "#3E3D3B",
  glass: "#AFC7CE",
  hob: "#1A1C20",
  screen: "#1D1F24",
  appliance: "#EAE5DC",
  plant: "#56764C",
  plant_dark: "#3B5733",
  pot: "#AE9176",
  lamp: "#FBF1DF",
};

// ---- Paired PBR Texture Generators (Color + Roughness + Bump — MengTo/Skills Recipe!) ----
function makeWoodPBR(colA, colB, jointHex, rows, cols, opts = {}) {
  const S = 512;
  const cCol = document.createElement("canvas"); cCol.width = S; cCol.height = S;
  const cRgh = document.createElement("canvas"); cRgh.width = S; cRgh.height = S;
  const cBmp = document.createElement("canvas"); cBmp.width = S; cBmp.height = S;
  const ctx = cCol.getContext("2d");
  const rctx = cRgh.getContext("2d");
  const bctx = cBmp.getContext("2d");

  const a = hexToRgb(colA), b = hexToRgb(colB), j = hexToRgb(jointHex);
  const rng = seededRng(opts.seed || 42);
  const rh = S / rows, cw = S / cols;

  // Base neutral roughness & height
  rctx.fillStyle = "rgb(142,142,142)";
  rctx.fillRect(0, 0, S, S);
  bctx.fillStyle = "rgb(160,160,160)";
  bctx.fillRect(0, 0, S, S);

  for (let r = 0; r < rows; r++) {
    const offset = opts.stagger !== false ? (r % 2) * (cw * 0.5) : 0;
    for (let col = -1; col <= cols; col++) {
      const mix = (rng() + rng()) * 0.5;
      const rgb = lerpColor(a, b, mix);
      const x = col * cw + offset, y = r * rh;

      ctx.fillStyle = `rgb(${rgb[0]},${rgb[1]},${rgb[2]})`;
      ctx.fillRect(x, y, cw, rh);

      // Per-plank subtle roughness variation (oiled European oak!)
      const rVal = Math.round((opts.baseRough || 135) + (rng() - 0.5) * 28);
      rctx.fillStyle = `rgb(${rVal},${rVal},${rVal})`;
      rctx.fillRect(x, y, cw, rh);

      const bVal = Math.round(168 + (rng() - 0.5) * 16);
      bctx.fillStyle = `rgb(${bVal},${bVal},${bVal})`;
      bctx.fillRect(x, y, cw, rh);

      if (opts.grain) {
        for (let g = 0; g < 18; g++) {
          const gy = y + rng() * rh;
          const gh = 0.8 + rng() * 1.5;
          const dark = rng() > 0.45;
          const alpha = 0.028 + rng() * 0.045;
          ctx.fillStyle = dark ? `rgba(88,56,26,${alpha})` : `rgba(255,244,225,${alpha * 0.65})`;
          ctx.fillRect(x, gy, cw, gh);
          // Pores are rougher & slightly recessed!
          rctx.fillStyle = dark ? `rgba(215,215,215,${alpha * 2.2})` : `rgba(95,95,95,${alpha * 1.6})`;
          rctx.fillRect(x, gy, cw, gh);
          bctx.fillStyle = dark ? `rgba(90,90,90,${alpha * 3.0})` : `rgba(210,210,210,${alpha * 1.8})`;
          bctx.fillRect(x, gy, cw, gh);
        }
      } else if (opts.stoneCloud) {
        for (let s = 0; s < 10; s++) {
          const sx = x + rng() * cw, sy = y + rng() * rh, sr = 12 + rng() * 28;
          const rg = ctx.createRadialGradient(sx, sy, 1, sx, sy, sr);
          const al = 0.025 + rng() * 0.032;
          rg.addColorStop(0, rng() > 0.5 ? `rgba(115,105,90,${al})` : `rgba(255,252,246,${al})`);
          rg.addColorStop(1, "rgba(115,105,90,0)");
          ctx.fillStyle = rg;
          ctx.fillRect(x, y, cw, rh);
        }
      }

      // Recessed matte joint / bevel groove between planks or tiles
      const jw = opts.jointWidth || 1.2;
      ctx.strokeStyle = `rgba(${j[0]},${j[1]},${j[2]},${opts.jointAlpha || 0.42})`;
      ctx.lineWidth = jw;
      ctx.strokeRect(x + 0.5, y + 0.5, cw - 1, rh - 1);

      rctx.strokeStyle = "rgb(235,235,235)"; // matte grout / seam
      rctx.lineWidth = jw + 0.8;
      rctx.strokeRect(x + 0.5, y + 0.5, cw - 1, rh - 1);

      bctx.strokeStyle = "rgb(40,40,40)"; // recessed seam height
      bctx.lineWidth = jw + 0.6;
      bctx.strokeRect(x + 0.5, y + 0.5, cw - 1, rh - 1);
    }
  }

  const map = new THREE.CanvasTexture(cCol);
  map.wrapS = map.wrapT = THREE.RepeatWrapping;
  map.colorSpace = THREE.SRGBColorSpace;
  map.anisotropy = 8;

  const roughnessMap = new THREE.CanvasTexture(cRgh);
  roughnessMap.wrapS = roughnessMap.wrapT = THREE.RepeatWrapping;
  roughnessMap.anisotropy = 8;

  const bumpMap = new THREE.CanvasTexture(cBmp);
  bumpMap.wrapS = bumpMap.wrapT = THREE.RepeatWrapping;
  bumpMap.anisotropy = 8;

  return { map, roughnessMap, bumpMap };
}

function makeMarblePBR(baseHex, veinHex) {
  const S = 512;
  const c = document.createElement("canvas"); c.width = S; c.height = S;
  const ctx = c.getContext("2d");
  ctx.fillStyle = baseHex;
  ctx.fillRect(0, 0, S, S);
  const rng = seededRng(99);
  const v = hexToRgb(veinHex);

  ctx.save();
  ctx.filter = "blur(2.5px)";
  for (let i = 0; i < 12; i++) {
    ctx.beginPath();
    let x = -40 + rng() * 200, y = rng() * S;
    ctx.moveTo(x, y);
    ctx.strokeStyle = `rgba(${v[0]},${v[1]},${v[2]},${0.32 + rng() * 0.20})`;
    ctx.lineWidth = 4 + rng() * 8;
    for (let s = 0; s < 12; s++) { x += 36 + rng() * 34; y += (rng() - 0.42) * 58; ctx.lineTo(x, y); }
    ctx.stroke();
  }
  ctx.restore();
  for (let i = 0; i < 14; i++) {
    ctx.beginPath();
    let x = -20 + rng() * 250, y = rng() * S;
    ctx.moveTo(x, y);
    ctx.strokeStyle = `rgba(${v[0]},${v[1]},${v[2]},${0.26 + rng() * 0.22})`;
    ctx.lineWidth = 0.9 + rng() * 1.6;
    for (let s = 0; s < 12; s++) { x += 32 + rng() * 38; y += (rng() - 0.42) * 48; ctx.lineTo(x, y); }
    ctx.stroke();
  }
  const map = new THREE.CanvasTexture(c);
  map.wrapS = map.wrapT = THREE.RepeatWrapping;
  map.colorSpace = THREE.SRGBColorSpace;
  map.anisotropy = 8;
  return { map };
}

function makeFabricPBR(hex, seed = 202) {
  const S = 256;
  const cCol = document.createElement("canvas"); cCol.width = S; cCol.height = S;
  const cBmp = document.createElement("canvas"); cBmp.width = S; cBmp.height = S;
  const ctx = cCol.getContext("2d");
  const bctx = cBmp.getContext("2d");
  ctx.fillStyle = hex;
  ctx.fillRect(0, 0, S, S);
  bctx.fillStyle = "rgb(128,128,128)";
  bctx.fillRect(0, 0, S, S);
  const rng = seededRng(seed);

  // Thread-level linen/boucle weave (MengTo 3d-cloth-material inspired!)
  for (let y = 0; y < S; y += 3) {
    ctx.fillStyle = y % 6 === 0 ? "rgba(65,52,38,0.036)" : "rgba(255,252,246,0.032)";
    ctx.fillRect(0, y, S, 1);
    bctx.fillStyle = y % 6 === 0 ? "rgb(100,100,100)" : "rgb(156,156,156)";
    bctx.fillRect(0, y, S, 1);
  }
  for (let x = 0; x < S; x += 3) {
    ctx.fillStyle = x % 6 === 0 ? "rgba(65,52,38,0.028)" : "rgba(255,252,246,0.026)";
    ctx.fillRect(x, 0, 1, S);
    bctx.fillStyle = x % 6 === 0 ? "rgba(95,95,95,0.5)" : "rgba(165,165,165,0.5)";
    bctx.fillRect(x, 0, 1, S);
  }
  for (let i = 0; i < 450; i++) {
    const px = rng() * S, py = rng() * S;
    ctx.fillStyle = rng() > 0.5 ? "rgba(60,48,36,0.03)" : "rgba(255,252,246,0.03)";
    ctx.fillRect(px, py, 2, 2);
  }
  const map = new THREE.CanvasTexture(cCol);
  map.wrapS = map.wrapT = THREE.RepeatWrapping;
  map.colorSpace = THREE.SRGBColorSpace;
  const bumpMap = new THREE.CanvasTexture(cBmp);
  bumpMap.wrapS = bumpMap.wrapT = THREE.RepeatWrapping;
  return { map, bumpMap };
}

function makeHobTexture(baseHex) {
  const S = 256;
  const c = document.createElement("canvas"); c.width = S; c.height = S;
  const ctx = c.getContext("2d");
  ctx.fillStyle = baseHex;
  ctx.fillRect(0, 0, S, S);
  ctx.strokeStyle = "rgba(170,178,186,0.34)";
  ctx.lineWidth = 3;
  [[74, 78, 36], [182, 78, 28], [74, 178, 28], [182, 178, 36]].forEach(([x, y, r]) => {
    ctx.beginPath(); ctx.arc(x, y, r, 0, Math.PI * 2); ctx.stroke();
    ctx.beginPath(); ctx.arc(x, y, 4, 0, Math.PI * 2); ctx.stroke();
  });
  const tex = new THREE.CanvasTexture(c);
  tex.colorSpace = THREE.SRGBColorSpace;
  return tex;
}

// ---- PMREM Architectural Studio Softbox Environment ----
function makeStudioEnv(renderer, mode = "emerald_studio") {
  const pmrem = new THREE.PMREMGenerator(renderer);
  const envScene = new THREE.Scene();
  const isEvening = mode === "evening_warm";
  envScene.background = srgb(isEvening ? "#1C212E" : "#E5DDD0");

  // Overhead studio softbox dome
  const overhead = new THREE.Mesh(
    new THREE.PlaneGeometry(44, 44),
    new THREE.MeshBasicMaterial({ color: srgb(isEvening ? "#2C354A" : "#FFFDF8"), side: THREE.DoubleSide })
  );
  overhead.position.set(0, 18, 0);
  overhead.rotation.x = Math.PI / 2;
  envScene.add(overhead);

  const cards = isEvening
    ? [
        [[-18, 8, -14], 22, 16, "#394660"],
        [[18, 6, 12], 22, 16, "#503928"],
        [[0, -14, 0], 40, 40, "#382A1E"],
      ]
    : [
        [[-20, 10, -14], 28, 20, "#FFF9EE"],
        [[20, 8, 12], 24, 18, "#E8E3DA"],
        [[0, 7, 22], 28, 16, "#F1EAE0"],
        [[0, 7, -22], 28, 16, "#ECE6DC"],
        // Warm honey oak floor bounce below for authentic architectural GI reflections!
        [[0, -14, 0], 42, 42, "#D2B38E"],
      ];

  cards.forEach(([pos, w, h, col]) => {
    const m = new THREE.Mesh(
      new THREE.PlaneGeometry(w, h),
      new THREE.MeshBasicMaterial({ color: srgb(col), side: THREE.DoubleSide })
    );
    m.position.set(pos[0], pos[1], pos[2]);
    m.lookAt(0, 0, 0);
    envScene.add(m);
  });

  const rt = pmrem.fromScene(envScene, 0.05);
  pmrem.dispose();
  return rt.texture;
}

// ---- Material Library (with Explicit envMap for r187 envMapIntensity + Physical Sheen/Clearcoat) ----
function createMaterialLib(lookCfg, envMap) {
  const p = Object.assign({}, (lookCfg && lookCfg.palette) || {}, PALETTE);
  if (lookCfg && lookCfg.palette_overrides) Object.assign(p, lookCfg.palette_overrides);
  else if (lookCfg && lookCfg.theme_override && lookCfg.palette) Object.assign(p, lookCfg.palette);
  const cache = {};

  const oak = makeWoodPBR(p.oak, p.oak_dark, p.oak_joint, 14, 3, { grain: true, baseRough: 138, jointWidth: 1.0, jointAlpha: 0.42, seed: 42 });
  [oak.map, oak.roughnessMap, oak.bumpMap].forEach((t) => t.repeat.set(0.32, 0.40));

  const deck = makeWoodPBR(p.deck, p.deck_dark, p.deck_joint, 18, 2, { grain: true, baseRough: 168, jointWidth: 1.4, jointAlpha: 0.48, seed: 55 });
  [deck.map, deck.roughnessMap, deck.bumpMap].forEach((t) => t.repeat.set(0.28, 0.42));

  const tile = makeWoodPBR(p.tile, p.tile_alt, p.tile_joint, 4, 4, { stagger: false, stoneCloud: true, baseRough: 100, jointWidth: 1.2, jointAlpha: 0.48, seed: 71 });
  [tile.map, tile.roughnessMap, tile.bumpMap].forEach((t) => t.repeat.set(0.42, 0.42));

  const stone = makeWoodPBR(p.stone, p.stone_alt, p.stone_joint, 3, 3, { stagger: false, stoneCloud: true, baseRough: 122, jointWidth: 1.1, jointAlpha: 0.40, seed: 83 });
  [stone.map, stone.roughnessMap, stone.bumpMap].forEach((t) => t.repeat.set(0.35, 0.35));

  const paving = makeWoodPBR(p.paving, p.stone_alt, p.paving_joint, 5, 5, { stagger: false, stoneCloud: true, baseRough: 165, jointWidth: 1.2, jointAlpha: 0.46, seed: 91 });
  [paving.map, paving.roughnessMap, paving.bumpMap].forEach((t) => t.repeat.set(0.45, 0.45));

  const marble = makeMarblePBR(p.counter, p.vein);
  marble.map.repeat.set(0.45, 0.45);

  const fabCream = makeFabricPBR(p.fabric_cream, 202);
  const fabLinen = makeFabricPBR(p.linen_white, 303);
  const fabBeige = makeFabricPBR(p.fabric_beige, 353);
  const fabSage = makeFabricPBR(p.sage, 404);
  const fabRug = makeFabricPBR(p.rug, 101);
  const hobTex = makeHobTexture(p.hob);

  const allMats = [];

  function get(name) {
    if (cache[name]) return cache[name];
    let mat;
    if (name === "oak") {
      mat = new THREE.MeshPhysicalMaterial({
        map: oak.map, roughnessMap: oak.roughnessMap, bumpMap: oak.bumpMap, bumpScale: 0.008,
        roughness: 0.92, metalness: 0.0, clearcoat: 0.14, clearcoatRoughness: 0.42,
        envMap, envMapIntensity: 0.55,
      });
    } else if (name === "deck") {
      mat = new THREE.MeshPhysicalMaterial({
        map: deck.map, roughnessMap: deck.roughnessMap, bumpMap: deck.bumpMap, bumpScale: 0.012,
        roughness: 0.95, metalness: 0.0, envMap, envMapIntensity: 0.42,
      });
    } else if (name === "tile") {
      mat = new THREE.MeshPhysicalMaterial({
        map: tile.map, roughnessMap: tile.roughnessMap, bumpMap: tile.bumpMap, bumpScale: 0.006,
        roughness: 0.85, metalness: 0.0, clearcoat: 0.18, clearcoatRoughness: 0.28,
        envMap, envMapIntensity: 0.60,
      });
    } else if (name === "stone") {
      mat = new THREE.MeshStandardMaterial({
        map: stone.map, roughnessMap: stone.roughnessMap, bumpMap: stone.bumpMap, bumpScale: 0.006,
        roughness: 0.90, metalness: 0.0, envMap, envMapIntensity: 0.48,
      });
    } else if (name === "paving") {
      mat = new THREE.MeshStandardMaterial({
        map: paving.map, roughnessMap: paving.roughnessMap, bumpMap: paving.bumpMap, bumpScale: 0.008,
        roughness: 0.95, metalness: 0.0, envMap, envMapIntensity: 0.40,
      });
    } else if (name === "counter") {
      mat = new THREE.MeshPhysicalMaterial({
        map: marble.map, roughness: 0.24, metalness: 0.02, clearcoat: 0.30, clearcoatRoughness: 0.18,
        envMap, envMapIntensity: 0.65,
      });
    } else if (name === "wall" || name === "wall_top") {
      mat = new THREE.MeshStandardMaterial({
        color: srgb(name === "wall_top" ? p.wall_top : p.wall),
        roughness: name === "wall_top" ? 0.92 : 0.88,
        metalness: 0.0,
        envMap,
        envMapIntensity: name === "wall_top" ? 0.26 : 0.34,
      });
    } else if (["fabric_cream", "linen_white", "fabric_beige", "sage", "rug"].includes(name)) {
      const fMap = {
        fabric_cream: [fabCream, "#F6F1E7"],
        linen_white: [fabLinen, "#FAF7F2"],
        fabric_beige: [fabBeige, "#E5DACB"],
        sage: [fabSage, "#B5C9B0"],
        rug: [fabRug, "#EFEAE1"],
      }[name];
      mat = new THREE.MeshPhysicalMaterial({
        map: fMap[0].map, bumpMap: fMap[0].bumpMap, bumpScale: 0.005,
        roughness: name === "rug" ? 0.94 : 0.88,
        metalness: 0.0,
        sheen: 0.55,
        sheenRoughness: 0.72,
        sheenColor: srgb(fMap[1]),
        envMap,
        envMapIntensity: 0.32,
      });
    } else if (name === "hob") {
      mat = new THREE.MeshPhysicalMaterial({
        map: hobTex, roughness: 0.38, metalness: 0.05, clearcoat: 0.25, clearcoatRoughness: 0.25,
        envMap, envMapIntensity: 0.22,
      });
    } else if (name === "lamp") {
      mat = new THREE.MeshStandardMaterial({
        color: srgb(p.lamp),
        emissive: srgb("#FFDFB0"),
        emissiveIntensity: 0.12,
        roughness: 0.65,
        envMap,
        envMapIntensity: 0.38,
      });
    } else if (name === "glass") {
      mat = new THREE.MeshPhysicalMaterial({
        color: srgb(p.glass),
        roughness: 0.08,
        metalness: 0.02,
        transparent: true,
        opacity: 0.36,
        ior: 1.48,
        envMap,
        envMapIntensity: 0.75,
        depthWrite: false,
      });
    } else {
      const roughMap = {
        slab: 0.90, ceramic: 0.16, chrome: 0.14, steel: 0.22, screen: 0.18,
        appliance: 0.28, frame: 0.44, wood_light: 0.50, wood_mid: 0.48,
        door: 0.48, cabinet: 0.56, plant: 0.68, plant_dark: 0.74, pot: 0.78, cavity: 0.78,
      };
      const metalMap = { chrome: 0.95, steel: 0.86 };
      const envInt = { slab: 0.32, chrome: 1.1, steel: 0.9, ceramic: 0.65, wood_light: 0.46, wood_mid: 0.46, door: 0.46 };
      mat = new THREE.MeshStandardMaterial({
        color: srgb(p[name] || "#CCCCCC"),
        roughness: roughMap[name] !== undefined ? roughMap[name] : 0.82,
        metalness: metalMap[name] || 0.0,
        envMap,
        envMapIntensity: envInt[name] !== undefined ? envInt[name] : 0.42,
      });
    }
    mat.name = "EG_" + name;
    cache[name] = mat;
    allMats.push(mat);
    return mat;
  }

  function setEnvMap(newEnv) {
    allMats.forEach((m) => { m.envMap = newEnv; });
  }

  return { get, setEnvMap };
}

// ---- Geometry Helpers (Plush Beveled Boxes + World-Space Planar UVs) ----
function makeExtrudedPoly(poly2d, z0, z1, mat, castShadow = true, receiveShadow = true, bevel = 0) {
  if (!poly2d || poly2d.length < 3) return null;
  const shape = new THREE.Shape();
  shape.moveTo(poly2d[0][0], poly2d[0][1]);
  for (let i = 1; i < poly2d.length; i++) shape.lineTo(poly2d[i][0], poly2d[i][1]);
  shape.closePath();

  const h = Math.max(0.005, z1 - z0);
  const bev = bevel ? Math.min(bevel, h * 0.35) : 0;
  const geo = new THREE.ExtrudeGeometry(shape, {
    depth: Math.max(0.002, h - 2 * bev),
    bevelEnabled: bev > 0.001,
    bevelThickness: bev,
    bevelSize: bev,
    bevelSegments: bev > 0.001 ? 2 : 0,
    curveSegments: 1,
  });
  geo.rotateX(-Math.PI / 2);
  const pos = geo.attributes.position, uv = geo.attributes.uv;
  for (let i = 0; i < pos.count; i++) uv.setXY(i, pos.getX(i), -pos.getZ(i));
  uv.needsUpdate = true;
  geo.computeVertexNormals();

  const mesh = new THREE.Mesh(geo, mat);
  mesh.position.y = z0 + bev;
  mesh.castShadow = castShadow;
  mesh.receiveShadow = receiveShadow;
  return mesh;
}

function makeBox(sx, sy, sz, mat, opts = {}) {
  const geo = new THREE.BoxGeometry(Math.max(sx, 0.004), Math.max(sy, 0.004), Math.max(sz, 0.004));
  const mesh = new THREE.Mesh(geo, mat);
  mesh.castShadow = !opts.noCast;
  mesh.receiveShadow = !opts.noRecv;
  return mesh;
}

function makeRoundedBox(sx, sy, sz, radius, mat, opts = {}) {
  const r = Math.min(radius || 0.02, sx * 0.38, sy * 0.42, sz * 0.38);
  if (r < 0.004) return makeBox(sx, sy, sz, mat, opts);
  const iw = Math.max(0.002, sx - 2 * r), id = Math.max(0.002, sz - 2 * r), ih = Math.max(0.002, sy - 2 * r);
  const hw = iw / 2, hd = id / 2;
  const shape = new THREE.Shape();
  shape.moveTo(-hw, -hd); shape.lineTo(hw, -hd); shape.lineTo(hw, hd); shape.lineTo(-hw, hd); shape.closePath();

  const geo = new THREE.ExtrudeGeometry(shape, {
    depth: ih, bevelEnabled: true, bevelThickness: r, bevelSize: r, bevelSegments: 3, curveSegments: 1,
  });
  geo.rotateX(-Math.PI / 2);
  geo.translate(0, -ih / 2, 0);
  geo.computeVertexNormals();
  const mesh = new THREE.Mesh(geo, mat);
  mesh.castShadow = !opts.noCast;
  mesh.receiveShadow = !opts.noRecv;
  return mesh;
}

function makeCyl(rx, ry, h, segs, mat) {
  const geo = new THREE.CylinderGeometry(1, 1, Math.max(h, 0.004), segs || 24);
  geo.scale(rx, 1, ry);
  const mesh = new THREE.Mesh(geo, mat);
  mesh.castShadow = true;
  mesh.receiveShadow = true;
  return mesh;
}

function addWorldBox(parent, cx, cy, z0, z1, lenX, lenY, rotZ, mat, noCast = false) {
  const h = Math.max(0.005, z1 - z0);
  const mesh = makeBox(lenX, h, lenY, mat, { noCast });
  mesh.position.set(cx, z0 + h / 2, -cy);
  mesh.rotation.y = rotZ || 0;
  parent.add(mesh);
  return mesh;
}

// ---- Architectural Shell & Furniture Builders (exact SceneSpec v1 parity) ----
function buildShell(sceneSpec, lookCfg, mats, rootGroup) {
  const floorMap = lookCfg.floor_mat_by_use;
  const cut = Number(sceneSpec.cut_height_m || 2.6);

  (sceneSpec.slabs || []).forEach((sl, i) => {
    const z1 = sl.z_top !== undefined ? sl.z_top : -0.01;
    const z0 = z1 - (sl.thickness || 0.28);
    const m = makeExtrudedPoly(sl.poly, z0, z1, mats.get("slab"), true, true);
    if (m) { m.name = "SLAB_" + i; rootGroup.add(m); }
  });

  (sceneSpec.rooms || []).forEach((rm) => {
    const mname = rm.floor_mat || floorMap[rm.use] || "oak";
    const zTop = ["bath", "laundry", "balcony", "porch", "stairs"].includes(rm.use) ? 0.0025 : 0.0;
    const m = makeExtrudedPoly(rm.poly, zTop - 0.012, zTop, mats.get(mname), false, true);
    if (m) { m.name = "ROOM_" + rm.id; rootGroup.add(m); }
  });

  const wallMat = mats.get("wall");
  const wallTopMat = mats.get("wall_top");
  const wallMatArray = [wallMat, wallMat, wallTopMat, wallMat, wallMat, wallMat];
  (sceneSpec.walls || []).forEach((seg, idx) => {
    const dx = seg.b[0] - seg.a[0], dy = seg.b[1] - seg.a[1];
    const L = Math.hypot(dx, dy);
    if (L < 0.005) return;
    const th = Number(seg.thickness || 0.16);
    const isVert = Math.abs(dy) > Math.abs(dx);
    const isSill = seg.z1 <= 1.5;
    const eps = (idx + 1) * 0.00008;
    const z0 = Number(seg.z0) + (isVert ? 0.001 : 0.0) + eps * 0.6;
    const z1 = Number(seg.z1) - (isVert ? 0.002 : 0.0) - eps;
    const thEff = Math.max(0.04, th - (isVert ? 0.002 : 0.0) - (isSill ? 0.003 : 0.0) - eps);
    const ext = !isSill ? th * 0.44 : 0.0;
    const cx = (seg.a[0] + seg.b[0]) / 2, cy = (seg.a[1] + seg.b[1]) / 2;
    const ang = Math.atan2(dy, dx);
    const h = Math.max(0.01, z1 - z0);
    const mesh = makeBox(L + 2 * ext, h, thEff, wallMatArray);
    mesh.position.set(cx, z0 + h / 2, -cy);
    mesh.rotation.y = ang;
    mesh.name = "WALL_" + seg.id;
    rootGroup.add(mesh);
  });

  const frameMat = mats.get("frame"), glassMat = mats.get("glass"), doorMat = mats.get("door");
  (sceneSpec.openings || []).forEach((op) => {
    if (op.kind === "window") {
      const dx = op.b[0] - op.a[0], dy = op.b[1] - op.a[1];
      const L = Math.hypot(dx, dy);
      if (L < 0.05) return;
      const ang = Math.atan2(dy, dx);
      const cx = (op.a[0] + op.b[0]) / 2, cy = (op.a[1] + op.b[1]) / 2;
      const sill = Number(op.sill !== undefined ? op.sill : 0.85);
      const head = Number(op.head !== undefined ? op.head : 2.38);
      addWorldBox(rootGroup, cx, cy, sill, sill + 0.05, L, 0.12, ang, frameMat);
      addWorldBox(rootGroup, cx, cy, head - 0.05, head, L, 0.12, ang, frameMat);
      addWorldBox(rootGroup, op.a[0], op.a[1], sill, head, 0.05, 0.12, ang, frameMat);
      addWorldBox(rootGroup, op.b[0], op.b[1], sill, head, 0.05, 0.12, ang, frameMat);
      if (L > 1.1) addWorldBox(rootGroup, cx, cy, sill, head, 0.04, 0.09, ang, frameMat);
      addWorldBox(rootGroup, cx, cy, sill + 0.04, head - 0.04, Math.max(0.05, L - 0.06), 0.02, ang, glassMat, true);
    } else if (op.kind === "door") {
      const h = op.hinge, l = op.latch;
      const wd = Math.hypot(l[0] - h[0], l[1] - h[1]);
      if (wd < 0.25) return;
      const dh = Number(op.height || 2.05);
      if (op.swing_to) {
        const angLeaf = Math.atan2(op.swing_to[1] - h[1], op.swing_to[0] - h[0]);
        const lx = h[0] + Math.cos(angLeaf) * (wd * 0.5), ly = h[1] + Math.sin(angLeaf) * (wd * 0.5);
        addWorldBox(rootGroup, lx, ly, 0, dh, wd * 0.96, 0.045, angLeaf, doorMat);
      }
      const angWall = Math.atan2(l[1] - h[1], l[0] - h[0]);
      addWorldBox(rootGroup, h[0], h[1], 0, dh, 0.045, 0.15, angWall, doorMat);
      addWorldBox(rootGroup, l[0], l[1], 0, dh, 0.045, 0.15, angWall, doorMat);
    }
  });

  (sceneSpec.railings || []).forEach((rl) => {
    const dx = rl.b[0] - rl.a[0], dy = rl.b[1] - rl.a[1];
    const L = Math.hypot(dx, dy);
    if (L < 0.05) return;
    const ang = Math.atan2(dy, dx);
    const cx = (rl.a[0] + rl.b[0]) / 2, cy = (rl.a[1] + rl.b[1]) / 2;
    const rh = Number(rl.height || 1.05);
    addWorldBox(rootGroup, cx, cy, 0.05, rh - 0.04, L, 0.025, ang, glassMat, true);
    addWorldBox(rootGroup, cx, cy, rh - 0.045, rh, L, 0.05, ang, frameMat);
    addWorldBox(rootGroup, cx, cy, 0, 0.055, L, 0.05, ang, frameMat);
  });

  (sceneSpec.columns || []).forEach((c) => {
    const m = c.kind === "slat" ? mats.get("wood_mid") : wallMat;
    addWorldBox(rootGroup, c.cx, c.cy, 0, Number(c.height || cut), c.w, c.d, 0, m);
  });

  (sceneSpec.stairs || []).forEach((st) => {
    const n = Math.max(2, st.steps || 7);
    const w = st.x1 - st.x0, h = st.y1 - st.y0;
    const indoor = st.kind !== "outdoor";
    const totalRise = !indoor ? 0.45 : Math.min(1.55, n * 0.18);
    const zBase = !indoor ? -0.45 : 0.0;
    const m = mats.get(!indoor ? "paving" : "stone");
    const mTread = mats.get("wood_light");
    const treadTh = indoor ? 0.036 : 0.0;
    for (let i = 0; i < n; i++) {
      const zTop = zBase + ((i + 1) / n) * totalRise;
      const zRiser = Math.max(zBase + 0.04, zTop - treadTh);
      if (st.direction === "north") {
        const sy = h / n, cy = st.y0 + (i + 0.5) * sy;
        addWorldBox(rootGroup, (st.x0 + st.x1) / 2, cy, zBase, zRiser, w - 0.01, sy * 0.92, 0, m);
        if (indoor) addWorldBox(rootGroup, (st.x0 + st.x1) / 2, cy - 0.01, zTop - treadTh, zTop, w, sy * 0.98, 0, mTread);
      } else if (st.direction === "south") {
        const sy = h / n, cy = st.y1 - (i + 0.5) * sy;
        addWorldBox(rootGroup, (st.x0 + st.x1) / 2, cy, zBase, zRiser, w - 0.01, sy * 0.92, 0, m);
        if (indoor) addWorldBox(rootGroup, (st.x0 + st.x1) / 2, cy + 0.01, zTop - treadTh, zTop, w, sy * 0.98, 0, mTread);
      } else if (st.direction === "east") {
        const sx = w / n, cx = st.x0 + (i + 0.5) * sx;
        addWorldBox(rootGroup, cx, (st.y0 + st.y1) / 2, zBase, zRiser, sx * 0.92, h - 0.01, 0, m);
        if (indoor) addWorldBox(rootGroup, cx - 0.01, (st.y0 + st.y1) / 2, zTop - treadTh, zTop, sx * 0.98, h, 0, mTread);
      } else {
        const sx = w / n, cx = st.x1 - (i + 0.5) * sx;
        addWorldBox(rootGroup, cx, (st.y0 + st.y1) / 2, zBase, zRiser, sx * 0.92, h - 0.01, 0, m);
        if (indoor) addWorldBox(rootGroup, cx + 0.01, (st.y0 + st.y1) / 2, zTop - treadTh, zTop, sx * 0.98, h, 0, mTread);
      }
    }
  });
}

function buildFurniture(sceneSpec, mats, rootGroup) {
  const lampPositions = [];

  (sceneSpec.objects || []).forEach((o) => {
    const g = new THREE.Group();
    g.name = "FURN_" + o.id;
    const rad = -(o.angle_deg || 0) * Math.PI / 180;
    g.position.set(o.cx, 0, -o.cy);
    g.rotation.y = rad;
    rootGroup.add(g);

    const w = Number(o.w), d = Number(o.d);
    const ca = Math.cos(-rad), sa = Math.sin(-rad);
    const toLocal = (wx, wy) => {
      const dx = wx - o.cx, dy = wy - o.cy;
      return [dx * ca - dy * sa, dx * sa + dy * ca];
    };
    const box = (x0, y0, z0, x1, y1, z1, mname, bevel = 0) => {
      const sx = Math.max(0.005, x1 - x0), sy = Math.max(0.005, z1 - z0), sz = Math.max(0.005, y1 - y0);
      const m = bevel ? makeRoundedBox(sx, sy, sz, bevel, mats.get(mname)) : makeBox(sx, sy, sz, mats.get(mname));
      m.position.set((x0 + x1) / 2, (z0 + z1) / 2, -(y0 + y1) / 2);
      g.add(m);
      return m;
    };
    const cyl = (cx, cy, z0, z1, rx, ry, mname, segs = 24) => {
      const h = Math.max(0.005, z1 - z0);
      const m = makeCyl(rx, ry, h, segs, mats.get(mname));
      m.position.set(cx, z0 + h / 2, -cy);
      g.add(m);
      return m;
    };
    const prism = (pts2d, z0, z1, mname, bevel = 0) => {
      const m = makeExtrudedPoly(pts2d, z0, z1, mats.get(mname), true, true, bevel);
      if (m) g.add(m);
      return m;
    };

    const v = o.variant || {};
    const localPoly = v.poly ? v.poly.map(([px, py]) => toLocal(px, py)) : null;

    if (o.type === "bed") {
      const hb = 0.09, yh = d / 2;
      box(-w / 2 - 0.03, yh - hb, 0, w / 2 + 0.03, yh, 1.06, "fabric_beige", 0.028);
      box(-w / 2, -d / 2, 0, w / 2, yh - hb, 0.28, "wood_light", 0.012);
      box(-w / 2 + 0.02, -d / 2 + 0.02, 0.28, w / 2 - 0.02, yh - hb - 0.01, 0.48, "linen_white", 0.048);
      box(-w / 2 + 0.005, -d / 2 + 0.005, 0.45, w / 2 - 0.005, yh - hb - 0.52, 0.56, "linen_white", 0.045);
      box(-w / 2 + 0.01, yh - hb - 0.64, 0.54, w / 2 - 0.01, yh - hb - 0.50, 0.585, "fabric_cream", 0.024);
      box(-w / 2 - 0.012, -d / 2 - 0.012, 0.48, w / 2 + 0.012, -d / 2 + 0.44, 0.585, "sage", 0.038);
      const n = Number(v.pillows || (w < 1.25 ? 1 : 2));
      const pw = (w - 0.16) / n - 0.05;
      for (let i = 0; i < n; i++) {
        const px = -w / 2 + 0.08 + (i + 0.5) * (w - 0.16) / n;
        box(px - pw / 2, yh - hb - 0.42, 0.47, px + pw / 2, yh - hb - 0.05, 0.65,
          i % 2 === 0 || n === 1 ? "linen_white" : "fabric_cream", 0.062);
      }
      if (n >= 2) box(-0.22, yh - hb - 0.52, 0.52, 0.22, yh - hb - 0.34, 0.69, "sage", 0.058);
    } else if (o.type === "nightstand") {
      const nw = Math.max(w, 0.36), nd = Math.max(d, 0.36);
      box(-nw / 2, -nd / 2, 0, nw / 2, nd / 2, 0.48, "wood_mid", 0.012);
      const r = Math.max(Math.min(nw, nd) * 0.25, 0.095);
      cyl(0, 0, 0.48, 0.61, 0.04, 0.04, "pot", 18);
      cyl(0, 0, 0.58, 0.77, r, r, "lamp", 24);
      lampPositions.push(new THREE.Vector3(o.cx, 0.85, -o.cy));
    } else if (o.type === "wardrobe") {
      const h = 2.15, t = 0.025;
      box(-w / 2, d / 2 - t, 0, w / 2, d / 2, h, "cabinet", 0.005);
      box(-w / 2, -d / 2, 0, -w / 2 + t, d / 2, h, "cabinet", 0.005);
      box(w / 2 - t, -d / 2, 0, w / 2, d / 2, h, "cabinet", 0.005);
      box(-w / 2, -d / 2, 0, w / 2, d / 2, 0.08, "cabinet");
      box(-w / 2 + t, -0.01, 1.78, w / 2 - t, 0.01, 1.80, "chrome");
      const tones = ["fabric_cream", "fabric_beige", "linen_white", "fabric_taupe", "sage"];
      const n = Math.max(3, Math.floor((w - 2 * t) / 0.095));
      for (let i = 0; i < n; i++) {
        if (i % 7 === 3) continue;
        const x = -w / 2 + t + (i + 0.5) * (w - 2 * t) / n;
        box(x - 0.019, -d / 2 + 0.06, 0.95 + 0.08 * ((i * 5) % 3), x + 0.019, d / 2 - 0.06, 1.76, tones[(i * 3) % tones.length], 0.008);
      }
    } else if (o.type === "sofa") {
      const seatH = 0.43, backH = 0.77;
      if (localPoly && localPoly.length > 4) {
        prism(localPoly, 0.05, seatH - 0.13, "fabric_beige", 0.018);
        prism(localPoly, seatH - 0.13, seatH, "fabric_cream", 0.032);
        const cxp = localPoly.reduce((s, q) => s + q[0], 0) / localPoly.length;
        const cyp = localPoly.reduce((s, q) => s + q[1], 0) / localPoly.length;
        const edges = localPoly.map((a, i) => {
          const b = localPoly[(i + 1) % localPoly.length];
          return { L: Math.hypot(b[0] - a[0], b[1] - a[1]), a, b };
        }).sort((u, v2) => v2.L - u.L);
        edges.slice(0, 2).forEach(({ L, a, b }, k) => {
          let nx = (b[1] - a[1]) / L, ny = -(b[0] - a[0]) / L;
          const mx = (a[0] + b[0]) / 2, my = (a[1] + b[1]) / 2;
          if (nx * (cxp - mx) + ny * (cyp - my) < 0) { nx = -nx; ny = -ny; }
          prism([a, b, [b[0] + nx * 0.22, b[1] + ny * 0.22], [a[0] + nx * 0.22, a[1] + ny * 0.22]], seatH - 0.12, backH, "fabric_cream", 0.035);
          (L > 1.6 ? [0.25, 0.75] : [0.5]).forEach((tt, j) => {
            const px = a[0] + (b[0] - a[0]) * tt + nx * 0.30;
            const py = a[1] + (b[1] - a[1]) * tt + ny * 0.30;
            box(px - 0.18, py - 0.18, seatH, px + 0.18, py + 0.18, seatH + 0.28, ["sage", "fabric_beige", "linen_white"][(k + j) % 3], 0.055);
          });
        });
      } else {
        const arm = w > 1.2 ? 0.16 : 0.10;
        box(-w / 2, -d / 2, 0.05, w / 2, d / 2, seatH - 0.12, "fabric_beige", 0.02);
        box(-w / 2, d / 2 - 0.22, seatH - 0.12, w / 2, d / 2, backH, "fabric_cream", 0.048);
        box(-w / 2, -d / 2, seatH - 0.12, -w / 2 + arm, d / 2, 0.63, "fabric_cream", 0.04);
        box(w / 2 - arm, -d / 2, seatH - 0.12, w / 2, d / 2, 0.63, "fabric_cream", 0.04);
        const n = Math.max(1, Math.round((w - 2 * arm) / 0.75));
        const cw = (w - 2 * arm) / n;
        for (let i = 0; i < n; i++) {
          const x = -w / 2 + arm + i * cw;
          box(x + 0.012, -d / 2 + 0.02, seatH - 0.12, x + cw - 0.012, d / 2 - 0.22, seatH, "fabric_cream", 0.042);
        }
        if (w > 1.2) {
          [-w / 2 + arm + 0.26, w / 2 - arm - 0.26].forEach((px, i) => {
            box(px - 0.18, d / 2 - 0.36, seatH, px + 0.18, d / 2 - 0.19, seatH + 0.32, i === 0 ? "sage" : "fabric_beige", 0.055);
          });
        }
      }
    } else if (o.type === "armchair") {
      box(-w / 2, -d / 2, 0.06, w / 2, d / 2, 0.28, "fabric_beige", 0.024);
      box(-w / 2 + 0.10, -d / 2 + 0.03, 0.28, w / 2 - 0.10, d / 2 - 0.16, 0.43, "fabric_cream", 0.042);
      box(-w / 2, d / 2 - 0.17, 0.28, w / 2, d / 2, 0.76, "fabric_cream", 0.045);
      box(-w / 2, -d / 2, 0.28, -w / 2 + 0.10, d / 2, 0.59, "fabric_cream", 0.036);
      box(w / 2 - 0.10, -d / 2, 0.28, w / 2, d / 2, 0.59, "fabric_cream", 0.036);
    } else if (o.type === "kitchen") {
      const pts = localPoly || [[-w / 2, -d / 2], [w / 2, -d / 2], [w / 2, d / 2], [-w / 2, d / 2]];
      prism(pts, 0, 0.10, "metal_dark");
      prism(pts, 0.10, 0.86, v.island ? "cabinet" : "wood_light", 0.005);
      prism(pts, 0.86, 0.90, "counter", 0.006);
      (v.sink || []).forEach(([sx, sy]) => {
        const [x, y] = toLocal(sx, sy);
        box(x - 0.26, y - 0.20, 0.896, x + 0.26, y + 0.20, 0.908, "steel", 0.006);
        box(x - 0.22, y - 0.16, 0.904, x + 0.22, y + 0.16, 0.912, "cavity", 0.006);
        cyl(x, y + 0.20, 0.90, 1.15, 0.016, 0.016, "chrome", 14);
      });
      (v.hob || []).forEach(([hx, hy]) => {
        const [x, y] = toLocal(hx, hy);
        box(x - 0.29, y - 0.25, 0.90, x + 0.29, y + 0.25, 0.914, "hob");
      });
      if (v.island) lampPositions.push(new THREE.Vector3(o.cx, 2.0, -o.cy));
    } else if (o.type === "dining_set") {
      const tw = Number(v.table_w_m || w), td = Number(v.table_d_m || d);
      const seats = Number(v.seats || 6);
      box(-tw / 2, -td / 2, 0.71, tw / 2, td / 2, 0.755, "wood_light", 0.014);
      const lx = tw / 2 - 0.08, ly = td / 2 - 0.08;
      [[-lx, -ly], [lx, -ly], [-lx, ly], [lx, ly]].forEach(([x, y]) => cyl(x, y, 0, 0.71, 0.026, 0.026, "wood_mid", 12));
      const addChair = (cx, cy, awayRad) => {
        const cg = new THREE.Group();
        cg.position.set(cx, 0, -cy);
        cg.rotation.y = awayRad - Math.PI / 2;
        const s = makeRoundedBox(0.43, 0.06, 0.43, 0.022, mats.get("fabric_cream"));
        s.position.y = 0.445;
        const b = makeRoundedBox(0.43, 0.38, 0.06, 0.024, mats.get("fabric_cream"));
        b.position.set(0, 0.655, -0.185);
        const leg = makeCyl(0.028, 0.028, 0.42, 12, mats.get("wood_mid"));
        leg.position.y = 0.21;
        cg.add(s, b, leg);
        g.add(cg);
      };
      const sideN = seats >= 4 ? 2 : 1;
      [-1, 1].forEach((sgn) => {
        for (let k = 0; k < sideN; k++) addChair(-tw / 2 + (k + 0.5) * (tw / sideN), sgn * (td / 2 + 0.26), sgn > 0 ? Math.PI / 2 : -Math.PI / 2);
      });
      if (seats >= 6) { addChair(-(tw / 2 + 0.26), 0, Math.PI); addChair(tw / 2 + 0.26, 0, 0); }
      lampPositions.push(new THREE.Vector3(o.cx, 2.0, -o.cy));
    } else if (o.type === "plant") {
      const r = Math.min(w, d) * 0.34;
      cyl(0, 0, 0, 0.34, r, r, "pot", 20);
      const rng = seededRng(o.pass_index || 17);
      for (let i = 0; i < 16; i++) {
        const a = (i / 16) * Math.PI * 2 + rng() * 0.35;
        const lr = r * (0.35 + rng() * 0.72);
        const leaf = new THREE.Mesh(
          new THREE.SphereGeometry(r * (0.45 + rng() * 0.22), 12, 10),
          mats.get(i % 2 === 0 ? "plant" : "plant_dark")
        );
        leaf.scale.set(1.3, 0.65, 1.3);
        leaf.position.set(Math.cos(a) * lr, 0.44 + rng() * 0.38, -Math.sin(a) * lr);
        leaf.castShadow = true;
        leaf.receiveShadow = true;
        g.add(leaf);
      }
    } else if (o.type === "low_table") {
      box(-w / 2, -d / 2, 0.36, w / 2, d / 2, 0.405, "wood_light", 0.012);
      const lx = w / 2 - 0.06, ly = d / 2 - 0.06;
      [[-lx, -ly], [lx, -ly], [-lx, ly], [lx, ly]].forEach(([x, y]) => cyl(x, y, 0, 0.36, 0.02, 0.02, "wood_mid", 10));
    } else if (o.type === "side_table") {
      const r = Math.min(w, d) * 0.46;
      cyl(0, 0, 0.48, 0.525, r, r, "wood_light", 28);
      cyl(0, 0, 0, 0.48, 0.028, 0.028, "metal_dark", 14);
    } else if (o.type === "stool") {
      const r = Math.min(w, d) * 0.46;
      cyl(0, 0, 0.61, 0.68, r, r, "fabric_beige", 24);
      cyl(0, 0, 0, 0.61, 0.024, 0.024, "metal_dark", 12);
    } else if (o.type === "rug") {
      box(-w / 2, -d / 2, 0.004, w / 2, d / 2, 0.018, "rug", 0.005);
    } else if (o.type === "unit") {
      box(-w / 2, -d / 2, 0, w / 2, d / 2, 0.72, "wood_light", 0.01);
    } else if (o.type === "tv") {
      box(-w / 2, d / 2 - 0.05, 0.78, w / 2, d / 2, 1.52, "screen", 0.006);
    } else if (o.type === "fridge") {
      box(-w / 2, -d / 2, 0, w / 2, d / 2, 1.95, "appliance", 0.015);
    } else if (o.type === "desk") {
      box(-w / 2, -d / 2, 0.72, w / 2, d / 2, 0.76, "wood_light", 0.01);
      box(-w / 2, -d / 2 + 0.04, 0, -w / 2 + 0.04, d / 2 - 0.04, 0.72, "wood_mid");
      box(w / 2 - 0.04, -d / 2 + 0.04, 0, w / 2, d / 2 - 0.04, 0.72, "wood_mid");
      box(-0.18, -0.05, 0.76, 0.18, 0.17, 0.785, "metal_dark", 0.005);
    } else if (o.type === "wc") {
      const ww = Math.min(w, 0.42), dd = Math.min(d, 0.62);
      box(-ww / 2, dd / 2 - 0.18, 0.34, ww / 2, dd / 2, 0.78, "ceramic", 0.02);
      cyl(0, -0.06, 0, 0.40, ww * 0.46, dd * 0.40, "ceramic", 28);
      cyl(0, -0.06, 0.40, 0.435, ww * 0.44, dd * 0.38, "ceramic", 28);
      cyl(0, -0.08, 0.432, 0.440, ww * 0.28, dd * 0.24, "cavity", 24);
    } else if (o.type === "basin") {
      box(-w / 2, -d / 2, 0.38, w / 2, d / 2, 0.82, "wood_mid", 0.01);
      box(-w / 2, -d / 2, 0.82, w / 2, d / 2, 0.855, "ceramic", 0.008);
      const bw = Math.min(0.24, w * 0.38), bd = Math.min(0.18, d * 0.38);
      box(-bw, -bd, 0.85, bw, bd, 0.94, "ceramic", 0.022);
      box(-bw + 0.032, -bd + 0.032, 0.935, bw - 0.032, bd - 0.032, 0.946, "cavity", 0.01);
      cyl(0, d / 2 - 0.05, 0.85, 1.06, 0.016, 0.016, "chrome", 14);
    } else if (o.type === "bathtub") {
      box(-w / 2, -d / 2, 0, w / 2, d / 2, 0.56, "ceramic", 0.032);
      box(-w / 2 + 0.08, -d / 2 + 0.08, 0.40, w / 2 - 0.08, d / 2 - 0.08, 0.568, "cavity", 0.024);
      cyl(0, d / 2 - 0.07, 0.55, 0.64, 0.02, 0.02, "chrome", 14);
    } else if (o.type === "shower") {
      box(-w / 2, -d / 2, 0, w / 2, d / 2, 0.06, "ceramic", 0.01);
      box(-w / 2, -d / 2, 0.06, w / 2, -d / 2 + 0.025, 2.05, "glass");
      cyl(0, 0, 0.056, 0.07, 0.052, 0.052, "chrome", 18);
      cyl(0, d / 2 - 0.14, 1.85, 1.88, 0.10, 0.10, "chrome", 18);
    } else if (o.type === "washer") {
      box(-w / 2, -d / 2, 0, w / 2, d / 2, 0.85, "appliance", 0.015);
      cyl(0, 0, 0.85, 0.866, Math.min(w, d) * 0.28, Math.min(w, d) * 0.28, "cavity", 24);
    }
  });

  return lampPositions;
}

// ---- Full-Screen Accumulation & Final AgX + N8AO Composite Shaders ----
const FS_VERT = `
varying vec2 vUv;
void main() {
  vUv = uv;
  gl_Position = vec4(position.xy, 0.0, 1.0);
}`;

const ACCUM_FRAG = `
uniform sampler2D tPrev;
uniform sampler2D tCurr;
uniform float uWeight;
varying vec2 vUv;
void main() {
  vec4 prev = texture2D(tPrev, vUv);
  vec4 curr = texture2D(tCurr, vUv);
  gl_FragColor = mix(prev, curr, uWeight);
}`;

const COMPOSITE_FRAG = `
uniform sampler2D tAccum;
uniform sampler2D tAO;
uniform vec3 uBgInner;
uniform vec3 uBgOuter;
uniform vec3 uAoTint;
uniform float uAoStrength;
uniform float uExposure;
varying vec2 vUv;

void main() {
  vec4 acc = texture2D(tAccum, vUv);
  float ao = texture2D(tAO, vUv).r;
  // Soft warm studio cyclorama paper background (linear space)
  float d = length((vUv - vec2(0.5, 0.46)) * vec2(1.15, 1.0));
  vec3 bg = mix(uBgInner, uBgOuter, smoothstep(0.0, 0.85, d));

  // Unpremultiply accumulated HDR scene color & shadow catcher
  float alpha = clamp(acc.a, 0.0, 1.0);
  vec3 fg = alpha > 1e-4 ? acc.rgb / alpha : vec3(0.0);

  // Apply crisp 3D N8AO crevice darkening ONLY on geometry pixels (alpha near 1 or interior)
  float aoMask = smoothstep(0.45, 0.95, alpha);
  float aoCurve = pow(clamp(ao, 0.0, 1.0), 1.15);
  vec3 aoMult = mix(vec3(1.0), mix(uAoTint, vec3(1.0), aoCurve), uAoStrength * aoMask);
  fg *= aoMult;

  // Apply AgX Tone Mapping ONCE on linear HDR foreground, then composite onto exact cyclorama paper!
  gl_FragColor = vec4(fg * uExposure, 1.0);
  #include <tonemapping_fragment>
  gl_FragColor.rgb = mix(bg, gl_FragColor.rgb, alpha);
  #include <colorspace_fragment>
}`;

// ---- Main Studio Mount API ----
export function mountStudioFloorplan(opts) {
  const { sceneSpec, lookCfg, width = 1600, height = 1200, container = document.body, preset = "emerald_studio", samples = 48 } = opts;
  const t0 = performance.now();

  const scene = new THREE.Scene();
  scene.background = null;

  const renderer = new THREE.WebGLRenderer({
    antialias: true,
    alpha: true,
    preserveDrawingBuffer: true,
    powerPreference: "high-performance",
  });
  renderer.setPixelRatio(opts.pixelRatio || 1);
  renderer.setSize(width, height, false);
  renderer.outputColorSpace = THREE.SRGBColorSpace;
  renderer.toneMapping = THREE.AgXToneMapping;
  renderer.toneMappingExposure = 1.0;
  renderer.shadowMap.enabled = true;
  renderer.shadowMap.type = THREE.PCFShadowMap;
  renderer.shadowMap.autoUpdate = false; // Manual shadow update per Fibonacci sample!

  renderer.domElement.style.width = "100%";
  renderer.domElement.style.height = "100%";
  renderer.domElement.style.display = "block";
  container.appendChild(renderer.domElement);

  const envEmerald = makeStudioEnv(renderer, "emerald_studio");
  const envEvening = makeStudioEnv(renderer, "evening_warm");
  scene.environment = preset === "evening_warm" ? envEvening : envEmerald;

  const mats = createMaterialLib(lookCfg, scene.environment);
  const modelGroup = new THREE.Group();
  modelGroup.name = "FLOORPLAN_" + sceneSpec.id;
  scene.add(modelGroup);

  buildShell(sceneSpec, lookCfg, mats, modelGroup);
  const lampPositions = buildFurniture(sceneSpec, mats, modelGroup);

  const b = sceneSpec.bounds_m;
  const cx = (b.xmin + b.xmax) / 2, cy = (b.ymin + b.ymax) / 2;
  const fw = b.xmax - b.xmin, fh = b.ymax - b.ymin;
  const span = Math.max(fw, fh);

  // Real 3D Shadow Catcher under slab (catches ALL 28 Fibonacci softbox shadow passes!)
  const groundCatcher = new THREE.Mesh(
    new THREE.PlaneGeometry(span * 5, span * 5),
    new THREE.ShadowMaterial({ color: srgb("#282017"), opacity: 0.42 })
  );
  groundCatcher.rotation.x = -Math.PI / 2;
  groundCatcher.position.set(cx, -0.30, -cy);
  groundCatcher.receiveShadow = true;
  groundCatcher.userData.skipExport = true;
  scene.add(groundCatcher);

  // ---- Studio Lights ----
  const hemi = new THREE.HemisphereLight(srgb("#FFFDF8"), srgb("#BBA88E"), 0.88);
  scene.add(hemi);

  // Primary Studio Softbox Key (jittered across a wide Fibonacci overhead disk for silky Cycles area-light shadows!)
  const softboxKey = new THREE.DirectionalLight(srgb("#FFFBF2"), 1.65);
  softboxKey.castShadow = true;
  softboxKey.shadow.mapSize.set(2048, 2048);
  const half = span * 0.90;
  softboxKey.shadow.camera.left = -half;
  softboxKey.shadow.camera.right = half;
  softboxKey.shadow.camera.top = half;
  softboxKey.shadow.camera.bottom = -half;
  softboxKey.shadow.camera.near = 1.0;
  softboxKey.shadow.camera.far = span * 6.0;
  softboxKey.shadow.bias = -0.00035;
  softboxKey.shadow.normalBias = 0.022;
  softboxKey.shadow.radius = 6.5;
  softboxKey.target.position.set(cx, 0.3, -cy);
  scene.add(softboxKey, softboxKey.target);

  // Gentle cool opposite fill so shadow interiors stay luminous & warm
  const fillLight = new THREE.DirectionalLight(srgb("#EEF2F8"), 0.28);
  fillLight.position.set(cx + span * 1.1, span * 1.1, -cy + span * 0.9);
  fillLight.target.position.set(cx, 0.3, -cy);
  scene.add(fillLight, fillLight.target);

  // Practical warm interior lamps (active in Meng-To inspired "evening_warm" preset!)
  const practicalLights = [];
  lampPositions.slice(0, 8).forEach((pos) => {
    const pl = new THREE.PointLight(srgb("#FFB96E"), 0.0, 5.5, 1.8);
    pl.position.copy(pos);
    pl.castShadow = false;
    scene.add(pl);
    practicalLights.push(pl);
  });

  // ---- Camera (Exact Emerald Garden 73 deg / 70mm equivalent lens) ----
  const lens = lookCfg.camera.lens_mm || 70;
  const sensorW = lookCfg.camera.sensor_width_mm || 36;
  const aspect = width / height;
  const sensorH = sensorW / aspect;
  const vFov = 2 * Math.atan(sensorH / (2 * lens)) * (180 / Math.PI);
  const camera = new THREE.PerspectiveCamera(vFov, aspect, 0.2, 500);
  const cut = Number(sceneSpec.cut_height_m || 2.6);
  const target = new THREE.Vector3(cx, cut * 0.36, -cy);

  const corners = [];
  for (const x of [b.xmin, b.xmax]) for (const y of [b.ymin, b.ymax]) for (const z of [-0.3, cut]) corners.push(new THREE.Vector3(x, z, -y));

  function setCameraView(pitchDeg, yawDeg, marginOverride) {
    const pRad = pitchDeg * Math.PI / 180, yRad = yawDeg * Math.PI / 180;
    const margin = marginOverride !== undefined ? marginOverride : (lookCfg.camera.margin || 0.065);
    let lo = 4, hi = 300, dist = 30;
    for (let it = 0; it < 45; it++) {
      dist = (lo + hi) / 2;
      camera.position.set(
        target.x + Math.sin(yRad) * Math.cos(pRad) * dist,
        target.y + Math.sin(pRad) * dist,
        target.z + Math.cos(yRad) * Math.cos(pRad) * dist
      );
      camera.lookAt(target);
      camera.updateMatrixWorld();
      let minX = 1e9, maxX = -1e9, minY = 1e9, maxY = -1e9;
      for (const pt of corners) {
        const ndc = pt.clone().project(camera);
        if (ndc.x < minX) minX = ndc.x; if (ndc.x > maxX) maxX = ndc.x;
        if (ndc.y < minY) minY = ndc.y; if (ndc.y > maxY) maxY = ndc.y;
      }
      const need = 1 - 2 * margin;
      if (Math.max((maxX - minX) / 2, (maxY - minY) / 2) / need > 1.0) lo = dist; else hi = dist;
    }
    return dist;
  }
  setCameraView(lookCfg.camera.pitch_deg || 73, 0);

  // ---- Render Targets & Passes (HalfFloat HDR + N8AO + Fibonacci Accumulation + AgX Final) ----
  const pw = Math.round(width * (opts.pixelRatio || 1));
  const ph = Math.round(height * (opts.pixelRatio || 1));
  const rtOpts = { type: THREE.HalfFloatType, format: THREE.RGBAFormat, minFilter: THREE.LinearFilter, magFilter: THREE.LinearFilter };
  const sampleRT = new THREE.WebGLRenderTarget(pw, ph, { ...rtOpts, samples: 4 });
  let accumRead = new THREE.WebGLRenderTarget(pw, ph, rtOpts);
  let accumWrite = new THREE.WebGLRenderTarget(pw, ph, rtOpts);
  const aoRT = new THREE.WebGLRenderTarget(pw, ph, { format: THREE.RGBAFormat, minFilter: THREE.LinearFilter, magFilter: THREE.LinearFilter });
  const dummyRT = new THREE.WebGLRenderTarget(4, 4);

  // N8AO full-res 3D screen-space ambient occlusion pass (runs ONCE per camera angle!)
  const n8aoPass = new N8AOPass(scene, camera, pw, ph);
  n8aoPass.setDisplayMode("AO");
  n8aoPass.configuration.aoRadius = 0.72; // architectural corner scale in meters
  n8aoPass.configuration.distanceFalloff = 1.1;
  n8aoPass.configuration.intensity = 2.4;
  n8aoPass.configuration.aoSamples = 24;
  n8aoPass.configuration.denoiseSamples = 8;
  n8aoPass.configuration.denoiseRadius = 12;
  n8aoPass.configuration.denoiseIterations = 2;
  n8aoPass.configuration.halfRes = false;
  n8aoPass.configuration.gammaCorrection = false;
  n8aoPass.configuration.depthMips = true;
  n8aoPass.renderToScreen = false;

  const fsGeo = new THREE.PlaneGeometry(2, 2);
  const fsCam = new THREE.OrthographicCamera(-1, 1, 1, -1, 0, 1);

  const accumMat = new THREE.ShaderMaterial({
    vertexShader: FS_VERT,
    fragmentShader: ACCUM_FRAG,
    uniforms: { tPrev: { value: null }, tCurr: { value: null }, uWeight: { value: 1.0 } },
    depthTest: false, depthWrite: false, toneMapped: false,
  });
  const accumScene = new THREE.Scene();
  accumScene.add(new THREE.Mesh(fsGeo, accumMat));

  const compMat = new THREE.ShaderMaterial({
    vertexShader: FS_VERT,
    fragmentShader: COMPOSITE_FRAG,
    uniforms: {
      tAccum: { value: null },
      tAO: { value: aoRT.texture },
      uBgInner: { value: srgb("#F6F0E6") },
      uBgOuter: { value: srgb("#EAE0D1") },
      uAoTint: { value: srgb("#2B2118") },
      uAoStrength: { value: 0.72 },
      uExposure: { value: 1.06 },
    },
    depthTest: false, depthWrite: false, toneMapped: true,
  });
  const compScene = new THREE.Scene();
  compScene.add(new THREE.Mesh(fsGeo, compMat));

  // ---- Preset Controller & Fibonacci Softbox Dome Sampler ----
  let activePreset = preset;
  let softboxSpread = 0.56; // wide studio overhead softbox cone!
  let baseAz = -32 * Math.PI / 180;
  let baseEl = 68 * Math.PI / 180;

  function applyPreset(name) {
    activePreset = name;
    if (name === "evening_warm") {
      scene.environment = envEvening;
      mats.setEnvMap(envEvening);
      mats.get("lamp").emissiveIntensity = 2.4;
      hemi.color.copy(srgb("#4A5D85"));
      hemi.groundColor.copy(srgb("#3B2B1E"));
      hemi.intensity = 0.42;
      softboxKey.color.copy(srgb("#8BA9D9"));
      softboxKey.intensity = 0.65;
      fillLight.color.copy(srgb("#FFD2A0"));
      fillLight.intensity = 0.16;
      groundCatcher.material.color.copy(srgb("#0D1018"));
      groundCatcher.material.opacity = 0.52;
      practicalLights.forEach((pl) => { pl.intensity = 2.8; });
      compMat.uniforms.uBgInner.value.copy(srgb("#222633"));
      compMat.uniforms.uBgOuter.value.copy(srgb("#141720"));
      compMat.uniforms.uAoTint.value.copy(srgb("#14100C"));
      compMat.uniforms.uAoStrength.value = 0.82;
      compMat.uniforms.uExposure.value = 1.15;
      softboxSpread = 0.42;
      baseAz = -38 * Math.PI / 180;
      baseEl = 62 * Math.PI / 180;
    } else {
      // Default: "emerald_studio" — crisp, luminous, velvety Cycles softbox GI parity!
      scene.environment = envEmerald;
      mats.setEnvMap(envEmerald);
      mats.get("lamp").emissiveIntensity = 0.16;
      hemi.color.copy(srgb("#FFFDF8"));
      hemi.groundColor.copy(srgb("#B39B7E"));
      hemi.intensity = 0.74;
      softboxKey.color.copy(srgb("#FFFBF2"));
      softboxKey.intensity = 2.05;
      fillLight.color.copy(srgb("#EEF2F8"));
      fillLight.intensity = 0.24;
      groundCatcher.material.color.copy(srgb("#261E16"));
      groundCatcher.material.opacity = 0.54;
      practicalLights.forEach((pl) => { pl.intensity = 0.0; });
      compMat.uniforms.uBgInner.value.copy(srgb("#F6F0E6"));
      compMat.uniforms.uBgOuter.value.copy(srgb("#EBE2D3"));
      compMat.uniforms.uAoTint.value.copy(srgb("#261C12"));
      compMat.uniforms.uAoStrength.value = 0.80;
      compMat.uniforms.uExposure.value = 1.16;
      softboxSpread = 0.64; // Huge overhead studio softbox -> ultra-soft feathered shadows!
      baseAz = -32 * Math.PI / 180;
      baseEl = 65 * Math.PI / 180;
    }
  }
  applyPreset(preset);

  const goldenAngle = Math.PI * (3 - Math.sqrt(5));
  function positionSoftboxSample(idx, total) {
    const sDist = span * 2.4;
    // Base key direction unit vector
    const bx = Math.sin(baseAz) * Math.cos(baseEl);
    const by = Math.sin(baseEl);
    const bz = -Math.cos(baseAz) * Math.cos(baseEl);
    const dir = new THREE.Vector3(bx, by, bz).normalize();
    // Orthonormal tangent frame around softbox center
    const up = new THREE.Vector3(0, 0, 1);
    const t1 = new THREE.Vector3().crossVectors(dir, up).normalize();
    const t2 = new THREE.Vector3().crossVectors(t1, dir).normalize();
    // Vogel / Fibonacci disk sample across the overhead softbox area
    const r = total <= 1 ? 0 : Math.sqrt((idx + 0.5) / total) * softboxSpread;
    const theta = idx * goldenAngle;
    const sDir = dir.clone()
      .addScaledVector(t1, Math.cos(theta) * r)
      .addScaledVector(t2, Math.sin(theta) * r);
    sDir.y = Math.max(0.45, sDir.y); // stay comfortably overhead (studio ceiling softbox!)
    sDir.normalize();
    softboxKey.position.set(cx + sDir.x * sDist, sDir.y * sDist, -cy + sDir.z * sDist);
  }

  function renderStudio(numSamples = samples) {
    const tr0 = performance.now();

    // 1. Accumulate N Fibonacci jittered studio softbox shadow passes in linear HDR FIRST
    //    (also initializes the PCFShadowMap depth texture cleanly before N8AO runs!)
    const ta0 = performance.now();
    renderer.toneMapping = THREE.NoToneMapping;
    renderer.setClearColor(0x000000, 0);
    for (let i = 0; i < numSamples; i++) {
      positionSoftboxSample(i, numSamples);
      renderer.shadowMap.needsUpdate = true;
      renderer.setRenderTarget(sampleRT);
      renderer.clear(true, true, true);
      renderer.render(scene, camera);

      accumMat.uniforms.tPrev.value = accumRead.texture;
      accumMat.uniforms.tCurr.value = sampleRT.texture;
      accumMat.uniforms.uWeight.value = 1.0 / (i + 1);
      renderer.setRenderTarget(accumWrite);
      renderer.render(accumScene, fsCam);

      const tmp = accumRead;
      accumRead = accumWrite;
      accumWrite = tmp;
    }
    const accumMs = performance.now() - ta0;

    // 2. Compute full-resolution denoised 3D N8AO ONCE (hide ground catcher so AO only measures real 3D geometry!)
    const tao0 = performance.now();
    groundCatcher.visible = false;
    renderer.setClearColor(0xffffff, 1);
    n8aoPass.render(renderer, aoRT, dummyRT);
    groundCatcher.visible = true;
    const aoMs = performance.now() - tao0;

    // 3. Single final composite + Blender AgX tone mapping to screen!
    renderer.toneMapping = THREE.AgXToneMapping;
    renderer.toneMappingExposure = 1.0;
    compMat.uniforms.tAccum.value = accumRead.texture;
    renderer.setRenderTarget(null);
    renderer.render(compScene, fsCam);

    return { aoMs, accumMs, totalRenderMs: performance.now() - tr0 };
  }

  const buildMs = performance.now() - t0;
  const renderStats = renderStudio(samples);

  // ---- Spec-Compliant glTF 2.0 Binary (.glb) Exporter (100% offline, zero CDN) ----
  function exportGLB(rootObject = modelGroup) {
    rootObject.updateMatrixWorld(true);
    const meshes = [];
    const materials = [];
    const matIndex = new Map();
    const bufferViews = [];
    const accessors = [];
    const binParts = [];
    let binLen = 0;

    function pushBytes(typedArray, target) {
      const u8 = new Uint8Array(typedArray.buffer, typedArray.byteOffset, typedArray.byteLength);
      const pad = (4 - (binLen % 4)) % 4;
      if (pad) { binParts.push(new Uint8Array(pad)); binLen += pad; }
      const bvIdx = bufferViews.length;
      const bv = { buffer: 0, byteOffset: binLen, byteLength: u8.byteLength };
      if (target) bv.target = target;
      bufferViews.push(bv);
      binParts.push(u8);
      binLen += u8.byteLength;
      return bvIdx;
    }

    function getMatIdx(m) {
      const mat = Array.isArray(m) ? m[0] : m;
      const key = (mat && mat.name) || "default";
      if (matIndex.has(key)) return matIndex.get(key);
      const idx = materials.length;
      const c = (mat && mat.color) ? mat.color : new THREE.Color(0xcccccc);
      const gltfMat = {
        name: key,
        pbrMetallicRoughness: {
          baseColorFactor: [c.r, c.g, c.b, (mat && mat.transparent) ? mat.opacity : 1.0],
          metallicFactor: (mat && mat.metalness !== undefined) ? mat.metalness : 0.0,
          roughnessFactor: (mat && mat.roughness !== undefined) ? mat.roughness : 0.7,
        },
      };
      if (mat && mat.transparent) gltfMat.alphaMode = "BLEND";
      materials.push(gltfMat);
      matIndex.set(key, idx);
      return idx;
    }

    const nodes = [];
    rootObject.traverse((obj) => {
      if (!obj.isMesh || !obj.geometry || !obj.visible || (obj.userData && obj.userData.skipExport)) return;
      const geo = obj.geometry.clone();
      geo.applyMatrix4(obj.matrixWorld);
      if (!geo.attributes.normal) geo.computeVertexNormals();
      const posAttr = geo.attributes.position;
      const normAttr = geo.attributes.normal;
      if (!posAttr || posAttr.count === 0) return;

      const posArr = new Float32Array(posAttr.count * 3);
      const min = [Infinity, Infinity, Infinity], max = [-Infinity, -Infinity, -Infinity];
      for (let i = 0; i < posAttr.count; i++) {
        const x = posAttr.getX(i), y = posAttr.getY(i), z = posAttr.getZ(i);
        posArr[i * 3] = x; posArr[i * 3 + 1] = y; posArr[i * 3 + 2] = z;
        if (x < min[0]) min[0] = x; if (x > max[0]) max[0] = x;
        if (y < min[1]) min[1] = y; if (y > max[1]) max[1] = y;
        if (z < min[2]) min[2] = z; if (z > max[2]) max[2] = z;
      }
      const normArr = new Float32Array(normAttr.count * 3);
      for (let i = 0; i < normAttr.count; i++) {
        normArr[i * 3] = normAttr.getX(i); normArr[i * 3 + 1] = normAttr.getY(i); normArr[i * 3 + 2] = normAttr.getZ(i);
      }

      const posBv = pushBytes(posArr, 34962);
      const posAcc = accessors.length;
      accessors.push({ bufferView: posBv, componentType: 5126, count: posAttr.count, type: "VEC3", min, max });

      const normBv = pushBytes(normArr, 34962);
      const normAcc = accessors.length;
      accessors.push({ bufferView: normBv, componentType: 5126, count: normAttr.count, type: "VEC3" });

      const prim = { attributes: { POSITION: posAcc, NORMAL: normAcc }, material: getMatIdx(obj.material) };
      if (geo.index) {
        const idxArr = new Uint32Array(geo.index.count);
        for (let i = 0; i < geo.index.count; i++) idxArr[i] = geo.index.getX(i);
        const idxBv = pushBytes(idxArr, 34963);
        const idxAcc = accessors.length;
        accessors.push({ bufferView: idxBv, componentType: 5125, count: idxArr.length, type: "SCALAR" });
        prim.indices = idxAcc;
      }
      const meshIdx = meshes.length;
      meshes.push({ name: obj.name || ("mesh_" + meshIdx), primitives: [prim] });
      nodes.push({ name: obj.name || ("node_" + meshIdx), mesh: meshIdx });
      geo.dispose();
    });

    const binPad = (4 - (binLen % 4)) % 4;
    if (binPad) { binParts.push(new Uint8Array(binPad)); binLen += binPad; }

    const gltf = {
      asset: { version: "2.0", generator: "OpenClips ThreeStudio r187" },
      scene: 0,
      scenes: [{ nodes: nodes.map((_, i) => i) }],
      nodes, meshes, materials, accessors, bufferViews,
      buffers: [{ byteLength: binLen }],
    };

    const jsonRaw = new TextEncoder().encode(JSON.stringify(gltf));
    const jsonPad = (4 - (jsonRaw.length % 4)) % 4;
    const jsonLen = jsonRaw.length + jsonPad;
    const totalLen = 12 + 8 + jsonLen + 8 + binLen;
    const out = new Uint8Array(totalLen);
    const dv = new DataView(out.buffer);
    dv.setUint32(0, 0x46546c67, true);
    dv.setUint32(4, 2, true);
    dv.setUint32(8, totalLen, true);
    dv.setUint32(12, jsonLen, true);
    dv.setUint32(16, 0x4e4f534a, true);
    out.set(jsonRaw, 20);
    for (let i = 0; i < jsonPad; i++) out[20 + jsonRaw.length + i] = 0x20;
    const binHdr = 20 + jsonLen;
    dv.setUint32(binHdr, binLen, true);
    dv.setUint32(binHdr + 4, 0x004e4942, true);
    let off = binHdr + 8;
    for (const part of binParts) { out.set(part, off); off += part.byteLength; }
    return out;
  }

  return {
    scene, camera, renderer, modelGroup, target,
    buildMs, ...renderStats,
    setCameraView,
    applyPreset,
    renderStudio,
    exportGLB,
    resize(newW, newH) {
      const dpr = opts.pixelRatio || 1;
      const npw = Math.max(64, Math.round(newW * dpr));
      const nph = Math.max(64, Math.round(newH * dpr));
      camera.aspect = newW / newH;
      camera.updateProjectionMatrix();
      renderer.setSize(newW, newH, false);
      sampleRT.setSize(npw, nph);
      accumRead.setSize(npw, nph);
      accumWrite.setSize(npw, nph);
      aoRT.setSize(npw, nph);
      n8aoPass.setSize(npw, nph);
    },
  };
}
