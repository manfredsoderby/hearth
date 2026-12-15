// Allegra moments (state choice for the TV home page). Run: node tests/test_moments.js
const assert = require("assert");
const HM = require("../screensaver/www/allegra-moments.js");
let t = 1e6, rechecks = [];
const m = HM.create({ now: () => t, recheck: ms => rechecks.push(ms) });
const S = (o) => Object.assign({ sat: "idle", mute: "off", alarm: "off", music: "idle" }, o);
const d = (o, extra) => m.decide(Object.assign({ S: S(o), rest: "signature", prev: "signature", hold: 0, timer: false }, extra));

assert.strictEqual(d({}), "signature");
assert.strictEqual(d({ sat: "processing" }), "thinking");
assert.strictEqual(d({ sat: "responding" }), "speaking");
assert.strictEqual(d({ sat: "idle" }, { hold: t + 500 }), "speaking", "held after a reply");
assert.strictEqual(d({ alarm: "on" }), "alarm");
assert.strictEqual(d({}, { timer: true }), "timer");
assert.strictEqual(d({ alarm: "on" }, { timer: true }), "alarm", "ringing beats a running timer");
assert.strictEqual(d({}, { ring: true }), "alarm", "a timer that ran out rings (alarm pose) even without the alarm switch");
assert.strictEqual(d({ music: "playing" }, { ring: true }), "alarm");
assert.strictEqual(d({ sat: "responding" }, { timer: true }), "timer", "a running timer outranks speaking");
assert.strictEqual(d({ sat: "responding", alarm: "on" }), "alarm", "ringing outranks speaking");
assert.strictEqual(d({ sat: "responding" }, { ring: true }), "alarm");
assert.strictEqual(d({ sat: "idle" }, { hold: t + 500, timer: true }), "timer", "the speaking hold does not win either");
assert.strictEqual(d({ sat: "processing" }, { timer: true }), "thinking", "she still thinks when asked");
assert.strictEqual(d({ sat: "responding" }), "speaking", "no timer: speaking as before");
assert.strictEqual(d({ music: "playing" }), "music");
assert.strictEqual(d({ mute: "on" }), "muted");
assert.strictEqual(d({ sat: null }), "sleep");
assert.strictEqual(d({ sat: "unavailable", mute: "on" }), "sleep", "no satellite: sleep, not muted");
// nod and interrupted
assert.strictEqual(d({ sat: "listening" }, { prev: "signature" }), "nod");
t += 400; assert.strictEqual(d({ sat: "listening" }, { prev: "nod" }), "listening");
assert.strictEqual(d({ sat: "listening" }, { prev: "speaking" }), "interrupted");
t += 800; assert.strictEqual(d({ sat: "listening" }, { prev: "interrupted" }), "listening");
// events: fresh ones play, old ones and replays do not
t += 5000; rechecks = [];
m.ingest([{ seq: 10, name: "confuse", sec: 4, ago: 1 }]);
assert.strictEqual(d({}), "confused"); assert.ok(rechecks.length, "asks to be called again when it ends");
t += 4000; assert.strictEqual(d({}), "signature", "confused ends");
m.ingest([{ seq: 10, name: "confuse", sec: 4, ago: 5 }]); assert.strictEqual(d({}), "signature", "same event is not replayed");
m.ingest([{ seq: 11, name: "sorry", sec: 8, ago: 30 }]); assert.strictEqual(d({}), "signature", "stale event ignored");
m.ingest([{ seq: 12, name: "sorry", sec: 8, ago: 0 }, { seq: 13, name: "bogus", sec: 3, ago: 0 }, null, { seq: "x" }]);
assert.strictEqual(d({}), "sorry");
assert.strictEqual(d({ sat: "listening" }, { prev: "sorry" }), "nod", "voice beats a moment");
t += 9000;
m.ingest([{ seq: 14, name: "delight", sec: 3, ago: 0 }]); assert.strictEqual(d({}), "delight");
t += 3100; m.ingest([{ seq: 15, name: "forget", sec: 9, ago: 0 }]); assert.strictEqual(d({}), "forgetting");
assert.strictEqual(d({ alarm: "on" }), "alarm", "a ringing alarm outranks a moment");
t += 9100; m.ingest([{ seq: 16, name: "gust", sec: 6, ago: 0 }]); assert.strictEqual(d({}), "pinwheel");
t += 6100;
m.ingest([{ seq: 17, name: "done", sec: 0, ago: 0 }]); assert.strictEqual(d({}), "done"); t += 500; assert.strictEqual(d({}), "signature");
assert.doesNotThrow(() => { m.ingest(undefined); m.ingest("x"); m.ingest([{ seq: 18, name: "constructor", ago: 0 }]); });
assert.strictEqual(d({}), "signature", "prototype names are not moments");
// a fresh page (first poll) with an old backlog plays nothing but remembers the numbers
const m2 = HM.create({ now: () => t }); m2.ingest([{ seq: 1, name: "sorry", sec: 8, ago: 60 }]);
assert.strictEqual(m2.decide({ S: S({}), rest: "idle", prev: "idle", hold: 0, timer: false }), "idle");
console.log("moments: all tests passed");
