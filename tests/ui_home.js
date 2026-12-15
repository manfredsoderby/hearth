// Browser test of the TV home page (needs playwright + Chrome). Run: node tests/ui_home.js   Exit 0 = pass. Skips (exit 0, says so) if no browser.
const { spawn } = require("child_process"); const assert = require("assert");
let chromium; try { chromium = require("playwright").chromium; } catch (e) { try { chromium = require("/opt/node22/lib/node_modules/playwright").chromium; } catch (e2) { console.log("ui_home: SKIPPED (no playwright)"); process.exit(0); } }
const PORT = 18000 + Math.floor(Math.random() * 1000);
const hub = spawn("python3", ["tests/fake_hub.py", String(PORT)], { stdio: "inherit" });
const sleep = ms => new Promise(r => setTimeout(r, ms));
(async () => {
  await sleep(800);
  const exe = ["/usr/bin/google-chrome", "/usr/bin/chromium"].find(p => require("fs").existsSync(p));
  const b = await chromium.launch({ executablePath: exe, args: ["--no-sandbox"] });
  const pg = await b.newPage({ viewport: { width: 1920, height: 1080 } });
  const errs = []; pg.on("pageerror", e => errs.push(String(e)));
  await pg.goto(`http://127.0.0.1:${PORT}/home`); await sleep(1500);
  const txt = s => pg.$eval(s, e => e.textContent), vis = s => pg.$eval(s, e => getComputedStyle(e).display !== "none" && getComputedStyle(e).opacity !== "0");
  const key = async (k, n = 1) => { for (let i = 0; i < n; i++) { await pg.keyboard.press(k); await sleep(120); } };
  const tiles = () => pg.$$eval(".tile", ts => ts.map(t => ({ label: t.textContent, x: Math.round(t.getBoundingClientRect().left + t.offsetWidth / 2), y: Math.round(t.getBoundingClientRect().top + t.offsetHeight / 2), f: t.classList.contains("f") })));
  // clock and font
  assert.match(await txt("#ct"), /^\d\d:\d\d$/); assert.match(await txt("#cd"), /^[A-Z][a-z]{2} \d{1,2}$/);
  assert.ok((await pg.$eval("#ct", e => getComputedStyle(e).fontFamily)).includes("Xmind"));
  const sz = await pg.evaluate(() => [getComputedStyle(document.getElementById("ct")).fontSize, getComputedStyle(document.getElementById("cd")).fontSize]); assert.strictEqual(sz[0], sz[1], "date and clock same size");
  assert.ok(await pg.evaluate(() => document.fonts.check("400 20px Xmind")), "Xmind font loads from the hub");
  // her words
  await sleep(600); assert.ok((await txt("#words")).includes("Magic Flute"), "reply shown under her");
  // settings cog
  await key("ArrowUp"); assert.ok(await pg.$eval("#cog", e => e.classList.contains("f"))); await key("Enter");
  assert.ok((await txt("#info")).includes("Settings") && (await txt("#info")).includes("Google's screen")); await key("Escape"); assert.ok(!(await pg.$eval("#info", e => e.classList.contains("on"))));
  await key("ArrowDown"); assert.ok(!(await pg.$eval("#cog", e => e.classList.contains("f"))));
  // Watch wheel
  await key("ArrowLeft"); await key("Enter"); await sleep(300);
  assert.strictEqual((await txt("#wtitle")).toLowerCase(), "watch"); assert.ok(await vis("#hint"));
  let t = await tiles(); assert.ok(t.length >= 4, "tiles " + t.length); assert.strictEqual(t.filter(x => x.f).length, 1);
  assert.ok(t.some(x => x.x < 960) && t.some(x => x.x > 960), "ring on both sides"); assert.ok(t.some(x => x.y > 410) && t.some(x => x.y < 410), "ring above and below");
  const before = JSON.stringify(t.map(x => [x.x, x.y])); await key("ArrowDown"); await sleep(500); assert.notStrictEqual(JSON.stringify((await tiles()).map(x => [x.x, x.y])), before, "Down spins the ring");
  // hold OK 0.6 s on an app: Remove / Keep panel, Keep preselected, Back keeps it
  await key("ArrowLeft"); const n0 = (await tiles()).length; await pg.keyboard.down("Enter"); await sleep(900); await pg.keyboard.up("Enter"); await sleep(200);
  assert.ok((await txt("#confirm")).includes("Remove") && (await pg.$eval("#confirm .rw.f", e => e.textContent)) === "Keep"); await key("Escape"); assert.strictEqual((await tiles()).length, n0, "Keep leaves the app");
  await key("Escape"); await sleep(200); assert.ok(!(await pg.$eval("#wheel", e => e.classList.contains("on"))));
  // Listen wheel: placeholder says what it will be
  await key("ArrowRight"); await key("Enter"); await sleep(300); t = await tiles(); assert.ok(t.some(x => x.label === "Radio"));
  await key("ArrowLeft"); await sleep(100); for (let i = 0; i < 6 && (await tiles()).find(x => x.f).label !== "Radio"; i++) await key("ArrowDown", 1);
  const focused = (await tiles()).find(x => x.f).label; assert.strictEqual(focused, "Radio", "could focus the Radio placeholder"); await key("Enter"); await sleep(150); assert.ok((await txt("#info")).includes("Not built yet")); await key("Escape"); assert.ok(await pg.$eval("#wheel", e => e.classList.contains("on")), "back in the wheel");
  await key("Escape");
  // Home stats: real rows
  await key("ArrowRight", 2); await key("Enter"); await sleep(300);
  for (let i = 0; i < 6 && (await tiles()).find(x => x.f).label !== "Home stats"; i++) await key("ArrowDown", 1);
  assert.strictEqual((await tiles()).find(x => x.f).label, "Home stats"); await key("Enter"); await sleep(1200);
  const st = await txt("#info"); assert.ok(st.includes("21.5") && st.includes("812") && st.includes("ppm"), "stats rows: " + st);
  await key("Escape"); await key("Escape");
  assert.deepStrictEqual(errs, [], "page errors"); await b.close(); hub.kill(); console.log("ui_home: all checks passed");
})().catch(e => { console.error("ui_home FAILED:", e.message); hub.kill(); process.exit(1); });
