// Allegra on the TV: the light renderer's shaders.
// Same look as the signed-off tuning page (claude/allegra-tv-look.md), but the heavy work is baked:
//  - BAKE_FS (once): the ray-traced maps -> radius, angle, redshift, hit, glass mask and edge, in float textures that filter in hardware.
//  - OCT_FS (once per filament copy): the filament noise, stored per radius and angle; only the angle moves with time.
//  - POLAR_FS (each frame, small): this frame's filament pattern from the stored noise.
//  - EMIS_FS (each frame, half size): the lit disc; then BLUR_FS twice (separable) for the glow.
//  - COMP_FS (each frame, full size): sky, lensing, glass, glow and disc, about 6 texture reads per pixel.

const L_COMMON = `
const float RS = .148;
const float K = 5.196152 / 22. / RS;
const float R_IN = 6., R_OUT = 34.;
vec3 tint(vec3 c, float hue, float sat){
  mat3 toYIQ = mat3(.299, .596, .211, .587, -.274, -.523, .114, -.322, .312);
  mat3 toRGB = mat3(1., 1., 1., .956, -.272, -1.106, .621, -.647, 1.703);
  vec3 y = toYIQ * c; float a = radians(-hue), cs = cos(a), sn = sin(a);
  y.yz = mat2(cs, sn, -sn, cs) * y.yz * sat;
  return max(toRGB * y, 0.);
}
float hsh(float x){ return fract(sin(x*127.1)*43758.5453); }
float vn(float x){ float i = floor(x), f = fract(x); f = f*f*(3.-2.*f); return mix(hsh(i), hsh(i+1.), f); }
float lanesAt(float rd){ return .42 + .38*vn(rd*5.5) + .2*vn(rd*2.1 + 7.); }
`;

const L_VS = `#version 300 es
in vec2 v; void main(){ gl_Position = vec4(v, 0., 1.); }`;

// ---- once: bake the maps ----
const BAKE_FS = `#version 300 es
precision highp float;
uniform sampler2D map, mapP; uniform vec2 mapSize; uniform float texPerPx;
layout(location = 0) out vec4 oA; layout(location = 1) out vec4 oB; layout(location = 2) out vec4 oC;
const float R_IN = 6., R_OUT = 34.;
vec4 Mt(ivec2 ij){ return texelFetch(map, clamp(ij, ivec2(0), ivec2(mapSize) - 1), 0); }
float radiusOf(vec4 m){ return R_IN + (m.r*255.*256. + m.g*255.)/65535. * (R_OUT - R_IN); }
float hitAt(vec2 xy){ return Mt(ivec2(floor(xy))).a > 0. ? 1. : 0.; }
void main(){
  ivec2 ij = ivec2(gl_FragCoord.xy);
  vec4 m = Mt(ij), q = texelFetch(mapP, ij, 0);
  bool hit = m.a > 0.;
  float rd = hit ? radiusOf(m) : 0.;
  float ph = (q.r*255.*256. + q.g*255.)/65535. * 6.2831853;
  float g = q.b * 2.5;
  vec4 m10 = Mt(ij + ivec2(1, 0)), m01 = Mt(ij + ivec2(0, 1));
  float r10 = m10.a > 0. ? radiusOf(m10) : -1., r01 = m01.a > 0. ? radiusOf(m01) : -1.;
  float foot = hit ? max(r10 > 0. ? abs(r10 - rd) : 0., r01 > 0. ? abs(r01 - rd) : 0.) * texPerPx : 0.;
  float dk = 2.5 * texPerPx;   // the tuning page's 2.5 screen pixels, in map pixels (at 1080 lines)
  vec2 c = gl_FragCoord.xy;
  float mC = hit ? 1. : 0., mL = hitAt(c - vec2(dk, 0.)), mR = hitAt(c + vec2(dk, 0.)), mD = hitAt(c - vec2(0., dk)), mU = hitAt(c + vec2(0., dk));
  oA = hit ? vec4(rd, cos(ph), sin(ph), g) : vec4(0.);
  oB = vec4(mC, (!hit && m.b > .5) ? 1. : 0., foot, (mC*2. + mL + mR + mD + mU) / 6.);
  oC = vec4(mR - mL, mU - mD, 0., 0.);
}`;

// ---- once per filament copy: the two noise octaves over (angle, radius) ----
const OCT_FS = `#version 300 es
precision highp float;
uniform vec2 osize; uniform float seed, lines;
out vec4 o;
float h3(vec3 p){ p = fract(p*vec3(.1031,.1030,.0973)); p += dot(p, p.yxz + 33.33); return fract((p.x + p.y)*p.z); }
float vn3(vec3 p){ vec3 i = floor(p), f = fract(p); f = f*f*(3.-2.*f);
  return mix(mix(mix(h3(i), h3(i+vec3(1,0,0)), f.x), mix(h3(i+vec3(0,1,0)), h3(i+vec3(1,1,0)), f.x), f.y),
             mix(mix(h3(i+vec3(0,0,1)), h3(i+vec3(1,0,1)), f.x), mix(h3(i+vec3(0,1,1)), h3(i+vec3(1,1,1)), f.x), f.y), f.z); }
void main(){
  float s = gl_FragCoord.x / osize.x * 6.2831853;            // the full angle s1 (or s2) of the tuning page
  float rd = 6. + gl_FragCoord.y / osize.y * 28.;
  vec2 cs = vec2(cos(s), sin(s));
  float f1 = vn3(vec3(rd*.9*lines, cs * (rd / 2.6) + seed));
  float f2 = vn3(vec3(rd*1.9*lines + 3., cs * (rd / 1.5) - seed));
  o = vec4(f1, f2, 0., 1.);
}`;

// ---- each frame: this frame's filaments (R) and the lanes (G), over (angle, radius) ----
const POLAR_FS = `#version 300 es
precision highp float;
uniform sampler2D octA, octB; uniform vec2 psize; uniform float turn, shear, seedA, seedB;
out vec4 o;
${L_COMMON}
float fil(sampler2D oct, float rd, float phi, float tt, float seed, float v){
  float k = pow(rd / 6., -shear);
  float s1 = phi - tt * k + seed, s2 = phi - tt * k * 1.35 + seed*1.7;
  float f1 = texture(oct, vec2(s1 / 6.2831853, v)).r, f2 = texture(oct, vec2(s2 / 6.2831853, v)).g;
  float n = .65*f1 + .35*f2;
  return pow(clamp(n, 0., 1.), 1.8) * 2.4;
}
void main(){
  const float CYC = 1.6;
  float phi = gl_FragCoord.x / psize.x * 6.2831853;
  float v = gl_FragCoord.y / psize.y;
  float rd = 6. + v * 28.;
  float a = fract(turn / CYC), b2 = fract(turn / CYC + .5);
  float wa = 1. - abs(2.*a - 1.);
  float fa = fil(octA, rd, phi, a * CYC, seedA, v);
  float fb = fil(octB, rd, phi, b2 * CYC, seedB, v);
  o = vec4(mix(fb, fa, wa), lanesAt(rd), 0., 1.);
}`;

// shared by the emission pass and the final pass: read the baked maps at a screen pixel
const L_READ = `
uniform sampler2D bA, bB, bC, polar; uniform vec2 res, mapSize; uniform float footScale;
uniform float light, sweep, size, warm, flow, lines, hue, sat, smooth_;
vec2 CEN(){ return res * vec2(.5, .62); }
#ifdef TINT_U
uniform mat3 tintM;                      // the colour turn, worked out once per frame on the CPU
vec3 tintX(vec3 c){ return max(tintM * c, 0.); }
#else
vec3 tintX(vec3 c){ return tint(c, hue, sat); }
#endif
vec3 pal(float x, float w){ vec3 lo = mix(vec3(.75,.2,.04), vec3(.95,.62,.25), w), hi = mix(vec3(.98,.55,.2), vec3(1.,.9,.7), w); return tintX(mix(lo, hi, x)); }
vec2 mapUV(vec2 px){ vec2 pm = (px - CEN()) / (.5*res.y) * K; return .5 + .5*vec2(pm.x / (mapSize.x / mapSize.y), pm.y); }
struct D { float hit, sw, foot, mask, rd, phi, g; vec2 grad, uv; vec2 pol; };
D readD(vec2 px, bool wantC){
  D d; d.uv = mapUV(px);
  if (any(lessThan(d.uv, vec2(0.))) || any(greaterThan(d.uv, vec2(1.)))){ d.hit = 0.; d.sw = 0.; d.foot = 0.; d.mask = 0.; d.rd = 0.; d.phi = 0.; d.g = 0.; d.grad = vec2(0.); d.pol = vec2(0.); return d; }
  vec4 B = texture(bB, d.uv), A = texture(bA, d.uv);
  d.hit = B.r; d.sw = B.g; d.foot = B.b / max(B.r, 1e-3) * footScale; d.mask = B.a;
  float cov = max(B.r, 1e-3);
  d.rd = A.r / cov; d.phi = atan(A.b, A.g); d.g = A.a / cov;
  d.grad = wantC ? texture(bC, d.uv).rg : vec2(0.);
  d.pol = d.hit > 0. ? texture(polar, vec2(d.phi / 6.2831853, (d.rd - 6.) / 28.)).rg : vec2(0.);
  return d;
}
vec3 emisD(D d){
  if (d.hit <= 0.) return vec3(0.);
  float rd = d.rd, x = clamp((rd - R_IN)/(R_OUT - R_IN), 0., 1.);
  float st = mix(d.pol.g, .62, smooth_);
  float aaF = clamp(1.4 - d.foot * .9 * lines * 1.3, 0., 1.);
  if (flow > 0.) st = mix(st, mix(.7, d.pol.r, aaF), flow);
  float on = smoothstep(sweep + .02, sweep - .06, x) * exp(-pow(x / max(size, .02), 2.) * 1.5);
  vec3 E = pal(clamp(1. - x*1.3, 0., 1.), warm) * pow(1. - x, 1.5) * st * pow(d.g, 3.) * on * 1.6;
  vec2 pe = (d.uv - .5) * 2.;
  E *= 1. - smoothstep(.72, .97, max(abs(pe.x), abs(pe.y)));
  return E * d.hit;
}
`;

// ---- each frame, half size: the lit disc only ----
const EMIS_FS = `#version 300 es
precision highp float;
uniform float down;
out vec4 o;
${L_COMMON}
${L_READ}
void main(){ vec2 px = (gl_FragCoord.xy) * down; o = vec4(emisD(readD(px, false)), 1.); }`;

// ---- each frame: separable blur of the lit disc ----
// diagnosis only: the cheapest possible frames
const SKYONLY_FS = `#version 300 es
precision highp float;
uniform sampler2D sky; uniform vec2 res; out vec4 o;
void main(){ o = vec4(texture(sky, gl_FragCoord.xy / res).rgb, 1.); }`;

const BLUR_FS = `#version 300 es
precision highp float;
uniform sampler2D src; uniform vec2 dir, srcSize; uniform float w[5], off[5];
out vec4 o;
void main(){
  vec2 uv = gl_FragCoord.xy / srcSize;
  vec3 c = texture(src, uv).rgb * w[0];
  for (int i = 1; i < 5; i++){ vec2 d = dir * off[i] / srcSize; c += (texture(src, uv + d).rgb + texture(src, uv - d).rgb) * w[i]; }
  o = vec4(c, 1.);
}`;

// ---- each frame, full size: everything ----
const COMP_FS = `#version 300 es
precision highp float;
uniform sampler2D sky, glow;
uniform float t, bright, soft, haze, breath, lens, glass, refr, blur, lanes, opac, outer;
uniform float zoom, waveR, waveA, fill, fill2, outlineA, coreA, glowMix;
out vec4 o;
${L_COMMON}
${L_READ}
vec3 skyAt(vec2 p){ vec2 px = p*.5*res.y + CEN(); return texture(sky, px / res).rgb; }
void main(){
  vec2 px = gl_FragCoord.xy;
  if (waveA > 0.){
    vec2 q = (px - CEN()) / (.5*res.y); float rq = length(q), w = .06 + .05*waveR;
    float ring = exp(-pow((rq - waveR)/w, 2.)) * sin((rq - waveR)/w * 3.14159);
    px += q / max(rq, 1e-3) * ring * waveA * .5*res.y;
  }
  vec2 p = (px - CEN()) / (.5*res.y); float r = length(p);
  // far from her: nothing but the sky (her pull and glow have faded to nothing there)
  vec2 uv0 = mapUV(px);
  bool inMapR = all(greaterThan(uv0, vec2(-.01))) && all(lessThan(uv0, vec2(1.01)));
  if (!inMapR && r > RS*7.2 && zoom <= 1.){ o = vec4(skyAt(p), 1.); return; }
  D d = readD(px, true);
  float thE = lens * RS * .8, taper = 1. - smoothstep(RS*3., RS*7., r);
  vec2 s = p - thE*thE * p / max(r*r, 1e-4) * taper;
  s += d.grad * refr * .01;
  vec3 c = skyAt(s);
  float gl2 = 0., laneGlint = 0.;
  if (d.hit > 0.){ float rd = d.rd, x = clamp((rd - R_IN)/(R_OUT - R_IN), 0., 1.), st = d.pol.g;
    float fade = exp(-pow(x / max(size, .02), 2.) * 1.5);
    float laneW = lanes * mix(1., 1. - fade, outer);
    float body = mix(fade, 1., outer) * (1. - smoothstep(.45, .95, x)) * (1. - smoothstep(.6, .95, max(abs(d.uv.x - .5), abs(d.uv.y - .5)) * 2.));
    gl2 = body * mix(1., .35 + 1.1*st, laneW) * d.hit;
    laneGlint = body * pow(st, 5.) * laneW * d.hit; }
  float gm = d.mask * gl2;
  c = mix(c, c*.7 + vec3(.03,.03,.035), clamp(gm * glass, 0., 1.));
  vec3 outlineC = pal(.9, warm) * clamp(length(d.grad)*.7, 0., 1.) * outlineA;
  c += vec3(.75,.78,.86) * laneGlint * glass * .05;
  bool overVoid = r < RS * zoom;
  if (overVoid) c *= 1. - coreA;
  float b = 1. + breath * sin(6.2831853 * t / 8.);
  float dd = max(r - RS*zoom, 0.);
  float ring = exp(-dd / (RS*zoom*soft));
  float far2 = exp(-dd / (RS*2.2)) * haze * smoothstep(RS*4.75, RS*2.25, r);
  float fillR = mix(RS, RS*7., fill), fillM = fill >= 1. ? 1. : smoothstep(fillR + RS*.8, fillR - RS*.8, r);
  float fillR2 = mix(RS, RS*7., fill2), fillG = fill2 >= 1. ? 1. : smoothstep(fillR2 + RS*1.2, fillR2 - RS*1.2, r);
  if (!overVoid) c += (pal(clamp(ring, 0., 1.), warm) * ring * bright + pal(.2, warm) * far2) * b * fillG;
  if (d.hit > 0.){
    float cover = clamp(opac * gl2, 0., 1.);
    vec3 smoke = pal(.15, warm) * .035 + vec3(.75,.78,.86) * laneGlint * glass * .06;
    c = mix(c, smoke, cover);
  }
  vec3 sharp = light > 0. ? emisD(d) : vec3(0.);
  vec3 soft2 = light > 0. ? mix(sharp, texture(glow, gl_FragCoord.xy / res).rgb, glowMix) : vec3(0.);
  c += mix(sharp, soft2, fillG) * light * fillM;
  c += outlineC;
  if (d.sw > .5) c *= 1. - coreA;
  if (zoom > 1.){ float edgeW = RS*.04; c *= smoothstep(RS*zoom - edgeW, RS*zoom + edgeW, r); c += pal(.95, warm) * exp(-pow((r - RS*zoom*1.02)/(RS*(.05 + .02*zoom)), 2.)) * .7 * smoothstep(1., 1.3, zoom); }
  o = vec4(c, 1.);
}`;

// ---- v2: the still layers (bent sky, glass, glow without breathing), refreshed in strips ----
const CACHE_FS = `#version 300 es
precision highp float;
uniform sampler2D sky, glow;
uniform float t, bright, soft, haze, breath, lens, glass, refr, blur, lanes, opac, outer;
uniform float zoom, waveR, waveA, fill, fill2, outlineA, coreA, glowMix;
layout(location = 0) out vec4 oBg; layout(location = 1) out vec4 oGlow;
${L_COMMON}
${L_READ}
vec3 skyAt(vec2 p){ vec2 px = p*.5*res.y + CEN(); return texture(sky, px / res).rgb; }
void main(){
  vec2 px = gl_FragCoord.xy;
  if (waveA > 0.){
    vec2 q = (px - CEN()) / (.5*res.y); float rq = length(q), w = .06 + .05*waveR;
    float ring = exp(-pow((rq - waveR)/w, 2.)) * sin((rq - waveR)/w * 3.14159);
    px += q / max(rq, 1e-3) * ring * waveA * .5*res.y;
  }
  vec2 p = (px - CEN()) / (.5*res.y); float r = length(p);
  // far from her: nothing but the sky (her pull and glow have faded to nothing there)
  vec2 uv0 = mapUV(px);
  bool inMapR = all(greaterThan(uv0, vec2(-.01))) && all(lessThan(uv0, vec2(1.01)));
  if (!inMapR && r > RS*7.2 && zoom <= 1.){ oBg = vec4(skyAt(p), 1.); oGlow = vec4(0., 0., 0., 1.); return; }
  D d = readD(px, true);
  float thE = lens * RS * .8, taper = 1. - smoothstep(RS*3., RS*7., r);
  vec2 s = p - thE*thE * p / max(r*r, 1e-4) * taper;
  s += d.grad * refr * .01;
  vec3 c = skyAt(s);
  float gl2 = 0., laneGlint = 0.;
  if (d.hit > 0.){ float rd = d.rd, x = clamp((rd - R_IN)/(R_OUT - R_IN), 0., 1.), st = d.pol.g;
    float fade = exp(-pow(x / max(size, .02), 2.) * 1.5);
    float laneW = lanes * mix(1., 1. - fade, outer);
    float body = mix(fade, 1., outer) * (1. - smoothstep(.45, .95, x)) * (1. - smoothstep(.6, .95, max(abs(d.uv.x - .5), abs(d.uv.y - .5)) * 2.));
    gl2 = body * mix(1., .35 + 1.1*st, laneW) * d.hit;
    laneGlint = body * pow(st, 5.) * laneW * d.hit; }
  float gm = d.mask * gl2;
  c = mix(c, c*.7 + vec3(.03,.03,.035), clamp(gm * glass, 0., 1.));
  vec3 outlineC = pal(.9, warm) * clamp(length(d.grad)*.7, 0., 1.) * outlineA;
  c += vec3(.75,.78,.86) * laneGlint * glass * .05;
  bool overVoid = r < RS * zoom;
  if (overVoid) c *= 1. - coreA;
  float dd = max(r - RS*zoom, 0.);
  float ring = exp(-dd / (RS*zoom*soft));
  float far2 = exp(-dd / (RS*2.2)) * haze * smoothstep(RS*4.75, RS*2.25, r);
  float fillR2 = mix(RS, RS*7., fill2), fillG = fill2 >= 1. ? 1. : smoothstep(fillR2 + RS*1.2, fillR2 - RS*1.2, r);
  vec3 G = overVoid ? vec3(0.) : (pal(clamp(ring, 0., 1.), warm) * ring * bright + pal(.2, warm) * far2) * fillG;
  float cover = 0.; vec3 smoke = vec3(0.);
  if (d.hit > 0.){ cover = clamp(opac * gl2, 0., 1.); smoke = pal(.15, warm) * .035 + vec3(.75,.78,.86) * laneGlint * glass * .06; }
  vec3 bg = c * (1. - cover) + smoke * cover + outlineC;
  G *= 1. - cover;
  float keep = d.sw > .5 ? 1. - coreA : 1.;
  bg *= keep; G *= keep;
  if (zoom > 1.){ float edgeW = RS*.04, z = smoothstep(RS*zoom - edgeW, RS*zoom + edgeW, r); bg *= z; G *= z; bg += pal(.95, warm) * exp(-pow((r - RS*zoom*1.02)/(RS*(.05 + .02*zoom)), 2.)) * .7 * smoothstep(1., 1.3, zoom); }
  oBg = vec4(bg, 1.); oGlow = vec4(G, 1.);
}`;

// ---- v3: as CACHE_FS, but the sky is the nebula only; stars are added each frame through the stored sky position ----
const CACHE3_FS = `#version 300 es
precision highp float;
uniform sampler2D sky, glow;
uniform float t, bright, soft, haze, breath, lens, glass, refr, blur, lanes, opac, outer;
uniform float zoom, waveR, waveA, fill, fill2, outlineA, coreA, glowMix;
layout(location = 0) out vec4 oBg; layout(location = 1) out vec4 oGlow; layout(location = 2) out vec4 oUV;
${L_COMMON}
${L_READ}
vec2 skyUV(vec2 p){ return (p*.5*res.y + CEN()) / res; }
vec3 skyAt(vec2 p){ return texture(sky, skyUV(p)).rgb; }
void main(){
  vec2 px = gl_FragCoord.xy;
  if (waveA > 0.){
    vec2 q = (px - CEN()) / (.5*res.y); float rq = length(q), w = .06 + .05*waveR;
    float ring = exp(-pow((rq - waveR)/w, 2.)) * sin((rq - waveR)/w * 3.14159);
    px += q / max(rq, 1e-3) * ring * waveA * .5*res.y;
  }
  vec2 p = (px - CEN()) / (.5*res.y); float r = length(p);
  // far from her: nothing but the sky (her pull and glow have faded to nothing there)
  vec2 uv0 = mapUV(px);
  bool inMapR = all(greaterThan(uv0, vec2(-.01))) && all(lessThan(uv0, vec2(1.01)));
  if (!inMapR && r > RS*7.2 && zoom <= 1.){ oBg = vec4(skyAt(p), 1.); oGlow = vec4(0., 0., 0., 1.); oUV = vec4(0., 0., 0., 1.); return; }
  D d = readD(px, true);
  float thE = lens * RS * .8, taper = 1. - smoothstep(RS*3., RS*7., r);
  vec2 s = p - thE*thE * p / max(r*r, 1e-4) * taper;
  s += d.grad * refr * .01;
  vec3 c = skyAt(s);
  vec2 suv = skyUV(s);
  float gl2 = 0., laneGlint = 0.;
  if (d.hit > 0.){ float rd = d.rd, x = clamp((rd - R_IN)/(R_OUT - R_IN), 0., 1.), st = d.pol.g;
    float fade = exp(-pow(x / max(size, .02), 2.) * 1.5);
    float laneW = lanes * mix(1., 1. - fade, outer);
    float body = mix(fade, 1., outer) * (1. - smoothstep(.45, .95, x)) * (1. - smoothstep(.6, .95, max(abs(d.uv.x - .5), abs(d.uv.y - .5)) * 2.));
    gl2 = body * mix(1., .35 + 1.1*st, laneW) * d.hit;
    laneGlint = body * pow(st, 5.) * laneW * d.hit; }
  float gm = d.mask * gl2;
  float ga = clamp(gm * glass, 0., 1.);
  c = mix(c, c*.7 + vec3(.03,.03,.035), ga);
  float starF = 1. - .3*ga;
  vec3 outlineC = pal(.9, warm) * clamp(length(d.grad)*.7, 0., 1.) * outlineA;
  c += vec3(.75,.78,.86) * laneGlint * glass * .05;
  bool overVoid = r < RS * zoom;
  if (overVoid){ c *= 1. - coreA; starF *= 1. - coreA; }
  float dd = max(r - RS*zoom, 0.);
  float ring = exp(-dd / (RS*zoom*soft));
  float far2 = exp(-dd / (RS*2.2)) * haze * smoothstep(RS*4.75, RS*2.25, r);
  float fillR2 = mix(RS, RS*7., fill2), fillG = fill2 >= 1. ? 1. : smoothstep(fillR2 + RS*1.2, fillR2 - RS*1.2, r);
  vec3 G = overVoid ? vec3(0.) : (pal(clamp(ring, 0., 1.), warm) * ring * bright + pal(.2, warm) * far2) * fillG;
  float cover = 0.; vec3 smoke = vec3(0.);
  if (d.hit > 0.){ cover = clamp(opac * gl2, 0., 1.); smoke = pal(.15, warm) * .035 + vec3(.75,.78,.86) * laneGlint * glass * .06; }
  vec3 bg = c * (1. - cover) + smoke * cover + outlineC;
  G *= 1. - cover;
  float keep = d.sw > .5 ? 1. - coreA : 1.;
  bg *= keep; G *= keep; starF *= (1. - cover) * keep;
  if (zoom > 1.){ float edgeW = RS*.04, z = smoothstep(RS*zoom - edgeW, RS*zoom + edgeW, r); bg *= z; G *= z; bg += pal(.95, warm) * exp(-pow((r - RS*zoom*1.02)/(RS*(.05 + .02*zoom)), 2.)) * .7 * smoothstep(1., 1.3, zoom); }
  oBg = vec4(bg, starF); oGlow = vec4(G, 1.); oUV = vec4(suv - gl_FragCoord.xy / res, 0., 1.);   // stored as an offset: half floats keep small offsets exact
}`;

// ---- v3, each frame: stored layers + twinkling stars + breathing ----
const MAIN3_FS = `#version 300 es
precision highp float;
uniform sampler2D cBg, cGlow, cUV, starC, starP; uniform vec2 res; uniform float t, breath;
out vec4 o;
void main(){ vec2 uv = gl_FragCoord.xy / res; float b = 1. + breath * sin(6.2831853 * t / 8.);
  vec4 bg = texture(cBg, uv); vec2 suv = uv + texture(cUV, uv).rg;
  vec4 prm = texture(starP, suv);                 // phase, speed, base, depth of each star's twinkle
  vec3 star = texture(starC, suv).rgb * (prm.b + prm.a * sin(prm.r * 6.2831853 + t * prm.g));
  o = vec4(bg.rgb + star * bg.a + texture(cGlow, uv).rgb * b, 1.); }`;


// ---- v2, each frame, full size: stored still layers + breathing ----
const MAIN_FS = `#version 300 es
precision highp float;
uniform sampler2D cBg, cGlow; uniform vec2 res; uniform float t, breath;
out vec4 o;
void main(){ vec2 uv = gl_FragCoord.xy / res; float b = 1. + breath * sin(6.2831853 * t / 8.);
  o = vec4(texture(cBg, uv).rgb + texture(cGlow, uv).rgb * b, 1.); }`;

// ---- v2, each frame: the moving disc, drawn only in the rectangle around her, added on top ----
const RECT_VS = `#version 300 es
in vec2 v; uniform vec4 rect; void main(){ gl_Position = vec4(mix(rect.xy, rect.zw, v * .5 + .5), 0., 1.); }`;
const DISC_FS = `#version 300 es
precision highp float;
uniform sampler2D glow; uniform float glowMix, coreA;
out vec4 o;
${L_COMMON}
${L_READ}
void main(){
  D d = readD(gl_FragCoord.xy, false);
  vec3 sharp = emisD(d);
  vec3 soft2 = mix(sharp, texture(glow, gl_FragCoord.xy / res).rgb, glowMix);
  o = vec4(soft2 * light * (d.sw > .5 ? 1. - coreA : 1.), 1.);
}`;
