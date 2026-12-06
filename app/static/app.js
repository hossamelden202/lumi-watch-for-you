/* Lumi · single page app (vanilla JS, no build step) */
'use strict';

/* ============================================================ helpers */
const $ = (s, e = document) => e.querySelector(s);
const $$ = (s, e = document) => [...e.querySelectorAll(s)];
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const sleep = ms => new Promise(r => setTimeout(r, ms));
const store = {
  get(k, d) { try { return localStorage.getItem('lumi.' + k) ?? d; } catch { return d; } },
  set(k, v) { try { localStorage.setItem('lumi.' + k, v); } catch { /* private mode */ } },
};

const S = {
  status: null, settings: null, defaults: null, videos: null, video: null, tab: 'summary',
  inputTab: 'link', lang: 'auto', file: null, url: '', job: null, jobTimer: null, tipTimer: null,
  draftMode: null, draftUrl: '', draftKey: '', testResult: null, busy: false, prefill: '', chatAbort: null,
};

async function api(path, opts = {}) {
  const r = await fetch(path, opts);
  if (!r.ok) {
    let m = '';
    try { const j = await r.json(); m = typeof j.detail === 'string' ? j.detail : ''; } catch { /* not json */ }
    const err = new Error(m || `Something went wrong (HTTP ${r.status})`); err.status = r.status; throw err;
  }
  return r.json();
}
const jpost = (p, body, method = 'POST') => api(p, { method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });

async function sse(url, body, onEv, signal) {
  const r = await fetch(url, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body), signal });
  if (!r.ok) {
    let m = ''; try { m = (await r.json()).detail; } catch { /* */ }
    throw new Error(m || `HTTP ${r.status}`);
  }
  const reader = r.body.getReader(), dec = new TextDecoder(); let buf = '';
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    buf += dec.decode(value, { stream: true });
    let i;
    while ((i = buf.indexOf('\n\n')) >= 0) {
      const chunk = buf.slice(0, i); buf = buf.slice(i + 2);
      const line = chunk.split('\n').find(l => l.startsWith('data:'));
      if (!line) continue;
      let ev; try { ev = JSON.parse(line.slice(5)); } catch { continue; }
      onEv(ev);
    }
  }
}

function upload(url, fd, onProgress) {
  return new Promise((res, rej) => {
    const x = new XMLHttpRequest();
    x.open('POST', url);
    x.upload.onprogress = e => e.lengthComputable && onProgress(e.loaded / e.total);
    x.onload = () => {
      let j = {}; try { j = JSON.parse(x.responseText); } catch { /* */ }
      x.status < 400 ? res(j) : rej(new Error(typeof j.detail === 'string' ? j.detail : `Upload failed (HTTP ${x.status})`));
    };
    x.onerror = () => rej(new Error("I couldn't reach Lumi's server. Is it still running?"));
    x.send(fd);
  });
}

const fmt = s => {
  s = Math.max(0, Math.floor(+s || 0));
  const h = Math.floor(s / 3600), m = Math.floor(s % 3600 / 60), x = s % 60, p = n => String(n).padStart(2, '0');
  return h ? `${h}:${p(m)}:${p(x)}` : `${p(m)}:${p(x)}`;
};
const niceDur = s => { s = Math.round(+s || 0); const h = Math.floor(s / 3600), m = Math.round(s % 3600 / 60); return h ? `${h}h ${m}m` : m ? `${m} min` : `${s}s`; };
const LANGS = { ar: 'Arabic', en: 'English', fr: 'French', es: 'Spanish', de: 'German', tr: 'Turkish', it: 'Italian', pt: 'Portuguese', ru: 'Russian', zh: 'Chinese', ja: 'Japanese', hi: 'Hindi' };
const langName = c => LANGS[(c || '').split('-')[0]] || (c || '?').toUpperCase();
const ago = t => { const d = (Date.now() / 1000 - t); if (d < 90) return 'just now'; if (d < 3600) return `${Math.round(d / 60)} min ago`; if (d < 86400) return `${Math.round(d / 3600)} h ago`; return new Date(t * 1000).toLocaleDateString(undefined, { month: 'short', day: 'numeric' }); };
const ytAt = (rec, sec) => {
  if (rec.source_kind !== 'youtube' || !rec.url) return '';
  try { const u = new URL(rec.url); u.searchParams.set('t', Math.floor(sec) + 's'); return u.toString(); } catch { return ''; }
};
const plural = (n, w) => `${n} ${w}${n === 1 ? '' : 's'}`;
const isAr = s => /[؀-ۿ]/.test(s || '');

function md(text, cites = false) {
  const inline = s => s
    .replace(/`([^`]+)`/g, '<code>$1</code>')
    .replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>')
    .replace(/(^|[^*\w])\*([^*\s][^*]*?)\*(?!\w)/g, '$1<em>$2</em>')
    .replace(/\[S(\d+)\]/g, (m, n) => cites ? `<button class="cite" type="button" data-cite="S${n}" aria-label="Source ${n}">${n}</button>` : '');
  let out = '', list = '', para = [];
  const flushP = () => { if (para.length) { out += `<p dir="auto">${para.join('<br>')}</p>`; para = []; } };
  const closeL = () => { if (list) { out += `</${list}>`; list = ''; } };
  for (const raw of esc(text || '').split('\n')) {
    const line = raw.trimEnd();
    let m;
    if (!line.trim()) { flushP(); closeL(); }
    else if ((m = line.match(/^\s*#{1,4}\s+(.*)$/))) { flushP(); closeL(); out += `<h3 dir="auto">${inline(m[1])}</h3>`; }
    else if ((m = line.match(/^\s*[-*•]\s+(.*)$/))) { flushP(); if (list !== 'ul') { closeL(); out += '<ul>'; list = 'ul'; } out += `<li dir="auto">${inline(m[1])}</li>`; }
    else if ((m = line.match(/^\s*\d+[.)]\s+(.*)$/))) { flushP(); if (list !== 'ol') { closeL(); out += '<ol>'; list = 'ol'; } out += `<li dir="auto">${inline(m[1])}</li>`; }
    else { closeL(); para.push(inline(line)); }
  }
  flushP(); closeL();
  return out;
}

function toast(msg, bad = false) {
  const t = document.createElement('div');
  t.className = 'toast' + (bad ? ' bad' : ''); t.textContent = msg;
  $('#toasts').appendChild(t);
  setTimeout(() => { t.style.transition = 'opacity .4s'; t.style.opacity = 0; setTimeout(() => t.remove(), 420); }, bad ? 6000 : 3200);
}

function confetti() {
  const box = $('#confetti'), e = ['✨', '🌸', '⭐', '💖', '🍀', '🎈', '🌈', '☁️'];
  for (let i = 0; i < 38; i++) {
    const n = document.createElement('i');
    n.textContent = e[i % e.length];
    n.style.cssText = `left:${Math.random() * 100}vw;--x:${(Math.random() - .5) * 240}px;--r:${(Math.random() - .5) * 900}deg;--t:${2 + Math.random() * 1.8}s;--s:${16 + Math.random() * 22}px;animation-delay:${Math.random() * .5}s`;
    box.appendChild(n);
    setTimeout(() => n.remove(), 4800);
  }
}

/* ============================================================ mascot */
const star = (cx, cy, ro, ri) => Array.from({ length: 10 }, (_, i) => {
  const a = -Math.PI / 2 + i * Math.PI / 5, r = i % 2 ? ri : ro;
  return `${(cx + r * Math.cos(a)).toFixed(1)},${(cy + r * Math.sin(a)).toFixed(1)}`;
}).join(' ');
const STAR = star(112, 10, 14, 6);
function lumi(mood = 'happy', label = 'Lumi') {
  const OUT = 'stroke="rgba(120,70,40,.14)" stroke-width="3"';
  const arm = (x, rot) => `<ellipse cx="${x}" cy="136" rx="11" ry="17" fill="#fff" ${OUT} transform="rotate(${rot} ${x} 136)"/>`;
  const eyes = (dx = 0, dy = 0, ry = 10) => `<g class="eyes"><ellipse cx="74" cy="112" rx="8.5" ry="${ry}" fill="#3b2f4a"/><ellipse cx="126" cy="112" rx="8.5" ry="${ry}" fill="#3b2f4a"/>
    <circle cx="${77 + dx}" cy="${107 + dy}" r="3.2" fill="#fff"/><circle cx="${129 + dx}" cy="${107 + dy}" r="3.2" fill="#fff"/></g>`;
  const cheeks = '<ellipse cx="55" cy="132" rx="11" ry="7" fill="#ff8fb1" opacity=".55"/><ellipse cx="145" cy="132" rx="11" ry="7" fill="#ff8fb1" opacity=".55"/>';
  const mouth = d => `<path d="${d}" stroke="#3b2f4a" stroke-width="4.2" fill="none" stroke-linecap="round" stroke-linejoin="round"/>`;
  return `<svg class="lumi" data-mood="${mood}" viewBox="0 0 200 200" role="img" aria-label="${label}">
  <ellipse cx="100" cy="192" rx="54" ry="7" fill="#3b2f4a" opacity=".1"/>
  <g class="float">
    <path d="M100 44 Q95 24 111 14" stroke="#3b2f4a" stroke-width="4" fill="none" stroke-linecap="round"/>
    <polygon class="star" points="${STAR}" fill="#ffd878" stroke="#f5b83d" stroke-width="2.4" stroke-linejoin="round"/>
    <ellipse cx="76" cy="184" rx="16" ry="8" fill="var(--p)"/><ellipse cx="124" cy="184" rx="16" ry="8" fill="var(--p)"/>
    <g class="m-happy"><g class="wave">${arm(25, 28)}</g>${arm(175, -22)}</g>
    <g class="m-think m-sad m-sleepy m-wow">${arm(25, 22)}${arm(175, -22)}</g>
    <circle cx="50" cy="66" r="25" fill="#fff" ${OUT}/><circle cx="150" cy="66" r="25" fill="#fff" ${OUT}/>
    <path d="M100 40C152 40 180 76 180 116 180 158 146 182 100 182 54 182 20 158 20 116 20 76 48 40 100 40Z" fill="#fff" ${OUT}/>
    <path d="M52 62C58 50 70 46 82 47" stroke="#fff" stroke-width="7" stroke-linecap="round" fill="none" opacity=".9" transform="translate(0 0)"/>
    ${cheeks}
    <g class="m-happy">${eyes()}${mouth('M88 128Q100 142 112 128')}</g>
    <g class="m-think">${eyes(3, -3)}${mouth('M94 132Q100 137 106 132')}
      <g class="orbit"><polygon points="${star(100, 22, 7, 3)}" fill="#ffd878"/><circle cx="188" cy="108" r="5" fill="#ff8fb1"/><circle cx="12" cy="108" r="5" fill="#b7a0ff"/></g></g>
    <g class="m-wow">${eyes(0, 0, 12)}<ellipse cx="100" cy="136" rx="9" ry="11" fill="#3b2f4a"/><ellipse cx="100" cy="140" rx="5" ry="5" fill="#ff8fb1"/></g>
    <g class="m-sad"><g class="eyes"><ellipse cx="74" cy="114" rx="8.5" ry="10" fill="#3b2f4a"/><ellipse cx="126" cy="114" rx="8.5" ry="10" fill="#3b2f4a"/><circle cx="77" cy="109" r="3.4" fill="#fff"/><circle cx="129" cy="109" r="3.4" fill="#fff"/></g>
      ${mouth('M90 140Q100 129 110 140')}<path d="M66 98Q74 92 84 96M134 96Q126 92 116 98" stroke="#3b2f4a" stroke-width="3.4" fill="none" stroke-linecap="round"/>
      <path d="M62 126q-6 10 0 14 6-4 0-14z" fill="#8cccff"/></g>
    <g class="m-sleepy"><path d="M64 114Q74 122 84 114M116 114Q126 122 136 114" stroke="#3b2f4a" stroke-width="4.2" fill="none" stroke-linecap="round"/>${mouth('M92 132Q100 138 108 132')}
      <text x="150" y="60" font-family="Fredoka,sans-serif" font-size="26" font-weight="600" fill="#b7a0ff">z</text><text x="166" y="40" font-family="Fredoka,sans-serif" font-size="19" font-weight="600" fill="#b7a0ff">z</text></g>
  </g></svg>`;
}

function setupSky() {
  const shapes = [
    c => `<svg viewBox="0 0 24 24"><polygon points="${star(12, 12, 11, 4.6)}" fill="${c}"/></svg>`,
    c => `<svg viewBox="0 0 24 24"><path d="M12 21s-8-5.3-8-11a4.6 4.6 0 0 1 8-3 4.6 4.6 0 0 1 8 3c0 5.700-8 11-8 11z" fill="${c}"/></svg>`,
    c => `<svg viewBox="0 0 40 24"><path d="M10 22a7 7 0 0 1-1-13.900A9 9 0 0 1 26 7a7.500 7.500 0 0 1 3 15z" fill="${c}"/></svg>`,
    c => `<svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="8" fill="none" stroke="${c}" stroke-width="3.500"/></svg>`,
  ];
  const cols = ['var(--k1)', 'var(--k2)', 'var(--k3)', 'var(--k4)', 'var(--k5)', 'var(--k6)'];
  const sky = $('#sky');
  for (let i = 0; i < 14; i++) {
    const el = document.createElement('i'), s = 16 + Math.random() * 30;
    el.style.cssText = `left:${Math.random() * 96}%;top:${Math.random() * 94}%;width:${s}px;height:${s}px;--d:${14 + Math.random() * 14}s;--dl:${-Math.random() * 14}s;opacity:${.22 + Math.random() * .25}`;
    el.innerHTML = shapes[i % shapes.length](cols[i % cols.length]);
    sky.appendChild(el);
  }
}

/* ============================================================ theme */
function applyTheme() {
  const r = document.documentElement;
  r.dataset.theme = store.get('theme', 'auto');
  r.dataset.accent = store.get('accent', 'peach');
}
function cycleTheme() {
  const dark = r => r.dataset.theme === 'night' || (r.dataset.theme === 'auto' && matchMedia('(prefers-color-scheme: dark)').matches);
  store.set('theme', dark(document.documentElement) ? 'day' : 'night');
  applyTheme(); if ($('#drawer').classList.contains('open')) renderDrawer();
}

/* ============================================================ status */
async function refreshStatus() {
  try { S.status = await api('/api/status'); } catch { S.status = { state: 'offline', message: "Can't reach Lumi's server", mode: 'local' }; }
  paintStatus();
  clearTimeout(refreshStatus.t);
  refreshStatus.t = setTimeout(refreshStatus, S.status.state === 'ready' ? 12000 : 1800);
}
function paintStatus() {
  const st = S.status; if (!st) return;
  const pill = $('#statusPill'); pill.dataset.state = st.state;
  const remote = st.mode === 'remote';
  let txt = ({
    ready: remote ? 'Remote GPU ready' : 'Lumi is ready', warming: 'Stretching…', starting: 'Waking up…',
    downloading: `Downloading ${st.download ? Math.round(st.download.pct) + '%' : '…'}`, offline: remote ? "GPU unreachable" : 'Offline', error: 'Needs a look', needs_link: 'Add your GPU link',
  })[st.state] || st.state;
  pill.querySelector('.txt').textContent = txt;
  pill.title = st.message || '';
  const b = $('#banner');
  if (['downloading', 'starting', 'warming'].includes(st.state) && !remote) {
    const p = st.download ? st.download.pct : 0;
    b.hidden = false;
    b.innerHTML = `<div class="banner-in">${lumi('sleepy')}<div style="flex:1;min-width:0"><b>Lumi is still waking up</b> — ${esc(st.state === 'downloading' ? `${st.download.label || 'her brain'} · ${p.toFixed(0)}%` : st.message)}
      <div style="color:var(--muted);font-size:.9rem">First time only (about 3 GB). You can already add a video, she'll start as soon as she's ready.</div>
      ${st.state === 'downloading' ? `<div class="bar"><span style="width:${Math.max(3, p)}%"></span></div>` : ''}</div></div>`;
  } else if (st.state === 'needs_link') {
    b.hidden = false;
    b.innerHTML = `<div class="banner-in">${lumi('wow')}<div style="flex:1;min-width:0"><b>One tiny step: connect a remote GPU ☁️</b>
      <div style="color:var(--muted);font-size:.92rem">Run the free notebook on Kaggle or Colab, then paste the link it prints. It takes a few minutes the first time.</div></div>
      <button class="btn small" data-act="open-settings">Connect</button></div>`;
    if (!sessionStorage.getItem('lumi.autoOpened')) {          // show the how-to once per visit
      try { sessionStorage.setItem('lumi.autoOpened', '1'); } catch { /* ignore */ }
      setTimeout(openSettings, 600);
    }
  } else if (['offline', 'error'].includes(st.state)) {
    b.hidden = false;
    b.innerHTML = `<div class="banner-in" style="background:color-mix(in srgb,var(--bad) 14%,var(--surface))">${lumi('sad')}<div style="flex:1"><b>${remote ? "I can't reach your remote GPU" : 'Lumi has a problem'}</b><div style="color:var(--muted);font-size:.92rem">${esc(st.message || '')}</div></div>
      <button class="btn small ghost" data-act="open-settings">Open settings</button></div>`;
  } else b.hidden = true;
}

/* ============================================================ router */
function go(h) { if (location.hash === h) route(); else location.hash = h; }
async function route() {
  clearInterval(S.jobTimer); clearInterval(S.tipTimer);
  if (S.chatAbort) { S.chatAbort.abort(); S.chatAbort = null; }
  const h = location.hash || '#/'; let m;
  window.scrollTo({ top: 0 });
  if ((m = h.match(/^#\/job\/(\w+)/))) return viewJob(m[1]);
  if ((m = h.match(/^#\/v\/(\w+)(?:\/(summary|chapters|transcript|ask))?/))) return viewVideo(m[1], m[2]);
  return viewHome();
}

/* ============================================================ HOME */
function greeting() {
  const h = new Date().getHours();
  const hi = h < 5 ? 'Still up?' : h < 12 ? 'Good morning!' : h < 18 ? 'Hi there!' : 'Good evening!';
  const subs = ["Drop in a video and I'll watch it for you, then tell you all about it.", "Got a long video? Let me watch it, you grab a snack. 🍪", "Paste a link, drop a file, or hand me some subtitles. I'm all ears."];
  return { h: `${hi} I'm <em>Lumi</em> 🌸`, p: subs[new Date().getDate() % subs.length] };
}
const validYT = u => /^(https?:\/\/)?([\w-]+\.)?(youtube\.com|youtu\.be|youtube-nocookie\.com)\//i.test((u || '').trim());
const canStart = () => S.inputTab === 'link' ? validYT(S.url) : !!S.file;

function inputBody() {
  if (S.inputTab === 'link') return `<label class="field"><span class="emoji">🔗</span><input id="urlIn" type="url" inputmode="url" autocomplete="off" spellcheck="false" placeholder="Paste a YouTube link…" value="${esc(S.url)}" aria-label="YouTube link"><button class="btn small ghost" type="button" data-act="paste">📋 Paste</button></label>`;
  if (S.file) return `<div class="picked"><span style="font-size:1.6rem">${S.inputTab === 'subs' ? '📝' : '🎞️'}</span><span class="name">${esc(S.file.name)}</span><span class="chip plain">${(S.file.size / 1048576).toFixed(S.file.size > 1e7 ? 0 : 1)} MB</span><button type="button" data-act="clear-file" aria-label="Remove file">✕</button></div>`;
  const subs = S.inputTab === 'subs';
  return `<div class="dropzone" id="dz" role="button" tabindex="0" data-act="pick"><span class="big">${subs ? '📝' : '🎞️'}</span><b>${subs ? 'Drop subtitles or a text file here' : 'Drop a video or audio file here'}</b><small>${subs ? '.srt · .vtt · .txt — fastest, no listening needed' : 'mp4 · mkv · mov · webm · mp3 · wav · m4a · flac …'} · or click to browse</small></div>`;
}
function paintInput() {
  $('#inputBody').innerHTML = inputBody();
  $$('[data-tab]').forEach(b => { const on = b.dataset.tab === S.inputTab; b.classList.toggle('on', on); b.setAttribute('aria-selected', on); });
  paintStart();
  const u = $('#urlIn'); if (u) u.focus({ preventScroll: true });
}
function paintStart() {
  const b = $('#startBtn'); if (!b) return;
  b.disabled = S.busy || !canStart();
  $('#startHint').textContent = S.busy ? '' : (canStart() ? '' : S.inputTab === 'link' ? 'Paste a YouTube link to begin' : 'Choose a file to begin');
}
function setFile(f) {
  if (!f) return;
  const ext = (f.name.split('.').pop() || '').toLowerCase();
  S.inputTab = ['srt', 'vtt', 'txt'].includes(ext) ? 'subs' : 'media';
  S.file = f; paintInput();
}

async function viewHome() {
  const g = greeting();
  $('#view').innerHTML = `
  <section class="hero">${lumi('happy')}<div class="bubble"><h1>${g.h}</h1><p>${g.p}</p></div></section>
  <section class="card drop-card">
    <div class="seg" role="tablist" aria-label="What do you want Lumi to watch?">
      <button role="tab" data-tab="link">🔗 YouTube link</button>
      <button role="tab" data-tab="media">🎞️ Video or audio</button>
      <button role="tab" data-tab="subs">📝 Subtitles</button>
    </div>
    <div id="inputBody"></div>
    <div class="lang-row"><span>Language</span><span class="pill-opts" role="group" aria-label="Video language">
      ${[['auto', 'Auto ✨'], ['en', 'English'], ['ar', 'العربية']].map(([v, l]) => `<button type="button" data-lang="${v}" class="${S.lang === v ? 'on' : ''}">${l}</button>`).join('')}</span></div>
    <div class="cta-row"><button class="btn big" id="startBtn" data-act="start">✨ Let Lumi watch it</button><span class="hint" id="startHint"></span></div>
  </section>
  <div class="shelf-head"><h2>🧸 Your shelf</h2><span class="chip plain" id="shelfCount" hidden></span></div>
  <div id="shelf"><div class="shelf"><div class="skeleton"></div><div class="skeleton"></div><div class="skeleton"></div></div></div>`;
  paintInput();
  try { S.videos = (await api('/api/videos')).videos; } catch { S.videos = []; }
  if (!$('#shelf')) return;
  paintShelf();
}
function paintShelf() {
  const v = S.videos || [];
  const cnt = $('#shelfCount'); cnt.hidden = !v.length; cnt.textContent = v.length;
  $('#shelf').innerHTML = v.length ? `<div class="shelf">${v.map(x => `
    <a class="book" href="#/v/${x.id}" style="--bk:var(--c${(x.color || 0) % 6 + 1})">
      <span class="em">${esc(x.emoji || '🎬')}</span>
      <h3 dir="auto">${esc(x.title)}</h3>
      <div class="meta"><span class="chip">⏱ ${niceDur(x.duration)}</span><span class="chip">🌍 ${esc(langName(x.language))}</span><span class="chip">📚 ${x.chapters}</span></div>
      <small style="color:var(--muted);font-weight:700">${ago(x.created)}</small>
      <button class="del" data-del="${x.id}" aria-label="Remove from shelf" title="Remove">🗑️</button>
    </a>`).join('')}</div>`
    : `<div class="empty">${lumi('sleepy')}<b style="font-family:var(--font-display);font-size:1.2rem;color:var(--ink)">Nothing here yet</b><span>Videos Lumi has watched will rest here, ready for questions anytime.</span></div>`;
}

async function startJob() {
  if (S.busy || !canStart()) return;
  const fd = new FormData();
  fd.append('kind', S.inputTab === 'link' ? 'youtube' : S.inputTab);
  fd.append('language', S.lang);
  if (S.inputTab === 'link') fd.append('url', S.url.trim()); else fd.append('file', S.file, S.file.name);
  S.busy = true; paintStart();
  const b = $('#startBtn'); b.disabled = true;
  try {
    const r = await upload('/api/jobs', fd, f => { if (S.file) b.textContent = `⬆️ Sending… ${Math.round(f * 100)}%`; });
    S.job = { id: r.job_id, name: S.inputTab === 'link' ? S.url.trim() : S.file.name };
    S.file = null; S.url = '';
    go('#/job/' + r.job_id);
  } catch (e) { toast(e.message, true); b.textContent = '✨ Let Lumi watch it'; }
  finally { S.busy = false; paintStart(); }
}

/* ============================================================ JOB */
const STONES = [['fetch', '🔗', 'Fetching'], ['listen', '👂', 'Listening'], ['chapters', '🧩', 'Chapters'], ['think', '💭', 'Thinking'], ['wrap', '🎀', 'Wrapping up']];
const TIPS = ['Long videos take a little while. Stretch, sip some tea 🍵', 'Lumi reads every chapter carefully so the summary is honest.', 'Tip: subtitles files are much faster than audio.', 'Everything stays on your machine. Lumi keeps secrets 🤫', 'Afterwards, ask Lumi anything about the video 💬', 'No rush. Good things take a moment ☁️'];

function viewJob(id) {
  const name = S.job && S.job.id === id ? S.job.name : '';
  $('#view').innerHTML = `<section class="card job" id="jobCard">
    <div id="jobLumi">${lumi('think')}</div>
    <h2 id="jobTitle">Lumi is on it…</h2>
    <div class="name" dir="auto">${esc(name)}</div>
    <div class="path" id="path">${STONES.map(([k, e, l]) => `<div class="stone" data-k="${k}"><span class="s">${e}</span>${l}</div>`).join('')}</div>
    <div class="bar"><span id="jobBar" style="width:2%"></span></div>
    <div class="pct" id="jobPct">0%</div>
    <div class="msg" id="jobMsg" style="justify-content:center">Starting…</div>
    <div class="tip" id="tip">${TIPS[0]}</div>
    <button class="btn ghost small" data-act="cancel-job">Cancel</button></section>`;
  let ti = 0;
  S.tipTimer = setInterval(() => { const t = $('#tip'); if (!t) return; t.style.opacity = 0; setTimeout(() => { ti = (ti + 1) % TIPS.length; t.textContent = TIPS[ti]; t.style.opacity = 1; }, 400); }, 7000);
  let fails = 0;
  const tick = async () => {
    let j;
    try { j = await api('/api/jobs/' + id); fails = 0; } catch (e) {
      if (e.status === 404) { clearInterval(S.jobTimer); toast("I lost track of that job (the server restarted?)", true); return go('#/'); }
      if (++fails > 8) { clearInterval(S.jobTimer); jobError({ error: "I can't reach Lumi's server any more." }); }
      return;
    }
    if (!$('#jobCard')) return clearInterval(S.jobTimer);
    const idx = STONES.findIndex(s => s[0] === j.stage);
    $$('.stone').forEach((el, i) => { el.classList.toggle('done', j.status === 'done' || i < idx); el.classList.toggle('on', j.status !== 'done' && i === idx); });
    $('#jobBar').style.width = Math.max(2, j.progress || 0) + '%';
    $('#jobPct').textContent = Math.round(j.progress || 0) + '%';
    $('#jobMsg').textContent = j.message || '';
    if (j.status === 'done') {
      clearInterval(S.jobTimer); $('#jobLumi').innerHTML = lumi('wow'); $('#jobTitle').textContent = 'All done! 🎉'; confetti();
      await sleep(1100); go('#/v/' + j.video_id);
    } else if (j.status === 'error') { clearInterval(S.jobTimer); jobError(j); }
    else if (j.status === 'cancelled') { clearInterval(S.jobTimer); toast('Cancelled. No worries!'); go('#/'); }
  };
  S.jobTimer = setInterval(tick, 900); tick();
}
function jobError(j) {
  const c = $('#jobCard'); if (!c) return;
  clearInterval(S.tipTimer);
  c.innerHTML = `${lumi('sad')}<h2>Oh no, that didn't work</h2>
    <div class="err-box"><b dir="auto">${esc(j.error || 'Unknown problem')}</b>${j.details ? `<details><summary>Technical details</summary><pre>${esc(j.details)}</pre></details>` : ''}</div>
    <div class="row" style="justify-content:center"><button class="btn" data-act="home">Try again</button><button class="btn ghost" data-act="open-settings">Settings</button></div>`;
}

/* ============================================================ VIDEO */
async function viewVideo(id, tab) {
  $('#view').innerHTML = '<div class="skeleton" style="min-height:90px;margin-bottom:18px"></div><div class="skeleton" style="min-height:280px"></div>';
  try { S.video = await api('/api/videos/' + id); } catch (e) { toast(e.message, true); return go('#/'); }
  S.tab = tab || 'summary';
  const v = S.video, c = `var(--c${(v.color || 0) % 6 + 1})`;
  $('#view').innerHTML = `
  <a class="back" href="#/">← Shelf</a>
  <div class="vhead" style="--bk:${c}">
    <div class="em">${esc(v.emoji)}</div>
    <div class="tt"><h1 dir="auto">${esc(v.title)}</h1>
      <div class="chips"><span class="chip">🌍 ${esc(langName(v.language))}</span><span class="chip">⏱ ${niceDur(v.duration)}</span><span class="chip">📚 ${plural(v.chapters.length, 'chapter')}</span><span class="chip">🧩 ${plural(v.chapters.reduce((a, x) => a + x.parts.length, 0), 'part')}</span><span class="chip plain" title="Where the words came from">${esc(v.source_label)}</span></div></div>
    <div class="acts"><a class="btn small ghost" href="/api/videos/${v.id}/export.md" download="lumi-summary.md">⬇ Export</a><button class="btn small ghost" data-act="delete-video">🗑️</button></div>
  </div>
  <nav class="tabs" role="tablist">${[['summary', '✨ Summary'], ['chapters', '🗺️ Chapters'], ['transcript', '📜 Transcript'], ['ask', '💬 Ask Lumi']].map(([k, l]) => `<button role="tab" data-vtab="${k}">${l}</button>`).join('')}</nav>
  <div id="pane" class="pane"></div>`;
  paintTab();
}
function setTab(t, replace = true) {
  S.tab = t; history.replaceState(null, '', `#/v/${S.video.id}/${t}`); paintTab();
  const tabs = $('.tabs'); if (tabs) window.scrollTo({ top: Math.max(0, tabs.offsetTop - 80), behavior: 'smooth' });
}
function paintTab() {
  $$('[data-vtab]').forEach(b => b.setAttribute('aria-selected', b.dataset.vtab === S.tab));
  const p = $('#pane'); p.className = 'pane'; void p.offsetWidth;
  ({ summary: tabSummary, chapters: tabChapters, transcript: tabTranscript, ask: tabAsk })[S.tab](p);
}

function tabSummary(p) {
  const v = S.video, total = v.chapters.reduce((a, c) => a + Math.max(1, c.end - c.start), 0);
  const cols = [1, 2, 3, 4, 5, 6];
  p.innerHTML = `
  <section class="card tldr"><div class="big-em">${esc(v.emoji)}</div><div><div class="eyebrow">⭐ In a nutshell</div><p dir="auto" style="margin-top:8px">${esc(v.tldr)}</p></div></section>
  <section style="margin-top:26px"><h2 class="section-title">🗺️ The journey</h2>
    <div class="strip">${v.chapters.map((c, i) => `<button style="flex:${Math.max(1, c.end - c.start) / total * 100};--sc:var(--c${cols[i % 6]})" data-goto="${c.id}" title="${esc(c.title)} · ${fmt(c.start)}" aria-label="${esc(c.title)}">${i + 1}</button>`).join('')}</div>
    <div class="strip-legend"><span>${fmt(0)}</span><span>click a colour to jump to that chapter</span><span>${fmt(v.duration)}</span></div></section>
  <section style="margin-top:30px"><h2 class="section-title">📌 Things worth remembering</h2>
    <div class="notes">${v.takeaways.map((t, i) => `<div class="note" style="--nc:var(--c${cols[(i + 1) % 6]});--rot:${[-1.6, 1.2, -.8, 1.7, -1.2, .9][i % 6]}deg"><span class="n">${i + 1}</span><div dir="auto">${esc(t)}</div></div>`).join('')}</div></section>
  <details class="fold" style="margin-top:30px"><summary>📖 The detailed version</summary><div class="body md">${md(v.summary_detailed)}</div></details>
  <p style="text-align:center;color:var(--muted);font-size:.85rem;margin-top:22px">Made with ${esc(v.made_with.model)} ${v.made_with.remote ? 'on a remote GPU' : 'on this computer'} in ${niceDur(v.made_with.seconds)} 🌱</p>`;
}

function tabChapters(p) {
  const v = S.video;
  p.innerHTML = `<div class="timeline">${v.chapters.map((c, i) => {
    const k = i % 6 + 1;
    return `<article class="chapter" id="ch-${c.id}" style="--cc:var(--k${k});--cc-soft:var(--c${k})">
      <header><div class="num">${c.id}</div><div style="flex:1;min-width:0"><h3 dir="auto">${esc(c.title)}</h3>
        <div class="row" style="gap:8px">${timeChip(c.start, c.end)}<button class="btn small ghost" data-explain="${c.id}">🔍 Explain chapter</button></div>
        <p class="csum" dir="auto">${esc(c.summary)}</p></div></header>
      <div class="expl-host" data-host="${c.id}"></div>
      <div class="parts">${c.parts.map(pt => `
        <div class="part" id="pt-${pt.id}"><div class="part-h"><span class="chip plain">${pt.id}</span><b dir="auto">${esc(pt.title)}</b>${timeChip(pt.start, pt.end)}</div>
          <p class="psum" dir="auto">${esc(pt.summary)}</p>
          <div class="btns"><button class="btn small" data-explain="${pt.id}">🔍 Explain this part</button><button class="btn small ghost" data-text="${pt.id}">📜 What was said</button><button class="btn small ghost" data-askpart="${pt.id}">💬 Ask Lumi</button></div>
          <div class="expl-host" data-host="${pt.id}"></div></div>`).join('')}</div></article>`;
  }).join('')}</div>`;
  const first = location.hash.match(/#goto-(\S+)/); if (first) document.getElementById('ch-' + first[1])?.scrollIntoView();
}
function timeChip(a, b) {
  const v = S.video; if (!v.timed) return '';
  const link = ytAt(v, a), t = `${fmt(a)} → ${fmt(b)}`;
  return link ? `<a class="time" href="${esc(link)}" target="_blank" rel="noopener" title="Open on YouTube at this moment">▶ ${t}</a>` : `<span class="time">${t}</span>`;
}
function findPart(id) { for (const c of S.video.chapters) for (const p of c.parts) if (p.id === id) return p; }

async function explain(id, refresh = false) {
  const host = document.querySelector(`[data-host="${id}"]`); if (!host) return;
  host.innerHTML = `<div class="expl"><div class="lbl">🔍 Lumi explains</div><div class="md" dir="auto"><span class="dots"><i></i><i></i><i></i></span> <span style="color:var(--muted)">Lumi is thinking it through…</span></div></div>`;
  const box = $('.md', host); let buf = '', fix = false, raf = 0;
  const paint = () => { raf = 0; box.innerHTML = (fix ? '<div class="note-fix">✨ Lumi slipped into the wrong language and is fixing it</div>' : '') + md(buf); box.classList.add('streaming'); };
  try {
    await sse(`/api/videos/${S.video.id}/explain`, { id, refresh }, ev => {
      if (ev.t === 'token') { buf += ev.v; if (!raf) raf = requestAnimationFrame(paint); }
      else if (ev.t === 'reset') { buf = ''; fix = true; paint(); }
      else if (ev.t === 'error') throw new Error(ev.v);
      else if (ev.t === 'done') { buf = ev.answer || buf; cancelAnimationFrame(raf); box.classList.remove('streaming'); box.innerHTML = md(buf); S.video.explanations[id] = buf; }
    });
    box.classList.remove('streaming');
    if (!buf) box.innerHTML = '<p>Hmm, I came up empty. Try again?</p>';
  } catch (e) { box.classList.remove('streaming'); box.innerHTML = `<p>⚠️ ${esc(e.message)}</p>`; }
}

function tabTranscript(p) {
  const v = S.video, N = 250; let q = '', shown = N;
  p.innerHTML = `<label class="search"><span>🔎</span><input id="tq" placeholder="Search the transcript…" aria-label="Search the transcript" autocomplete="off"><span class="chip plain" id="tcount"></span></label><div class="tlist" id="tlist"></div><div style="text-align:center;margin-top:16px" id="more"></div>`;
  const draw = () => {
    const rx = q ? new RegExp(q.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'), 'gi') : null;
    const rows = rx ? v.transcript.filter(t => rx.test(t.text) || (rx.lastIndex = 0)) : v.transcript;
    $('#tcount').textContent = rx ? `${rows.length} found` : `${rows.length} lines`;
    const hl = t => { const e = esc(t); if (!q) return e; const qe = esc(q).replace(/[.*+?^${}()|[\]\\]/g, '\\$&'); return e.replace(new RegExp(qe, 'gi'), m => `<mark>${m}</mark>`); };
    $('#tlist').innerHTML = rows.slice(0, shown).map(t => {
      const link = ytAt(v, t.start);
      return `<div class="tl ${v.timed ? '' : 'notime'}">${v.timed ? (link ? `<a class="time" href="${esc(link)}" target="_blank" rel="noopener">${fmt(t.start)}</a>` : `<span class="time">${fmt(t.start)}</span>`) : ''}<span dir="auto">${hl(t.text)}</span></div>`;
    }).join('') || '<div class="empty">Nothing matches that. 🔍</div>';
    $('#more').innerHTML = rows.length > shown ? `<button class="btn ghost small" id="moreBtn">Show more (${rows.length - shown} left)</button>` : '';
    const mb = $('#moreBtn'); if (mb) mb.onclick = () => { shown += 400; draw(); };
  };
  $('#tq').addEventListener('input', e => { q = e.target.value.trim(); shown = N; draw(); });
  draw();
}

/* ---------- chat ---------- */
const SUGGEST = {
  en: ["What's this video about?", 'What are the key points?', 'Explain it like I\'m 12', 'What can I learn from it?'],
  ar: ['الفيديو ده عن إيه؟', 'إيه أهم النقط فيه؟', 'اشرحلي كأني عندي 12 سنة', 'إيه اللي أقدر أتعلمه منه؟'],
};
function srcChips(srcs) {
  if (!srcs || !srcs.length) return '';
  const v = S.video;
  return `<div class="srcs"><span class="lbl">📎 Lumi looked at</span>${srcs.map(s => `<button type="button" class="src-chip" data-src="${s.id}" title="${esc(s.header)}"><b>${s.id}</b>${v.timed ? fmt(s.start) : esc((s.header || '').slice(0, 18))}</button>`).join('')}</div><div class="src-pop" hidden></div>`;
}
function userBubble(q) { return `<div class="msg user"><div class="b" dir="auto">${esc(q)}</div></div>`; }
function lumiBubble(a, srcs) { return `<div class="msg lumi-m"><div class="av">${lumi('happy')}</div><div class="b">${srcChips(srcs)}<div class="md ans" dir="auto">${md(a, true)}</div></div></div>`; }

function tabAsk(p) {
  const v = S.video, lang = v.language === 'ar' ? 'ar' : 'en';
  p.innerHTML = `
  ${v.chat.length ? `<div class="chat-tools"><button class="link-btn" data-act="clear-chat">Clear conversation</button></div>` : ''}
  <div class="chat" id="chat">
    <div class="msg lumi-m"><div class="av">${lumi('wow')}</div><div class="b" dir="auto">${lang === 'ar' ? 'أنا شفت الفيديو كله 🌸 اسألني أي حاجة عنه!' : "I've watched the whole thing 🌸 Ask me anything about it!"}</div></div>
    ${v.chat.map(c => userBubble(c.q) + lumiBubble(c.a, c.sources)).join('')}
  </div>
  <div class="suggest" id="suggest" ${v.chat.length ? 'hidden' : ''}>${SUGGEST[lang].map(s => `<button type="button" data-suggest="${esc(s)}">${esc(s)}</button>`).join('')}</div>
  <form class="composer" id="composer"><textarea id="q" rows="1" dir="auto" placeholder="${lang === 'ar' ? 'اسأل عن الفيديو…' : 'Ask about the video…'}" aria-label="Your question"></textarea>
    <button class="send" type="submit" aria-label="Send"><svg viewBox="0 0 24 24"><path d="M3.4 20.4 21 12 3.4 3.600 3.300 10l11.200 2-11.200 2z"/></svg></button></form>`;
  const q = $('#q');
  const grow = () => { q.style.height = 'auto'; q.style.height = Math.min(160, q.scrollHeight) + 'px'; };
  q.addEventListener('input', grow);
  q.addEventListener('keydown', e => { if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) { e.preventDefault(); $('#composer').requestSubmit(); } });
  $('#composer').addEventListener('submit', e => { e.preventDefault(); ask(q.value); });
  if (S.prefill) { q.value = S.prefill; S.prefill = ''; grow(); q.focus(); }
  const last = $('#chat').lastElementChild; if (v.chat.length && last) last.scrollIntoView({ block: 'end' });
}

async function ask(text) {
  text = (text || '').trim(); if (!text || S.chatAbort) return;
  const v = S.video, chat = $('#chat'), q = $('#q');
  q.value = ''; q.style.height = 'auto'; $('#suggest').hidden = true;
  chat.insertAdjacentHTML('beforeend', userBubble(text) + `<div class="msg lumi-m" id="live"><div class="av">${lumi('think')}</div><div class="b"><div class="srcs-host"></div><div class="md ans" dir="auto"><span class="dots"><i></i><i></i><i></i></span> <span style="color:var(--muted)">Lumi is flipping through the video…</span></div></div></div>`);
  const live = $('#live'); live.id = ''; live.scrollIntoView({ block: 'end', behavior: 'smooth' });
  const ans = $('.ans', live), host = $('.srcs-host', live);
  let buf = '', srcs = [], fix = false, raf = 0, got = false;
  const paint = () => { raf = 0; ans.innerHTML = (fix ? '<div class="note-fix">✨ Lumi slipped into the wrong language, fixing it</div>' : '') + md(buf, true); ans.classList.add('streaming'); };
  const ctl = S.chatAbort = new AbortController();
  const form = $('#composer'); $('.send', form).innerHTML = '<svg viewBox="0 0 24 24"><rect x="6" y="6" width="12" height="12" rx="3"/></svg>';
  $('.send', form).onclick = e => { if (S.chatAbort) { e.preventDefault(); S.chatAbort.abort(); } };
  try {
    await sse(`/api/videos/${v.id}/ask`, { question: text }, ev => {
      if (ev.t === 'sources') { srcs = ev.sources; live._srcs = srcs; host.innerHTML = srcChips(srcs); }
      else if (ev.t === 'status' && ev.v === 'writing') $('.av', live).innerHTML = lumi('happy');
      else if (ev.t === 'token') { got = true; buf += ev.v; if (!raf) raf = requestAnimationFrame(paint); }
      else if (ev.t === 'reset') { buf = ''; fix = true; paint(); }
      else if (ev.t === 'error') throw new Error(ev.v);
      else if (ev.t === 'done') { cancelAnimationFrame(raf); buf = ev.answer || buf; ans.classList.remove('streaming'); ans.innerHTML = md(buf, true); v.chat.push({ q: text, a: buf, sources: srcs }); }
    }, ctl.signal);
    if (!got && !buf) ans.innerHTML = '<p>Hmm, I came up empty. Try asking in another way?</p>';
  } catch (e) {
    ans.classList.remove('streaming');
    if (e.name === 'AbortError') { ans.innerHTML = md(buf || '*(stopped)*', true); }
    else { ans.innerHTML = `<p>⚠️ ${esc(e.message)}</p>`; $('.av', live).innerHTML = lumi('sad'); }
  } finally {
    S.chatAbort = null; if ($('#composer')) { $('.send', $('#composer')).innerHTML = '<svg viewBox="0 0 24 24"><path d="M3.4 20.4 21 12 3.4 3.600 3.300 10l11.200 2-11.200 2z"/></svg>'; $('#q')?.focus(); }
  }
}
function showSource(msgEl, id) {
  const pop = $('.src-pop', msgEl); if (!pop) return;
  const chat = S.video.chat, idx = $$('.lumi-m', $('#chat')).indexOf(msgEl) - 1;
  const srcs = msgEl._srcs || chat[idx]?.sources || [];
  const s = srcs.find(x => x.id === id);
  $$('.src-chip', msgEl).forEach(c => c.classList.toggle('on', c.dataset.src === id && pop.hidden));
  if (!s || !s.text) { pop.hidden = true; return; }
  if (!pop.hidden && pop.dataset.id === id) { pop.hidden = true; $$('.src-chip', msgEl).forEach(c => c.classList.remove('on')); return; }
  pop.dataset.id = id; pop.hidden = false;
  const link = ytAt(S.video, s.start);
  pop.innerHTML = `<div class="h"><span class="chip">${id}</span>${S.video.timed ? (link ? `<a class="time" href="${esc(link)}" target="_blank" rel="noopener">▶ ${fmt(s.start)} → ${fmt(s.end)}</a>` : `<span class="time">${fmt(s.start)} → ${fmt(s.end)}</span>`) : ''}<span style="color:var(--muted)" dir="auto">${esc(s.header)}</span></div><div dir="auto">${esc(s.text)}</div>`;
}

/* ============================================================ SETTINGS DRAWER */
async function openSettings() {
  try { const r = await api('/api/settings'); S.settings = r.settings; S.defaults = r.defaults; } catch (e) { return toast(e.message, true); }
  S.draftMode = S.settings.mode; S.draftUrl = S.settings.remote_url || ''; S.draftKey = ''; S.testResult = null;
  renderDrawer();
  $('#drawer').classList.add('open'); $('#drawer').setAttribute('aria-hidden', 'false'); $('#scrim').hidden = false;
}
function closeSettings() { $('#drawer').classList.remove('open'); $('#drawer').setAttribute('aria-hidden', 'true'); $('#scrim').hidden = true; refreshStatus(); }

async function saveSetting(patch, msg) {
  try {
    const r = await jpost('/api/settings', patch, 'PUT'); S.settings = r.settings;
    if (msg) toast(msg); refreshStatus(); return r;
  } catch (e) { toast(e.message, true); }
}

function renderDrawer() {
  const s = S.settings, st = S.status || {}, remote = S.draftMode === 'remote';
  const theme = store.get('theme', 'auto'), accent = store.get('accent', 'peach');
  const al = s.answer_language;
  $('#drawer').innerHTML = `
  <div class="drawer-top"><h2>${lumi('happy').replace('class="lumi"', 'class="lumi" style="width:38px"')} Settings</h2><button class="icon-btn" data-act="close-settings" aria-label="Close settings">✕</button></div>
  <div class="drawer-in">
    <section class="set" style="margin-top:4px"><h3>🧠 Where does Lumi think?</h3><p class="sub">The default works out of the box. Only change this if you want a bigger brain.</p>
      <div class="modes">
        <button class="mode ${!remote ? 'on' : ''}" data-mode="local"><span class="e">🏠</span><b>On this computer</b><small>Private and free. Uses a small ${esc(s.local_model)} model through Ollama.</small>${s.mode === 'local' ? '<span class="tag">in use</span>' : ''}</button>
        <button class="mode ${remote ? 'on' : ''}" data-mode="remote"><span class="e">☁️</span><b>Remote GPU</b><small>Faster and smarter. Use Kaggle, Colab or any cloud with a link.</small>${s.mode === 'remote' && s.remote_url ? '<span class="tag">in use</span>' : ''}</button>
      </div>
      ${remote ? `<div class="remote">
        <div class="in"><label for="ru">Link to your GPU</label><input id="ru" type="url" inputmode="url" spellcheck="false" placeholder="https://something.trycloudflare.com" value="${esc(S.draftUrl)}"><small>The link the notebook prints at the end. Works with any OpenAI-compatible server too.</small></div>
        <div class="in"><label for="rk">Password / API key <span style="font-weight:600;color:var(--muted)">(only if your server needs one)</span></label><input id="rk" type="password" autocomplete="off" placeholder="${s.remote_key_set ? '•••••••• saved' : 'leave empty'}" value="${esc(S.draftKey)}"></div>
        <div class="row"><button class="btn small" data-act="connect" id="connectBtn">🔌 Connect</button>${s.mode === 'remote' && s.remote_url ? '<span class="chip">link saved</span>' : ''}</div>
        ${S.testResult ? `<div class="result ${S.testResult.ok ? 'ok' : 'bad'}"><span>${S.testResult.ok ? '✅' : '😿'}</span><div>${S.testResult.ok ? `<b>Connected!</b> Brain: <b>${esc(S.testResult.llm || 'auto')}</b>${S.testResult.gpu ? ` on <b>${esc(S.testResult.gpu)}</b>` : ''}${S.testResult.asr ? ' · remote listening ✓' : ''}` : esc(S.testResult.message)}</div></div>` : ''}
      </div>` : ''}
      <details class="howto" ${remote ? 'open' : ''}><summary>🪄 How do I get a free remote GPU?</summary>
        <ol class="steps">
          <li><b>Get the notebook</b><p>Open Kaggle or Google Colab, create a new notebook and import this file.</p><div class="btns"><a class="btn small" href="/static/lumi_remote_gpu.ipynb" download>⬇ Download notebook</a><a class="btn small ghost" href="https://www.kaggle.com/code" target="_blank" rel="noopener">Kaggle ↗</a><a class="btn small ghost" href="https://colab.research.google.com/" target="_blank" rel="noopener">Colab ↗</a></div></li>
          <li><b>Turn on the GPU</b><p>Kaggle: Settings → Accelerator → <i>GPU T4</i>, and Internet → On.<br>Colab: Runtime → Change runtime type → <i>T4 GPU</i>.</p></li>
          <li><b>Press “Run all”</b><p>The first time takes about 5–10 minutes. At the end it prints a link like <code>https://….trycloudflare.com</code>.</p></li>
          <li><b>Paste the link above</b><p>Press <i>Connect</i>. Done! Keep the notebook tab open while you use it, and stop it when you're finished.</p></li>
        </ol></details>
    </section>

    <section class="set"><h3>💬 Language of Lumi's writing</h3><p class="sub">Summaries and answers. “Same as the video” is the smart default.</p>
      <div class="seg" role="group" style="display:flex;flex-wrap:wrap">${[['auto', 'Same as the video ✨'], ['en', 'English'], ['ar', 'العربية'], ['egyptian', 'مصري']].map(([v, l]) => `<button data-al="${v}" class="${al === v ? 'on' : ''}">${l}</button>`).join('')}</div></section>

    <section class="set"><h3>🎨 Make it yours</h3>
      <div class="seg" role="group">${[['auto', '🌗 Auto'], ['day', '☀️ Day'], ['night', '🌙 Night']].map(([v, l]) => `<button data-theme-set="${v}" class="${theme === v ? 'on' : ''}">${l}</button>`).join('')}</div>
      <div class="swatches" style="margin-top:14px">${[['peach', '#ff9e80'], ['lavender', '#b7a0ff'], ['mint', '#6fd9b0'], ['sky', '#7cc4ff']].map(([v, c]) => `<button class="swatch ${accent === v ? 'on' : ''}" style="--sw:${c}" data-accent-set="${v}" aria-label="${v}">${accent === v ? '✓' : ''}</button>`).join('')}</div></section>

    <details class="adv"><summary>🔧 Advanced <span style="font-weight:600">(you can ignore this)</span></summary>
      <div class="in"><label for="lm">Local model (Ollama name)</label><input id="lm" value="${esc(s.local_model)}" spellcheck="false"><small>Default <code>${esc(S.defaults.local_model)}</code>. Lumi downloads it automatically if it's missing.</small></div>
      <div class="in"><label for="mm">Only watch the first … minutes</label><input id="mm" type="number" min="0" value="${s.max_minutes}"><small>0 = the whole video (default).</small></div>
      <div class="in"><label for="rm">Remote model name</label><input id="rm" value="${esc(s.remote_model)}" placeholder="automatic" spellcheck="false"></div>
      <div class="row"><button class="btn small ghost" data-act="reset-settings">↩ Back to happy defaults</button></div></details>
  </div>`;
}

/* ============================================================ events */
document.addEventListener('click', async e => {
  const t = e.target.closest('button,a,[data-act],[data-tab],[data-mode]'); if (!t) return;
  const d = t.dataset;
  if (d.del) { e.preventDefault(); e.stopPropagation(); if (confirm('Remove this video from the shelf?')) { try { await api('/api/videos/' + d.del, { method: 'DELETE' }); S.videos = S.videos.filter(v => v.id !== d.del); paintShelf(); } catch (er) { toast(er.message, true); } } return; }
  if (d.tab) { S.inputTab = d.tab; S.file = null; return paintInput(); }
  if (d.lang) { S.lang = d.lang; $$('[data-lang]').forEach(b => b.classList.toggle('on', b.dataset.lang === S.lang)); return; }
  if (d.vtab) return setTab(d.vtab);
  if (d.goto) { setTab('chapters'); setTimeout(() => document.getElementById('ch-' + d.goto)?.scrollIntoView({ behavior: 'smooth', block: 'start' }), 60); return; }
  if (d.explain) return explain(d.explain);
  if (d.text) { const host = document.querySelector(`[data-host="${d.text}"]`), p = findPart(d.text); host.innerHTML = host.firstElementChild?.classList.contains('src-text') ? '' : `<div class="src-text md" dir="auto">${esc(p.text)}</div>`; return; }
  if (d.askpart) { const p = findPart(d.askpart); S.prefill = (S.video.language === 'ar' ? `احكيلي أكتر عن "${p.title}"` : `Tell me more about "${p.title}"`); return setTab('ask'); }
  if (d.suggest) return ask(d.suggest);
  if (d.src) { const m = t.closest('.msg'); return showSource(m, d.src); }
  if (d.cite) { const m = t.closest('.msg'); return showSource(m, d.cite); }
  if (d.mode) { S.draftMode = d.mode; S.testResult = null; if (d.mode === 'local' && S.settings.mode !== 'local') { await saveSetting({ mode: 'local' }, 'Back to running on this computer 🏠'); } return renderDrawer(); }
  if (d.al) { await saveSetting({ answer_language: d.al }); return renderDrawer(); }
  if (d.themeSet) { store.set('theme', d.themeSet); applyTheme(); return renderDrawer(); }
  if (d.accentSet) { store.set('accent', d.accentSet); applyTheme(); return renderDrawer(); }
  switch (d.act) {
    case 'open-settings': return openSettings();
    case 'close-settings': return closeSettings();
    case 'home': return go('#/');
    case 'paste': try { const tx = await navigator.clipboard.readText(); S.url = tx.trim(); paintInput(); } catch { toast('Your browser blocked pasting. Press Ctrl+V in the box instead.'); } return;
    case 'pick': return pickFile();
    case 'clear-file': S.file = null; return paintInput();
    case 'start': return startJob();
    case 'cancel-job': try { await api(`/api/jobs/${location.hash.split('/').pop()}/cancel`, { method: 'POST' }); } catch { /* ignore */ } return;
    case 'delete-video': if (confirm('Remove this video from the shelf?')) { await api('/api/videos/' + S.video.id, { method: 'DELETE' }); toast('Removed 🧺'); go('#/'); } return;
    case 'clear-chat': await api(`/api/videos/${S.video.id}/chat/clear`, { method: 'POST' }); S.video.chat = []; return paintTab();
    case 'connect': return connect();
    case 'reset-settings': if (confirm('Reset all settings to the happy defaults?')) { const r = await api('/api/settings/reset', { method: 'POST' }); S.settings = r.settings; S.draftMode = 'local'; S.testResult = null; store.set('theme', 'auto'); store.set('accent', 'peach'); applyTheme(); renderDrawer(); toast('All back to defaults 🌷'); refreshStatus(); } return;
  }
});
$('#scrim').addEventListener('click', closeSettings);
$('#statusPill').addEventListener('click', openSettings);
$('#settingsBtn').addEventListener('click', openSettings);
$('#themeBtn').addEventListener('click', cycleTheme);
document.addEventListener('keydown', e => { if (e.key === 'Escape') closeSettings(); });

document.addEventListener('input', e => {
  if (e.target.id === 'urlIn') { S.url = e.target.value; paintStart(); }
  if (e.target.id === 'ru') S.draftUrl = e.target.value;
  if (e.target.id === 'rk') S.draftKey = e.target.value;
});
document.addEventListener('keydown', e => {
  if (e.target.id === 'urlIn' && e.key === 'Enter') { e.preventDefault(); startJob(); }
  if (e.target.id === 'dz' && (e.key === 'Enter' || e.key === ' ')) { e.preventDefault(); pickFile(); }
  if (e.target.id === 'ru' && e.key === 'Enter') connect();
});
document.addEventListener('change', async e => {
  if (e.target.id === 'lm') { const v = e.target.value.trim(); await saveSetting({ local_model: v || S.defaults.local_model }, 'Saved. Lumi will download that model if needed.'); renderDrawer(); }
  if (e.target.id === 'mm') await saveSetting({ max_minutes: e.target.value || 0 }, 'Saved');
  if (e.target.id === 'rm') await saveSetting({ remote_model: e.target.value.trim() }, 'Saved');
});
document.addEventListener('paste', e => {
  if (e.target.id === 'urlIn') setTimeout(() => { S.url = e.target.value; paintStart(); }, 0);
});
// drag & drop anywhere on the home page
['dragenter', 'dragover'].forEach(n => document.addEventListener(n, e => { if (!$('#startBtn')) return; e.preventDefault(); $('#dz')?.classList.add('over'); }));
['dragleave', 'drop'].forEach(n => document.addEventListener(n, e => { $('#dz')?.classList.remove('over'); }));
document.addEventListener('drop', e => { if (!$('#startBtn')) return; e.preventDefault(); setFile(e.dataTransfer.files[0]); });

function pickFile() {
  const i = document.createElement('input'); i.type = 'file';
  i.accept = S.inputTab === 'subs' ? '.srt,.vtt,.txt,text/plain' : 'video/*,audio/*,.mkv,.m4a,.opus,.aac,.flac,.ogg';
  i.onchange = () => setFile(i.files[0]); i.click();
}

async function connect() {
  const b = $('#connectBtn'); if (!b) return;
  const url = ($('#ru')?.value || S.draftUrl || '').trim();
  if (!url) { S.testResult = { ok: false, message: 'Paste the link from the notebook first 🙂' }; return renderDrawer(); }
  b.disabled = true; b.textContent = '🔌 Connecting…';
  try {
    const body = { remote_url: url }; if (S.draftKey) body.remote_key = S.draftKey;
    const r = await jpost('/api/settings/test', body);
    S.testResult = r; S.draftUrl = r.url || url;
    if (r.ok) {
      const put = { mode: 'remote', remote_url: r.url }; if (S.draftKey) put.remote_key = S.draftKey;
      await saveSetting(put); S.draftKey = '';
      toast('Connected! Lumi now thinks on your remote GPU ☁️✨');
    }
  } catch (e) { S.testResult = { ok: false, message: e.message }; }
  renderDrawer();
}

/* ============================================================ boot */
applyTheme();
setupSky();
$('#brandMark').innerHTML = lumi('happy');
window.addEventListener('hashchange', route);
refreshStatus();
route();
