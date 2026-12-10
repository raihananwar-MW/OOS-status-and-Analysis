/*
 * Minimal dashboard runtime for the OOS & PO Tracker.
 * Provides the small API the page scripts use:
 *   dash.calc(id, { inputs, fn })   derived tables, recomputed when data or filters change
 *   dash.draw(name, fn)             renders every element with data-draw="name"
 *   dash.data(id)                   { status: 'loading' | 'ok' | 'error', data }
 *   dash.params() / dash.setParams(obj)   filter state, kept in the URL hash
 *   dash.onData(fn)                 called after every recompute
 * Datasets are plain JSON files ({ rows: [...] }) under ./data/.
 */
(function () {
  const DATASETS = { skus: 'data/skus.json', history: 'data/history.json' };
  const DEFAULT_PARAMS = {
    market: 'UAE', univ: 't300', period: '60',
    segments: ['Retail', 'PL', 'Distribution'], rop: ['ROP', 'Non-ROP'],
    hide_np: true, hide_voos: false, brand: '', cat: ''
  };

  const calcs = {}, calcOrder = [], draws = {}, listeners = [];
  const state = {};          // id -> { status, data, error }
  let params = readParams();
  let scheduled = false;

  function readParams() {
    let p = {};
    try {
      const h = decodeURIComponent((location.hash || '').replace(/^#/, ''));
      if (h) p = JSON.parse(h);
    } catch (e) { p = {}; }
    if (!Object.keys(p).length) {
      try { p = JSON.parse(localStorage.getItem('oos-params') || '{}'); } catch (e) { p = {}; }
    }
    return Object.assign({}, DEFAULT_PARAMS, p);
  }

  function saveParams() {
    const changed = {};
    Object.keys(params).forEach((k) => {
      if (JSON.stringify(params[k]) !== JSON.stringify(DEFAULT_PARAMS[k])) changed[k] = params[k];
    });
    const h = Object.keys(changed).length ? '#' + encodeURIComponent(JSON.stringify(changed)) : ' ';
    try { history.replaceState(null, '', h === ' ' ? location.pathname + location.search : h); } catch (e) { /* ignore */ }
    try { localStorage.setItem('oos-params', JSON.stringify(changed)); } catch (e) { /* ignore */ }
  }

  function recompute() {
    calcOrder.forEach((id) => {
      const c = calcs[id];
      const ins = c.inputs.map((i) => state[i] || { status: 'loading' });
      const bad = ins.find((s) => s.status === 'error');
      if (bad) { state[id] = { status: 'error', error: bad.error }; return; }
      if (ins.some((s) => s.status !== 'ok')) { state[id] = { status: 'loading' }; return; }
      try {
        state[id] = { status: 'ok', data: c.fn.apply(null, ins.map((s) => s.data)) };
      } catch (e) {
        console.error('calc ' + id + ' failed', e);
        state[id] = { status: 'error', error: e };
      }
    });
  }

  function drawOne(name) {
    const fn = draws[name];
    if (!fn) return;
    document.querySelectorAll('[data-draw="' + name + '"]').forEach((el) => {
      try { fn(el); } catch (e) { console.error('draw ' + name + ' failed', e); }
    });
  }

  function refresh() {
    scheduled = false;
    recompute();
    Object.keys(draws).forEach(drawOne);
    listeners.forEach((fn) => { try { fn(); } catch (e) { console.error(e); } });
  }

  function schedule() {
    if (scheduled) return;
    scheduled = true;
    requestAnimationFrame(refresh);
  }

  window.dash = {
    calc(id, def) {
      if (!calcs[id]) calcOrder.push(id);
      calcs[id] = def;
      schedule();
    },
    draw(name, fn) {
      if (fn) { draws[name] = fn; schedule(); } else { drawOne(name); }
    },
    data(id) { return state[id] || { status: 'loading' }; },
    params() { return params; },
    setParams(obj) {
      params = Object.assign({}, params, obj);
      saveParams();
      schedule();
    },
    onData(fn) { listeners.push(fn); schedule(); }
  };

  window.addEventListener('hashchange', () => { params = readParams(); schedule(); });
  window.addEventListener('resize', () => { clearTimeout(window.__dashResize); window.__dashResize = setTimeout(schedule, 150); });

  Object.keys(DATASETS).forEach((id) => {
    state[id] = { status: 'loading' };
    fetch(DATASETS[id], { cache: 'no-cache' })
      .then((r) => { if (!r.ok) throw new Error(DATASETS[id] + ': HTTP ' + r.status); return r.json(); })
      .then((j) => { state[id] = { status: 'ok', data: Array.isArray(j) ? j : (j.rows || []) }; schedule(); })
      .catch((e) => { console.error(e); state[id] = { status: 'error', error: e }; schedule(); });
  });
})();
