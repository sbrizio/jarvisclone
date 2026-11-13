// Schermate interattive dell'HUD: chat, casa, macchine, memoria. Usa KEY, $, el, addLog, decide della pagina.
// Niente innerHTML: il testo (anche quello dei server e del modello) entra solo come textContent.
(function () {
  const H = () => ({'X-Jarvis-Key': KEY, 'Content-Type': 'application/json'});
  const get = async path => { const r = await fetch(path, {headers: H()}); return r.ok ? r.json() : null; };
  const post = async (path, body) => {
    const r = await fetch(path, {method: 'POST', headers: H(), body: JSON.stringify(body)});
    return r.json().catch(() => ({status: 'error', detail: 'HTTP ' + r.status}));
  };

  /* ---------- schede ---------- */
  const loaders = {};
  function show(v) {
    document.body.dataset.view = v;
    for (const b of document.querySelectorAll('#tabs button')) b.setAttribute('aria-selected', String(b.dataset.v === v));
    try { localStorage.setItem('jview', v); } catch (e) {}
    if (loaders[v]) loaders[v]();
  }
  for (const b of document.querySelectorAll('#tabs button')) b.onclick = () => show(b.dataset.v);

  /* ---------- chat ---------- */
  // formattazione minima e sicura: blocchi ``` come <pre>, il resto testo semplice
  function rich(text) {
    const frag = document.createDocumentFragment();
    String(text).split('```').forEach((part, i) => {
      if (i % 2) frag.append(el('pre', '', part.replace(/^\w*\n/, '')));
      else if (part) frag.append(document.createTextNode(part));
    });
    return frag;
  }
  function bubble(cls, text, via) {
    const box = $('chatlog'), b = el('div', 'msg ' + cls);
    b.append(rich(text));
    if (via) b.append(el('span', 'via', via));
    box.append(b);
    while (box.children.length > 120) box.firstChild.remove();
    box.scrollTop = box.scrollHeight;
  }
  let historyLoaded = false;
  loaders.chat = async () => {
    if (historyLoaded) return;
    const rows = await get('/api/chat/history');
    if (!rows) return;
    historyLoaded = true;
    for (const r of rows) bubble(r.who === 'stefano' ? 'me' : '', r.text, r.channel === 'voce' ? 'a voce' : '');
    if (!rows.length) bubble('sys', 'Scrivi qui: stesso Jarvis della voce. Le conferme si danno solo a voce.');
  };
  window.onJarvisEvent = e => {
    if (!historyLoaded) return;
    if (e.type === 'heard') bubble('me', e.text, e.by === 'chat' ? '' : 'a voce');
    else if (e.type === 'say') bubble('', e.text, e.by === 'chat' ? '' : 'a voce');
    else if (['tool', 'result', 'confirm', 'denied', 'error'].includes(e.type) && e.text) bubble('sys', e.text);
    if (e.type === 'result' && document.body.dataset.view === 'casa') loaders.casa();
  };
  $('chatform').onsubmit = async ev => {
    ev.preventDefault();
    const text = $('chatin').value.trim();
    if (!text) return;
    $('chatin').value = '';
    $('chatin').disabled = true;
    try {
      const r = await post('/api/chat', {text});
      if (r.status !== 'ok') bubble('sys', r.detail || 'Errore');
    } finally { $('chatin').disabled = false; $('chatin').focus(); }
  };

  /* ---------- casa ---------- */
  const ACTIONS = {light: ['turn_on', 'turn_off'], switch: ['turn_on', 'turn_off'], media_player: ['media_play', 'media_pause']};
  function device(id, st) {
    const row = el('div', 'dev'), s = st || {}, dom = id.split('.')[0];
    const on = ['on', 'playing'].includes(s.state);
    const name = el('div', '', s.nome || id);
    name.append(el('div', 'st' + (on ? ' on' : ''), (s.state || '—') + (s.nome ? ' · ' + id : '')));
    row.append(name);
    const acts = ACTIONS[dom];
    if (acts) {
      const b = el('button', '', on ? 'Spegni' : 'Accendi');
      if (dom === 'media_player') b.textContent = on ? 'Pausa' : 'Play';
      b.onclick = async () => { const r = await post('/api/request', {entity: id, action: on ? acts[1] : acts[0]}); if (r.status !== 'ok') addLog(r.status === 'needs_confirmation' ? 'confirm' : 'error', `${id}: ${r.status === 'needs_confirmation' ? 'serve la conferma a voce' : r.status}`); loaders.casa(); };
      row.append(b);
    }
    return row;
  }
  loaders.casa = async () => {
    const d = await get('/api/house');
    if (!d) return;
    const sc = $('scene');
    sc.replaceChildren();
    for (const n of d.scene) {
      const b = el('button', '', n + (d.attiva === n ? ' ●' : ''));
      b.onclick = async () => { const r = await post('/api/scene', {nome: n}); addLog('result', `Scena ${n}: ${r.state || r.detail || r.status}`); loaders.casa(); };
      sc.append(b);
    }
    const box = $('stanze');
    box.replaceChildren();
    for (const [room, groups] of Object.entries(d.stanze)) {
      const card = el('section', 'panel');
      card.append(el('h2', '', room));
      for (const ids of Object.values(groups)) for (const id of ids || []) card.append(device(id, d.stati[id]));
      box.append(card);
    }
  };

  /* ---------- memoria ---------- */
  loaders.memoria = async () => {
    const d = await get('/api/memory');
    if (!d) return;
    $('profilo').textContent = d.profilo;
    const box = $('note');
    box.replaceChildren();
    if (!d.note.length) box.append(el('div', 'empty', 'Nessuna nota'));
    for (const n of d.note) {
      const row = el('div', 'note');
      row.append(el('div', '', `${n.categoria} / ${n.titolo}: ${n.testo}`));
      const b = el('button', 'no', 'Cancella');
      b.onclick = async () => { if (!confirm(`Cancellare la nota "${n.titolo}"?`)) return; await post('/api/memory/forget', {categoria: n.categoria, titolo: n.titolo}); loaders.memoria(); };
      row.append(b, el('small', '', 'aggiornata ' + n.aggiornata));
      box.append(row);
    }
  };

  window.JarvisViews = {loaders, show, get, post};
  let start = 'hud';
  try { start = localStorage.getItem('jview') || 'hud'; } catch (e) {}
  if (new URLSearchParams(location.search).get('display') === '1') start = 'hud';
  show(start);
})();
