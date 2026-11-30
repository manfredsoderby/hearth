// Allegra on the TV, light renderer (step B). Also runs the tuning page's original shader (?ref=1) for side-by-side checks.
// URL options: ref=1 · scale=0.75 (render size) · mode=idle|listening|listenSpin|thinking|responding · seq=1 (loop the sequence)
//              idlefps=30 · freeze=<seconds> (draw one still frame at that time, for comparisons) · minutes=N (stop after N minutes)
"use strict";
const Q = new URLSearchParams(location.search);
const REF = Q.get('ref') === '1';
let SCALE = +(Q.get('scale') || 1);
const DIAG = Q.get('diag') === '1';
// switches (diagnosis and fixes): tint worked out on the CPU; sky drawn once; no glow pass; no filament pass; sky only; blank
const F = {tintU: Q.get('tintu') !== '0', nosky: Q.get('nosky') === '1', noglow: false, nopolar: false, skyonly: false, blank: false};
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
function drawSky(ts, nebOnly){
  const W = skyC.width, H = skyC.height, d = skyD;
  sx.fillStyle = '#020104'; sx.fillRect(0, 0, W, H);
  for (const [x,y,rx,c] of [[.22,.30,.42,'rgba(92,40,78,.30)'],[.80,.70,.36,'rgba(88,52,30,.25)'],[.60,.20,.5,'rgba(40,30,70,.22)']]){
    const g = sx.createRadialGradient(x*W, y*H, 0, x*W, y*H, rx*W); g.addColorStop(0, c); g.addColorStop(1, 'rgba(0,0,0,0)'); sx.fillStyle = g; sx.fillRect(0, 0, W, H); }
  if (nebOnly) return;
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
let W, H;
function sizeCanvas(){ cv.width = Math.round(innerWidth * d * SCALE); cv.height = Math.round(innerHeight * d * SCALE); W = cv.width; H = cv.height; }
sizeCanvas();
sizeSky(Math.round(innerWidth*d), Math.round(innerHeight*d), d);   // the sky always at full size: it is uploaded rarely

function compile(fs, defs, vs){
  if (defs) fs = fs.replace('\n', '\n' + defs.map(x => '#define ' + x).join('\n') + '\n');
  const sh = (ty, src) => { const s = gl.createShader(ty); gl.shaderSource(s, src); gl.compileShader(s);
    if (!gl.getShaderParameter(s, gl.COMPILE_STATUS)) { const e = gl.getShaderInfoLog(s); LOG('HEARTH_ERROR shader ' + e); throw new Error(e); } return s; };
  const p = gl.createProgram(); gl.attachShader(p, sh(gl.VERTEX_SHADER, vs || L_VS)); gl.attachShader(p, sh(gl.FRAGMENT_SHADER, fs));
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
const OCT_W = 512, OCT_H = 384;     // filament noise: angle x radius
const P_W = 512, P_H = 384;         // this frame's filaments: angle x radius
const DOWN = 2;                     // the lit disc and its glow at half size
let P = {};
let bA, bB, bC, octs = [], polarT, polarF, emisT, emisF, blurT1, blurF1, blurT2, blurF2;
const TEX_PER_PX_1080 = 900 / 1080 * (5.196152 / 22 / .148);
function setupLight(){
  P.bake = compile(BAKE_FS); P.oct = compile(OCT_FS); P.polar = compile(POLAR_FS); P.blur = compile(BLUR_FS);
  P.emisU = compile(EMIS_FS, ['TINT_U']); P.compU = compile(COMP_FS, ['TINT_U']); P.emisF = compile(EMIS_FS); P.compF = compile(COMP_FS);
  P.sky = compile(SKYONLY_FS);
  buildStars();
  P.cache = compile(CACHE_FS, ['TINT_U']); P.cache3 = compile(CACHE3_FS, ['TINT_U']); P.main3 = compile(MAIN3_FS); P.main = compile(MAIN_FS); P.disc = compile(DISC_FS, ['TINT_U'], RECT_VS);
  bA = tex(1600, 900, gl.RGBA16F, gl.LINEAR); bB = tex(1600, 900, gl.RGBA16F, gl.LINEAR); bC = tex(1600, 900, gl.RGBA16F, gl.LINEAR);
  const bakeF = fbo(bA, bB, bC);
  gl.useProgram(P.bake); bindTex(1, mapTex); bindTex(2, mapPTex);
  gl.uniform1i(P.bake.u('map'), 1); gl.uniform1i(P.bake.u('mapP'), 2); gl.uniform2f(P.bake.u('mapSize'), 1600, 900); gl.uniform1f(P.bake.u('texPerPx'), TEX_PER_PX_1080);
  draw(bakeF);
  for (let i = 0; i < 3; i++){ const t = tex(OCT_W, OCT_H, gl.RGBA16F, gl.LINEAR, gl.REPEAT); octs.push({t, f: fbo(t), key: null, row: 0}); }
  polarT = tex(P_W, P_H, gl.RGBA16F, gl.LINEAR, gl.REPEAT); polarF = fbo(polarT);
  allocSize();
}
let cacheFull, cacheHalf;
function allocCache(div){ const w = Math.ceil(W / div), h = Math.ceil(H / div);
  const bg = tex(w, h, gl.RGBA8, gl.LINEAR), gw = tex(w, h, gl.RGBA8, gl.LINEAR); return {bg, gw, f: fbo(bg, gw), w, h, valid: false}; }
function allocSize(){
  for (const c of [cacheFull, cacheHalf]) if (c){ gl.deleteTexture(c.bg); gl.deleteTexture(c.gw); }
  cacheFull = allocCache(1); cacheHalf = allocCache(2); if (typeof allocSize3 === 'function' && P.cache3) allocSize3();
  for (const t of [emisT, blurT1, blurT2]) if (t) gl.deleteTexture(t);
  const ew = Math.ceil(W / DOWN), eh = Math.ceil(H / DOWN);
  emisT = tex(ew, eh, gl.RGBA16F, gl.LINEAR); emisF = fbo(emisT);
  blurT1 = tex(ew, eh, gl.RGBA16F, gl.LINEAR); blurF1 = fbo(blurT1);
  blurT2 = tex(ew, eh, gl.RGBA16F, gl.LINEAR); blurF2 = fbo(blurT2);
}
function tintMatrix(hue, sat){   // the same colour turn as tint() in the shader, as one matrix (column-major for GL)
  const a = -hue * Math.PI / 180, cs = Math.cos(a), sn = Math.sin(a);
  const toYIQ = [[.299,.587,.114],[.596,-.274,-.322],[.211,-.523,.312]];
  const S = [[1,0,0],[0,cs*sat,-sn*sat],[0,sn*sat,cs*sat]];
  const toRGB = [[1,.956,.621],[1,-.272,-.647],[1,-1.106,1.703]];
  const mul = (A, B) => A.map((r, i) => B[0].map((_, j) => r.reduce((s2, _, k) => s2 + A[i][k]*B[k][j], 0)));
  const M = mul(toRGB, mul(S, toYIQ));
  return [M[0][0], M[1][0], M[2][0], M[0][1], M[1][1], M[2][1], M[0][2], M[1][2], M[2][2]];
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
  const tm = u('tintM'); if (tm) gl.uniformMatrix3fv(tm, false, tintMatrix(V.hue, V.sat));
}
function lightFrame(ts, turn){
  if (F.blank){ gl.bindFramebuffer(gl.FRAMEBUFFER, null); gl.viewport(0, 0, W, H); gl.clearColor(.01, 0, .02, 1); gl.clear(gl.COLOR_BUFFER_BIT); return; }
  if (F.skyonly){ gl.useProgram(P.sky); bindTex(0, skyTex); gl.uniform1i(P.sky.u('sky'), 0); gl.uniform2f(P.sky.u('res'), W, H); draw(null); return; }
  P.emis = F.tintU ? P.emisU : P.emisF; P.comp = F.tintU ? P.compU : P.compF;
  bindTex(3, bA); bindTex(4, bB); bindTex(5, bC);
  const lit = V.light > 0.001;
  if (lit && !F.nopolar){
    // this frame's filaments
    const [A, B] = prepareFilaments(turn, 96);
    gl.useProgram(P.polar); bindTex(7, A.t); bindTex(8, B.t);
    gl.uniform1i(P.polar.u('octA'), 7); gl.uniform1i(P.polar.u('octB'), 8);
    gl.uniform2f(P.polar.u('psize'), P_W, P_H); gl.uniform1f(P.polar.u('turn'), turn); gl.uniform1f(P.polar.u('shear'), V.shear);
    gl.uniform1f(P.polar.u('seedA'), A.seed); gl.uniform1f(P.polar.u('seedB'), B.seed);
    draw(polarF);
  }
  if (lit){
    bindTex(6, polarT);
    // the glow: lit disc at half size, blurred
    const br = V.blur * .045 * H;                  // the tuning page's blur radius, in screen pixels
    if (br > .5 && !F.noglow){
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


// ---------- v2: the still layers stored, refreshed in strips; each frame only breathing and the disc ----------
const V2_URL = Q.get('v') !== '1';
let V2d = true, glideLoop = false, glideFlip = false;
const V2 = () => V2_URL && V2d;
const STILL = ['bright','soft','haze','warm','lens','glass','refr','lanes','opac','outer','size','hue','sat','smooth','sweep','lines','blur','light','flow'];
let stillKey = '', stripsLeft = 0, stripTotal = 4;
function setCacheUniforms(p){
  setLook(p); const u = p.u;
  gl.uniform1i(u('sky'), 0); gl.uniform1f(u('t'), 0);
  for (const k of ['bright','soft','haze','breath','lens','glass','refr','blur','lanes','opac','outer']) gl.uniform1f(u(k), V[k]);
  gl.uniform1f(u('zoom'), 1); gl.uniform1f(u('waveR'), 0); gl.uniform1f(u('waveA'), 0); gl.uniform1f(u('fill'), 1); gl.uniform1f(u('fill2'), 1);
  gl.uniform1f(u('outlineA'), 0); gl.uniform1f(u('coreA'), 1);
}
function renderCache(c, y0, y1){   // rows y0..y1 of the stored layers (in the cache's own pixels)
  gl.useProgram(P.cache); bindTex(0, skyTex); bindTex(3, bA); bindTex(4, bB); bindTex(5, bC); bindTex(6, polarT);
  setCacheUniforms(P.cache);
  gl.uniform2f(P.cache.u('res'), c.w, c.h); gl.uniform1f(P.cache.u('footScale'), 1080 / c.h);
  draw(c.f, 0, y0, c.w, y1 - y0);
}
function v2Frame(ts, turn, skyChanged){
  const key = STILL.map(k => V[k].toFixed(3)).join(',');
  const moving = key !== stillKey;
  const lit = V.light > 0.001;
  if (lit) bindTex(6, polarT);
  let cache;
  if (moving){                                       // a glide: the still layers change every frame, so draw them at half size
    renderCache(cacheHalf, 0, cacheHalf.h); cacheFull.valid = false; stillKey = key; stripsLeft = stripTotal; cache = cacheHalf;
  } else {
    if (skyChanged && stripsLeft === 0 && cacheFull.valid) stripsLeft = stripTotal;
    if (stripsLeft > 0){ const i = stripTotal - stripsLeft, h = Math.ceil(cacheFull.h / stripTotal);
      renderCache(cacheFull, i*h, Math.min(cacheFull.h, (i+1)*h)); stripsLeft--; if (stripsLeft === 0) cacheFull.valid = true; }
    cache = cacheFull.valid ? cacheFull : cacheHalf;
  }
  const glowMix = discInputs(turn);
  // the frame: stored layers with breathing, then the disc added in its rectangle
  gl.useProgram(P.main); bindTex(11, cache.bg); bindTex(12, cache.gw);
  gl.uniform1i(P.main.u('cBg'), 11); gl.uniform1i(P.main.u('cGlow'), 12); gl.uniform2f(P.main.u('res'), W, H);
  gl.uniform1f(P.main.u('t'), ts/1000); gl.uniform1f(P.main.u('breath'), V.breath);
  draw(null);
  drawDisc(glowMix);
}
function discInputs(turn){
  const lit = V.light > 0.001;
  let glowMix = 0;
  if (lit){
    if (!F.nopolar){
      const [A, B] = prepareFilaments(turn, 48);
      gl.useProgram(P.polar); bindTex(7, A.t); bindTex(8, B.t);
      gl.uniform1i(P.polar.u('octA'), 7); gl.uniform1i(P.polar.u('octB'), 8);
      gl.uniform2f(P.polar.u('psize'), P_W, P_H); gl.uniform1f(P.polar.u('turn'), turn); gl.uniform1f(P.polar.u('shear'), V.shear);
      gl.uniform1f(P.polar.u('seedA'), A.seed); gl.uniform1f(P.polar.u('seedB'), B.seed);
      draw(polarF);
    }
    bindTex(3, bA); bindTex(4, bB); bindTex(5, bC); bindTex(6, polarT);
    const br = V.blur * .045 * H;
    if (br > .5 && !F.noglow){
      // only the rectangle around her (in the half-size pixels): the lit disc is zero everywhere else
      const R = discRect(), ex0 = Math.max(0, Math.floor(R.px0 / DOWN)), ey0 = Math.max(0, Math.floor(R.py0 / DOWN));
      const ew = Math.min(emisT.w, Math.ceil(R.px1 / DOWN)) - ex0, eh = Math.min(emisT.h, Math.ceil(R.py1 / DOWN)) - ey0;
      gl.useProgram(P.emisU); setLook(P.emisU); gl.uniform1f(P.emisU.u('down'), DOWN); draw(emisF, ex0, ey0, ew, eh);
      const k = gaussian(br * .42 / DOWN);
      gl.useProgram(P.blur); gl.uniform1i(P.blur.u('src'), 9); gl.uniform1fv(P.blur.u('w'), k.w); gl.uniform1fv(P.blur.u('off'), k.off);
      gl.uniform2f(P.blur.u('srcSize'), emisT.w, emisT.h);
      bindTex(9, emisT); gl.uniform2f(P.blur.u('dir'), 1, 0); draw(blurF1, ex0, ey0, ew, eh);
      bindTex(9, blurT1); gl.uniform2f(P.blur.u('dir'), 0, 1); draw(blurF2, ex0, ey0, ew, eh);
      glowMix = Math.min(1, br / 2);
    }
  }
  return glowMix;
}
function discRect(){   // her rectangle in screen pixels, with room for the glow
  const hy = .5 * H / (5.196152 / 22 / .148), hx = hy * 1600 / 900, pad = V.blur * .045 * H * 2.5 + 6, cx = .5 * W, cy = .62 * H;
  return {px0: cx - hx - pad, px1: cx + hx + pad, py0: cy - hy - pad, py1: cy + hy + pad};
}
function drawDisc(glowMix){
  const lit = V.light > 0.001;
  if (lit){
    const hy = .5 * H / (5.196152 / 22 / .148), hx = hy * 1600 / 900, pad = V.blur * .045 * H + 4;
    const cx = .5 * W, cy = .62 * H;
    const x0 = (cx - hx - pad) / W * 2 - 1, x1 = (cx + hx + pad) / W * 2 - 1, y0 = (cy - hy - pad) / H * 2 - 1, y1 = (cy + hy + pad) / H * 2 - 1;
    gl.useProgram(P.disc); setLook(P.disc); bindTex(10, blurT2);
    gl.uniform1i(P.disc.u('glow'), 10); gl.uniform1f(P.disc.u('glowMix'), glowMix); gl.uniform1f(P.disc.u('coreA'), 1);
    gl.uniform4f(P.disc.u('rect'), x0, y0, x1, y1);
    gl.enable(gl.BLEND); gl.blendFunc(gl.ONE, gl.ONE); draw(null); gl.disable(gl.BLEND);
  }
}



// ---------- v3: stars as their own textures, twinkle worked out on the GPU each frame ----------
let V3 = Q.get('v') !== '2' && Q.get('v') !== '1';
let starCT, starPT, nebT, cache3Full, cache3Half, still3Key = '';
function starList(){   // the same stars as the tuning page (same seed), plus the signature, as {x, y, r, col, p, w, base, amp}
  const W = skyC.width, H = skyC.height, d = skyD, out = [];
  const rgb = c => c.split(',').map(Number);
  for (const t of stars) out.push({x: t.x, y: t.y, r: t.s, col: rgb(t.c), p: t.p, w: t.w, base: .4, amp: .25});
  const sxc = .835*W, syc = .80*H, rr = .024*H;
  for (let i = 0; i < 7; i++){ const a = i/7*6.283 + .4;
    out.push({x: sxc + Math.cos(a)*rr*1.25, y: syc + Math.sin(a)*rr*.55 - Math.cos(a)*rr*.18, r: (i % 3 ? .55 : .75)*d, col: [255,248,236], p: i*1.7, w: .4, base: .42, amp: .18}); }
  out.push({x: sxc + rr*1.9, y: syc - rr*1.1, r: .9*d, col: [255,214,170], p: 0, w: .3, base: .6, amp: .15});
  return out;
}
function buildStars(){
  const W = skyC.width, H = skyC.height, C = new Uint8Array(W*H*4), Pm = new Uint8Array(W*H*4);
  for (let i = 3; i < C.length; i += 4) C[i] = 255;
  for (const st of starList()){
    const R = st.r + 1, x0 = Math.max(0, Math.floor(st.x - R)), x1 = Math.min(W - 1, Math.ceil(st.x + R)), y0 = Math.max(0, Math.floor(st.y - R)), y1 = Math.min(H - 1, Math.ceil(st.y + R));
    for (let y = y0; y <= y1; y++) for (let x = x0; x <= x1; x++){
      let n = 0;                                          // area coverage, 4x4 samples per pixel, as the browser's own anti-aliasing
      for (let sy = 0; sy < 4; sy++) for (let sx2 = 0; sx2 < 4; sx2++){ const dx = x + (sx2 + .5)/4 - st.x, dy = y + (sy + .5)/4 - st.y; if (dx*dx + dy*dy <= st.r*st.r) n++; }
      const cov = n / 16;
      if (cov <= 0) continue;
      const k = ((H - 1 - y) * W + x) * 4;               // GL rows run bottom-up
      for (let j = 0; j < 3; j++) C[k+j] = Math.min(255, C[k+j] + st.col[j] * cov);
      if (cov >= .3 || Pm[k+2] === 0){ Pm[k] = ((st.p / 6.2831853) % 1) * 255; Pm[k+1] = st.w * 255; Pm[k+2] = st.base * 255; Pm[k+3] = st.amp * 255; }
    }
  }
  gl.pixelStorei(gl.UNPACK_FLIP_Y_WEBGL, false); gl.pixelStorei(gl.UNPACK_PREMULTIPLY_ALPHA_WEBGL, false);
  starCT = tex(W, H, null, gl.LINEAR); gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, W, H, 0, gl.RGBA, gl.UNSIGNED_BYTE, C);
  starPT = tex(W, H, null, gl.NEAREST); gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, W, H, 0, gl.RGBA, gl.UNSIGNED_BYTE, Pm);
  drawSky(0, true);                                      // the nebula, once
  nebT = tex(W, H, null, gl.LINEAR); gl.pixelStorei(gl.UNPACK_FLIP_Y_WEBGL, true);
  gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, skyC);
}
function allocCache3(div){ const w = Math.ceil(W / div), h = Math.ceil(H / div);
  const bg = tex(w, h, gl.RGBA8, gl.LINEAR), gw = tex(w, h, gl.RGBA8, gl.LINEAR), uv = tex(w, h, gl.RGBA16F, gl.LINEAR);
  return {bg, gw, uv, f: fbo(bg, gw, uv), w, h, valid: false}; }
function allocSize3(){ for (const c of [cache3Full, cache3Half]) if (c){ gl.deleteTexture(c.bg); gl.deleteTexture(c.gw); gl.deleteTexture(c.uv); }
  cache3Full = allocCache3(1); cache3Half = allocCache3(+(Q.get('glidediv') || 3)); }
function renderCache3(c){
  gl.useProgram(P.cache3); bindTex(0, nebT); bindTex(3, bA); bindTex(4, bB); bindTex(5, bC); bindTex(6, polarT);
  setCacheUniforms(P.cache3);
  gl.uniform2f(P.cache3.u('res'), c.w, c.h); gl.uniform1f(P.cache3.u('footScale'), 1080 / c.h);
  draw(c.f);
}
let fullPending = 0;
function v3Frame(ts, turn){
  const key = STILL.map(k => V[k].toFixed(3)).join(',');
  let cache;
  if (key !== still3Key){ renderCache3(cache3Half); still3Key = key; cache3Full.valid = false; fullPending = 2; cache = cache3Half; }
  else if (!cache3Full.valid){
    if (--fullPending <= 0){ renderCache3(cache3Full); cache3Full.valid = true; }   // once, a moment after the glide ends
    cache = cache3Full.valid ? cache3Full : cache3Half;
  } else cache = cache3Full;
  const glowMix = discInputs(turn);
  gl.useProgram(P.main3); const u = P.main3.u;
  bindTex(11, cache.bg); bindTex(12, cache.gw); bindTex(13, cache.uv); bindTex(14, starCT); bindTex(15, starPT);
  gl.uniform1i(u('cBg'), 11); gl.uniform1i(u('cGlow'), 12); gl.uniform1i(u('cUV'), 13); gl.uniform1i(u('starC'), 14); gl.uniform1i(u('starP'), 15);
  gl.uniform2f(u('res'), W, H); gl.uniform1f(u('t'), ts/1000); gl.uniform1f(u('breath'), V.breath);
  draw(null);
  drawDisc(glowMix);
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
  const cap = lowPower ? 30 : (idleish && !DIAG ? IDLE_FPS : 60);
  if (ts - lastDraw < 1000/cap - 4) return;
  const dt = lastTs ? Math.min(.1, (ts - lastTs)/1000) : 0;
  if (lastTs) record(ts - lastTs);
  lastTs = ts; lastDraw = ts;
  if (glideLoop && !glide){ glideFlip = !glideFlip; glideTo(glideFlip ? 'thinking' : 'listenSpin', 1.5); mode = 'diag'; }
  stepGlide(performance.now());
  turn += V.spin * dt * 6.2831853 / 7.5;
  let skyChanged = false;
  if (!F.nosky && !(V3 && V2()) && ts - lastSky > 200){ uploadSky(ts); lastSky = ts; skyChanged = true; }      // the stars twinkle over 8-30 s: 5 updates a second is plenty
  REF ? refFrame(ts, turn) : (V3 && V2() && !F.blank && !F.skyonly ? v3Frame(ts, turn) : (V2() && !F.blank && !F.skyonly ? v2Frame(ts, turn, skyChanged) : lightFrame(ts, turn)));
  if (performance.now() - statT0 > 30000){ report(); statT0 = performance.now(); }
}

// ---------- diagnosis: try one change at a time, 8 s each, and log the frame rate of each ----------
const DIAG_STEPS = [
  ['v2 thinking (last soak)', 'thinking', 1, {v2: true}],
  ['v3 idle', 'idle', 1, {}],
  ['v3 listening (spin)', 'listenSpin', 1, {}],
  ['v3 thinking', 'thinking', 1, {}],
  ['v3 responding', 'responding', 1, {}],
  ['v3 thinking, no filament pass', 'thinking', 1, {nopolar: true}],
  ['v3 thinking, no glow pass', 'thinking', 1, {noglow: true}],
  ['v3 glide loop (worst case)', 'glide', 1, {}],
];
async function runDiag(){
  const pause = ms => new Promise(r => setTimeout(r, ms));
  const out = [];
  await pause(3000);
  for (const [name, m, sc, flags] of DIAG_STEPS){
    Object.assign(F, {tintU: true, nosky: false, noglow: false, nopolar: false, skyonly: false, blank: false}, flags);
    if (sc !== SCALE){ SCALE = sc; sizeCanvas(); allocSize(); }
    V2d = !flags.v1; V3 = !flags.v1 && !flags.v2; still3Key = '';
    if (m === 'glide'){ V = Object.assign({}, PRESETS.listenSpin); glideLoop = true; } else { V = Object.assign({}, PRESETS[m]); glideLoop = false; }
    mode = 'diag'; glide = null; linesFil = V.lines; stillKey = '';
    uploadSky(performance.now());
    await pause(2000); stats.diag = [];
    await pause(6000);
    const a = (stats.diag || []).slice().sort((x, y) => x - y);
    const mean = a.reduce((x, y) => x + y, 0) / Math.max(1, a.length);
    const r = {name, w: W, h: H, fps: +(1000/mean).toFixed(1), p95_ms: a.length ? +a[Math.floor(a.length*.95)].toFixed(1) : null};
    out.push(r); LOG('HEARTH_DIAG ' + JSON.stringify(r));
  }
  LOG('HEARTH_DIAG_DONE ' + JSON.stringify(out));
  window.hearthStop();
}

(async () => {
  try {
    await loadMaps();
    if (REF) refProg = compile(REF_FS); else setupLight();
    LOG('HEARTH_READY ' + JSON.stringify({renderer: REF ? 'ref' : 'light', w: W, h: H}));
    if (FREEZE !== null){
      // one still frame at a fixed time, for comparing the two renderers
      const ts = FREEZE * 1000, turn = V.spin * FREEZE * 6.2831853 / 7.5;
      linesFil = V.lines; uploadSky(ts);
      if (REF) refFrame(ts, turn);
      else if (V3 && V2()){ still3Key = STILL.map(k => V[k].toFixed(3)).join(','); cache3Full.valid = false; fullPending = 0; v3Frame(ts, turn); }
      else if (V2()){ stillKey = STILL.map(k => V[k].toFixed(3)).join(','); stripsLeft = 1; stripTotal = 1; v2Frame(ts, turn, false); }
      else lightFrame(ts, turn);
      gl.finish();
      window.HEARTH_DONE = true; return;
    }
    if (Q.get('seq') === '1') runSeq();
    if (DIAG) runDiag();
    const mins = +(Q.get('minutes') || 0);
    if (mins > 0) setTimeout(() => { report(); LOG('HEARTH_TIMEUP'); window.hearthStop(); }, mins * 60000);
    requestAnimationFrame(frame);
  } catch (e) { LOG('HEARTH_ERROR ' + e); }
})();
