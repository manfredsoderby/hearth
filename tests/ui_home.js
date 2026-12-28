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
  await pg.addInitScript(() => { window.__st = []; window.addEventListener("allegra-state", e => window.__st.push(e.detail)); });
  await pg.goto(`http://127.0.0.1:${PORT}/home`); await sleep(1500);
  // a timer that runs out: countdown readout, timer pose, then ringing (alarm pose, pulsing readout)
  assert.ok(await pg.$eval("#big", e => e.classList.contains("on")), "big countdown visible"); assert.match(await pg.$eval("#big .n", e => e.textContent), /^0:0[1-5]$/);
  await sleep(5200); assert.ok(await pg.$eval("#big", e => e.classList.contains("ring")), "readout rings at zero");
  const seq = await pg.evaluate(() => window.__st); assert.ok(seq.includes("timer") && seq.indexOf("alarm") > seq.indexOf("timer"), "poses: " + seq);
  const txt = s => pg.$eval(s, e => e.textContent), vis = s => pg.$eval(s, e => getComputedStyle(e).display !== "none" && getComputedStyle(e).opacity !== "0");
  const key = async (k, n = 1) => { for (let i = 0; i < n; i++) { await pg.keyboard.press(k); await sleep(120); } };
  const tiles = () => pg.$$eval(".tile", ts => ts.map(t => ({ label: t.textContent, x: Math.round(t.getBoundingClientRect().left + t.offsetWidth / 2), y: Math.round(t.getBoundingClientRect().top + t.offsetHeight / 2), f: t.classList.contains("f") })));
  // clock and font
  assert.match(await txt("#ct"), /^\d\d:\d\d$/); assert.match(await txt("#cd"), /^[A-Z][a-z]{2} \d{1,2}$/);
  assert.ok((await pg.$eval("#ct", e => getComputedStyle(e).fontFamily)).includes("Xmind"));
  const sz = await pg.evaluate(() => [getComputedStyle(document.getElementById("ct")).fontSize, getComputedStyle(document.getElementById("cd")).fontSize]); assert.strictEqual(sz[0], sz[1], "date and clock same size");
  assert.ok(await pg.evaluate(() => document.fonts.check("400 20px Xmind")), "Xmind font loads from the hub");
  // her words
  await sleep(2500); assert.ok((await txt("#words")).includes("Magic Flute"), "reply shown beside her");
  const wr = await pg.$eval("#words", e => { const r = e.getBoundingClientRect(); return { l: r.left, r: r.right, t: r.top, b: r.bottom, W: innerWidth, H: innerHeight }; });
  assert.ok(wr.r <= wr.W && wr.t >= 0 && wr.b <= wr.H, "her words stay on screen"); const parting = await pg.evaluate(() => document.body.classList.contains("parting"));
  if (parting) { const bb = await pg.$eval("#big", e => e.getBoundingClientRect().bottom); assert.ok(wr.t >= bb - 2 && wr.r < wr.W * 0.5, "while the readout fills the left, her words sit under it"); }
  else assert.ok(wr.l >= wr.W * 0.7, "her words sit to the right of her, clear of the plant");
  const pc = await pg.evaluate(() => { try { const c = document.getElementById("allegra").contentDocument.getElementById("c"); const r = c && c.getBoundingClientRect(); return r && r.width ? [r.left, r.right] : null; } catch (e) { return null; } });
  if (pc && !parting) { const vis = await pg.evaluate(() => { const c = document.getElementById("allegra").contentDocument.getElementById("c"); const r = c.getBoundingClientRect(); return [r.left, r.right]; }); assert.ok(wr.l >= vis[1] - 0.02 * wr.W, "her words do not overlap the plant canvas: " + wr.l + " vs " + vis[1]); }
  // settings cog
  await key("ArrowUp"); assert.ok(await pg.$eval("#cog", e => e.classList.contains("f"))); await key("Enter");
  assert.ok((await txt("#info")).includes("Settings") && (await txt("#info")).includes("Google's screen")); await key("Escape"); assert.ok(!(await pg.$eval("#info", e => e.classList.contains("on"))));
  await key("ArrowDown"); assert.ok(!(await pg.$eval("#cog", e => e.classList.contains("f"))));
  // Watch wheel
  await key("ArrowLeft"); await key("Enter"); await sleep(300);
  assert.strictEqual((await txt("#wtitle")).toLowerCase(), "watch"); if (pc) assert.strictEqual(await pg.$eval("#face", e => e.className), "on", "still sunflower in the wheel centre"); assert.ok(await vis("#hint"));
  let t = await tiles(); assert.ok(t.length >= 4, "tiles " + t.length); assert.strictEqual(t.filter(x => x.f).length, 1);
  assert.ok(t.some(x => x.x < 960) && t.some(x => x.x > 960), "ring on both sides"); assert.ok(t.some(x => x.y > 410) && t.some(x => x.y < 410), "ring above and below");
  // Down must bring the app BELOW the focus into the focus (focus is on the right side; the tile just under it, y larger, becomes focused)
  { const f0 = t.find(x => x.f), below = t.filter(x => x.x > 960 && x.y > f0.y).sort((p, q) => p.y - q.y)[0];
    if (below) { await key("ArrowDown"); await sleep(500); assert.strictEqual((await tiles()).find(x => x.f).label, below.label, "Down focuses the app below"); await key("ArrowUp"); await sleep(500); assert.strictEqual((await tiles()).find(x => x.f).label, f0.label, "Up goes back"); } }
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
  // Home: categories only, each with its own menu; she moves aside
  await key("ArrowRight", 2); await key("Enter"); await sleep(300);
  t = await tiles(); assert.deepStrictEqual(t.map(x => x.label), ["Lights", "Air", "Clock", "Lists", "Today", "+"]);
  assert.ok(t.every(x => Math.abs(x.x - 960) >= 400), "no tile in her column: " + t.map(x => x.x));
  assert.strictEqual(t.find(x => x.f).label, "Lights"); await key("Enter"); await sleep(600);
  assert.strictEqual(await txt("#menu h2"), "Lights"); assert.ok(await pg.evaluate(() => document.body.classList.contains("parting")), "she moves aside");
  assert.strictEqual(await pg.$$eval("#menu .row", r => r.length), 4); assert.strictEqual(await pg.$$eval("#menu .row.f", r => r.length), 0);
  assert.ok((await txt("#menu")).includes("Switching from the TV is off"), "nothing to switch");
  await key("Escape"); assert.ok(await pg.$eval("#wheel", e => e.classList.contains("on")) && !(await pg.$eval("#menu", e => e.classList.contains("on"))), "Back returns to the Home wheel");
  for (const name of ["Air", "Clock", "Lists", "Today"]) {
    for (let i = 0; i < 8 && (await tiles()).find(x => x.f).label !== name; i++) await key("ArrowDown");
    await key("Enter"); await sleep(600); assert.strictEqual(await txt("#menu h2"), name); assert.ok(!(await txt("#menu")).includes("not answering"), name); await key("Escape");
  }
  await key("Escape");

  // ring geometry: 3..8 tiles, 16:9 / 4:3 / 720p. No overlaps, inside the 5% overscan margin, title clear of the top tile, hint clear of the pills.
  for (const [w, h] of [[1920, 1080], [1440, 1080], [1280, 720]]) for (let n = 2; n <= 7; n++) {
    const g = await b.newPage({ viewport: { width: w, height: h } });
    await g.addInitScript(n => localStorage.setItem("hearth-wheel-watch", JSON.stringify(Array.from({ length: n }, (_, i) => [null, "App " + i]))), n);
    await g.goto(`http://127.0.0.1:${PORT}/home`); await sleep(500); await g.keyboard.press("ArrowLeft"); await g.keyboard.press("Enter"); await sleep(250);
    const r = await g.evaluate(() => {
      const bx = e => { const r = e.getBoundingClientRect(); return [r.left, r.top, r.right, r.bottom]; };
      return { tiles: Array.from(document.querySelectorAll(".tile")).map(bx), title: bx(document.getElementById("wtitle").firstChild ? (() => { const rg = document.createRange(); rg.selectNodeContents(document.getElementById("wtitle")); return rg; })() : document.getElementById("wtitle")), hint: bx(document.getElementById("hint")), pills: bx(document.getElementById("pills").firstChild) };
    });
    const tag = `${w}x${h} n=${n}`; const T = r.tiles;
    for (let i = 0; i < T.length; i++) {
      assert.ok(T[i][0] >= w * 0.05 && T[i][2] <= w * 0.95 && T[i][1] >= h * 0.05 && T[i][3] <= h * 0.95, tag + " tile " + i + " inside the 5% margin " + T[i].map(Math.round));
      assert.ok(T[i][1] > r.title[3] + 4, tag + " tile clear of the title");
      assert.ok(T[i][3] < r.pills[1], tag + " tile above the pills");
      for (let j = i + 1; j < T.length; j++) assert.ok(T[i][2] <= T[j][0] || T[j][2] <= T[i][0] || T[i][3] <= T[j][1] || T[j][3] <= T[i][1], `${tag} tiles ${i} and ${j} overlap`);
    }
    assert.ok(r.title[1] >= h * 0.04, tag + " title inside the top margin"); assert.ok(r.hint[3] <= r.pills[1], tag + " hint above the pills");
    await g.close();
  }
  assert.deepStrictEqual(errs, [], "page errors"); await b.close(); hub.kill(); console.log("ui_home: all checks passed");
})().catch(e => { console.error("ui_home FAILED:", e.message); hub.kill(); process.exit(1); });
