const REF_FS = `#version 300 es
precision highp float;
uniform vec2 res; uniform float t, bright, soft, haze, warm, breath, lens, glass, refr, light, sweep, blur, size, lanes, opac;
uniform sampler2D sky, map, mapP; uniform vec2 skySize, stageOff, mapSize; uniform float turn, flow, shear, lines, hue, sat, smooth_, outer, timer, prog, faceOn, zoom, waveR, waveA, fill, fill2, outlineA, coreA;
out vec4 o;
const float RS = .148;                    // her shadow's radius, in half-heights of the screen (same size as before)
const float K = 5.196152 / 22. / RS;      // scale between screen and the traced map (half-height 22 M)
vec2 CEN(){ return res * vec2(.5, .62); } // where she sits: 50% across, 38% down
const float R_IN = 6., R_OUT = 34.;
// colour: the timer's palette, then turned round the colour wheel (YIQ hue rotation keeps brightness the same) and saturated or calmed
vec3 tint(vec3 c){
  mat3 toYIQ = mat3(.299, .596, .211, .587, -.274, -.523, .114, -.322, .312);
  mat3 toRGB = mat3(1., 1., 1., .956, -.272, -1.106, .621, -.647, 1.703);
  vec3 y = toYIQ * c; float a = radians(-hue), cs = cos(a), sn = sin(a);   // positive hue goes towards gold, negative towards rose and violet
  y.yz = mat2(cs, sn, -sn, cs) * y.yz * sat;
  return max(toRGB * y, 0.);
}
vec3 pal(float x, float w){ vec3 lo = mix(vec3(.75,.2,.04), vec3(.95,.62,.25), w), hi = mix(vec3(.98,.55,.2), vec3(1.,.9,.7), w); return tint(mix(lo, hi, x)); }
float hsh(float x){ return fract(sin(x*127.1)*43758.5453); }
float vn(float x){ float i = floor(x), f = fract(x); f = f*f*(3.-2.*f); return mix(hsh(i), hsh(i+1.), f); }
// read the traced map: where on the disc this pixel's light came from
vec2 mapUV(vec2 px){ vec2 pm = (px - CEN()) / (.5*res.y) * K; return .5 + .5*vec2(pm.x / (mapSize.x / mapSize.y), pm.y); }
bool inMap(vec2 px){ vec2 u = mapUV(px); return all(greaterThan(u, vec2(0.))) && all(lessThan(u, vec2(1.))); }
vec4 M(vec2 px){ if (!inMap(px)) return vec4(0.); return texelFetch(map, ivec2(clamp(mapUV(px) * mapSize, vec2(0.), mapSize - 1.)), 0); }
bool hitOf(vec4 m){ return m.a > 0.; }
float radiusOf(vec4 m){ return R_IN + (m.r*255.*256. + m.g*255.)/65535. * (R_OUT - R_IN); }
vec4 P(vec2 px){ return texelFetch(mapP, ivec2(clamp(mapUV(px) * mapSize, vec2(0.), mapSize - 1.)), 0); }
float phiOf(vec4 q){ return (q.r*255.*256. + q.g*255.)/65535. * 6.2831853; }
float gOf(vec4 q){ return q.b * 2.5; }
float h3(vec3 p){ p = fract(p*vec3(.1031,.1030,.0973)); p += dot(p, p.yxz + 33.33); return fract((p.x + p.y)*p.z); }
float vn3(vec3 p){ vec3 i = floor(p), f = fract(p); f = f*f*(3.-2.*f);
  return mix(mix(mix(h3(i), h3(i+vec3(1,0,0)), f.x), mix(h3(i+vec3(0,1,0)), h3(i+vec3(1,1,0)), f.x), f.y),
             mix(mix(h3(i+vec3(0,0,1)), h3(i+vec3(1,0,1)), f.x), mix(h3(i+vec3(0,1,1)), h3(i+vec3(1,1,1)), f.x), f.y), f.z); }
// filaments that orbit (after the reference GIF): thin, bright, stretched along the orbit, with dark gaps between them.
// Each radius turns at its own Keplerian speed, so the inside runs ahead of the outside.
float filamentsAt(float rd, float phi, float tt, float seed){
  float k = pow(rd / 6., -shear);                                  // how much faster the inside turns than the outside
  float s1 = phi - tt * k + seed, s2 = phi - tt * k * 1.35 + seed*1.7;   // the fine detail drifts a little faster: it shimmers, as gas does
  vec2 c1 = vec2(cos(s1), sin(s1)) * (rd / 2.6), c2 = vec2(cos(s2), sin(s2)) * (rd / 1.5);   // longer dashes: cleaner loops
  float n = .65*vn3(vec3(rd*.9*lines, c1 + seed)) + .35*vn3(vec3(rd*1.9*lines + 3., c2 - seed));   // wide enough to be a few pixels each
  return pow(clamp(n, 0., 1.), 1.8) * 2.4;
}
// two copies of the pattern take turns, each fading out before the shear stretches it into grain (the flow-map trick)
float filaments(float rd, float phi){
  const float CYC = 1.6;                                           // in turn units: the inner edge moves about 1.6 rad per copy
  float a = fract(turn / CYC), b2 = fract(turn / CYC + .5);
  float wa = 1. - abs(2.*a - 1.);
  float fa = filamentsAt(rd, phi, a * CYC, floor(turn / CYC) * 3.1);
  float fb = filamentsAt(rd, phi, b2 * CYC, floor(turn / CYC + .5) * 3.1 + 11.);
  return mix(fb, fa, wa);
}
float lanesAt(float rd){ return .42 + .38*vn(rd*5.5) + .2*vn(rd*2.1 + 7.); }   // the soft bands the disc is made of
// read radius and angle smoothly between map pixels (the packed values can't be filtered by the hardware, so it's done here),
// and report how much radius one screen pixel covers, so lines thinner than a pixel can fade out instead of breaking into noise
vec3 smoothRP(vec2 px){
  vec2 uv = mapUV(px) * mapSize - .5, f = fract(uv); ivec2 i0 = ivec2(floor(uv));
  float rs = 0., ps = 0., ws = 0., r00 = -1., r10 = -1., r01 = -1., p0 = 0.;
  for (int k = 0; k < 4; k++){
    ivec2 o = ivec2(k & 1, k >> 1), ij = clamp(i0 + o, ivec2(0), ivec2(mapSize) - 1);
    vec4 m = texelFetch(map, ij, 0); if (!hitOf(m)) continue;
    float rk = radiusOf(m), pk = phiOf(texelFetch(mapP, ij, 0));
    if (ws == 0.) p0 = pk;
    pk = p0 + mod(pk - p0 + 3.14159265, 6.2831853) - 3.14159265;     // keep angles on the same side of the wrap
    float w = (o.x == 1 ? f.x : 1. - f.x) * (o.y == 1 ? f.y : 1. - f.y) + 1e-4;
    rs += rk*w; ps += pk*w; ws += w;
    if (k == 0) r00 = rk; if (k == 1) r10 = rk; if (k == 2) r01 = rk;
  }
  float texPerPx = mapSize.y / res.y * K;
  float foot = (r00 > 0. ? max(r10 > 0. ? abs(r10 - r00) : 0., r01 > 0. ? abs(r01 - r00) : 0.) : 0.) * texPerPx;
  return vec3(rs / max(ws, 1e-4), ps / max(ws, 1e-4), foot);
}
vec3 emis(vec2 px){
  vec4 m = M(px); if (!hitOf(m)) return vec3(0.);
  vec4 q = P(px);
  vec3 sp = smoothRP(px);
  float rd = sp.x, x = clamp((rd - R_IN)/(R_OUT - R_IN), 0., 1.), g = gOf(q);
  float st = mix(lanesAt(rd), .62, smooth_);                           // idle and listening lanes; 'disc lines' can smooth them away
  float aaF = clamp(1.4 - sp.z * .9 * lines * 1.3, 0., 1.);            // thinking streaks fade only where thinner than a pixel
  if (flow > 0.) st = mix(st, mix(.7, filaments(rd, sp.y), aaF), flow);
  float on = smoothstep(sweep + .02, sweep - .06, x) * exp(-pow(x / max(size, .02), 2.) * 1.5);
  vec3 E = pal(clamp(1. - x*1.3, 0., 1.), warm) * pow(1. - x, 1.5) * st * pow(g, 3.) * on * 1.6;
  if (timer > 0. && faceOn > .5){
    // (face-on experiment) the timer on the disc itself: a beam hand at the disc angle for the time gone, sweeping clockwise from twelve;
    // the part it has passed dims softly behind it. Every image of the disc (lensed ones too) follows, because each pixel knows its angle.
    float a = mod(1.5707963 - sp.y, 6.2831853), sw = 6.2831853 * prog;
    float passed = (1. - smoothstep(sw - .45, sw - .02, a)) * smoothstep(0., .35, a);   // soft at twelve too
    float da = abs(mod(a - sw + 3.14159265, 6.2831853) - 3.14159265);
    float beam = exp(-pow(da * rd / .9, 2.)) * (1. - x*.6);
    E = E * mix(1., .16, passed * timer) + pal(.98, warm) * beam * 1.4 * timer * on;
  }
  vec2 pe = (mapUV(px) - .5) * 2.;
  E *= 1. - smoothstep(.72, .97, max(abs(pe.x), abs(pe.y)));   // light fades out before her frame: no box
  return E;
}
float n2(vec2 p){ vec2 i = floor(p), f = fract(p); f = f*f*(3.-2.*f);
  float a = fract(sin(dot(i, vec2(127.1,311.7)))*43758.5453), b = fract(sin(dot(i+vec2(1,0), vec2(127.1,311.7)))*43758.5453),
        c = fract(sin(dot(i+vec2(0,1), vec2(127.1,311.7)))*43758.5453), d = fract(sin(dot(i+vec2(1,1), vec2(127.1,311.7)))*43758.5453);
  return mix(mix(a,b,f.x), mix(c,d,f.x), f.y); }
float fbm2(vec2 p){ float v = 0., a = .5; for (int i = 0; i < 5; i++){ v += a*n2(p); p = p*2.03 + vec2(1.7,9.2); a *= .5; } return v; }
vec3 heat(float x){ return mix(mix(vec3(.55,.18,.05), vec3(.94,.62,.25), smoothstep(.0,.5,x)), vec3(1.,.95,.86), smoothstep(.55,1.,x)); }
// THE TIMER, as signed off in round 1: a marbled whirlpool round her, a beam hand from twelve, twelve hour glints, passed time dimmed.
// Same maths as the original clip; her old units (horizon .2) are mapped onto this canvas (shadow RS).
vec4 oldTimer(vec2 pn){
  const float R = .2; vec2 p = pn * (R / RS);
  float r = length(p), a = atan(p.x, p.y);
  float sp = a + 2.6*log(max(r, .001)) - t*.9;
  float marble = fbm2(vec2(cos(sp)*2. + r*6., sin(sp)*2. + r*3.) + vec2(t*.05, 0.));
  float arms = .5 + .5*sin(sp*3. + marble*4.);
  float fall = smoothstep(R*1.02, R*1.3, r) * (1. - smoothstep(.55, 1.15, r));
  float e = fall * (.25 + .9*pow(arms, 3.)) * (.6 + .6*marble) * pow(max(1.2 - r, 0.), 1.4);
  vec3 col = tint(heat(clamp(e*1.2, 0., 1.))) * e * 1.7;
  float ha = prog * 6.2831853;
  float d = abs(mod(a - ha + 3.14159265, 6.2831853) - 3.14159265);
  float beam = exp(-pow(d*r / .02, 2.)) * smoothstep(R*1.05, R*1.5, r) * (1. - smoothstep(.55, .95, r));
  beam += .35 * exp(-pow(d*r / .07, 2.)) * smoothstep(R*1.05, R*1.5, r) * (1. - smoothstep(.45, .9, r));
  float aw = mod(a, 6.2831853);
  float passed = smoothstep(0., .9, aw) * smoothstep(0., .9, ha) * (1. - smoothstep(ha - .5, ha + .02, aw));
  float dim = mix(1., .12, passed);
  col *= dim;
  col += tint(vec3(1.,.93,.8)) * beam * 1.1;
  float hour = abs(mod(a + 3.14159265/12., 3.14159265/6.) - 3.14159265/12.);
  float glint = exp(-pow(hour*r/.01, 2.)) * exp(-pow((r - .72)/.035, 2.));
  col += tint(vec3(1.,.85,.6)) * glint * .8 * mix(1., .15, passed);
  return vec4(col, dim);
}
vec3 skyAt(vec2 p){ vec2 px = p*.5*res.y + CEN(); return texture(sky, (stageOff + px) / skySize).rgb; }
void main(){
  vec2 px = gl_FragCoord.xy;
  if (waveA > 0.){   // a gravitational wave: a ring that runs outward from her and ripples space (sky and disc) as it passes
    vec2 q = (px - CEN()) / (.5*res.y); float rq = length(q), w = .06 + .05*waveR;
    float ring = exp(-pow((rq - waveR)/w, 2.)) * sin((rq - waveR)/w * 3.14159);
    px += q / max(rq, 1e-3) * ring * waveA * .5*res.y;
  }
  vec2 p = (px - CEN()) / (.5*res.y); float r = length(p);
  float aspect = res.x / res.y;
  vec4 m = M(px); bool hit = hitOf(m); bool swallowed = !hit && m.b > .5;
  // the sky behind her, bent by her gravity; the bend fades out before the canvas edge so the sky joins up
  float edge = max(abs(p.x)/aspect, abs(p.y));
  float thE = lens * RS * .8, taper = 1. - smoothstep(RS*3., RS*7., r);   // gravity's pull on the sky fades with distance, smoothly
  vec2 s = p - thE*thE * p / max(r*r, 1e-4) * taper;
  // the unlit disc as glass: a soft mask from the map, refracting along its edges
  float k = 2.5;
  float mC = hit ? 1. : 0.;
  float mL = hitOf(M(px - vec2(k,0))) ? 1. : 0., mR = hitOf(M(px + vec2(k,0))) ? 1. : 0., mD = hitOf(M(px - vec2(0,k))) ? 1. : 0., mU = hitOf(M(px + vec2(0,k))) ? 1. : 0.;
  float mask = (mC*2. + mL + mR + mD + mU) / 6.;
  vec2 grad = vec2(mR - mL, mU - mD);
  s += grad * refr * .01;
  vec3 c = skyAt(s);
  float gl2 = 0., laneGlint = 0.;
  if (hit){ float rd = radiusOf(m), x = clamp((rd - R_IN)/(R_OUT - R_IN), 0., 1.), st = lanesAt(rd);
    float fade = exp(-pow(x / max(size, .02), 2.) * 1.5);
    float laneW = lanes * mix(1., 1. - fade, outer);                   // with 'outer', the glass lines live only beyond the coloured part
    float body = mix(fade, 1., outer) * (1. - smoothstep(.45, .95, x)) * (1. - smoothstep(.6, .95, max(abs(mapUV(px).x - .5), abs(mapUV(px).y - .5)) * 2.));   // soft outer edge: no box
    gl2 = body * mix(1., .35 + 1.1*st, laneW);
    laneGlint = body * pow(st, 5.) * laneW; }
  float gm = mask * mix(gl2, 1., 0.) ;
  c = mix(c, c*.7 + vec3(.03,.03,.035), clamp(gm * glass, 0., 1.));
  vec3 outlineC = pal(.9, warm) * clamp(length(grad)*.7, 0., 1.) * outlineA;   // the shape's outline (its silhouette edge), lit during the relight
  c += vec3(.75,.78,.86) * laneGlint * glass * .05;   // the lanes catch a little light, like glass
  // behind the disc: the void inside her shadow, her glow outside it
  bool overVoid = r < RS * zoom;
  if (overVoid) c *= 1. - coreA;
  float b = 1. + breath * sin(6.2831853 * t / 8.);
  float d = max(r - RS*zoom, 0.);
  float ring = exp(-d / (RS*zoom*soft));
  float far2 = exp(-d / (RS*2.2)) * haze * smoothstep(RS*4.75, RS*2.25, r);
  // fill < 1: she is lit only below a soft line that rises from her bottom to her top (the words lighting her back up)
  // fill: the disc's lines light first, bottom to top; fill2: the glow, blur and outline follow behind
  // relight fills spread outward from her centre (radially): fill for the disc's lines, fill2 for the glow
  float fillR = mix(RS, RS*7., fill), fillM = fill >= 1. ? 1. : smoothstep(fillR + RS*.8, fillR - RS*.8, r);
  float fillR2 = mix(RS, RS*7., fill2), fillG = fill2 >= 1. ? 1. : smoothstep(fillR2 + RS*1.2, fillR2 - RS*1.2, r);
  if (!overVoid) c += (pal(clamp(ring, 0., 1.), warm) * ring * bright + pal(.2, warm) * far2) * b * fillG;
  // the disc itself sits in front of all that: smoky, partly opaque glass, so the band looks the same over the void as over the glow
  if (hit){
    float cover = clamp(opac * gl2, 0., 1.);
    vec3 smoke = pal(.15, warm) * .035 + vec3(.75,.78,.86) * laneGlint * glass * .06;
    c = mix(c, smoke, cover);
  }
  // the lit disc, blurred into a glow: a spiral of samples around this pixel (golden angle)
  vec3 e = emis(px) * .35;
  float br = blur * .045 * res.y, wsum = .35;
  for (int i = 0; i < 12; i++){
    float fi = float(i) + .5, rad = br * sqrt(fi / 12.), ang = fi * 2.3999632;
    float w = 1. - .6*sqrt(fi/12.);
    e += emis(px + rad*vec2(cos(ang), sin(ang))) * w; wsum += w;
  }
  vec3 discLight = mix(emis(px), e / wsum, fillG) * light * fillM;   // sharp lines first, the blur after
  if (timer > 0. && faceOn < .5){ vec4 ot = oldTimer(p); c += discLight * mix(1., ot.a, timer) + ot.rgb * timer; }   // the old timer over her disc
  else c += discLight;
  c += outlineC;
  if (swallowed) c *= 1. - coreA;   // coreA < 1: her void fades out (she becomes the visual aid's line)
  if (zoom > 1.){ float edgeW = RS*.04; c *= smoothstep(RS*zoom - edgeW, RS*zoom + edgeW, r); c += pal(.95, warm) * exp(-pow((r - RS*zoom*1.02)/(RS*(.05 + .02*zoom)), 2.)) * .7 * smoothstep(1., 1.3, zoom); }   // the swollen shadow, with a thin rim of light
  o = vec4(c, 1.); }`;
