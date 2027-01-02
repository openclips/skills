/**
 * OpenClips Moves (`vendor/moves.js`): movement that speeds up and slows down, for a scene that draws itself.
 *
 * What makes a drawn film stiff is seldom the picture. A camera that comes to rest at every point of its way, a thing
 * that flies at one speed and stops dead, rows that all start at once: each arrives on time and still jerks. These five
 * functions have no such corner. Each one is made once and then asked with a second (`tl.time()`), so it can be sought
 * to any frame, and motion blur sees its real path.
 *
 *   <script src="../vendor/moves.js"></script>
 *   const { through, orbit, flight, wave, rows } = OpenClipsMoves;
 *
 *   // One value, or an object or a list of values, through its points without stopping on the way.
 *   const view = through([[0, { x: 0, zoom: 1 }], [2, { x: 300, zoom: 1.2 }], [3, { x: 900, zoom: 4 }]], { log: ["zoom"] });
 *   view(1.4).zoom
 *
 *   // From one state to another along a curve that was measured in an example (`movement[].keys`).
 *   const turn = through([[11.0, near], [11.9, front]], { curve: [[11.04, 0], [11.45, 0.45], [11.87, 1]] });
 *
 *   // A camera that walks around a thing: degrees around and above it, how far away, and what it looks at.
 *   const eye = orbit([{ t: 8, around: 0, above: 0, far: 40, at: [0, 0, 0] }, { t: 8.8, around: 31, above: 27, far: 24, at: [2, 0, 0] }]);
 *   camera.position.set(...eye(t).position); camera.lookAt(...eye(t).at);
 *
 *   // A thing that flies to its place, and lands softly.
 *   const tile = flight({ from: [4, -2, 9], to: [0, 0, 0], lands: 16.8, takes: 0.7, lift: [0, 0.6, 0] });
 *   mesh.position.set(...tile(t).at);
 *
 *   // Many things one after another, and a wall that opens row by row.
 *   const pops = wave({ count: 40, from: 12, to: 12.9, takes: 0.25 });       pops(t, i)      // 0 to 1
 *   const opens = rows({ count: 14, from: 20.1, to: 20.35, takes: 0.4, reach: 30 });   opens(t, row)   // how far this row is
 */
(function (global) {
  "use strict";

  const clamp01 = (u) => (u < 0 ? 0 : u > 1 ? 1 : u);

  // Rest, speed up, slow down, rest, with no corner in the speed either. `early` puts the top speed before the middle,
  // because what comes to a viewer slows down for longer than it speeds up.
  const smooth = (u, early) => {
    const w = Math.pow(clamp01(u), early || 1);
    return w * w * w * (10 - 15 * w + 6 * w * w);
  };

  // A curve through points that never swings beyond them. At its ends it rests, or goes on moving with `moving`.
  function line(times, values, moving) {
    const n = times.length, steep = [], slope = new Array(n).fill(0);
    for (let i = 0; i < n - 1; i++) steep.push((values[i + 1] - values[i]) / (times[i + 1] - times[i]));
    for (let i = 1; i < n - 1; i++) {
      const a = steep[i - 1], b = steep[i], before = times[i] - times[i - 1], after = times[i + 1] - times[i];
      if (a * b > 0) slope[i] = (3 * (before + after)) / ((2 * after + before) / a + (after + 2 * before) / b);
    }
    if (moving) { slope[0] = steep[0]; slope[n - 1] = steep[n - 2]; }
    return function (t) {
      if (t <= times[0]) return values[0];
      if (t >= times[n - 1]) return values[n - 1];
      let i = 0;
      while (t >= times[i + 1]) i++;
      const h = times[i + 1] - times[i], u = (t - times[i]) / h, u2 = u * u, u3 = u2 * u;
      return (2 * u3 - 3 * u2 + 1) * values[i] + (u3 - 2 * u2 + u) * h * slope[i] + (3 * u2 - 2 * u3) * values[i + 1] + (u3 - u2) * h * slope[i + 1];
    };
  }

  function check(points, name) {
    if (!Array.isArray(points) || points.length < 2) throw new Error("OpenClipsMoves." + name + " needs two points or more, each [second, value].");
    points.forEach(function (point, i) {
      if (!Number.isFinite(point[0]) || (i && point[0] <= points[i - 1][0])) throw new Error("OpenClipsMoves." + name + ": each point comes later than the one before it.");
    });
  }

  function through(points, options) {
    const how = options || {}, first = points && points[0] && points[0][1];
    check(points, "through");
    if (how.curve) {
      check(how.curve, "through");
      const share = line(how.curve.map((p) => p[0]), how.curve.map((p) => p[1]), false);
      const ends = through([[0, first], [1, points[points.length - 1][1]]], { log: how.log, moving: true });
      return (t) => ends(clamp01(share(t)));
    }
    const times = points.map((p) => p[0]);
    const one = function (pick, log) {
      const values = points.map(pick);
      if (!values.every((v) => Number.isFinite(v) && (!log || v > 0))) throw new Error("OpenClipsMoves.through: every point has the same numbers" + (log ? ", above 0 for `log`." : "."));
      const found = line(times, log ? values.map(Math.log) : values, how.moving);
      return log ? (t) => Math.exp(found(t)) : found;
    };
    if (typeof first === "number") return one((p) => p[1], how.log === true);
    const names = Object.keys(first), logs = Array.isArray(how.log) ? how.log : [];
    const each = names.map((name) => one((p) => p[1][name], logs.includes(name)));
    return function (t) {
      const now = Array.isArray(first) ? [] : {};
      names.forEach((name, i) => { now[name] = each[i](t); });
      return now;
    };
  }

  // In a straight line from one place to another a camera cuts through the circle and comes too close. Around the thing
  // it keeps its distance, and a way in or out goes by shares, since half as far looks twice as near.
  function orbit(stations, options) {
    const at = through(stations.map((s) => [s.t, [s.around || 0, s.above || 0, s.far, ...(s.at || [0, 0, 0])]]), { ...options, log: ["2"] });
    return function (t) {
      const [around, above, far, x, y, z] = at(t), a = (around * Math.PI) / 180, b = (above * Math.PI) / 180;
      return { position: [x + far * Math.cos(b) * Math.sin(a), y + far * Math.sin(b), z + far * Math.cos(b) * Math.cos(a)], at: [x, y, z], around, above, far };
    };
  }

  function flight(options) {
    const { from, to, lands, takes = 0.7, lift = [0, 0, 0], early = 0.8 } = options;
    if (!(takes > 0) || !Number.isFinite(lands) || !Array.isArray(from) || !Array.isArray(to)) throw new Error("OpenClipsMoves.flight needs `from`, `to`, `lands` and `takes`.");
    return function (t) {
      const u = clamp01((t - lands + takes) / takes), share = smooth(u, early), step = 1e-3;
      const over = Math.sin(Math.PI * share);
      return {
        at: from.map((a, i) => a + (to[i] - a) * share + over * (lift[i] || 0)),
        share: share,
        speed: (smooth(u + step, early) - smooth(u - step, early)) / (2 * step),     // 0 at rest, about 2 at its fastest
        there: u >= 1,
      };
    };
  }

  // The first few start apart from each other and the rest come closer and closer: an even beat reads as a machine.
  function wave(options) {
    const { count, from, to, takes = 0.3, bend = 0.75, early = 0.8 } = options;
    if (!(count > 0) || !(to >= from) || !(takes > 0)) throw new Error("OpenClipsMoves.wave needs `count`, `from`, `to` and `takes`.");
    return (t, i) => smooth((t - from - (to - from) * Math.pow(count > 1 ? i / (count - 1) : 0, bend)) / takes, early);
  }

  // Rows leave to the left and to the right by turns, the middle ones first, faster and faster as they go.
  function rows(options) {
    const { count, from, to, takes = 0.45, reach } = options, middle = (count - 1) / 2;
    if (!(count > 0) || !(to >= from) || !(takes > 0) || !(reach > 0)) throw new Error("OpenClipsMoves.rows needs `count`, `from`, `to`, `takes` and `reach`.");
    return function (t, row) {
      const starts = from + ((to - from) * Math.abs(row - middle)) / Math.max(1, middle);
      return (row % 2 ? 1 : -1) * reach * Math.pow(clamp01((t - starts) / takes), 2.6);
    };
  }

  global.OpenClipsMoves = { through: through, orbit: orbit, flight: flight, wave: wave, rows: rows, smooth: smooth };
})(typeof window !== "undefined" ? window : globalThis);
