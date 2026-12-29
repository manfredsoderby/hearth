// Gives the imported page the storage calls it was written for, backed by this app.
(() => {
  const at = p => new URL(p, new URL('.', document.baseURI));
  const listeners = new Set();
  let rev = 0, data = null, timer = null;
  const fail = code => Object.assign(new Error(code), { code });
  const clone = v => v === undefined ? undefined : JSON.parse(JSON.stringify(v));
  const snap = (id, v) => ({ id, exists: v !== undefined, data: () => clone(v) });
  const list = col => Object.entries((data[col] || {})).map(([id, v]) => snap(id, v));
  const split = path => { const i = path.lastIndexOf('/'); return [path.slice(0, i), path.slice(i + 1)]; };

  function tell() {
    for (const l of listeners) {
      const now = JSON.stringify(l.read());
      if (now !== l.last) { l.last = now; try { l.cb(l.make()); } catch (e) { console.error(e); } }
    }
  }
  function take(r) { if (r.db && r.rev >= rev) { rev = r.rev; data = r.db; tell(); } }
  async function call(path, opts) {
    let r;
    try { r = await fetch(at(path), opts); } catch (e) { throw fail('unavailable'); }
    if (!r.ok) throw fail(r.status === 413 ? 'quota_exceeded' : r.status === 404 ? 'not_found' : 'unavailable');
    return r.json();
  }
  async function poll() {
    clearTimeout(timer);
    try { take(await call('api/db?rev=' + (data ? rev : 0))); }
    catch (e) { /* offline or restarting: try again */ }
    timer = setTimeout(poll, document.hidden ? 30000 : 3000);
  }
  document.addEventListener('visibilitychange', () => { if (!document.hidden) poll(); });

  function listen(read, make, cb) {
    const l = { read, make, cb, last: null };
    listeners.add(l);
    if (data) tell();
    return () => listeners.delete(l);
  }
  async function write(op, collection, id, value) {
    const r = await call('api/write', { method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ op, collection, id, data: value }) });
    take(r);
    return r.id;
  }
  async function ready() { if (!data) take(await call('api/db?rev=0')); }
  function doc(path) {
    const [col, id] = split(path);
    return {
      id,
      get: async () => { await ready(); return snap(id, (data[col] || {})[id]); },
      set: v => write('set', col, id, v),
      update: v => write('update', col, id, v),
      delete: () => write('delete', col, id),
      onSnapshot: cb => listen(() => (data[col] || {})[id] ?? null, () => snap(id, (data[col] || {})[id]), cb),
    };
  }
  const db = {
    doc,
    collection: col => ({
      doc: id => doc(col + '/' + id),
      add: async v => doc(col + '/' + await write('add', col, null, v)),
      get: async () => { await ready(); return { docs: list(col) }; },
      onSnapshot: cb => listen(() => data[col] || {}, () => ({ docs: list(col) }), cb),
    }),
  };
  const assets = {
    upload: async (blob, o) => call('api/assets', { method: 'POST',
      headers: { 'Content-Type': (o && o.type) || blob.type || 'image/jpeg' }, body: blob }),
  };
  window.claude = { use: async name => name === 'db' ? db : name === 'assets' ? assets : null };
  poll();
})();
