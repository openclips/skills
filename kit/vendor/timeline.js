/**
 * OpenClips Deterministic Timeline Runtime (`kit/vendor/timeline.js`).
 *
 * MIT License — Copyright (c) OpenClips Contributors.
 *
 * Lightweight, zero-dependency, deterministic timeline engine for offline HyperFrames
 * static and video compositions. Every `seek(t)` evaluates purely from recorded baselines
 * so random-access and parallel frame captures always produce identical pixels regardless
 * of seek order.
 *
 * Exposes `window.OpenClipsTimeline`:
 *   - `OpenClipsTimeline.timeline({ paused: true })` -> Timeline instance registered on
 *     `window.__timelines[id]` for HyperFrames (`seek`, `time`, `progress`, `pause`,
 *     `paused`, `duration`, `totalDuration`, `timeScale`, `eventCallback`, `add`, `kill`).
 *   - `OpenClipsTimeline.set(target, vars)` -> applies initial state and records baseline.
 */
(function (global) {
  "use strict";

  const RESERVED = new Set([
    "duration",
    "ease",
    "stagger",
    "immediateRender",
    "onUpdate",
    "onStart",
    "onComplete",
    "delay",
    "overwrite",
    "paused",
    "defaults",
  ]);

  const TRANSFORM_KEYS = new Set([
    "x",
    "y",
    "xPercent",
    "yPercent",
    "scale",
    "scaleX",
    "scaleY",
    "rotation",
  ]);

  const PX_KEYS = new Set([
    "top",
    "right",
    "bottom",
    "left",
    "width",
    "height",
    "borderRadius",
    "borderWidth",
    "padding",
    "margin",
  ]);

  const DEFAULT_TRANSFORM = {
    x: 0,
    y: 0,
    xPercent: 0,
    yPercent: 0,
    scaleX: 1,
    scaleY: 1,
    rotation: 0,
  };

  function clamp01(x) {
    return x <= 0 ? 0 : x >= 1 ? 1 : x;
  }

  function resolveEase(ease) {
    if (typeof ease === "function") return ease;
    if (!ease || ease === "none" || ease === "linear") {
      return function (p) {
        return p;
      };
    }
    const raw = String(ease).trim();
    const backMatch = /^back\.(in|out|inOut)(?:\(([-+]?\d*\.?\d+)\))?$/i.exec(raw);
    if (backMatch) {
      const mode = backMatch[1].toLowerCase();
      const s = backMatch[2] !== undefined ? parseFloat(backMatch[2]) : 1.70158;
      if (mode === "out") {
        return function (p) {
          const u = p - 1;
          return 1 + (s + 1) * u * u * u + s * u * u;
        };
      }
      if (mode === "in") {
        return function (p) {
          return (s + 1) * p * p * p - s * p * p;
        };
      }
      const s2 = s * 1.525;
      return function (p) {
        return p < 0.5
          ? (Math.pow(2 * p, 2) * ((s2 + 1) * 2 * p - s2)) / 2
          : (Math.pow(2 * p - 2, 2) * ((s2 + 1) * (p * 2 - 2) + s2) + 2) / 2;
      };
    }

    switch (raw.toLowerCase()) {
      case "power1.in":
        return function (p) { return p * p; };
      case "power1.out":
        return function (p) { return 1 - (1 - p) * (1 - p); };
      case "power1.inout":
        return function (p) { return p < 0.5 ? 2 * p * p : 1 - Math.pow(-2 * p + 2, 2) / 2; };
      case "power2.in":
        return function (p) { return p * p * p; };
      case "power2.out":
        return function (p) { return 1 - Math.pow(1 - p, 3); };
      case "power2.inout":
        return function (p) { return p < 0.5 ? 4 * p * p * p : 1 - Math.pow(-2 * p + 2, 3) / 2; };
      case "power3.in":
        return function (p) { return p * p * p * p; };
      case "power3.out":
        return function (p) { return 1 - Math.pow(1 - p, 4); };
      case "power3.inout":
        return function (p) { return p < 0.5 ? 8 * p * p * p * p : 1 - Math.pow(-2 * p + 2, 4) / 2; };
      case "power4.in":
        return function (p) { return Math.pow(p, 5); };
      case "power4.out":
        return function (p) { return 1 - Math.pow(1 - p, 5); };
      case "power4.inout":
        return function (p) { return p < 0.5 ? 16 * Math.pow(p, 5) : 1 - Math.pow(-2 * p + 2, 5) / 2; };
      case "expo.in":
        return function (p) { return p <= 0 ? 0 : Math.pow(2, 10 * p - 10); };
      case "expo.out":
        return function (p) { return p >= 1 ? 1 : 1 - Math.pow(2, -10 * p); };
      case "expo.inout":
        return function (p) {
          if (p <= 0) return 0;
          if (p >= 1) return 1;
          return p < 0.5 ? Math.pow(2, 20 * p - 10) / 2 : (2 - Math.pow(2, -20 * p + 10)) / 2;
        };
      case "sine.in":
        return function (p) { return 1 - Math.cos((p * Math.PI) / 2); };
      case "sine.out":
        return function (p) { return Math.sin((p * Math.PI) / 2); };
      case "sine.inout":
        return function (p) { return -(Math.cos(Math.PI * p) - 1) / 2; };
      default:
        return function (p) { return p; };
    }
  }

  function isElement(obj) {
    return !!(obj && typeof obj === "object" && obj.nodeType === 1 && obj.style);
  }

  function resolveTargets(target) {
    if (!target) return [];
    if (typeof target === "string") {
      if (typeof document === "undefined" || !document.querySelectorAll) return [];
      return Array.prototype.slice.call(document.querySelectorAll(target));
    }
    if (isElement(target)) return [target];
    if (Array.isArray(target)) {
      const out = [];
      for (let i = 0; i < target.length; i++) {
        const sub = resolveTargets(target[i]);
        for (let j = 0; j < sub.length; j++) out.push(sub[j]);
      }
      return out;
    }
    if (typeof target === "object" && typeof target.length === "number" && typeof target.item === "function") {
      return Array.prototype.slice.call(target);
    }
    if (typeof target === "object") return [target];
    return [];
  }

  function extractProps(vars) {
    const out = {};
    if (!vars || typeof vars !== "object") return out;
    const keys = Object.keys(vars);
    for (let i = 0; i < keys.length; i++) {
      const k = keys[i];
      if (RESERVED.has(k)) continue;
      if (k === "scale") {
        out.scaleX = vars[k];
        out.scaleY = vars[k];
      } else {
        out[k] = vars[k];
      }
    }
    return out;
  }

  function parseUnitValue(v) {
    if (typeof v === "number" && Number.isFinite(v)) {
      return { num: v, unit: "" };
    }
    if (typeof v === "string") {
      const m = /^([-+]?\d*\.?\d+)([a-z%]*)$/i.exec(v.trim());
      if (m) {
        return { num: parseFloat(m[1]), unit: m[2] || "" };
      }
    }
    return null;
  }

  function parseBlurPx(v) {
    if (typeof v !== "string") return null;
    const trimmed = v.trim();
    if (trimmed === "none" || trimmed === "") return 0;
    const m = /^blur\(\s*([-+]?\d*\.?\d+)(px)?\s*\)$/i.exec(trimmed);
    return m ? parseFloat(m[1]) : null;
  }

  function interpolateValue(fromVal, toVal, e, prop) {
    if (prop === "filter") {
      const b0 = parseBlurPx(fromVal);
      const b1 = parseBlurPx(toVal);
      if (b0 !== null && b1 !== null) {
        const b = Math.max(0, b0 + (b1 - b0) * e);
        return "blur(" + b.toFixed(2) + "px)";
      }
      return e >= 1 ? toVal : fromVal;
    }
    const u0 = parseUnitValue(fromVal);
    const u1 = parseUnitValue(toVal);
    if (u0 && u1 && (u0.unit === u1.unit || u0.unit === "" || u1.unit === "")) {
      const unit = u1.unit || u0.unit;
      const num = u0.num + (u1.num - u0.num) * e;
      return unit ? num + unit : num;
    }
    return e >= 1 ? toVal : fromVal;
  }

  // Recorded per-target initial baselines captured on first touch or via `OpenClipsTimeline.set`.
  const baselineStore = new WeakMap();

  function getBaseline(target) {
    let rec = baselineStore.get(target);
    if (!rec) {
      rec = { props: {}, hasTransform: false };
      baselineStore.set(target, rec);
    }
    return rec;
  }

  function readInitialProp(target, prop) {
    if (isElement(target)) {
      if (TRANSFORM_KEYS.has(prop)) {
        return DEFAULT_TRANSFORM[prop];
      }
      if (prop.indexOf("--") === 0) {
        const inlineVar = target.style.getPropertyValue(prop);
        if (inlineVar) return inlineVar.trim();
        if (typeof getComputedStyle === "function") {
          const cv = getComputedStyle(target).getPropertyValue(prop);
          if (cv) return cv.trim();
        }
        return 0;
      }
      const inlineVal = target.style[prop];
      if (inlineVal !== undefined && inlineVal !== "") return inlineVal;
      if (prop === "opacity") {
        if (typeof getComputedStyle === "function") {
          const op = parseFloat(getComputedStyle(target).opacity);
          if (Number.isFinite(op)) return op;
        }
        return 1;
      }
      if (prop === "filter") {
        if (typeof getComputedStyle === "function") {
          const f = getComputedStyle(target).filter;
          if (f && f !== "none") return f;
        }
        return "blur(0px)";
      }
      if (typeof getComputedStyle === "function") {
        const comp = getComputedStyle(target)[prop];
        if (comp !== undefined && comp !== "") return comp;
      }
      return "";
    }
    return target[prop] !== undefined ? target[prop] : 0;
  }

  function ensureBaselineProps(target, propsObj) {
    const rec = getBaseline(target);
    const keys = Object.keys(propsObj);
    for (let i = 0; i < keys.length; i++) {
      const k = keys[i];
      if (TRANSFORM_KEYS.has(k)) {
        rec.hasTransform = true;
        if (!(k in rec.props)) rec.props[k] = DEFAULT_TRANSFORM[k];
      } else if (!(k in rec.props)) {
        rec.props[k] = readInitialProp(target, k);
      }
    }
  }

  function flushTargetState(target, state, hasTransform) {
    if (!isElement(target)) {
      const keys = Object.keys(state);
      for (let i = 0; i < keys.length; i++) {
        const k = keys[i];
        target[k] = state[k];
      }
      return;
    }

    const keys = Object.keys(state);
    let touchTransform = hasTransform;
    for (let i = 0; i < keys.length; i++) {
      const k = keys[i];
      if (TRANSFORM_KEYS.has(k)) {
        touchTransform = true;
        continue;
      }
      const val = state[k];
      if (k.indexOf("--") === 0) {
        target.style.setProperty(k, String(val));
      } else if (typeof val === "number" && PX_KEYS.has(k)) {
        target.style[k] = val + "px";
      } else if (val === undefined || val === null) {
        target.style[k] = "";
      } else {
        target.style[k] = String(val);
      }
    }

    if (touchTransform) {
      const x = Number(state.x || 0);
      const y = Number(state.y || 0);
      const xp = Number(state.xPercent || 0);
      const yp = Number(state.yPercent || 0);
      const sx = state.scaleX !== undefined ? Number(state.scaleX) : 1;
      const sy = state.scaleY !== undefined ? Number(state.scaleY) : 1;
      const rot = Number(state.rotation || 0);
      const parts = [];
      if (xp !== 0 || yp !== 0) {
        parts.push("translate(" + xp.toFixed(4) + "%, " + yp.toFixed(4) + "%)");
      }
      if (x !== 0 || y !== 0) {
        parts.push("translate3d(" + x.toFixed(3) + "px, " + y.toFixed(3) + "px, 0px)");
      }
      if (rot !== 0) {
        parts.push("rotate(" + rot.toFixed(4) + "deg)");
      }
      if (sx !== 1 || sy !== 1) {
        parts.push("scale(" + sx.toFixed(5) + ", " + sy.toFixed(5) + ")");
      }
      target.style.transform = parts.length ? parts.join(" ") : "none";
    }
  }

  function applyImmediateSet(target, vars) {
    const props = extractProps(vars);
    const targets = resolveTargets(target);
    for (let i = 0; i < targets.length; i++) {
      const el = targets[i];
      const rec = getBaseline(el);
      const keys = Object.keys(props);
      for (let j = 0; j < keys.length; j++) {
        const k = keys[j];
        if (TRANSFORM_KEYS.has(k)) rec.hasTransform = true;
        rec.props[k] = props[k];
      }
      flushTargetState(el, rec.props, rec.hasTransform);
    }
  }

  function Timeline(opts) {
    this._paused = !!(opts && opts.paused);
    this._time = 0;
    this._timeScale = 1;
    this._entries = [];
    this._nextOrder = 0;
    this._onUpdate = null;
    this._killed = false;
  }

  Timeline.prototype._resolvePosition = function (position) {
    if (typeof position === "number" && Number.isFinite(position)) {
      return Math.max(0, position);
    }
    return this.duration();
  };

  Timeline.prototype._pushOp = function (kind, target, fromVars, toVars, position) {
    const targets = resolveTargets(target);
    if (!targets.length) return this;
    const baseAt = this._resolvePosition(position);
    const meta = toVars || fromVars || {};
    const dur = kind === "set" ? 0 : Math.max(0, Number(meta.duration !== undefined ? meta.duration : 0.5));
    const stagger = Number(meta.stagger || 0);
    const easeFn = resolveEase(meta.ease);
    const immediateRender = meta.immediateRender !== undefined
      ? meta.immediateRender
      : (kind === "fromTo" || kind === "from");
    const onUpdate = typeof meta.onUpdate === "function" ? meta.onUpdate : null;
    const fromProps = fromVars ? extractProps(fromVars) : null;
    const toProps = toVars ? extractProps(toVars) : null;

    for (let i = 0; i < targets.length; i++) {
      const el = targets[i];
      if (fromProps) ensureBaselineProps(el, fromProps);
      if (toProps) ensureBaselineProps(el, toProps);
      this._entries.push({
        type: "op",
        kind: kind,
        target: el,
        fromProps: fromProps,
        toProps: toProps,
        start: baseAt + i * stagger,
        dur: dur,
        easeFn: easeFn,
        immediateRender: immediateRender,
        onUpdate: onUpdate,
        order: this._nextOrder++,
      });
    }
    return this;
  };

  Timeline.prototype.set = function (target, vars, position) {
    return this._pushOp("set", target, null, vars, position);
  };

  Timeline.prototype.to = function (target, vars, position) {
    return this._pushOp("to", target, null, vars, position);
  };

  Timeline.prototype.from = function (target, vars, position) {
    return this._pushOp("from", target, vars, null, position);
  };

  Timeline.prototype.fromTo = function (target, fromVars, toVars, position) {
    return this._pushOp("fromTo", target, fromVars, toVars, position);
  };

  Timeline.prototype.add = function (child, position) {
    if (!child || typeof child._flatten !== "function") return this;
    const at = this._resolvePosition(position);
    this._entries.push({
      type: "child",
      child: child,
      at: at,
      order: this._nextOrder++,
    });
    return this;
  };

  Timeline.prototype._flatten = function (offset, scale, out) {
    const ownScale = Math.abs(this._timeScale) || 1;
    const effScale = scale * ownScale;
    for (let i = 0; i < this._entries.length; i++) {
      const entry = this._entries[i];
      if (entry.type === "child") {
        entry.child._flatten(offset + entry.at / effScale, effScale, out);
      } else {
        out.push({
          kind: entry.kind,
          target: entry.target,
          fromProps: entry.fromProps,
          toProps: entry.toProps,
          start: offset + entry.start / effScale,
          dur: entry.dur / effScale,
          easeFn: entry.easeFn,
          immediateRender: entry.immediateRender,
          onUpdate: entry.onUpdate,
          order: out.length,
        });
      }
    }
  };

  Timeline.prototype._allOps = function () {
    const ops = [];
    this._flatten(0, 1, ops);
    ops.sort(function (a, b) {
      return a.start !== b.start ? a.start - b.start : a.order - b.order;
    });
    return ops;
  };

  Timeline.prototype.duration = function () {
    const ops = [];
    this._flatten(0, 1, ops);
    let maxEnd = 0;
    for (let i = 0; i < ops.length; i++) {
      const end = ops[i].start + ops[i].dur;
      if (end > maxEnd) maxEnd = end;
    }
    return maxEnd;
  };

  Timeline.prototype.totalDuration = function () {
    return this.duration();
  };

  Timeline.prototype.timeScale = function (val) {
    if (arguments.length === 0) return this._timeScale;
    const n = Number(val);
    if (Number.isFinite(n) && n > 0) this._timeScale = n;
    return this;
  };

  Timeline.prototype.eventCallback = function (type, fn) {
    if (type === "onUpdate") {
      if (arguments.length === 1) return this._onUpdate;
      this._onUpdate = typeof fn === "function" ? fn : null;
    }
    return this;
  };

  Timeline.prototype.pause = function (atTime) {
    this._paused = true;
    if (atTime !== undefined && atTime !== null) {
      this.seek(atTime, false);
    }
    return this;
  };

  Timeline.prototype.paused = function (val) {
    if (arguments.length === 0) return this._paused;
    this._paused = !!val;
    return this;
  };

  Timeline.prototype.play = function () {
    this._paused = false;
    return this;
  };

  function evaluateOps(ops, targetTime, upToIndex) {
    const stateMap = new Map();
    const transformFlags = new Map();
    const limit = upToIndex !== undefined ? upToIndex : ops.length;

    for (let i = 0; i < limit; i++) {
      const el = ops[i].target;
      if (!stateMap.has(el)) {
        const base = getBaseline(el);
        stateMap.set(el, Object.assign({}, base.props));
        transformFlags.set(el, base.hasTransform);
      }
    }

    // Pass 1: immediateRender pre-start states (reverse order so earliest op wins per prop).
    for (let i = limit - 1; i >= 0; i--) {
      const op = ops[i];
      if (!op.immediateRender || !op.fromProps) continue;
      const st = stateMap.get(op.target);
      const keys = Object.keys(op.fromProps);
      for (let j = 0; j < keys.length; j++) {
        st[keys[j]] = op.fromProps[keys[j]];
      }
    }

    // Pass 2: chronological replay up to `targetTime`.
    for (let i = 0; i < limit; i++) {
      const op = ops[i];
      if (op.start > targetTime + 1e-9) continue;
      const st = stateMap.get(op.target);
      if (op.kind === "set") {
        const keys = Object.keys(op.toProps || {});
        for (let j = 0; j < keys.length; j++) {
          st[keys[j]] = op.toProps[keys[j]];
        }
      } else if (op.kind === "fromTo") {
        const rawP = op.dur <= 0 ? 1 : clamp01((targetTime - op.start) / op.dur);
        const e = op.easeFn(rawP);
        const keys = Object.keys(op.toProps || {});
        for (let j = 0; j < keys.length; j++) {
          const k = keys[j];
          const fVal = op.fromProps && k in op.fromProps ? op.fromProps[k] : st[k];
          st[k] = interpolateValue(fVal, op.toProps[k], e, k);
        }
      } else if (op.kind === "to") {
        const rawP = op.dur <= 0 ? 1 : clamp01((targetTime - op.start) / op.dur);
        const e = op.easeFn(rawP);
        const startState = evaluateOps(ops, op.start, i).stateMap.get(op.target) || st;
        const keys = Object.keys(op.toProps || {});
        for (let j = 0; j < keys.length; j++) {
          const k = keys[j];
          const fVal = k in startState ? startState[k] : st[k];
          st[k] = interpolateValue(fVal, op.toProps[k], e, k);
        }
      } else if (op.kind === "from") {
        const rawP = op.dur <= 0 ? 1 : clamp01((targetTime - op.start) / op.dur);
        const e = op.easeFn(rawP);
        const startState = evaluateOps(ops, op.start, i).stateMap.get(op.target) || st;
        const keys = Object.keys(op.fromProps || {});
        for (let j = 0; j < keys.length; j++) {
          const k = keys[j];
          const tVal = k in startState ? startState[k] : st[k];
          st[k] = interpolateValue(op.fromProps[k], tVal, e, k);
        }
      }
    }

    return { stateMap: stateMap, transformFlags: transformFlags };
  }

  Timeline.prototype.seek = function (timeSec) {
    if (this._killed) return this;
    const t = Math.max(0, Number(timeSec) || 0);
    this._time = t;
    const ops = this._allOps();
    const res = evaluateOps(ops, t, ops.length);

    res.stateMap.forEach(function (st, el) {
      flushTargetState(el, st, res.transformFlags.get(el) === true);
    });

    for (let i = 0; i < ops.length; i++) {
      if (ops[i].onUpdate) {
        ops[i].onUpdate();
      }
    }
    if (this._onUpdate) {
      this._onUpdate();
    }
    return this;
  };

  Timeline.prototype.time = function (timeSec) {
    if (arguments.length === 0) return this._time;
    return this.seek(timeSec);
  };

  Timeline.prototype.progress = function (p) {
    const dur = this.duration();
    if (arguments.length === 0) return dur > 0 ? clamp01(this._time / dur) : 0;
    return this.seek(clamp01(Number(p) || 0) * dur);
  };

  Timeline.prototype.kill = function () {
    this._killed = true;
    this._entries = [];
    this._onUpdate = null;
    return this;
  };

  global.OpenClipsTimeline = {
    timeline: function (opts) {
      return new Timeline(opts);
    },
    set: applyImmediateSet,
  };
})(typeof window !== "undefined" ? window : globalThis);
