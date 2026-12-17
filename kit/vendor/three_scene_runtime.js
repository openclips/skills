/**
 * OpenClips Deterministic Three.js + Timeline Scene Runtime (Offline Kit Helper)
 *
 * Implements the deterministic code-video contract for HyperFrames compositions:
 * - Zero `requestAnimationFrame`, zero wall-clock `Date.now()`, zero unseeded `Math.random()`.
 * - All motion is driven strictly from `t` (seconds) via timeline `onUpdate` or `window.renderFrame(frameIndex)`.
 * - Works 100% offline paired with `vendor/three.min.js` (Three.js r149 UMD) and `vendor/timeline.js`.
 *
 * Typical usage inside a HyperFrames scene beat (`scenes/<beat_id>.html`):
 *   <script src="../vendor/timeline.js"></script>
 *   <script src="../vendor/three.min.js"></script>
 *   <script src="../vendor/three_scene_runtime.js"></script>
 *   <script>
 *     const stage = OpenClipsThree.createStage({
 *       container: document.getElementById("canvas-wrap"),
 *       width: 1080, height: 1920, fps: 30, duration: 8.0,
 *       background: 0x0d111a, seed: 42
 *     });
 *     stage.mountTimeline("scene-id", (t, p, ctx) => {
 *       // Update camera, meshes, 2D-in-3D sprites, or 3D chart bars strictly from (t, p)
 *     });
 *   </script>
 */
(function (global) {
  "use strict";

  function mulberry32(seed) {
    let a = (seed >>> 0) || 1;
    return function () {
      a |= 0;
      a = (a + 0x6d2b79f5) | 0;
      let t = Math.imul(a ^ (a >>> 15), 1 | a);
      t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
      return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
    };
  }

  function clamp01(x) {
    return x < 0 ? 0 : x > 1 ? 1 : x;
  }

  function easeOutCubic(x) {
    const t = clamp01(x);
    return 1 - Math.pow(1 - t, 3);
  }

  function easeInOutCubic(x) {
    const t = clamp01(x);
    return t < 0.5 ? 4 * t * t * t : 1 - Math.pow(-2 * t + 2, 3) / 2;
  }

  function createStage(opts) {
    if (!global.THREE) {
      throw new Error("OpenClipsThree requires vendor/three.min.js loaded first.");
    }
    const THREE = global.THREE;
    const width = Number(opts.width || 1080);
    const height = Number(opts.height || 1920);
    const fps = Number(opts.fps || 30);
    const duration = Number(opts.duration || 6.0);
    const fov = Number(opts.fov || 40);
    const rng = mulberry32(Number(opts.seed || 1337));

    const scene = new THREE.Scene();
    if (opts.background !== undefined && opts.background !== null) {
      scene.background = new THREE.Color(opts.background);
    }
    if (opts.fog) {
      scene.fog = new THREE.FogExp2(opts.fog.color || 0x0d111a, Number(opts.fog.density || 0.035));
    }

    const camera = new THREE.PerspectiveCamera(fov, width / height, 0.1, 200);
    camera.position.set(0, 1.8, 9.5);
    camera.lookAt(0, 0, 0);

    const renderer = new THREE.WebGLRenderer({
      antialias: true,
      alpha: opts.alpha === true,
      preserveDrawingBuffer: true,
      powerPreference: "high-performance",
    });
    renderer.setPixelRatio(1);
    renderer.setSize(width, height, false);
    if (renderer.shadowMap) {
      renderer.shadowMap.enabled = opts.shadows !== false;
      renderer.shadowMap.type = THREE.PCFSoftShadowMap;
    }

    const container = opts.container || document.body;
    renderer.domElement.style.width = "100%";
    renderer.domElement.style.height = "100%";
    renderer.domElement.style.display = "block";
    container.appendChild(renderer.domElement);

    // Balanced studio 3-point lighting ready out of the box
    const ambient = new THREE.AmbientLight(0xdbe6ff, 0.55);
    scene.add(ambient);
    const keyLight = new THREE.DirectionalLight(0xfff4e6, 1.35);
    keyLight.position.set(5, 9, 7);
    keyLight.castShadow = opts.shadows !== false;
    scene.add(keyLight);
    const rimLight = new THREE.DirectionalLight(opts.accent || 0xff8c42, 0.85);
    rimLight.position.set(-6, 4, -5);
    scene.add(rimLight);

    /**
     * Create a 2D-in-3D billboard plane (for Seedream transparent RGBA props or pixel-art sprites).
     */
    function addSpriteCard(textureUrl, cardOpts) {
      const cfg = cardOpts || {};
      const loader = new THREE.TextureLoader();
      const tex = loader.load(textureUrl);
      if (cfg.pixelArt) {
        tex.magFilter = THREE.NearestFilter;
        tex.minFilter = THREE.NearestFilter;
      }
      const mat = new THREE.MeshStandardMaterial({
        map: tex,
        transparent: true,
        alphaTest: cfg.alphaTest !== undefined ? cfg.alphaTest : 0.08,
        roughness: cfg.roughness !== undefined ? cfg.roughness : 0.72,
        side: THREE.DoubleSide,
      });
      const geo = new THREE.PlaneGeometry(Number(cfg.w || 2.4), Number(cfg.h || 2.4));
      const mesh = new THREE.Mesh(geo, mat);
      mesh.position.set(Number(cfg.x || 0), Number(cfg.y || 0), Number(cfg.z || 0));
      mesh.castShadow = true;
      scene.add(mesh);
      return mesh;
    }

    /**
     * Build a 3D animated bar-chart group spanning the visual stage with smooth deterministic growth.
     */
    function addBarChart(items, chartOpts) {
      const cfg = chartOpts || {};
      const group = new THREE.Group();
      const count = Math.max(1, items.length);
      const spacing = Number(cfg.spacing || 1.35);
      const barW = Number(cfg.barWidth || 0.78);
      const barD = Number(cfg.barDepth || 0.78);
      const maxH = Number(cfg.maxHeight || 4.8);
      const maxVal = Math.max(1e-6, ...items.map((it) => Number(it.value || 0)));
      const bars = [];

      items.forEach((it, idx) => {
        const targetH = Math.max(0.08, (Number(it.value || 0) / maxVal) * maxH);
        const geo = new THREE.BoxGeometry(barW, 1.0, barD);
        geo.translate(0, 0.5, 0);
        const mat = new THREE.MeshStandardMaterial({
          color: it.highlight ? (cfg.accent || 0xff8c42) : (cfg.muted || 0x3b4861),
          roughness: 0.35,
          metalness: 0.18,
          emissive: it.highlight ? (cfg.accent || 0xff8c42) : 0x000000,
          emissiveIntensity: it.highlight ? 0.18 : 0.0,
        });
        const mesh = new THREE.Mesh(geo, mat);
        mesh.position.x = (idx - (count - 1) / 2) * spacing;
        mesh.scale.y = 0.001;
        mesh.castShadow = true;
        mesh.receiveShadow = true;
        group.add(mesh);
        bars.push({ mesh, targetH, item: it, index: idx });
      });

      scene.add(group);
      return {
        group,
        bars,
        update(t, startAt, stagger, growDur) {
          const s0 = Number(startAt || 0);
          const st = Number(stagger || 0.16);
          const dur = Math.max(0.1, Number(growDur || 0.75));
          bars.forEach((b) => {
            const p = easeOutCubic((t - (s0 + b.index * st)) / dur);
            b.mesh.scale.y = Math.max(0.001, b.targetH * p);
          });
        },
      };
    }

    /**
     * Mount a deterministic timeline (`window.__timelines[id]`) and `window.renderFrame(frameIndex)`.
     */
    function mountTimeline(compId, renderAtTime) {
      const ctx = { THREE, scene, camera, renderer, rng, width, height, fps, duration, clamp01, easeOutCubic, easeInOutCubic };
      const state = { t: 0 };

      function drawAt(tSec) {
        const clamped = Math.max(0, Math.min(duration, Number(tSec || 0)));
        const progress = duration > 0 ? clamped / duration : 0;
        renderAtTime(clamped, progress, ctx);
        renderer.render(scene, camera);
      }

      global.renderFrame = function (frameIndex) {
        drawAt(Number(frameIndex || 0) / fps);
      };

      const timelineLib = global.OpenClipsTimeline || global.gsap;
      if (timelineLib && typeof timelineLib.timeline === "function") {
        const tl = timelineLib.timeline({ paused: true });
        tl.to(state, {
          t: duration,
          duration: duration,
          ease: "none",
          onUpdate: function () {
            drawAt(state.t);
          },
        }, 0);
        global.__timelines = global.__timelines || {};
        global.__timelines[compId] = tl;
        drawAt(0);
        return tl;
      }

      drawAt(0);
      return null;
    }

    return {
      THREE,
      scene,
      camera,
      renderer,
      rng,
      ambient,
      keyLight,
      rimLight,
      addSpriteCard,
      addBarChart,
      mountTimeline,
    };
  }

  global.OpenClipsThree = {
    createStage: createStage,
    mulberry32: mulberry32,
    clamp01: clamp01,
    easeOutCubic: easeOutCubic,
    easeInOutCubic: easeInOutCubic,
  };
})(window);
