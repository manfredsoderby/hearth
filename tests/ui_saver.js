// Browser test of the screensaver page: small now-playing card top-left, photographer-first credit. Run: node tests/ui_saver.js
const { spawn } = require("child_process"); const assert = require("assert");
let chromium; try { chromium = require("playwright").chromium; } catch (e) { try { chromium = require("/opt/node22/lib/node_modules/playwright").chromium; } catch (e2) { console.log("ui_saver: SKIPPED (no playwright)"); process.exit(0); } }
const PORT = 19000 + Math.floor(Math.random() * 900);
const hub = spawn("python3", ["tests/fake_hub.py", String(PORT)], { stdio: "inherit" });
const sleep = ms => new Promise(r => setTimeout(r, ms));
const PNG = Buffer.from("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==", "base64");
(async () => {
  await sleep(800);
  const exe = ["/usr/bin/google-chrome", "/usr/bin/chromium"].find(p => require("fs").existsSync(p));
  const b = await chromium.launch({ executablePath: exe, args: ["--no-sandbox"] });
  const pg = await b.newPage({ viewport: { width: 1920, height: 1080 } });
  const errs = []; pg.on("pageerror", e => errs.push(String(e)));
  await pg.route("**/photos.json", r => r.fulfill({ json: { settings: { seconds: 60, fade: 1, fit: "fill" }, photos: [{ id: "x", src: "https://images.unsplash.com/p.png", name: "Ada Photographer", profile: "https://unsplash.com/@ada?utm_source=hearth", link: "https://unsplash.com/photos/x", color: "#000000", alt: "" }] } }));
  await pg.route("https://images.unsplash.com/**", r => r.fulfill({ body: PNG, contentType: "image/png" }));
  const t00 = Date.now();
  await pg.route("**/nowplaying.json", r => r.fulfill({ json: { state: "playing", title: "Song title", artist: "An Artist", position: Math.floor(10 + (Date.now() - t00) / 1000), age: 0.4, duration: 200, night: 0 } }));
  await pg.goto(`http://127.0.0.1:${PORT}/saver`); await sleep(3000);
  const cr = await pg.$eval("#credit", e => ({ t: e.textContent, who: e.querySelector("a.who") && e.querySelector("a.who").textContent, href: e.querySelector("a.who") && e.querySelector("a.who").href, r: e.getBoundingClientRect().toJSON() }));
  assert.strictEqual(cr.t, "Photo by Ada Photographer on Unsplash"); assert.strictEqual(cr.who, "Ada Photographer"); assert.ok(cr.href.includes("utm_source=hearth"));
  const np = await pg.$eval(".np", e => ({ r: e.getBoundingClientRect().toJSON(), on: e.classList.contains("on") }));
  assert.ok(np.on, "card visible while playing");
  // the song clock counts every second, steadily, between polls (server says position 10 and is 0 s old)
  const secs = async () => { const t = await pg.$eval(".np .t0", e => e.textContent); const m = t.split(":"); return +m[0] * 60 + +m[1]; };
  const a = await secs(); await new Promise(r => setTimeout(r, 2300)); const c = await secs();
  assert.ok(c - a >= 2 && c - a <= 3, "song clock counted " + a + " -> " + c);
  assert.ok(np.r.left < 100 && np.r.top < 100, "card is top left: " + JSON.stringify(np.r));
  assert.ok(np.r.width <= 1920 * 0.32 && np.r.height <= 1080 * 0.3, "card is small: " + np.r.width + "x" + np.r.height);
  assert.ok(cr.r.top > np.r.bottom, "credit and card do not collide");
  assert.deepStrictEqual(errs, []);
  await pg.screenshot({ path: "/tmp/saver.png" });
  await b.close(); hub.kill(); console.log("ui_saver: all checks passed");
})().catch(e => { console.error("ui_saver FAILED:", e.message); hub.kill(); process.exit(1); });
