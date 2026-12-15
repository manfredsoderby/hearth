/* Allegra's moments for the TV home page: which plant state to show, from the hub feed (allegra.json) and its one-off events.
   Same priority order as the plant page's own decide(). No art in here, only state names. Plain ES5 so it also runs in node for tests.
   HearthMoments.create({now, recheck}) -> { ingest(events), decide(ctx) }   (recheck(ms) asks the caller to call decide() again in ms) */
(function (root) {
  var MAP = { confuse: ["confused", 4], sorry: ["sorry", 8], delight: ["delight", 3], forget: ["forgetting", 9], gust: ["pinwheel", 6], done: ["done", 1.1] };
  var FRESH = 8;   // seconds: an event older than this when first seen (page just opened, hub restarted) is not replayed

  function create(opts) {
    opts = opts || {};
    var clock = opts.now || Date.now, recheck = opts.recheck || function () {};
    var until = { confused: 0, sorry: 0, delight: 0, forgetting: 0, pinwheel: 0, done: 0 };
    var seen = null, nodUntil = 0, intUntil = 0;

    function ingest(events) {
      if (!Array.isArray(events)) return;
      var max = seen;
      events.forEach(function (e) {
        if (!e || typeof e.seq !== "number" || typeof e.name !== "string") return;
        if (max === null || e.seq > max) max = e.seq;
        if (seen !== null && e.seq <= seen) return;
        var m = MAP.hasOwnProperty(e.name) ? MAP[e.name] : null, ago = +e.ago || 0;
        if (!m || ago > FRESH) return;
        var left = ((e.sec > 0 ? e.sec : m[1]) - ago) * 1000;
        if (left <= 0) return;
        until[m[0]] = clock() + left;
        recheck(left + 30);
      });
      if (max !== null) seen = max;
    }

    // ctx: S {sat, mute, alarm, music}, rest (resting look), prev (state now shown), hold (ms timestamp: keep speaking), timer (a timer is running), ring (a timer has just run out)
    function decide(ctx) {
      var now = clock(), S = ctx.S, prev = ctx.prev, st = ctx.rest;
      var sat = S.sat, known = !(sat == null || sat === "unavailable" || sat === "unknown");
      if (sat === "listening" && (prev === "speaking" || prev === "interrupted")) {
        if (now >= intUntil && prev === "speaking") { intUntil = now + 700; recheck(720); }
        st = now < intUntil ? "interrupted" : "listening";
      } else if (sat === "listening") {
        st = "listening";
        if (["listening", "nod", "speaking", "interrupted", "sleep"].indexOf(prev) < 0 && now >= nodUntil + 1500) { nodUntil = now + 320; recheck(340); }
        if (now < nodUntil) st = "nod";
      } else if (sat === "processing") st = "thinking";
      // M, 15 Dec: the signature poses (a ringing alarm or timer, then a running timer) outrank speaking. Her words still show beside her.
      else if (S.alarm === "on" || ctx.ring) st = "alarm";
      else if (ctx.timer) st = "timer";
      else if (sat === "responding") st = "speaking";
      else if (now < (ctx.hold || 0)) st = "speaking";
      else if (now < until.done) { st = until.done - now > 650 ? "done" : ctx.rest; if (st === ctx.rest) recheck(until.done - now + 20); }
      else if (now < until.confused) st = "confused";
      else if (now < until.sorry) st = "sorry";
      else if (now < until.delight) st = "delight";
      else if (now < until.forgetting) st = "forgetting";
      else if (now < until.pinwheel) st = "pinwheel";
      else if (S.music === "playing") st = "music";
      else if (S.mute === "on" && known) st = "muted";
      else if (S.mute === "on" || !known) st = "sleep";
      return st;
    }
    return { ingest: ingest, decide: decide };
  }
  var api = { create: create };
  if (typeof module !== "undefined" && module.exports) module.exports = api; else root.HearthMoments = api;
})(typeof window !== "undefined" ? window : this);
