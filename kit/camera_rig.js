/**
 * OpenClips 2.5D/3D Smooth Virtual Camera Rig (`kit/camera_rig.js`).
 *
 * Deterministic, frame-accurate scrub-compatible camera engine for HyperFrames scenes.
 * Eliminates the three classic CSS/timeline "choppy slide" defects:
 *   1. Non-linear trajectory bending: interpolates zoom logarithmically (Van Wijk & Nuij),
 *      coupling world-space translation to exponential scale so apparent motion stays straight.
 *   2. Stop-and-go waypoint stutter: evaluates C1-continuous Catmull-Rom / cubic Hermite
 *      keyframe splines so the camera flows seamlessly through holds and transitions without
 *      decelerating to zero velocity at every seam.
 *   3. Flat 2D stepping during whips: computes instantaneous camera velocity `(vx, vy, vScale)`
 *      on every rendered frame to drive subtle 3D perspective banking (`rotateX`, `rotateY`)
 *      and deterministic SVG directional motion blur (`<feGaussianBlur stdDeviation="bx,by">`).
 *
 * Usage inside a HyperFrames scene `<script>`:
 *   const rig = OpenClipsCameraRig.attach(tl, {
 *     duration: 20.0,
 *     viewport: "#vp",        // centered anchor at (W/2, H/2)
 *     camera: "#cam",         // 3D scale + banking container
 *     world: "#world",        // main 1.0x plane
 *     layers: [
 *       { el: "#bg-layer", parallax: 0.80, offsetX: -350, offsetY: -200 },
 *       { el: "#dust-layer", parallax: 1.22, offsetX: 350, offsetY: 200 },
 *     ],
 *     blurNode: "#cam-blur",  // optional <feGaussianBlur id="cam-blur" stdDeviation="0 0"/>
 *     blurTarget: "#cam",     // element receiving filter: url(#cam-blur-filter) only while blurring
 *     blurFilterId: "cam-blur-filter",
 *     maxBlurPx: 14,
 *     bankDeg: 5.5,
 *     keyframes: [
 *       { t: 0.0,  x: 1200, y: 1000, scale: 0.48, rot: -1.5 },
 *       { t: 1.4,  x: 1200, y: 1000, scale: 1.05, rot:  0.0 },
 *       { t: 2.0,  x: 2950, y: 1050, scale: 1.85, rot:  0.8 },
 *     ],
 *   });
 */
(function (global) {
  "use strict";

  function clamp(v, lo, hi) {
    return v < lo ? lo : v > hi ? hi : v;
  }

  function resolveEl(ref) {
    if (!ref) return null;
    return typeof ref === "string" ? document.querySelector(ref) : ref;
  }

  /**
   * Monotone-safe Catmull-Rom tangent (Fritsch-Carlson style clamping prevents overshoot on
   * abrupt holds while preserving silky C1 velocity continuity across moving segments).
   */
  function computeTangents(times, values, tension) {
    const n = values.length;
    const m = new Array(n).fill(0);
    if (n < 2) return m;
    const sec = new Array(n - 1);
    for (let i = 0; i < n - 1; i++) {
      const dt = Math.max(1e-5, times[i + 1] - times[i]);
      sec[i] = (values[i + 1] - values[i]) / dt;
    }
    const factor = 1 - clamp(tension == null ? 0.15 : tension, 0, 1);
    m[0] = sec[0] * factor;
    m[n - 1] = sec[n - 2] * factor;
    for (let i = 1; i < n - 1; i++) {
      if (Math.abs(sec[i - 1]) < 1e-9 || Math.abs(sec[i]) < 1e-9) {
        // A hold on either side: leave it at rest, or the picture drifts away and back while it holds
        m[i] = 0;
      } else if (sec[i - 1] * sec[i] < 0) {
        // Local extremum or reversal: allow a gentle blend
        m[i] = 0.25 * (sec[i - 1] + sec[i]) * factor;
      } else {
        const dt0 = Math.max(1e-5, times[i] - times[i - 1]);
        const dt1 = Math.max(1e-5, times[i + 1] - times[i]);
        // Weighted harmonic-like average avoids wild spikes between fast whips and slow drifts
        const w1 = 2 * dt1 + dt0;
        const w2 = dt1 + 2 * dt0;
        m[i] = ((w1 + w2) / (w1 / sec[i - 1] + w2 / sec[i])) * factor;
      }
    }
    return m;
  }

  function evalHermite(times, values, tangents, t) {
    const n = times.length;
    if (n === 0) return { v: 0, dv: 0 };
    if (n === 1 || t <= times[0]) return { v: values[0], dv: 0 };
    if (t >= times[n - 1]) return { v: values[n - 1], dv: 0 };

    // Binary search active segment
    let lo = 0;
    let hi = n - 2;
    while (lo <= hi) {
      const mid = (lo + hi) >> 1;
      if (t < times[mid]) hi = mid - 1;
      else if (t > times[mid + 1]) lo = mid + 1;
      else {
        lo = mid;
        break;
      }
    }
    const i = clamp(lo, 0, n - 2);
    const dt = Math.max(1e-5, times[i + 1] - times[i]);
    const u = clamp((t - times[i]) / dt, 0, 1);
    const u2 = u * u;
    const u3 = u2 * u;

    const h00 = 2 * u3 - 3 * u2 + 1;
    const h10 = u3 - 2 * u2 + u;
    const h01 = -2 * u3 + 3 * u2;
    const h11 = u3 - u2;

    const dh00 = (6 * u2 - 6 * u) / dt;
    const dh10 = (3 * u2 - 4 * u + 1) / dt;
    const dh01 = (-6 * u2 + 6 * u) / dt;
    const dh11 = (3 * u2 - 2 * u) / dt;

    const p0 = values[i];
    const p1 = values[i + 1];
    const m0 = tangents[i];
    const m1 = tangents[i + 1];

    return {
      v: h00 * p0 + h10 * dt * m0 + h01 * p1 + h11 * dt * m1,
      dv: dh00 * p0 + dh10 * dt * m0 + dh01 * p1 + dh11 * dt * m1,
    };
  }

  function buildEvaluator(keyframes, opts) {
    const sorted = keyframes.slice().sort((a, b) => a.t - b.t);
    const times = sorted.map((k) => Number(k.t));
    const xs = sorted.map((k) => Number(k.x));
    const ys = sorted.map((k) => Number(k.y));
    const lnScales = sorted.map((k) => Math.log(Math.max(0.05, Number(k.scale || 1))));
    const rots = sorted.map((k) => Number(k.rot || 0));
    const rxs = sorted.map((k) => Number(k.rx || 0));
    const rys = sorted.map((k) => Number(k.ry || 0));

    const tension = opts && opts.tension != null ? opts.tension : 0.12;
    const tx = computeTangents(times, xs, tension);
    const ty = computeTangents(times, ys, tension);
    const ts = computeTangents(times, lnScales, tension);
    const tr = computeTangents(times, rots, tension);
    const trx = computeTangents(times, rxs, tension);
    const try_ = computeTangents(times, rys, tension);

    return function sample(t) {
      const ex = evalHermite(times, xs, tx, t);
      const ey = evalHermite(times, ys, ty, t);
      const es = evalHermite(times, lnScales, ts, t);
      const er = evalHermite(times, rots, tr, t);
      const erx = evalHermite(times, rxs, trx, t);
      const ery = evalHermite(times, rys, try_, t);
      const scale = Math.exp(es.v);
      return {
        x: ex.v,
        y: ey.v,
        scale: scale,
        rot: er.v,
        rx: erx.v,
        ry: ery.v,
        vx: ex.dv,
        vy: ey.dv,
        vLogScale: es.dv,
      };
    };
  }

  function attach(tl, cfg) {
    const duration = Number(cfg.duration || 10.0);
    const cameraEl = resolveEl(cfg.camera);
    const worldEl = resolveEl(cfg.world);
    const blurNode = resolveEl(cfg.blurNode);
    const blurTarget = resolveEl(cfg.blurTarget || cfg.camera);
    const blurFilterId = cfg.blurFilterId || "cam-blur-filter";
    const maxBlurPx = Number(cfg.maxBlurPx != null ? cfg.maxBlurPx : 14);
    const blurThreshold = Number(cfg.blurThreshold != null ? cfg.blurThreshold : 380);
    const blurGain = Number(cfg.blurGain != null ? cfg.blurGain : 0.0055);
    const zoomBlurGain = Number(cfg.zoomBlurGain != null ? cfg.zoomBlurGain : 5.5);
    const bankDeg = Number(cfg.bankDeg != null ? cfg.bankDeg : 5.0);
    const perspectivePx = Number(cfg.perspectivePx != null ? cfg.perspectivePx : 1400);
    const layers = (cfg.layers || []).map((l) => ({
      el: resolveEl(l.el),
      parallax: Number(l.parallax != null ? l.parallax : 1.0),
      offsetX: Number(l.offsetX || 0),
      offsetY: Number(l.offsetY || 0),
    }));

    const sample = buildEvaluator(cfg.keyframes || [], cfg);

    function applyAt(t) {
      const p = sample(t);
      const screenVx = p.vx * p.scale;
      const screenVy = p.vy * p.scale;
      const speed = Math.hypot(screenVx, screenVy);

      // Subtle velocity-coupled 3D banking (feels like a real weighted 3D gimbal camera)
      const dynRy = clamp(-screenVx / 480, -bankDeg, bankDeg);
      const dynRx = clamp(screenVy / 540, -bankDeg * 0.75, bankDeg * 0.75);
      const totalRx = p.rx + dynRx;
      const totalRy = p.ry + dynRy;

      if (cameraEl) {
        cameraEl.style.transform =
          `perspective(${perspectivePx}px) rotateX(${totalRx.toFixed(3)}deg) rotateY(${totalRy.toFixed(3)}deg) ` +
          `rotateZ(${p.rot.toFixed(3)}deg) scale3d(${p.scale.toFixed(5)}, ${p.scale.toFixed(5)}, 1)`;
      }
      if (worldEl) {
        worldEl.style.transform = `translate3d(${(-p.x).toFixed(2)}px, ${(-p.y).toFixed(2)}px, 0px)`;
      }
      for (let i = 0; i < layers.length; i++) {
        const L = layers[i];
        if (!L.el) continue;
        const lx = -p.x * L.parallax + L.offsetX;
        const ly = -p.y * L.parallax + L.offsetY;
        L.el.style.transform = `translate3d(${lx.toFixed(2)}px, ${ly.toFixed(2)}px, 0px)`;
      }

      // Deterministic directional motion blur only during high-velocity whips & macro dives
      if (blurNode && blurTarget) {
        const zoomBlur = Math.max(0, Math.abs(p.vLogScale) - 0.45) * zoomBlurGain;
        const panActive = Math.max(0, speed - blurThreshold);
        const bx = clamp((Math.abs(screenVx) / Math.max(1, speed)) * panActive * blurGain + zoomBlur * 0.55, 0, maxBlurPx);
        const by = clamp((Math.abs(screenVy) / Math.max(1, speed)) * panActive * blurGain + zoomBlur * 0.55, 0, maxBlurPx);
        if (bx > 0.35 || by > 0.35) {
          blurNode.setAttribute("stdDeviation", `${bx.toFixed(2)} ${by.toFixed(2)}`);
          blurTarget.style.filter = `url(#${blurFilterId})`;
        } else {
          blurNode.setAttribute("stdDeviation", "0 0");
          blurTarget.style.filter = "none";
        }
      }

      if (typeof cfg.onUpdate === "function") {
        cfg.onUpdate(p, t);
      }
    }

    // Apply Frame 0 immediately so scrub at t=0 is crisp
    applyAt(0);

    const driver = { t: 0 };
    tl.to(
      driver,
      {
        t: duration,
        duration: duration,
        ease: "none",
        onUpdate: function () {
          applyAt(driver.t);
        },
      },
      Number(cfg.startAt || 0)
    );

    return { sample: sample, applyAt: applyAt };
  }

  global.OpenClipsCameraRig = {
    attach: attach,
    buildEvaluator: buildEvaluator,
  };
})(typeof window !== "undefined" ? window : globalThis);
