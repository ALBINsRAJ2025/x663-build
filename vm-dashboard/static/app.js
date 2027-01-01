const TOKEN = window.__X663_TOKEN__ || '';
const $ = id => document.getElementById(id);
const state = {
  data: null,
  currentKey: null,
  presetsSig: null,
  displayedAction: null,
  filter: 'all',
  query: '',
  refreshing: false,
  refreshQueued: false,
};
let currentLogId = null;
let currentLogTimer = null;
let confirmCallback = null;

function esc(s) {
  return String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
}
function bytes(n) {
  if (n == null) return '–';
  const u = ['B', 'KiB', 'MiB', 'GiB', 'TiB'];
  let i = 0, v = Number(n);
  if (!isFinite(v)) return '–';
  while (v >= 1024 && i < u.length - 1) { v /= 1024; i++; }
  return v.toFixed(v >= 100 || i === 0 ? 0 : 1) + ' ' + u[i];
}
function rate(n) { return bytes(n) + '/s'; }
function dur(sec) {
  if (sec == null || !isFinite(sec)) return '–';
  sec = Math.max(0, Math.round(sec));
  if (sec < 60) return sec + 's';
  const m = Math.floor(sec / 60), s = sec % 60;
  if (m < 60) return m + 'm ' + s + 's';
  const h = Math.floor(m / 60), mm = m % 60;
  return h + 'h ' + mm + 'm';
}
function fmtTime(iso) { return iso ? String(iso).replace('T', ' ').replace('Z', '') : '–'; }
function elapsedSince(iso) {
  if (!iso) return null;
  const t = Date.parse(iso);
  if (!t) return null;
  return Math.max(0, (Date.now() - t) / 1000);
}
function barPct(p) { return Math.max(0, Math.min(100, Number(p) || 0)); }
function setText(el, text) {
  if (!el) return;
  const s = String(text ?? '');
  if (el.textContent !== s) el.textContent = s;
}
function setHTML(el, html) {
  if (!el) return;
  if (el.__html !== html) { el.innerHTML = html; el.__html = html; }
}
function setBadge(el, status, label) {
  if (!el) return;
  el.className = 'badge ' + (status || 'idle');
  setText(el, (label || status || 'idle').toUpperCase());
}

class TerminalFollower {
  constructor(pre, followBtn, jumpBtn) {
    this.pre = pre;
    this.followBtn = followBtn;
    this.jumpBtn = jumpBtn;
    this.follow = true;
    this.hasContent = false;
    this.lastText = '';
    pre.addEventListener('scroll', () => {
      const atBottom = pre.scrollHeight - pre.scrollTop - pre.clientHeight <= 28;
      if (atBottom !== this.follow) { this.follow = atBottom; this.controls(); }
    }, { passive: true });
    if (followBtn) followBtn.addEventListener('click', () => {
      this.follow = true;
      this.scrollBottom();
      this.controls();
    });
    if (jumpBtn) jumpBtn.addEventListener('click', () => {
      this.follow = true;
      this.scrollBottom();
      this.controls();
    });
    this.controls();
  }
  scrollBottom() {
    const pre = this.pre;
    pre.scrollTop = pre.scrollHeight;
    requestAnimationFrame(() => { pre.scrollTop = pre.scrollHeight; });
  }
  controls() {
    if (this.followBtn) {
      this.followBtn.textContent = this.follow ? '● Following' : '○ Paused';
      this.followBtn.classList.toggle('active', this.follow);
    }
    if (this.jumpBtn) this.jumpBtn.hidden = this.follow;
  }
  reset(text, forceFollow = true) {
    this.lastText = '';
    this.hasContent = false;
    this.follow = forceFollow;
    this.pre.textContent = text || '';
    this.lastText = text || '';
    this.hasContent = true;
    if (this.follow) this.scrollBottom();
    this.controls();
  }
  update(text) {
    text = text || '';
    if (this.hasContent && text === this.lastText) return;
    const pre = this.pre;
    const oldTop = pre.scrollTop;
    if (this.hasContent && this.lastText && text.startsWith(this.lastText)) {
      const delta = text.slice(this.lastText.length);
      if (delta) pre.appendChild(document.createTextNode(delta));
    } else {
      pre.textContent = text;
    }
    this.lastText = text;
    this.hasContent = true;
    if (this.follow) {
      pre.scrollTop = pre.scrollHeight;
    } else {
      pre.scrollTop = oldTop;
    }
    this.controls();
  }
}

const liveTerminal = new TerminalFollower($('liveTail'), $('liveFollowBtn'), $('liveJumpBtn'));
const logTerminal = new TerminalFollower($('logContent'), $('logFollowBtn'), $('logJumpBtn'));

function sparkSVG(series, opts = {}) {
  const w = 180, h = 44, pad = 3;
  const list = (series || []).map(s => ({
    color: s.color,
    values: (s.values || []).filter(v => typeof v === 'number' && isFinite(v)),
  })).filter(s => s.values.length);
  if (!list.length) {
    return '<svg class="spark" viewBox="0 0 180 44" preserveAspectRatio="none" aria-hidden="true">' +
      '<line x1="3" y1="41" x2="177" y2="41" stroke="rgba(133,152,184,.25)" stroke-dasharray="4 4" vector-effect="non-scaling-stroke"/></svg>';
  }
  const all = list.flatMap(s => s.values);
  const max = opts.max != null ? opts.max : Math.max(...all, 1);
  const min = opts.min != null ? opts.min : Math.min(...all, 0);
  const span = (max - min) || 1;
  const paths = list.map(s => {
    const n = s.values.length;
    const pts = s.values.map((v, i) => {
      const x = pad + (n > 1 ? i / (n - 1) : 0) * (w - pad * 2);
      const y = h - pad - ((Math.max(min, Math.min(max, v)) - min) / span) * (h - pad * 2);
      return [x, y];
    });
    const line = pts.map((p, i) => (i ? 'L' : 'M') + p[0].toFixed(1) + ' ' + p[1].toFixed(1)).join(' ');
    const area = line + ` L ${pts[pts.length - 1][0].toFixed(1)} ${h - pad} L ${pts[0][0].toFixed(1)} ${h - pad} Z`;
    return `<path d="${area}" fill="${s.color}" opacity=".1"/>` +
      `<path d="${line}" fill="none" stroke="${s.color}" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" vector-effect="non-scaling-stroke"/>`;
  }).join('');
  return `<svg class="spark" viewBox="0 0 ${w} ${h}" preserveAspectRatio="none" aria-hidden="true">${paths}</svg>`;
}

function toast(msg, kind = 'info') {
  const el = document.createElement('div');
  el.className = 'toast ' + kind;
  el.textContent = msg;
  $('toastStack').appendChild(el);
  setTimeout(() => {
    el.classList.add('hide');
    setTimeout(() => el.remove(), 280);
  }, 4200);
}

async function postJSON(path, body) {
  const r = await fetch(path, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', 'X-X663-Token': TOKEN },
    body: JSON.stringify(body || {}),
  });
  let data = {};
  try { data = await r.json(); } catch (e) {}
  if (!r.ok) throw new Error(data.error || ('HTTP ' + r.status));
  return data;
}

function ensurePresets(d) {
  const presets = d.presets || [];
  const sig = JSON.stringify(presets.map(p => [p.id, p.name, p.kind, p.available]));
  if (sig === state.presetsSig) return;
  state.presetsSig = sig;
  const wrap = $('presetButtons');
  if (!presets.length) { wrap.innerHTML = ''; return; }
  wrap.innerHTML = presets.map(p =>
    `<button class="btn preset-btn" type="button" data-preset="${esc(p.id)}" title="${esc(p.description)}" ${p.available ? '' : 'disabled'}>` +
    `<span class="preset-dot"></span><span>${esc(p.name)}</span></button>`
  ).join('');
}

function renderPresetState(d) {
  ensurePresets(d);
  const running = !!d.current;
  const presets = d.presets || [];
  document.querySelectorAll('#presetButtons [data-preset]').forEach(btn => {
    const p = presets.find(x => x.id === btn.dataset.preset);
    btn.disabled = running || !p || !p.available;
  });
  $('stopBtn').hidden = !running;
}

function renderCurrent(d) {
  const cur = d.current;
  const last = cur ? cur.action : (d.last_action || null);
  const key = cur ? ('run:' + cur.action.id) : (last ? ('last:' + last.id) : 'idle');
  const changed = key !== state.currentKey;
  state.currentKey = key;
  state.displayedAction = last;
  const tailText = cur ? (cur.tail || []).join('\n') : (d.last_action ? (d.last_action.tail || []).join('\n') : '');
  if (changed) {
    liveTerminal.reset(tailText || (last ? '' : 'No action output yet. Start a preset or run x663-action on the VM.\n'), true);
  }
  const fill = $('progressFill');
  const stopBtn = $('stopBtn');
  if (!last) {
    setText($('currentTitle'), 'No action yet');
    setBadge($('currentStatusBadge'), 'idle', 'idle');
    setText($('currentKind'), '—');
    setText($('currentCmd'), 'Run a preset action or x663-action on the VM.');
    setText($('progressText'), 'Idle');
    setText($('progressPct'), '');
    fill.className = 'progress-fill idle';
    fill.style.width = '0%';
    setText($('currentElapsed'), 'elapsed —');
    setText($('currentLogSize'), 'log —');
    setText($('currentLastLine'), '');
    setText($('tailTitle'), 'live output');
    liveTerminal.update(tailText || 'No action output yet. Start a preset or run x663-action on the VM.\n');
    $('liveOpenLogBtn').disabled = true;
    $('liveDownloadBtn').disabled = true;
    return;
  }
  setText($('currentTitle'), last.name || ('Action #' + last.id));
  setText($('currentKind'), last.kind || 'action');
  setText($('currentCmd'), '$ ' + (last.command || ''));
  $('currentCmd').title = last.command || '';
  setText($('tailTitle'), '#' + last.id + (cur ? ' · live output' : ' · last output'));
  $('liveOpenLogBtn').disabled = false;
  $('liveDownloadBtn').disabled = false;
  if (cur) {
    setBadge($('currentStatusBadge'), 'running', 'running');
    const p = cur.progress;
    if (p && p.percent != null && !p.indeterminate) {
      const pct = barPct(p.percent);
      setText($('progressText'), (p.text || 'Running') + (p.current != null ? ` (${p.current}/${p.total})` : ''));
      setText($('progressPct'), pct + '%');
      fill.className = 'progress-fill';
      fill.style.width = pct + '%';
    } else {
      setText($('progressText'), p && p.text ? p.text : 'Running…');
      setText($('progressPct'), '');
      fill.className = 'progress-fill indeterminate';
      fill.style.width = '';
    }
    const elapsed = cur.elapsed_sec != null ? cur.elapsed_sec : elapsedSince(last.started_at);
    setText($('currentElapsed'), 'elapsed ' + dur(elapsed));
    setText($('currentLogSize'), 'log ' + bytes(cur.log_size));
    setText($('currentLastLine'), cur.last_line || '');
    $('currentLastLine').title = cur.last_line || '';
    liveTerminal.update(tailText);
  } else {
    setBadge($('currentStatusBadge'), last.status || 'idle', last.status || 'idle');
    const p = last.progress;
    if (p && p.percent != null && !p.indeterminate) {
      const pct = barPct(p.percent);
      setText($('progressText'), p.text || last.status || 'done');
      setText($('progressPct'), pct + '%');
      fill.className = 'progress-fill ' + (last.status === 'success' ? 'green' : last.status === 'failed' ? 'red' : 'amber');
      fill.style.width = pct + '%';
    } else {
      setText($('progressText'), last.status === 'success' ? 'completed' : (last.status || 'done'));
      setText($('progressPct'), '');
      fill.className = 'progress-fill ' + (last.status === 'success' ? 'green' : last.status === 'failed' ? 'red' : 'amber');
      fill.style.width = last.status === 'success' ? '100%' : (last.status === 'failed' ? '100%' : '0%');
    }
    setText($('currentElapsed'), 'duration ' + dur(last.duration_sec));
    setText($('currentLogSize'), 'log ' + bytes(last.log_size));
    setText($('currentLastLine'), last.last_line || '');
    $('currentLastLine').title = last.last_line || '';
    liveTerminal.update(tailText);
  }
  stopBtn.hidden = !cur;
}

function renderStats(d) {
  const hist = d.history || [];
  const cpu = d.stats.cpu;
  const cpuPct = Number(cpu.percent) || 0;
  setText($('cpuPct'), cpuPct.toFixed(1) + '%');
  $('cpuBar').style.width = barPct(cpuPct) + '%';
  const load = d.server.loadavg || [];
  setText($('loadAvg'), 'load ' + (load.length ? load.map(x => Number(x).toFixed(2)).join(' / ') : '—'));
  setText($('cpuModel'), `${d.server.cpu_model || 'CPU'} · ${d.server.cpu_count || '?'} threads`);
  setHTML($('cores'), (cpu.cores || []).map(c => {
    const u = Number(c.usage) || 0;
    const cls = u > 85 ? 'red' : (u > 60 ? 'amber' : 'cyan');
    return `<div class="core"><div class="core-top"><span>${esc(String(c.name).replace('cpu', ''))}</span><span>${u.toFixed(0)}%</span></div>` +
      `<div class="progress-track"><div class="progress-fill ${cls}" style="width:${barPct(u)}%"></div></div></div>`;
  }).join(''));
  setHTML($('sparkCpu'), sparkSVG([{ values: hist.map(p => p.cpu), color: '#38e8ff' }], { min: 0, max: 100 }));

  const m = d.stats.memory;
  setText($('memPct'), (Number(m.percent) || 0).toFixed(1) + '%');
  $('memBar').style.width = barPct(m.percent) + '%';
  setText($('memUsed'), `${bytes(m.used)} / ${bytes(m.total)}`);
  setHTML($('memKv'),
    `<div>Available</div><div>${bytes(m.available)}</div>` +
    `<div>Swap</div><div>${m.swap_total ? `${bytes(m.swap_used)} / ${bytes(m.swap_total)} (${m.swap_percent}%)` : 'none'}</div>` +
    `<div>Cache</div><div>${bytes(m.cached)}</div>` +
    `<div>Buffers</div><div>${bytes(m.buffers)}</div>`);
  setHTML($('sparkMem'), sparkSVG([{ values: hist.map(p => p.mem), color: '#3df5a5' }], { min: 0, max: 100 }));

  const net = d.stats.network || {};
  setText($('netRx'), rate(net.rx_rate));
  setText($('netTx'), rate(net.tx_rate));
  const ifs = net.interfaces || [];
  setText($('netIface'), ifs.length ? ifs.map(x => x.name).join(', ') : 'no interface');
  setHTML($('sparkNet'), sparkSVG([
    { values: hist.map(p => p.rx), color: '#3df5a5' },
    { values: hist.map(p => p.tx), color: '#a78bfa' },
  ], { min: 0 }));
  setHTML($('netKv'),
    `<div>Received</div><div>${bytes(net.rx_total)}</div>` +
    `<div>Sent</div><div>${bytes(net.tx_total)}</div>` +
    `<div>Interfaces</div><div>${esc(ifs.map(x => x.name).join(', ') || '—')}</div>`);

  const io = d.stats.disk_io || {};
  setText($('diskIo'), `R ${rate(io.read_rate)} · W ${rate(io.write_rate)}`);
  let dh = '';
  for (const [k, v] of Object.entries(d.stats.disk || {})) {
    if (v.error) { dh += `<div class="bad" style="font-size:11px;padding:6px 0">${esc(k)}: ${esc(v.error)}</div>`; continue; }
    const cls = v.percent > 90 ? 'red' : (v.percent > 75 ? 'amber' : 'green');
    dh += `<div class="disk-row"><div class="disk-top"><div class="name">${esc(k)}<span>${esc(v.path)}</span></div>` +
      `<div class="nums">${bytes(v.used)} / ${bytes(v.total)} · ${v.percent}%</div></div>` +
      `<div class="progress-track slim"><div class="progress-fill ${cls}" style="width:${barPct(v.percent)}%"></div></div>` +
      `<div class="disk-foot">${bytes(v.free)} free</div></div>`;
  }
  setHTML($('diskWrap'), dh);

  const cc = d.stats.ccache || {};
  if (cc.error) {
    setText($('ccRate'), '–');
    setText($('ccSize'), cc.error);
    setHTML($('ccKv'), '');
  } else {
    setText($('ccRate'), (cc.hit_rate != null ? Number(cc.hit_rate).toFixed(1) : '0') + '% hit rate');
    setText($('ccSize'), `${Number(cc.cache_size_gb ?? 0).toFixed(2)} / ${cc.max_size_gb ?? '?'} GB`);
    $('ccBar').style.width = barPct(cc.percent ?? 0) + '%';
    setHTML($('ccKv'),
      `<div>Hits / attempts</div><div>${cc.hits ?? 0} / ${cc.hit_attempts ?? 0}</div>` +
      `<div>Misses</div><div>${cc.misses ?? 0}</div>` +
      `<div>Direct hits</div><div>${cc.direct_hits ?? 0} / ${cc.direct_attempts ?? 0}</div>` +
      `<div>Preprocessed</div><div>${cc.preprocessed_hits ?? 0} / ${cc.preprocessed_attempts ?? 0}</div>`);
  }

  setText($('hostHost'), d.server.hostname || '');
  setHTML($('sysGrid'),
    `<div class="sys-cell"><div class="mini-label">Load 1 / 5 / 15</div><div class="v">${load.length ? load.map(x => Number(x).toFixed(2)).join(' / ') : '—'}</div></div>` +
    `<div class="sys-cell"><div class="mini-label">Tasks</div><div class="v">${d.server.tasks_running ?? '–'} / ${d.server.tasks_total ?? '–'}</div></div>` +
    `<div class="sys-cell"><div class="mini-label">Uptime</div><div class="v">${dur(d.server.uptime_sec)}</div></div>`);
  setHTML($('hostKv'),
    `<div>Host</div><div>${esc(d.server.hostname)}</div>` +
    `<div>Kernel</div><div>${esc(d.server.kernel || '—')}</div>` +
    `<div>CPU</div><div>${esc(d.server.cpu_model || '—')}</div>` +
    `<div>Service</div><div>${esc(d.server.service || '—')}</div>` +
    `<div>Dashboard</div><div>${esc(d.server.public_url || '—')}</div>` +
    `<div>Generated</div><div>${fmtTime(d.generated_at)}</div>`);
}

function renderProcesses(d) {
  const procs = d.stats.processes || [];
  setText($('procMeta'), `${procs.length} top processes · sampled live`);
  if (!procs.length) {
    setHTML($('procBody'), '<tr><td colspan="8" class="empty">Process telemetry unavailable.</td></tr>');
    return;
  }
  setHTML($('procBody'), procs.map(p =>
    `<tr><td class="mono">${esc(p.pid)}</td><td>${esc(p.user)}</td>` +
    `<td class="mono ${p.cpu > 80 ? 'bad' : (p.cpu > 40 ? 'warn' : '')}">${Number(p.cpu).toFixed(1)}</td>` +
    `<td class="mono">${Number(p.mem).toFixed(1)}</td><td class="mono">${bytes((p.rss_kb || 0) * 1024)}</td>` +
    `<td class="mono">${esc(p.stat)}</td><td class="mono">${esc(p.etime)}</td>` +
    `<td class="cmd-cell cmd-cell-wide" title="${esc(p.command)}">${esc(p.command)}</td></tr>`
  ).join(''));
}

function renderGit(d) {
  const entries = Object.entries(d.git || {});
  if (!entries.length) {
    setHTML($('gitWrap'), '<div class="empty">No repositories found.</div>');
    return;
  }
  setHTML($('gitWrap'), entries.map(([k, v]) => {
    if (!v.present) return `<div class="repo-row"><span class="repo-name">${esc(k)}</span><span class="repo-state none">not cloned</span></div>`;
    if (!v.repo) return `<div class="repo-row"><span class="repo-name">${esc(k)}</span><span class="repo-state none">no git metadata</span></div>`;
    const cls = v.dirty ? 'dirty' : 'clean';
    const label = v.dirty ? `dirty (${v.dirty_count})` : 'clean';
    return `<div class="repo-row"><span class="repo-name">${esc(k)}</span>` +
      `<span class="pill">${esc(v.branch || '?')}</span>` +
      `<span class="repo-commit" title="${esc(v.commit || '')}">${esc(v.commit || '')}</span>` +
      `<span class="repo-state ${cls}">${esc(label)}</span></div>`;
  }).join(''));
}

function renderActions() {
  const d = state.data;
  if (!d) return;
  const all = d.actions || [];
  const list = all.filter(a => {
    if (state.filter !== 'all' && a.status !== state.filter) return false;
    if (state.query) {
      const q = state.query.toLowerCase();
      return [a.id, a.name, a.kind, a.command, a.status].some(x => String(x ?? '').toLowerCase().includes(q));
    }
    return true;
  });
  setText($('actionsCount'), `${list.length} / ${all.length}`);
  if (!list.length) {
    setHTML($('actionsBody'), '<tr><td colspan="7" class="empty">No matching actions.</td></tr>');
    return;
  }
  const cur = d.current;
  setHTML($('actionsBody'), list.map(a => {
    let durTxt = a.duration_sec != null ? dur(a.duration_sec)
      : (a.status === 'running' ? dur(cur && String(cur.action.id) === String(a.id) ? cur.elapsed_sec : elapsedSince(a.started_at)) : '–');
    const extra = a.status === 'running' && a.progress && a.progress.percent != null
      ? ` <span class="muted small mono">${a.progress.percent}%</span>` : '';
    const badge = `<span class="badge ${esc(a.status)}">${esc(a.status)}</span>`;
    return `<tr><td class="mono">${esc(a.id)}</td>` +
      `<td>${badge}${extra}</td>` +
      `<td><span class="pill">${esc(a.kind)}</span></td>` +
      `<td><div class="action-name">${esc(a.name)}</div><div class="cmd-cell" title="${esc(a.command || '')}">${esc(a.command || '')}</div></td>` +
      `<td class="mono" style="white-space:nowrap">${fmtTime(a.started_at)}</td>` +
      `<td class="mono" style="white-space:nowrap">${durTxt}</td>` +
      `<td><div class="cell-actions">` +
      `<button class="btn tiny" type="button" data-log-id="${esc(a.id)}" data-log-name="${esc(a.name)}">Log</button>` +
      `<a class="btn tiny ghost" href="/api/log/${encodeURIComponent(a.id)}?download=1">Download</a>` +
      `</div></td></tr>`;
  }).join(''));
}

function renderArtifacts(d) {
  const arts = d.artifacts || [];
  setText($('artifactsMeta'), arts.length ? `${arts.length} artifact${arts.length === 1 ? '' : 's'}` : '');
  if (!arts.length) {
    setHTML($('artifactsWrap'), '<div class="empty">No artifacts found in out/target/product/X663 yet.</div>');
    return;
  }
  setHTML($('artifactsWrap'), '<div class="artifacts-list">' + arts.map(a =>
    `<div class="artifact-row"><div class="artifact-name">${esc(a.name)}</div>` +
    `<div class="artifact-meta">${bytes(a.size)} · ${fmtTime(a.mtime)}</div>` +
    `<a class="btn tiny" href="/api/download/artifact/${encodeURIComponent(a.name)}">Download</a></div>`
  ).join('') + '</div>');
}

function renderStatus(d) {
  state.data = d;
  setText($('subtitle'), `${d.server.hostname} · up ${dur(d.server.uptime_sec)} · refreshed ${new Date().toLocaleTimeString()}`);
  const live = $('liveBadge');
  if (d.current) {
    live.className = 'live-pill running';
    setText($('liveText'), 'LIVE · ACTION RUNNING');
  } else {
    live.className = 'live-pill idle';
    setText($('liveText'), 'LIVE · IDLE');
  }
  $('publicLink').textContent = d.server.public_url;
  $('publicLink').href = d.server.public_url;
  renderPresetState(d);
  renderCurrent(d);
  renderStats(d);
  renderProcesses(d);
  renderGit(d);
  renderActions();
  renderArtifacts(d);
  if (currentLogId) updateLogMetaFromState();
}

async function refresh() {
  if (state.refreshing) { state.refreshQueued = true; return; }
  state.refreshing = true;
  try {
    const r = await fetch('/api/status', { cache: 'no-store' });
    if (!r.ok) throw new Error('HTTP ' + r.status);
    const d = await r.json();
    renderStatus(d);
  } catch (e) {
    const live = $('liveBadge');
    live.className = 'live-pill failed';
    setText($('liveText'), 'DISCONNECTED');
  } finally {
    state.refreshing = false;
    if (state.refreshQueued) {
      state.refreshQueued = false;
      refresh();
    }
  }
}

function findActionById(id) {
  const d = state.data;
  if (!d) return null;
  if (d.current && String(d.current.action.id) === String(id)) return d.current.action;
  if (d.last_action && String(d.last_action.id) === String(id)) return d.last_action;
  return (d.actions || []).find(a => String(a.id) === String(id)) || null;
}

function updateLogMetaFromState() {
  if (!currentLogId) return;
  const a = findActionById(currentLogId);
  if (a) setText($('logMeta'), `#${a.id} · ${a.status} · ${bytes(a.log_size)} · ${a.kind}`);
}

function openLog(id, name) {
  currentLogId = String(id);
  setText($('logTitle'), 'Log #' + id + (name ? ' · ' + name : ''));
  setText($('logMeta'), 'loading…');
  $('logDownload').href = '/api/log/' + encodeURIComponent(id) + '?download=1';
  $('logModal').classList.add('open');
  $('logModal').setAttribute('aria-hidden', 'false');
  document.body.classList.add('modal-open');
  logTerminal.reset('Loading log…', true);
  loadLog();
  if (currentLogTimer) clearInterval(currentLogTimer);
  currentLogTimer = setInterval(loadLog, 1800);
}

async function loadLog() {
  if (!currentLogId) return;
  const id = currentLogId;
  try {
    const r = await fetch('/api/log/' + encodeURIComponent(id) + '?tail=2000', { cache: 'no-store' });
    if (!r.ok) throw new Error('HTTP ' + r.status);
    const text = await r.text();
    if (currentLogId !== id) return;
    logTerminal.update(text);
    updateLogMetaFromState();
  } catch (e) {
    if (currentLogId === id && (!logTerminal.hasContent || logTerminal.lastText === 'Loading log…')) {
      logTerminal.reset('Failed to load log: ' + e.message, true);
    }
  }
}

function closeLog() {
  if (currentLogTimer) clearInterval(currentLogTimer);
  currentLogTimer = null;
  currentLogId = null;
  $('logModal').classList.remove('open');
  $('logModal').setAttribute('aria-hidden', 'true');
  if (!$('confirmModal').classList.contains('open')) document.body.classList.remove('modal-open');
}

function openConfirm({ eyebrow, title, text, okLabel, danger, onOk }) {
  setText($('confirmEyebrow'), eyebrow || 'Confirm action');
  setText($('confirmTitle'), title || 'Are you sure?');
  setText($('confirmText'), text || '');
  setText($('confirmOk'), okLabel || 'Confirm');
  $('confirmOk').className = 'btn ' + (danger ? 'danger' : 'primary');
  confirmCallback = onOk;
  $('confirmModal').classList.add('open');
  $('confirmModal').setAttribute('aria-hidden', 'false');
  document.body.classList.add('modal-open');
  setTimeout(() => $('confirmCancel').focus(), 30);
}

function closeConfirm(confirmed) {
  const fn = confirmCallback;
  confirmCallback = null;
  $('confirmModal').classList.remove('open');
  $('confirmModal').setAttribute('aria-hidden', 'true');
  if (!$('logModal').classList.contains('open')) document.body.classList.remove('modal-open');
  if (confirmed && fn) fn();
}

function downloadActionLog() {
  const a = state.displayedAction;
  if (!a) return;
  const link = document.createElement('a');
  link.href = '/api/log/' + encodeURIComponent(a.id) + '?download=1';
  link.download = '';
  document.body.appendChild(link);
  link.click();
  link.remove();
}

$('presetButtons').addEventListener('click', e => {
  const btn = e.target.closest('[data-preset]');
  if (!btn || btn.disabled || !state.data) return;
  const p = (state.data.presets || []).find(x => x.id === btn.dataset.preset);
  if (!p) return;
  openConfirm({
    eyebrow: p.kind + ' preset',
    title: 'Run ' + p.name + '?',
    text: p.description + '\n\n' + p.confirm,
    okLabel: 'Start',
    danger: !!p.danger,
    onOk: async () => {
      try {
        await postJSON('/api/action/run', { preset: p.id });
        toast('Started: ' + p.name, 'success');
        await refresh();
      } catch (err) {
        toast(err.message, 'error');
      }
    },
  });
});

$('stopBtn').addEventListener('click', () => {
  const cur = state.data && state.data.current;
  if (!cur) return;
  openConfirm({
    eyebrow: 'Danger zone',
    title: 'Stop action #' + cur.action.id + '?',
    text: 'This sends SIGTERM to the action wrapper and its process group, then marks the action interrupted.',
    okLabel: 'Stop action',
    danger: true,
    onOk: async () => {
      try {
        await postJSON('/api/action/stop', {});
        toast('Action stopped', 'warn');
        await refresh();
      } catch (err) {
        toast(err.message, 'error');
      }
    },
  });
});

$('refreshBtn').addEventListener('click', async () => {
  const btn = $('refreshBtn');
  if (btn.disabled) return;
  btn.disabled = true;
  btn.classList.add('spin');
  try {
    await postJSON('/api/refresh', {});
    toast('Telemetry refreshed', 'success');
    await refresh();
  } catch (err) {
    toast(err.message, 'error');
  } finally {
    btn.disabled = false;
    btn.classList.remove('spin');
  }
});

$('liveOpenLogBtn').addEventListener('click', () => {
  const a = state.displayedAction;
  if (a) openLog(a.id, a.name);
});
$('liveDownloadBtn').addEventListener('click', downloadActionLog);

$('actionsBody').addEventListener('click', e => {
  const btn = e.target.closest('[data-log-id]');
  if (!btn) return;
  openLog(btn.dataset.logId, btn.dataset.logName || '');
});

$('actionSearch').addEventListener('input', e => {
  state.query = String(e.target.value || '').trim();
  renderActions();
});
$('actionFilter').addEventListener('change', e => {
  state.filter = e.target.value || 'all';
  renderActions();
});

$('logCloseBtn').addEventListener('click', closeLog);
$('logModal').addEventListener('click', e => { if (e.target.id === 'logModal') closeLog(); });
$('confirmCancel').addEventListener('click', () => closeConfirm(false));
$('confirmOk').addEventListener('click', () => closeConfirm(true));
$('confirmModal').addEventListener('click', e => { if (e.target.id === 'confirmModal') closeConfirm(false); });
document.addEventListener('keydown', e => {
  if (e.key !== 'Escape') return;
  if ($('confirmModal').classList.contains('open')) closeConfirm(false);
  else if ($('logModal').classList.contains('open')) closeLog();
});

refresh();
setInterval(refresh, 2500);
