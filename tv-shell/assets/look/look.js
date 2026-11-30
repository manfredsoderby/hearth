// Allegra on the TV, light renderer (step B). Also runs the tuning page's original shader (?ref=1) for side-by-side checks.
// URL options: ref=1 · scale=0.75 (render size) · mode=idle|listening|listenSpin|thinking|responding · seq=1 (loop the sequence)
//              idlefps=30 · freeze=<seconds> (draw one still frame at that time, for comparisons) · minutes=N (stop after N minutes)
"use strict";
const Q = new URLSearchParams(location.search);
const REF = Q.get('ref') === '1';
const SCALE = +(Q.get('scale') || 1);
const IDLE_FPS = +(Q.get('idlefps') || 30);
const FREEZE = Q.has('freeze') ? +Q.get('freeze') : null;
const LOG = s => console.log(s);

// ---------- the presets, signed off 27 Nov (copied from the tuning page) ----------
const KEYS = ['light','sweep','size','blur','bright','soft','haze','warm','breath','lens','glass','refr','lanes','opac','flow','spin','shear','lines','hue','sat','smooth','outer','voice','timer','prog'];
const PRESETS = {
  idle: {light:0, sweep:1, size:.35, blur:.35, bright:.45, soft:.03, haze:.04, warm:.05, breath:.1, lens:1, glass:0, refr:1, lanes:0, opac:0, flow:0, spin:0, shear:2.4, lines:1.7, hue:-8, sat:.45, smooth:1, outer:1, voice:0, timer:0, prog:0},
  listening: {light:.5, sweep:1, size:2, blur:.15, bright:.5, soft:.4, haze:.6, warm:.1, breath:.1, lens:2.5, glass:1, refr:1, lanes:.5, opac:0, flow:0, spin:0, shear:2.4, lines:1.7, hue:-8, sat:.7, smooth:0, outer:0, voice:0, timer:0, prog:0},
  listenSpin: {light:.5, sweep:1, size:2, blur:.15, bright:.5, soft:.4, haze:.6, warm:.1, breath:.1, lens:2.5, glass:1, refr:1, lanes:.5, opac:0, flow:.55, spin:1, shear:2, lines:3, hue:-8, sat:.7, smooth:0, outer:0, voice:0, timer:0, prog:0},
  thinking: {light:.9, sweep:.7, size:1.7, blur:0, bright:.7, soft:.2, haze:0, warm:0, breath:.1, lens:2.5, glass:1.5, refr:1, lanes:.5, opac:.6, flow:.5, spin:4, shear:2, lines:3, hue:-8, sat:.95, smooth:0, outer:0, voice:0, timer:0, prog:0},
  responding: {light:.9, sweep:.7, size:1.7, blur:0, bright:.7, soft:.2, haze:0, warm:0, breath:.1, lens:2.5, glass:1.5, refr:1, lanes:.5, opac:.6, flow:.5, spin:4, shear:2, lines:3, hue:-8, sat:1.25, smooth:0, outer:0, voice:0, timer:0, prog:0}};
let V = Object.assign({}, PRESETS[Q.get('mode') || 'idle']);
let mode = Q.get('mode') || 'idle';
let glideTarget = V;

// ---------- the sky: same recipe as the tuning page, from a fixed seed so both renderers get the same stars ----------
function rng(seed){ return () => { seed |= 0; seed = seed + 0x6D2B79F5 | 0; let t = Math.imul(seed ^ seed >>> 15, 1 | seed); t = t + Math.imul(t ^ t >>> 7, 61 | t) ^ t; return ((t ^ t >>> 14) >>> 0) / 4294967296; }; }
const skyC = document.createElement('canvas'), sx = skyC.getContext('2d');
let stars = [];
function sizeSky(w, h, d){
  skyC.width = w; skyC.height = h; const R = rng(20261127), cssW = w / d, cssH = h / d;
  stars = Array.from({length: Math.round(cssW*cssH/1400)}, () => ({x: R()*w, y: R()*h, s: (R()**3)*1.6*d + .3*d,
    p: R()*6.28, w: .2 + R()*.6, c: R() < .15 ? '255,214,170' : (R() < .2 ? '190,210,255' : '255,250,240')}));
  const cx = .835*w, cy = .80*h, rad = .05*h; stars = stars.filter(t => Math.hypot(t.x - cx, (t.y - cy)*1.6) > rad);
  skyD = d;
}
let skyD = 1;
function drawSky(ts){
  const W = skyC.width, H = skyC.height, d = skyD;
  sx.fillStyle = '#020104'; sx.fillRect(0, 0, W, H);
  for (const [x,y,rx,c] of [[.22,.30,.42,'rgba(92,40,78,.30)'],[.80,.70,.36,'rgba(88,52,30,.25)'],[.60,.20,.5,'rgba(40,30,70,.22)']]){
    const g = sx.createRadialGradient(x*W, y*H, 0, x*W, y*H, rx*W); g.addColorStop(0, c); g.addColorStop(1, 'rgba(0,0,0,0)'); sx.fillStyle = g; sx.fillRect(0, 0, W, H); }
  for (const s of stars){ sx.fillStyle = `rgba(${s.c},${(.4 + .25*Math.sin(s.p + ts*.001*s.w)).toFixed(3)})`; sx.beginPath(); sx.arc(s.x, s.y, s.s, 0, 6.283); sx.fill(); }
  const sxc = .835*W, syc = .80*H, rr = .024*H;
  for (let i = 0; i < 7; i++){ const a = i/7*6.283 + .4, x = sxc + Math.cos(a)*rr*1.25, y = syc + Math.sin(a)*rr*.55 - Math.cos(a)*rr*.18;
    sx.fillStyle = `rgba(255,248,236,${(.42 + .18*Math.sin(i*1.7 + ts*.0004)).toFixed(3)})`; sx.beginPath(); sx.arc(x, y, (i % 3 ? .55 : .75)*d, 0, 6.283); sx.fill(); }
  sx.fillStyle = `rgba(255,214,170,${(.6 + .15*Math.sin(ts*.0003)).toFixed(3)})`; sx.beginPath(); sx.arc(sxc + rr*1.9, syc - rr*1.1, .9*d, 0, 6.283); sx.fill();
}

// ---------- GL setup ----------
const cv = document.getElementById('gl');
const gl = cv.getContext('webgl2', {antialias: false, alpha: false, depth: false, stencil: false, powerPreference: 'high-performance', preserveDrawingBuffer: FREEZE !== null});
if (!gl) { LOG('HEARTH_ERROR no webgl2'); throw new Error('no webgl2'); }
gl.getExtension('EXT_color_buffer_float');
const d = Math.min(2, devicePixelRatio || 1);
cv.width = Math.round(innerWidth * d * SCALE); cv.height = Math.round(innerHeight * d * SCALE);
const W = cv.width, H = cv.height;
sizeSky(Math.round(innerWidth*d), Math.round(innerHeight*d), d);   // the sky always at full size: it is uploaded rarely

function compile(fs){
  const sh = (ty, src) => { const s = gl.createShader(ty); gl.shaderSource(s, src); gl.compileShader(s);
    if (!gl.getShaderParameter(s, gl.COMPILE_STATUS)) { const e = gl.getShaderInfoLog(s); LOG('HEARTH_ERROR shader ' + e); throw new Error(e); } return s; };
  const p = gl.createProgram(); gl.attachShader(p, sh(gl.VERTEX_SHADER, L_VS)); gl.attachShader(p, sh(gl.FRAGMENT_SHADER, fs));
  gl.bindAttribLocation(p, 0, 'v'); gl.linkProgram(p);
  if (!gl.getProgramParameter(p, gl.LINK_STATUS)) throw new Error(gl.getProgramInfoLog(p));
  const cache = {}; p.u = n => (n in cache) ? cache[n] : (cache[n] = gl.getUniformLocation(p, n));
  return p;
}
const vb = gl.createBuffer(); gl.bindBuffer(gl.ARRAY_BUFFER, vb);
gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1,-1,1,-1,-1,1,1,1]), gl.STATIC_DRAW);
gl.enableVertexAttribArray(0); gl.vertexAttribPointer(0, 2, gl.FLOAT, false, 0, 0);

function tex(w, h, internal, filter, wrapS){
  const t = gl.createTexture(); gl.bindTexture(gl.TEXTURE_2D, t);
  if (internal) gl.texStorage2D(gl.TEXTURE_2D, 1, internal, w, h);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, filter); gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, filter);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, wrapS || gl.CLAMP_TO_EDGE); gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
  t.w = w; t.h = h; return t;
}
function fbo(...texs){ const f = gl.createFramebuffer(); gl.bindFramebuffer(gl.FRAMEBUFFER, f);
  texs.forEach((t, i) => gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.COLOR_ATTACHMENT0 + i, gl.TEXTURE_2D, t, 0));
  gl.drawBuffers(texs.map((_, i) => gl.COLOR_ATTACHMENT0 + i));
  const st = gl.checkFramebufferStatus(gl.FRAMEBUFFER); if (st !== gl.FRAMEBUFFER_COMPLETE) LOG('HEARTH_ERROR fbo ' + st);
  f.w = texs[0].w; f.h = texs[0].h; return f; }
function bindTex(unit, t){ gl.activeTexture(gl.TEXTURE0 + unit); gl.bindTexture(gl.TEXTURE_2D, t); }
function draw(f, x, y, w, h){ gl.bindFramebuffer(gl.FRAMEBUFFER, f); gl.viewport(0, 0, f ? f.w : W, f ? f.h : H);
  if (w !== undefined){ gl.enable(gl.SCISSOR_TEST); gl.scissor(x, y, w, h); }
  gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4); gl.disable(gl.SCISSOR_TEST); }

// the maps, uploaded as the tuning page does (flipped, not premultiplied)
const mapTex = tex(1600, 900, null, gl.NEAREST), mapPTex = tex(1600, 900, null, gl.NEAREST);
function loadImg(src){ return new Promise((res, rej) => { const i = new Image(); i.onload = () => res(i); i.onerror = rej; i.src = src; }); }
async function loadMaps(){
  const [a, b] = await Promise.all([loadImg(typeof MAP_R !== 'undefined' ? MAP_R : 'disc_r.png'), loadImg(typeof MAP_P !== 'undefined' ? MAP_P : 'disc_phi.png')]);
  gl.pixelStorei(gl.UNPACK_FLIP_Y_WEBGL, true); gl.pixelStorei(gl.UNPACK_PREMULTIPLY_ALPHA_WEBGL, false); gl.pixelStorei(gl.UNPACK_COLORSPACE_CONVERSION_WEBGL, gl.NONE);
  for (const [t, img] of [[mapTex, a], [mapPTex, b]]){ gl.bindTexture(gl.TEXTURE_2D, t); gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, img); }
}
const skyTex = tex(skyC.width, skyC.height, null, gl.LINEAR);
function uploadSky(ts){ drawSky(ts); gl.bindTexture(gl.TEXTURE_2D, skyTex); gl.pixelStorei(gl.UNPACK_FLIP_Y_WEBGL, true);
  gl.pixelStorei(gl.UNPACK_PREMULTIPLY_ALPHA_WEBGL, false); gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, skyC); }

// ---------- the original renderer (for checks only) ----------
let refProg = null;
function refFrame(ts, turn){
  gl.useProgram(refProg); gl.bindFramebuffer(gl.FRAMEBUFFER, null); gl.viewport(0, 0, W, H);
  bindTex(0, skyTex); bindTex(1, mapTex); bindTex(2, mapPTex);
  const u = refProg.u;
  gl.uniform1i(u('sky'), 0); gl.uniform1i(u('map'), 1); gl.uniform1i(u('mapP'), 2);
  gl.uniform2f(u('skySize'), W, H); gl.uniform2f(u('mapSize'), 1600, 900); gl.uniform2f(u('stageOff'), 0, 0);
  gl.uniform2f(u('res'), W, H); gl.uniform1f(u('t'), ts/1000); gl.uniform1f(u('turn'), turn);
  gl.uniform1f(u('zoom'), 1); gl.uniform1f(u('waveR'), 0); gl.uniform1f(u('waveA'), 0); gl.uniform1f(u('fill'), 1); gl.uniform1f(u('fill2'), 1);
  gl.uniform1f(u('outlineA'), 0); gl.uniform1f(u('coreA'), 1); gl.uniform1f(u('faceOn'), 0);
  KEYS.forEach(k => gl.uniform1f(u(k === 'smooth' ? 'smooth_' : k), V[k]));
  gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);
}

// ---------- the light renderer ----------
const OCT_W = 512, OCT_H = 768;     // filament noise: angle x radius
const P_W = 512, P_H = 768;         // this frame's filaments: angle x radius
const DOWN = 2;                     // the lit disc and its glow at half size
let P = {};
let bA, bB, bC, octs = [], polarT, polarF, emisT, emisF, blurT1, blurF1, blurT2, blurF2;
const TEX_PER_PX_1080 = 900 / 1080 * (5.196152 / 22 / .148);
function setupLight(){
  P.bake = compile(BAKE_FS); P.oct = compile(OCT_FS); P.polar = compile(POLAR_FS); P.emis = compile(EMIS_FS); P.blur = compile(BLUR_FS); P.comp = compile(COMP_FS);
  bA = tex(1600, 900, gl.RGBA16F, gl.LINEAR); bB = tex(1600, 900, gl.RGBA16F, gl.LINEAR); bC = tex(1600, 900, gl.RGBA16F, gl.LINEAR);
  const bakeF = fbo(bA, bB, bC);
  gl.useProgram(P.bake); bindTex(1, mapTex); bindTex(2, mapPTex);
  gl.uniform1i(P.bake.u('map'), 1); gl.uniform1i(P.bake.u('mapP'), 2); gl.uniform2f(P.bake.u('mapSize'), 1600, 900); gl.uniform1f(P.bake.u('texPerPx'), TEX_PER_PX_1080);
  draw(bakeF);
  for (let i = 0; i < 3; i++){ const t = tex(OCT_W, OCT_H, gl.RGBA16F, gl.LINEAR, gl.REPEAT); octs.push({t, f: fbo(t), key: null, row: 0}); }
  polarT = tex(P_W, P_H, gl.RGBA16F, gl.LINEAR, gl.REPEAT); polarF = fbo(polarT);
  const ew = Math.ceil(W / DOWN), eh = Math.ceil(H / DOWN);
  emisT = tex(ew, eh, gl.RGBA16F, gl.LINEAR); emisF = fbo(emisT);
  blurT1 = tex(ew, eh, gl.RGBA16F, gl.LINEAR); blurF1 = fbo(blurT1);
  blurT2 = tex(ew, eh, gl.RGBA16F, gl.LINEAR); blurF2 = fbo(blurT2);
}

// filament noise per copy: a = floor(turn/CYC), b = floor(turn/CYC + .5); bake the next one a few rows per frame, ahead of time
const CYC = 1.6;
let linesFil = V.lines;
const seedOf = (copy, n) => copy === 'a' ? n * 3.1 : n * 3.1 + 11;
function keyOf(copy, n){ return copy + n + '/' + linesFil.toFixed(2); }
function bakeRows(o, rows){
  if (o.row >= OCT_H) return;
  rows = Math.min(OCT_H - o.row, rows);
  gl.useProgram(P.oct); gl.uniform2f(P.oct.u('osize'), OCT_W, OCT_H); gl.uniform1f(P.oct.u('seed'), o.seed); gl.uniform1f(P.oct.u('lines'), linesFil);
  draw(o.f, 0, o.row, OCT_W, rows); o.row += rows;
}
function prepareFilaments(turn, budgetRows){
  const na = Math.floor(turn / CYC), nb = Math.floor(turn / CYC + .5);
  const next = (turn / CYC) % 1 < .5 ? ['b', nb + 1] : ['a', na + 1];
  const want = [['a', na], ['b', nb], next];
  const got = want.map(([c, n]) => octs.find(o => o.key === keyOf(c, n)) || null);
  const free = octs.filter(o => !got.includes(o));
  want.forEach(([c, n], i) => { if (!got[i]){ const o = free.shift(); o.key = keyOf(c, n); o.seed = seedOf(c, n); o.row = 0; got[i] = o; } });
  bakeRows(got[0], OCT_H); bakeRows(got[1], OCT_H);   // the two in use must be complete now
  bakeRows(got[2], budgetRows);                       // the next one: a few rows per frame, ahead of time
  return [got[0], got[1]];
}

function gaussian(sigma){   // 9 taps folded into 5 linear reads
  const w = [], off = [];
  if (sigma < .05){ return {w: [1,0,0,0,0], off: [0,1,2,3,4]}; }
  const g = x => Math.exp(-x*x / (2*sigma*sigma));
  const raw = [g(0)]; for (let i = 1; i <= 8; i++) raw.push(g(i));
  let sum = raw[0]; for (let i = 1; i <= 8; i++) sum += 2*raw[i];
  w.push(raw[0]/sum); off.push(0);
  for (let i = 1; i <= 7; i += 2){ const a = raw[i], b = raw[i+1], ww = a + b; w.push(ww/sum); off.push((i*a + (i+1)*b) / ww); }
  return {w, off};
}

function setLook(p){
  const u = p.u;
  gl.uniform2f(u('res'), W, H); gl.uniform2f(u('mapSize'), 1600, 900); gl.uniform1f(u('footScale'), 1080 / H);
  for (const k of ['light','sweep','size','warm','flow','lines','hue','sat']) gl.uniform1f(u(k), V[k]);
  gl.uniform1f(u('smooth_'), V.smooth);
  gl.uniform1i(u('bA'), 3); gl.uniform1i(u('bB'), 4); gl.uniform1i(u('bC'), 5); gl.uniform1i(u('polar'), 6);
}
function lightFrame(ts, turn){
  bindTex(3, bA); bindTex(4, bB); bindTex(5, bC);
  const lit = V.light > 0.001;
  if (lit){
    // this frame's filaments
    const [A, B] = prepareFilaments(turn, 96);
    gl.useProgram(P.polar); bindTex(7, A.t); bindTex(8, B.t);
    gl.uniform1i(P.polar.u('octA'), 7); gl.uniform1i(P.polar.u('octB'), 8);
    gl.uniform2f(P.polar.u('psize'), P_W, P_H); gl.uniform1f(P.polar.u('turn'), turn); gl.uniform1f(P.polar.u('shear'), V.shear);
    gl.uniform1f(P.polar.u('seedA'), A.seed); gl.uniform1f(P.polar.u('seedB'), B.seed);
    draw(polarF);
    bindTex(6, polarT);
    // the glow: lit disc at half size, blurred
    const br = V.blur * .045 * H;                  // the tuning page's blur radius, in screen pixels
    if (br > .5){
      gl.useProgram(P.emis); setLook(P.emis); gl.uniform1f(P.emis.u('down'), DOWN); draw(emisF);
      const k = gaussian(br * .42 / DOWN);
      gl.useProgram(P.blur); gl.uniform1i(P.blur.u('src'), 9); gl.uniform1fv(P.blur.u('w'), k.w); gl.uniform1fv(P.blur.u('off'), k.off);
      gl.uniform2f(P.blur.u('srcSize'), emisT.w, emisT.h);
      bindTex(9, emisT); gl.uniform2f(P.blur.u('dir'), 1, 0); draw(blurF1);
      bindTex(9, blurT1); gl.uniform2f(P.blur.u('dir'), 0, 1); draw(blurF2);
    }
    bindTex(10, blurT2);
    var glowMix = Math.min(1, br / 2);
  }
  gl.useProgram(P.comp); setLook(P.comp); bindTex(0, skyTex); bindTex(6, polarT); bindTex(10, blurT2);
  const u = P.comp.u;
  gl.uniform1i(u('sky'), 0); gl.uniform1i(u('glow'), 10);
  gl.uniform1f(u('t'), ts/1000);
  for (const k of ['bright','soft','haze','breath','lens','glass','refr','blur','lanes','opac','outer']) gl.uniform1f(u(k), V[k]);
  gl.uniform1f(u('zoom'), 1); gl.uniform1f(u('waveR'), 0); gl.uniform1f(u('waveA'), 0); gl.uniform1f(u('fill'), 1); gl.uniform1f(u('fill2'), 1);
  gl.uniform1f(u('outlineA'), 0); gl.uniform1f(u('coreA'), 1); gl.uniform1f(u('glowMix'), lit ? glowMix : 0);
  draw(null);
}

// ---------- modes and glides ----------
let glide = null;
function glideTo(name, secs){ const to = PRESETS[name]; glide = {from: Object.assign({}, V), to, t0: performance.now(), secs}; mode = name;
  if (to.flow > 0) linesFil = to.lines; }
function stepGlide(now){ if (!glide) return; const f = Math.min(1, (now - glide.t0)/1000/glide.secs), e = f*f*(3 - 2*f);
  KEYS.forEach(k => V[k] = glide.from[k] + (glide.to[k] - glide.from[k])*e); if (f >= 1) glide = null; }
const SEQ = [['idle', 2.0, 2.5], ['listenSpin', 1.2, 3.5], ['thinking', 2.5, 4.5], ['responding', 1.5, 5.0]];
async function runSeq(){ const pause = ms => new Promise(r => setTimeout(r, ms));
  for (;;) for (const [m, g, hold] of SEQ){ glideTo(m, g); await pause((g + hold) * 1000); } }

// ---------- frame loop, with frame-time stats per mode ----------
let turn = 0, lastTs = 0, lastDraw = 0, lastSky = -1e9, stopped = false;
const stats = {}; let statT0 = performance.now();
function record(dt){ const s = stats[mode] || (stats[mode] = []); s.push(dt); }
function report(){
  const out = {renderer: REF ? 'ref' : 'light', w: W, h: H, modes: {}};
  for (const [m, a] of Object.entries(stats)){ if (!a.length) continue; a.sort((x, y) => x - y);
    const mean = a.reduce((x, y) => x + y, 0) / a.length;
    out.modes[m] = {fps: +(1000/mean).toFixed(1), p95_ms: +a[Math.floor(a.length*.95)].toFixed(1), max_ms: +a[a.length-1].toFixed(1), frames: a.length}; }
  LOG('HEARTH_PERF ' + JSON.stringify(out));
  for (const k in stats) stats[k] = [];
}
window.hearthStop = () => { stopped = true; gl.bindFramebuffer(gl.FRAMEBUFFER, null); gl.clearColor(0,0,0,1); gl.clear(gl.COLOR_BUFFER_BIT); };
window.hearthLowPower = on => { LOG('HEARTH_LOWPOWER ' + on); lowPower = !!on; };
let lowPower = false;
function frame(ts){
  if (stopped) return;
  requestAnimationFrame(frame);
  if (document.hidden) { lastTs = 0; return; }
  const idleish = V.light < .001 && !glide;
  const cap = lowPower ? 30 : (idleish ? IDLE_FPS : 60);
  if (ts - lastDraw < 1000/cap - 4) return;
  const dt = lastTs ? Math.min(.1, (ts - lastTs)/1000) : 0;
  if (lastTs) record(ts - lastTs);
  lastTs = ts; lastDraw = ts;
  stepGlide(performance.now());
  turn += V.spin * dt * 6.2831853 / 7.5;
  if (ts - lastSky > 200){ uploadSky(ts); lastSky = ts; }      // the stars twinkle over 8-30 s: 5 updates a second is plenty
  REF ? refFrame(ts, turn) : lightFrame(ts, turn);
  if (performance.now() - statT0 > 30000){ report(); statT0 = performance.now(); }
}

(async () => {
  try {
    await loadMaps();
    if (REF) refProg = compile(REF_FS); else setupLight();
    LOG('HEARTH_READY ' + JSON.stringify({renderer: REF ? 'ref' : 'light', w: W, h: H}));
    if (FREEZE !== null){
      // one still frame at a fixed time, for comparing the two renderers
      const ts = FREEZE * 1000, turn = V.spin * FREEZE * 6.2831853 / 7.5;
      linesFil = V.lines; uploadSky(ts); REF ? refFrame(ts, turn) : lightFrame(ts, turn); gl.finish();
      window.HEARTH_DONE = true; return;
    }
    if (Q.get('seq') === '1') runSeq();
    const mins = +(Q.get('minutes') || 0);
    if (mins > 0) setTimeout(() => { report(); LOG('HEARTH_TIMEUP'); window.hearthStop(); }, mins * 60000);
    requestAnimationFrame(frame);
  } catch (e) { LOG('HEARTH_ERROR ' + e); }
})();
