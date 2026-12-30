'use strict';
/* The Lights menu: one slim row per lamp or room; a row opens into a square pad (up and down is brightness, left to
   right is warm to cool) with a slider beside and below it. A room's lamps share one pad. window.LightsPanel is all
   the page sees: open(sheet, data), update(data). data = {states, lights, groups, post(url, body), close()}. */
window.LightsPanel = (() => {
let KMIN=2700, KMAX=6500, data = null, root = null, shape = '';
const lamps = {};                  // what the panel shows for each single lamp
let sent = {};                     // what the hub was last told, or last reported
const hold = {};                   // until when a lamp's own reports are ignored: it is still catching up
let tree = [], open = null, sel = 'all', dragging = false;
const esc = t => String(t ?? '').replace(/[&<>"]/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'})[c]);
const clamp = (v,a,b) => Math.min(b, Math.max(a,v));
const avg = a => a.reduce((s,v)=>s+v,0)/a.length;
const group = id => tree.find(n => n.kids && n.id===id);
function tint(k){
  const s=[[2000,[255,173,92]],[3200,[255,228,196]],[5500,[220,235,255]],[6500,[205,224,255]]];
  let i=0; while (i<2 && k>s[i+1][0]) i++;
  const t=clamp((k-s[i][0])/(s[i+1][0]-s[i][0]),0,1);
  return `rgb(${s[i][1].map((c,n)=>Math.round(c+(s[i+1][1][n]-c)*t)).join(',')})`;
}
const kidsOf = id => { const g = group(id); return g ? g.kids.filter(k => lamps[k].avail) : (lamps[id] && lamps[id].avail ? [id] : []); };
const active = pad => group(pad) && sel!=='all' ? sel : pad;
const lit = id => kidsOf(id).filter(k=>lamps[k].on);
/* where the group's puck sits: where it was left if the lamps still agree with that, else the average of the lit ones */
function centre(g){
  const on = lit(g.id); if (!on.length) return null;
  if (g.c && on.every(i => g.off[i] && lamps[i].br===clamp(g.c.br+g.off[i].br,1,100) && lamps[i].k===clamp(g.c.k+g.off[i].k,KMIN,KMAX))) return g.c;
  return {br:Math.round(avg(on.map(i=>lamps[i].br))), k:Math.round(avg(on.map(i=>lamps[i].k)))};
}
const value = id => group(id) ? centre(group(id)) : (lamps[id] && lamps[id].avail && lamps[id].on ? lamps[id] : null);
const readout = v => v ? `${v.br}% · ${v.k}K` : '';

/* ---------- what the hub says ---------- */
const st = id => data.states[id] || {};
const roomName = id => (st(id).name||id).replace(/ (ceiling )?lamps?$/i,'');
const iconOf = name => /corridor|hall/i.test(name) ? 'corridor' : /bed/i.test(name) ? 'bedroom' : /kitchen/i.test(name) ? 'kitchen' : /main|living/i.test(name) ? 'living' : 'arches';
function build(){
  const groups = data.groups || {}, inside = new Set(Object.values(groups).flat());
  tree = data.lights.filter(id => !inside.has(id)).map(id => {
    if (!groups[id]) return {id, name:roomName(id)};
    const kids = groups[id].map((k,i) => { const n = /bulb (\d+)$/i.exec(st(k).name||''); return {id:k, name:n ? 'Bulb '+n[1] : roomName(k)}; })
      .sort((a,b) => a.name.localeCompare(b.name, undefined, {numeric:true}));
    kids.forEach((k,i) => { const n = /^Bulb (\d+)$/.exec(k.name); k.mark = n ? n[1] : k.name[0]; k.ring = n ? ['1','2','3'][(n[1]-1)%3] : ['K','L','1','2','3'][i%5]; });
    return {id, name:roomName(id), kids:kids.map(k=>k.id), meta:Object.fromEntries(kids.map(k=>[k.id,k])), word:kids.every(k=>/^Bulb/.test(k.name)) ? 'bulbs' : 'lamps'};
  });
  const order = ['living', 'kitchen', 'corridor', 'bedroom', 'arches'];   // main room first, bedroom last
  tree.sort((a,b) => order.indexOf(iconOf(a.name)) - order.indexOf(iconOf(b.name)));
  const singles = tree.flatMap(n => n.kids ? n.kids.map(k => [k, n.meta[k].name]) : [[n.id, n.name]]);
  for (const [id, name] of singles) lamps[id] = {br:60, k:2700, on:false, ...lamps[id], name};
  const ranges = singles.map(([id]) => st(id).attrs || {});
  KMIN = Math.max(2000, ...ranges.map(a => a.min_color_temp_kelvin || 0)); if (KMIN===2000) KMIN = 2700;
  KMAX = Math.min(10000, ...ranges.map(a => a.max_color_temp_kelvin || 6500));
}
/* take a lamp's report, unless a finger is on the pad or it has only just been told something */
function read(){
  for (const id in lamps){
    const s = st(id), a = s.attrs || {}, l = lamps[id];
    l.avail = s.state==='on' || s.state==='off';
    if (dragging || hold[id] > Date.now()) continue;
    l.on = s.state==='on';
    if (a.brightness!=null) l.br = clamp(Math.round(a.brightness/2.55),1,100);
    if (a.color_temp_kelvin!=null) l.k = clamp(Math.round(a.color_temp_kelvin),KMIN,KMAX);
    sent[id] = {on:l.on, br:l.br, k:l.k};
  }
}
let later = 0;
const holdFor = ids => { ids.forEach(i => hold[i] = Date.now()+2000); clearTimeout(later); later = setTimeout(() => update(), 2100); };

/* ---------- telling the hub: only what changed, at most one round every 0.3 s while a finger moves ---------- */
/* if the hub does not take it, show again what the lamps really report */
const tell = (url, body, ids) => data.post(url, body).then(r => { if (!r.ok) throw 0; }).catch(() => { ids.forEach(i => delete hold[i]); update(); });
let timer = 0, sending = false, again = false;
function push(){ if (!timer) timer = setTimeout(flush, 120); }
async function flush(){
  timer = 0; if (sending){ again = true; return; }
  const batch = new Map(), off = [];
  for (const id in lamps){
    const l = lamps[id], was = sent[id]; if (!l.avail || !was) continue;
    if (!l.on){ if (was.on) off.push(id); }
    else {
      const body = {};
      if (!was.on || l.br!==was.br) body.brightness = l.br;
      if (!was.on || l.k!==was.k) body.kelvin = l.k;
      if (Object.keys(body).length){ const key = JSON.stringify(body); if (!batch.has(key)) batch.set(key, {body, ids:[]}); batch.get(key).ids.push(id); }
    }
    if (!l.on && !was.on) continue;
    sent[id] = {on:l.on, br:l.br, k:l.k};
  }
  const calls = off.map(id => ['api/light', {entity:id, action:'off'}, [id]]).concat([...batch.values()].map(b => ['api/light_set', {entities:b.ids, ...b.body}, b.ids]));
  if (!calls.length) return;
  sending = true; holdFor(calls.flatMap(c => c[2]));
  await Promise.all(calls.map(c => tell(...c)));
  setTimeout(() => { sending = false; if (again){ again = false; flush(); } }, 180);
}

/* ---------- the list ---------- */
const $q = s => root.querySelector(s);
function rowHtml(n){
  return `<div class="row"><button type="button" class="dot" data-dot="${esc(n.id)}" style="--icon:url(art/room-${iconOf(n.name)}.webp)"><i></i></button>
    <button type="button" class="head" data-head="${esc(n.id)}" aria-expanded="false"><span class="name">${esc(n.name)}</span>${n.kids?`<span class="count">${n.kids.length} ${n.word}</span>`:''}<span class="read"></span></button></div>`;
}
/* each lamp of a room has a number (bulbs) or initial in its own sunflower ring: on its faded dot and in the drop-down */
const metaOf = id => tree.find(n => n.kids && n.kids.includes(id)).meta[id];
const keyOf = id => id==='all' ? '' : `<span class="key" style="background-image:url(art/ring-${metaOf(id).ring}.webp), radial-gradient(circle, #F6F1E3 0 36%, transparent 39%)">${esc(metaOf(id).mark)}</span>`;
const picker = g => `<div class="who"><button type="button" data-who aria-haspopup="true" aria-expanded="false"></button>
  <div class="menu" role="menu" hidden>${['all', ...g.kids.filter(k=>lamps[k].avail)].map(v => `<button type="button" role="menuitemradio" data-sel="${esc(v)}">${keyOf(v)}<span>${v==='all'?'All':esc(lamps[v].name)}</span><small></small></button>`).join('')}</div></div>`;
const scenesOf = id => { const l = kidsOf(id).map(i => (st(i).attrs||{}).effect_list || []); return l.length ? l.reduce((x,y) => x.filter(e => y.includes(e))).slice().sort() : []; };
function drawer(id){
  const g = group(id), hint = g ? 'Hold Match for brightness too' : '', scenes = scenesOf(id);
  return `<div class="drawer">${g?`<div class="tools">${picker(g)}<button type="button" class="match">Match warmth</button></div>`:''}
  <div class="control">
    <div class="slide v" data-axis="br" role="slider" tabindex="0" aria-orientation="vertical" aria-label="Brightness" aria-valuemin="1" aria-valuemax="100"><i></i></div>
    <svg class="pad" viewBox="0 0 340 340" data-pad="${esc(id)}" data-axis="both" role="application" tabindex="0" aria-label="Up and down is brightness, left to right is warm to cool"></svg>
    <div class="slide h" data-axis="k" role="slider" tabindex="0" aria-label="Warmth" aria-valuemin="${KMIN}" aria-valuemax="${KMAX}"><i></i></div>
  </div>
  <div class="axes"><span>Warm</span><span class="hint" data-idle="${hint}">${hint}</span><span>Cool</span></div>
  ${scenes.length?`<select class="scene" aria-label="Scene"><option value="">Choose a scene</option>${scenes.map(e=>`<option>${esc(e)}</option>`).join('')}</select>`:''}</div>`;
}
function render(){
  const list = $q('.list'), top = list.scrollTop;
  list.innerHTML = tree.map(n => `<div class="item" data-id="${esc(n.id)}">${rowHtml(n)}${open===n.id && kidsOf(n.id).length?drawer(n.id):''}</div>`).join('')
    + '<button type="button" class="alloff">All lights off</button>';
  list.scrollTop = top;
  list.querySelectorAll('[data-dot]').forEach(b => b.onclick = () => power(b.dataset.dot));
  list.querySelectorAll('[data-head]').forEach(b => b.onclick = () => toggle(b.dataset.head));
  list.querySelectorAll('[data-sel]').forEach(b => b.onclick = () => { sel = b.dataset.sel; showMenu(false); paint(); });
  list.querySelectorAll('[data-who]').forEach(b => b.onclick = () => showMenu(b.nextElementSibling.hidden));
  list.querySelectorAll('[data-pad]').forEach(wirePad);
  const fx = $q('.scene'); if (fx) fx.onchange = () => { if (fx.value) scene(fx.value); };
  $q('.alloff').onclick = allOff;
  paint();
}
function paint(){
  root.querySelectorAll('.item').forEach(el => {
    const id = el.dataset.id, v = value(id), row = el.firstElementChild, reach = kidsOf(id).length;
    el.classList.toggle('on', !!v); el.classList.toggle('open', open===id);
    el.style.setProperty('--tint', v ? tint(v.k) : 'transparent');
    row.querySelector('.read').textContent = reach ? readout(v) : 'not reachable';
    const d = row.querySelector('.dot'); d.disabled = !reach; d.setAttribute('aria-pressed', !!v); d.setAttribute('aria-label', `${row.querySelector('.name').textContent}: turn ${v?'off':'on'}`);
    row.querySelector('.head').setAttribute('aria-expanded', open===id);
  });
  root.querySelectorAll('[data-sel]').forEach(b => { const v = b.dataset.sel, now = value(v==='all'?open:v);
    b.setAttribute('aria-checked', v===sel); b.parentElement.classList.toggle('allsel', sel==='all'); b.querySelector('small').textContent = now ? readout(now) : 'off'; });
  const who = $q('[data-who]'); if (who) who.innerHTML = root.querySelector(`[data-sel="${sel}"]`).innerHTML.replace(/<small>.*<\/small>/,'');
  $q('.alloff').disabled = !Object.values(lamps).some(l => l.avail && l.on);
  const pad = $q('[data-pad]'); if (pad) paintPad(pad);
}
function showMenu(on){
  const m = root && $q('.menu'); if (!m) return;
  m.hidden = !on; m.previousElementSibling.setAttribute('aria-expanded', on);
}
addEventListener('pointerdown', e => { if (!e.target.closest('.who')) showMenu(false); }, true);
addEventListener('keydown', e => { if (e.key==='Escape') showMenu(false); });
/* the room's painting: on or off, and each lamp comes back as it was */
function power(id){
  const on = !lit(id).length, ids = kidsOf(id);
  ids.forEach(i => { lamps[i].on = on; sent[i] = {on, br:lamps[i].br, k:lamps[i].k}; });
  holdFor(ids); ids.forEach(i => tell('api/light', {entity:i, action:on?'on':'off'}, [i])); paint();
}
function allOff(){
  const ids = Object.keys(lamps);
  ids.forEach(i => { lamps[i].on = false; if (sent[i]) sent[i].on = false; });
  holdFor(ids); tell('api/lights_off', {}, ids); paint();
}
/* a scene goes to the lamps that are on, or to all of them if none is */
function scene(effect){
  const id = active(open), ids = lit(id).length ? lit(id) : kidsOf(id);
  ids.forEach(i => { lamps[i].on = true; if (sent[i]) sent[i].on = true; });
  tell('api/light_set', {entities:ids, effect}, ids); paint();
}
/* opening only looks: nothing switches on until the pad, a slider or the painting is touched */
function toggle(id){
  open = open===id ? null : id; sel = 'all'; render();
  const el = root.querySelector('.item.open'); if (el) el.scrollIntoView({block:'nearest'});
}

let snapped = {};                          // the lines the moving dot is resting on right now
/* ---------- the pad: x is warmth, y is brightness ---------- */
/* a lamp's marker on the pad */
const marker = (i, x, y, size, op, cls) => `<g class="${cls}" opacity="${op}"><circle cx="${x}" cy="${y}" r="${size*.27}" fill="#F6F1E3"/><image href="art/ring-${metaOf(i).ring}.webp" x="${x-size/2}" y="${y-size/2}" width="${size}" height="${size}"/><text x="${x}" y="${y+size*.15}" text-anchor="middle" font-size="${size*.43}" fill="#211711">${esc(metaOf(i).mark)}</text></g>`;
/* the stroke round the sun: short near dim and warm (bottom left), nearly closed near bright and cool (top right) */
function arc(x, y, br, k){
  const near = 1 - Math.hypot((KMAX-k)/(KMAX-KMIN), (100-br)/99)/Math.SQRT2;
  const sweep = 55 + clamp(near,0,1)*285, from = -45 - sweep/2, N = 60, out = [], back = [];
  for (let i=0;i<=N;i++){
    const t = i/N, a = (from + sweep*t)*Math.PI/180, w = .6 + 4.6*Math.pow(Math.sin(Math.PI*(.04+.92*t)), .8), r = 26 + .5*Math.sin(t*7);
    out.push(`${(x+(r+w/2)*Math.cos(a)).toFixed(2)},${(y+(r+w/2)*Math.sin(a)).toFixed(2)}`); back.unshift(`${(x+(r-w/2)*Math.cos(a)).toFixed(2)},${(y+(r-w/2)*Math.sin(a)).toFixed(2)}`);
  }
  return `<polygon class="arc" data-sweep="${Math.round(sweep)}" points="${out.concat(back).join(' ')}" fill="#F5E29C" stroke="#C97A1E" stroke-width="1" stroke-linejoin="round"/>`;
}
const M=20, W=300;                       // plot inset and size inside the 340 square
const px = k => M + (k-KMIN)/(KMAX-KMIN)*W, py = br => M + (100-br)/99*W;
function paintPad(svg){
  const pad = svg.dataset.pad, id = active(pad), asleep = !lit(id).length;
  /* a dark lamp shows where it was left; the first touch on the pad switches it on there */
  const v = value(id) || {br:Math.round(avg(kidsOf(id).map(i=>lamps[i].br))), k:Math.round(avg(kidsOf(id).map(i=>lamps[i].k)))};
  svg.classList.toggle('asleep', asleep);
  const x = px(v.k), y = py(v.br), c = tint(v.k);
  const faded = group(pad) ? lit(pad).filter(i => i!==id) : [];
  /* the weave is your pad art; on top: snap lines, the other lamps, and your ring with the lamp's colour inside */
  const guide = (x1,y1,x2,y2) => `<g class="guide" stroke-linecap="round"><line x1="${x1}" y1="${y1}" x2="${x2}" y2="${y2}" stroke="#332217" stroke-width="5"/><line x1="${x1}" y1="${y1}" x2="${x2}" y2="${y2}" stroke="#F5E29C" stroke-width="2.5"/></g>`;
  svg.innerHTML = `${snapped.k!==undefined?guide(px(snapped.k),M,px(snapped.k),M+W):''}${snapped.br!==undefined?guide(M,py(snapped.br),M+W,py(snapped.br)):''}
    ${faded.map(i => marker(i, px(lamps[i].k), py(lamps[i].br), 34, sel==='all'?1:.55, 'ghostdot')).join('')}
    <g class="puck"><circle cx="${x}" cy="${y}" r="30" fill="url(#halo)"/>${arc(x,y,v.br,v.k)}<image href="art/sun.webp" x="${x-25}" y="${y-25}" width="50" height="50"/></g>
    ${group(pad) && sel!=='all' ? marker(sel, x<60?x+38:x-28, y>285?y+2:y+28, 30, 1, 'picked') : ''}
    <defs><radialGradient id="halo"><stop offset=".45" stop-color="#FFF8E6" stop-opacity=".9"/><stop offset="1" stop-color="#FFF8E6" stop-opacity="0"/></radialGradient></defs>`;
  const box = svg.parentElement;
  const match = box.parentElement.querySelector('.match'); if (match) match.disabled = lit(pad).length<2;
  /* the two sliders sit where the puck is: same span as the pad's dots */
  const br = box.querySelector('.slide.v'), kv = box.querySelector('.slide.h');
  br.querySelector('i').style.bottom = (M + (v.br-1)/99*W)/340*100 + '%'; kv.querySelector('i').style.left = px(v.k)/340*100 + '%';
  for (const [el, n, t] of [[br, v.br, v.br+'%'], [kv, v.k, v.k+'K']]){ el.classList.toggle('asleep', asleep); el.setAttribute('aria-valuenow', n); el.setAttribute('aria-valuetext', asleep?'off':t); }
}
/* move the lamp, or the whole group keeping each lamp's offset (kept even when one hits an edge) */
function move(id, to){
  holdFor(kidsOf(id)); push();
  const g = group(id);
  if (!lit(id).length) kidsOf(id).forEach(i => lamps[i].on = true);
  if (!g) return void Object.assign(lamps[id], to);
  const c = centre(g), next = {br:to.br ?? c.br, k:to.k ?? c.k};
  if (g.c!==c){ g.off = {}; lit(id).forEach(i => g.off[i] = {br:lamps[i].br-c.br, k:lamps[i].k-c.k}); }
  lit(id).forEach(i => Object.assign(lamps[i], {br:clamp(next.br+g.off[i].br,1,100), k:clamp(next.k+g.off[i].k,KMIN,KMAX)}));
  g.c = next;
}
let lastTap = {t:0};
function wirePad(svg){
  const pad = svg.dataset.pad, box = svg.parentElement, drawn = box.parentElement, hint = drawn.querySelector('.hint');
  wireMatch(drawn, pad);
  let s = null;
  const apply = to => { if (Object.keys(to).length){ move(active(pad), to); paint(); } };
  box.querySelectorAll('[data-axis]').forEach(el => wireAxis(el, el.dataset.axis));
  function wireAxis(el, axis){
    const both = axis==='both';
    /* a tap lands where you touch; dragging on the pad, the puck rides 24px above the finger so it can be seen */
    const at = e => {
      const r = el.getBoundingClientRect(), far = Math.hypot(e.clientX-s.x, e.clientY-s.y);
      const lift = both && e.pointerType==='touch' ? clamp((far-6)*1.2, 0, 24) : 0;
      const ux = (e.clientX-r.left)*340/r.width, uy = (e.clientY-lift-r.top)*340/r.height;
      const bs = s.fine ? 1 : 5, ks = s.fine ? 20 : 100, to = {};
      if (axis!=='k') to.br = clamp(Math.round((100-(uy-M)/W*99)/bs)*bs, 1, 100);
      if (axis!=='br') to.k = clamp(Math.round((KMIN+(ux-M)/W*(KMAX-KMIN))/ks)*ks, KMIN, KMAX);
      snapped = {};
      if (group(pad) && sel!=='all') for (const i of lit(pad)){ if (i===sel) continue;
        for (const [a, near] of [['k', 'k' in to && Math.abs(px(lamps[i].k)-ux)<9], ['br', 'br' in to && Math.abs(py(lamps[i].br)-uy)<9]])
          if (near && snapped[a]===undefined){ to[a] = lamps[i][a]; snapped[a] = lamps[i][a]; } }
      return to;
    };
    const hold = () => { clearTimeout(s.timer); s.timer = setTimeout(() => { if (s){ s.fine = true; hint.textContent = 'fine steps'; } }, 400); };
    el.addEventListener('pointerdown', e => {
      if (s || e.button) return; e.preventDefault(); el.setPointerCapture(e.pointerId);
      dragging = true; s = {el, x:e.clientX, y:e.clientY, still:{x:e.clientX,y:e.clientY}, buf:[], fine:false};
      const id = active(pad), g = group(id);
      s.back = kidsOf(id).map(i => [i, {br:lamps[i].br, k:lamps[i].k, on:lamps[i].on}]); s.backG = g && {c:g.c, off:g.off}; s.id = id;
      const to = at(e); s.buf.push({t:e.timeStamp, to}); apply(to); hold();
    });
    el.addEventListener('pointermove', e => {
      if (!s || s.el!==el) return;
      if (Math.hypot(e.clientX-s.still.x, e.clientY-s.still.y) > 4){ s.still = {x:e.clientX,y:e.clientY}; if (!s.fine) hold(); }
      const to = at(e); s.buf.push({t:e.timeStamp, to}); if (s.buf.length>40) s.buf.shift(); apply(to);
    });
    const end = () => { snapped = {}; clearTimeout(s.timer); hint.textContent = hint.dataset.idle; s = null; dragging = false; push(); };
    el.addEventListener('pointerup', e => {
      if (!s || s.el!==el) return;
      /* the last 25 ms are the thumb leaving the glass: go back to where it was before that */
      const good = [...s.buf].reverse().find(p => e.timeStamp - p.t >= 25) || s.buf[0]; apply(good.to);
      const still = Math.hypot(e.clientX-s.x, e.clientY-s.y) < 8, id = s.id;
      if (both && still && group(id) && e.timeStamp-lastTap.t < 320 && Math.hypot(e.clientX-lastTap.x, e.clientY-lastTap.y) < 30){
        const g = group(id), c = centre(g); lit(id).forEach(i => Object.assign(lamps[i], {br:c.br, k:c.k})); g.c = null; holdFor(lit(id));
      }
      lastTap = still && both ? {t:e.timeStamp, x:e.clientX, y:e.clientY} : {t:0};
      end(); paint();
    });
    el.addEventListener('pointercancel', () => { if (!s || s.el!==el) return; s.back.forEach(([i,v]) => Object.assign(lamps[i], v)); if (s.backG) Object.assign(group(s.id), s.backG); end(); paint(); });
    el.addEventListener('keydown', e => {
      const d = {ArrowUp:['br',5], ArrowDown:['br',-5], ArrowRight:['k',100], ArrowLeft:['k',-100]}[e.key]; if (!d) return; e.preventDefault();
      let [a,n] = d; if (!both && a!==axis){ a = axis; n = Math.sign(n)*(axis==='br'?5:100); }
      const id = active(pad); apply({[a]: clamp((value(id)||lamps[kidsOf(id)[0]])[a]+n, a==='br'?1:KMIN, a==='br'?100:KMAX)});
    });
  }
}

/* one tap: every lit lamp takes the picked lamp's warmth and keeps its own brightness. Held: brightness too.
   With All picked, they meet at the group's own spot. */
function wireMatch(box, pad){
  const b = box.querySelector('.match'); if (!b) return;
  let timer = 0, held = false;
  const run = both => {
    const from = value(active(pad)) || value(pad); if (!from) return;
    const to = both ? {br:from.br, k:from.k} : {k:from.k};
    lit(pad).forEach(i => Object.assign(lamps[i], to)); group(pad).c = null; holdFor(lit(pad)); push(); paint();
  };
  b.addEventListener('pointerdown', () => { held = false; timer = setTimeout(() => { held = true; if (navigator.vibrate) navigator.vibrate(12); run(true); }, 500); });
  for (const t of ['pointerup','pointerleave','pointercancel']) b.addEventListener(t, () => clearTimeout(timer));
  b.addEventListener('contextmenu', e => e.preventDefault());
  b.addEventListener('click', () => { if (!held) run(false); held = false; });
}

/* ---------- the page's side ---------- */
function update(next){
  if (next) Object.assign(data, next);
  if (!root || !$q('.list')) return;   // another menu has the sheet now
  build(); read();
  const now = JSON.stringify([tree.map(n => [n.id, n.name, n.kids]), Object.keys(lamps).map(i => lamps[i].avail), open && scenesOf(open).length]);
  if (dragging) return;
  if (now!==shape){ shape = now; if (sel!=='all' && !(lamps[sel]||{}).avail) sel = 'all'; render(); } else paint();
}
function show(sheet, d){
  data = d; open = null; sel = 'all'; shape = ''; dragging = false; sent = {};
  for (const k in hold) delete hold[k];
  sheet.innerHTML = '<header><h1>Lights</h1><button type="button" class="close" aria-label="Close">✕</button></header><div class="list"></div>';
  root = sheet; $q('.close').onclick = () => data.close();
  update();
}
return {open:show, update};
})();
