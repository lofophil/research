'use strict';
/* AI Paper. Talks to paper_ui.py through the WebView2 host (one JSON request per message). */
let D = null, page = 'home', runId = '', detailData = null, docTab = 0, seq = 0, picked = '', view = 'plan', pdfPage = 0;
let conns = null, lastView = '', putNote = '', composing = false, newRefs = [], doctorResult = null;
const pending = new Map(), pictures = new Map();
const $ = s => document.querySelector(s);
const esc = v => String(v ?? '').replace(/[&<>"']/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]));
const when = t => esc(String(t || '').slice(5, 16).replace('T', ' '));
const STATUS = {QUEUED: '准备开始', RUNNING: '进行中', WAITING_H1: '等你确认方案', WAITING_H2: '等你验收论文', PAUSED: '已暂停', BLOCKED: '需要你决定', ACCEPTED: '已验收', CANCELLED: '已终止'};
const STEP = {pending: '等待中', running: '进行中', done: '完成', revise: '要求修改', blocked: '需要你决定', need: '等账号或文件', waiting: '等你', hold: '等额度'};
const EXEC = {claude: 'Claude Code', codex: 'Codex', local: '本机程序'};
const PUB = {PENDING: '等待执行', SENDING: '发布中', SUBMITTED: '已提交，待核对上线', ONLINE: '已上线', FAILED: '失败，可重试', UNKNOWN: '结果未知，请先核对', DRYRUN: '演练'};
const EFFORTS = [['', '默认（xhigh）'], ['high', 'high'], ['xhigh', 'xhigh'], ['max', 'max（最深，最耗额度）']];

const host = window.chrome && window.chrome.webview;
function request(q) {
  return new Promise((resolve, reject) => {
    const req = ++seq;
    pending.set(req, {resolve, reject});
    const msg = {...q, req};
    if (host) host.postMessage(msg); else setTimeout(() => window.mockReply(msg), 30);
  });
}

function onReply(r) {
  const p = pending.get(r.req);
  if (!p) return;
  pending.delete(r.req);
  if (r.error) { toast(r.error, true); p.reject(new Error(r.error)); } else p.resolve(r);
}

function toast(text, err) {
  const t = $('#toast'); t.textContent = text; t.className = 'show' + (err ? ' err' : '');
  clearTimeout(toast.h); toast.h = setTimeout(() => t.className = '', err ? 6000 : 2600);
}
if (host) host.addEventListener('message', e => onReply(e.data));
else { const s = document.createElement('script'); s.src = 'mock.js'; s.onload = () => load(); document.head.appendChild(s); }
window.onReply = onReply;

async function act(q, then) {
  try { const r = await request(q); if (r.message) toast(r.message); if (then) await then(r); await load(); return r; }
  catch (e) { return null; }
}
async function load(quiet) {
  const at = page + runId;
  try {
    const d = await request({cmd: 'state'});
    if (page === 'run' && runId) { const r = await request({cmd: 'run', id: runId}); if (at === page + runId) detailData = r; }
    D = d;
  } catch (e) { if (page === 'run' && !detailData) page = 'home'; return; }
  const now = JSON.stringify([D, page === 'run' ? detailData : 0], (k, v) => k === 'req' || k === 'updated' || k === 'heartbeat' ? undefined : v);
  if (quiet && now === lastView) return;   // nothing new: leave the page and what Phil is typing alone
  lastView = now;
  render();
  document.body.dataset.ready = 'yes';
}
function go(p, id) {
  page = p; $('#content').scrollTop = 0;
  if (id !== undefined) { runId = id; docTab = 0; picked = ''; view = 'plan'; pdfPage = 0; }
  if (p === 'run') detailData = null;
  render(); if (p === 'run') load();
}
window.go = go;

const needsPhil = r => ['WAITING_H1', 'WAITING_H2', 'BLOCKED'].includes(r.status) || (r.todo || []).length > 0 || r.key_alert > 0;
const statusText = r => r.status === 'PAUSED' && r.resume_at ? (r.waiting_for === 'network' ? '等网站恢复，' : '等额度恢复，') + when(r.resume_at) + ' 自动继续' : r.status === 'PAUSED' && (Array.isArray(r.need) ? r.need.length : r.need) ? '等你提供账号或文件' : STATUS[r.status];

function keepForm(draw) {   // redrawing must not lose what Phil typed, opened or scrolled to
  const key = page + runId, same = keepForm.key === key, old = {}, open = {};
  if (same) {
    document.querySelectorAll('#content [id]').forEach(e => { if (e.matches('input,select:not([data-pick]),textarea')) old[e.id] = ['checkbox', 'radio'].includes(e.type) ? e.checked : e.value; });
    document.querySelectorAll('#content details[id]').forEach(d => open[d.id] = d.open);
  }
  const f = document.activeElement, at = same && f && f.id && f.matches('textarea') ? [f.id, f.selectionStart, f.selectionEnd, f.scrollTop] : null;
  const top = $('#content').scrollTop, tab = view + docTab, docTop = same && keepForm.tab === tab && $('#content .doc') ? $('#content .doc').scrollTop : 0;
  draw();
  for (const [id, v] of Object.entries(old)) { const e = document.getElementById(id); if (e) { if (['checkbox', 'radio'].includes(e.type)) e.checked = v; else if (e.tagName !== 'SELECT' || [...e.options].some(o => o.value === v)) e.value = v; } }
  for (const [id, v] of Object.entries(open)) { const d = document.getElementById(id); if (d) d.open = v; }
  if ($('#content .doc')) $('#content .doc').scrollTop = docTop;
  if (same) $('#content').scrollTop = top;
  const talk = $('#talk'); if (talk) talk.scrollTop = talk.scrollHeight;
  if (at && document.getElementById(at[0])) { const e = document.getElementById(at[0]); e.focus({preventScroll: true}); e.setSelectionRange(at[1], at[2]); e.scrollTop = at[3]; }
  keepForm.key = key; keepForm.tab = tab;
}
function render() {
  if (!D) return;
  const nav = [['home', '首页'], ['roles', '角色'], ['accounts', '数据账号'], ['settings', '设置']], w = D.runs.filter(needsPhil).length;
  $('#side').innerHTML = `<div class="brand">AI Paper<span>科研论文工作流</span></div>` +
    nav.map(([k, t]) => `<button data-go="${k}" class="${page === k || (page === 'run' && k === 'home') ? 'on' : ''}">${t}${k === 'home' && w ? `<span class="count">${w}</span>` : ''}</button>`).join('') +
    `<div class="foot">版本 ${esc(D.version)}<br>你只需要确认方案（H1）和验收论文（H2）。过程中可以随时写意见。</div>`;
  const u = D.usage;
  $('#bar').innerHTML = `<div class="title">${{home: '首页', roles: '角色', accounts: '数据账号', settings: '设置', run: '论文任务'}[page]}</div><span class="small muted">最近 ${D.window} 小时：Claude ${u.claude.window} 次 · Codex ${u.codex.window} 次</span><button data-act="refresh">刷新</button>`;
  keepForm(() => { $('#content').innerHTML = ({home, roles: roleList, accounts: accountsPage, settings: settingsPage, run: runPage})[page](); });
  showPictures();
}
async function showPictures() {   // figures and PDF pages arrive one by one
  for (const img of document.querySelectorAll('#content img[data-path]')) {
    const id = runId, key = [id, img.dataset.path, img.dataset.page || '', img.dataset.mark || ''].join('|');
    if (!pictures.has(key)) {
      if (pictures.size > 60) pictures.clear();
      pictures.set(key, request({cmd: 'picture', id, path: img.dataset.path, page: +img.dataset.page || 0}).then(r => r.data).catch(() => { pictures.delete(key); return ''; }));
    }
    const data = await pictures.get(key);
    if (data && img.isConnected) img.src = data;
  }
}

/* ---------------------------------------------------------------- home */
function home() {
  const w = D.runs.filter(needsPhil), live = D.runs.filter(r => !needsPhil(r) && r.status !== 'ACCEPTED'), done = D.runs.filter(r => r.status === 'ACCEPTED' && !needsPhil(r));
  const list = (title, rows) => rows.length ? `<h2>${title}</h2><div class="card list">${rows.map(item).join('')}</div>` : '';
  return `<div class="hero"><h1>写下你的研究问题</h1>
    <p>AI 先查文献、核查数据，写出一份方案给你确认。之后数据、文献、实验和写作同时推进，最后把论文交给你验收。</p>
    <textarea id="direction" maxlength="3000" placeholder="例：研究 2015–2024 年新南威尔士州 MODIS 与 SEED 植被指数产品的一致性差异，产出一篇可投稿到 Remote Sensing 的英文论文。"></textarea>
    <div class="opts"><div><label>项目</label><select id="project">${D.projects.map(p => `<option value="${esc(p.id)}">${esc(p.name)} · ${esc(p.id.split('/')[1])}</option>`).join('')}<option value="__new">＋ 新建项目…</option></select></div>
      <div><label>新项目名称（选择“新建项目”时填写）</label><input id="newProject" maxlength="60" placeholder="例：NSW 植被指数对比"></div>
      <button class="primary" data-act="create" style="height:38px">开始</button></div>
      <div class="row" style="margin-top:10px"><button data-act="pickRefs">添加参考资料</button><span class="small">${newRefs.length ? newRefs.map((f, i) => `${esc(f.split(/[\\/]/).pop())} <a data-act="dropRef" data-i="${i}" style="color:#fff;text-decoration:underline">移除</a>`).join('　') : '可选：论文、已有方案。AI 会先读再写，内容会发送给订阅模型。'}</span></div></div>
    ${D.moving.length ? `<h2>正在转入</h2>${D.moving.map(m => `<div class="card"><b>${esc(m.direction)}</b><p class="small muted">${esc(m.id)} · 旧平台做完手上的步骤后自动转到这里继续，不用操作。</p></div>`).join('')}` : ''}${list('等你处理', w)}${list('进行中', live)}${list('已完成', done)}${D.runs.length + D.moving.length ? '' : '<div class="card empty">还没有论文任务</div>'}`;
}
function item(r) {
  const line = r.key_alert ? '有数据密钥需要重新绑定' : r.todo.length ? '等你：' + r.todo.join('、') : r.now.length ? '正在做：' + r.now.join('、') : '';
  return `<div class="item" data-run="${esc(r.id)}"><span class="tag R">第 ${r.version} 版</span>
    <div><b>${esc(r.direction)}</b><div class="small muted">${esc(r.project_name)} · 创建 ${when(r.created)} · ${r.done}/${r.total} 步${line ? ' · ' + esc(line) : ''}</div>
    ${r.error && !r.todo.length ? `<div class="small" style="color:var(--warn)">${esc(r.error.slice(0, 200))}</div>` : ''}<div class="progress"><i style="width:${Math.round(100 * r.done / r.total)}%"></i></div></div>
    <span class="st ${r.status}">${statusText(r)}</span></div>`;
}

/* ---------------------------------------------------------------- one paper */
const look = x => x.status === 'pending' && x.hold ? 'hold' : x.status || 'pending';
function box(x) {
  const k = look(x), a = x.acting, model = m => m ? ' · ' + esc(m) : '';
  const line = k === 'running' ? (a ? `${esc(a.role)} · ${EXEC[a.provider]}${model(a.model)} · 从 ${esc((a.since || x.started || '').slice(11, 16))} 开始` : '本机程序正在执行')
    : k === 'hold' ? `${x.hold.kind === 'network' ? '等网站恢复' : '等额度恢复'}，${when(x.hold.until)} 继续` : k === 'done' ? esc(x.role ? `${x.role} · ${EXEC[x.provider] || ''}` : x.kind === 'gate' ? '已确认' : '本机程序')
    : k === 'pending' ? (x.waits.length ? '等：' + esc(x.waits.join('、')) : '排队，马上开始') : esc(STEP[k]);
  const dirs = (x.folders || []).filter(f => f.ready).map(f => `<button class="dir" data-open="${esc(f.path)}" title="打开文件夹 ${esc(f.path)}">📂 ${esc(f.name)}</button>`).join('');
  return `<div class="cell"><button class="box ${k} ${picked === x.id ? 'on' : ''}" data-step="${esc(x.id)}"><b>${esc(x.title)}</b>${x.attempts > 1 && k !== 'done' ? ` <span class="who">第 ${x.attempts} 次</span>` : ''}<div class="who">${line}</div></button>${dirs ? `<div class="dirs">${dirs}</div>` : ''}</div>`;
}
function stepDetail(x) {
  const k = look(x), v = x.verdict;
  return `<div class="card" style="margin-top:10px"><div class="row spread"><h3>${esc(x.title)} <span class="small muted">${esc(x.role || '')} ${esc(x.role_name)}</span></h3><div class="row"><span class="st ${k}">${STEP[k]}</span><a data-step="">收起</a></div></div>
    <p class="small muted">${x.after.length ? '需要先完成：' + esc(x.after.join('、')) : '一开始就可以做'}${x.will ? ` · 将由 ${EXEC[x.will]}${x.will_model ? ' · ' + esc(x.will_model) : '（最强模型）'} 执行` : ''}${x.provider ? ` · 由 ${EXEC[x.provider] || esc(x.provider)}${x.model ? ' · ' + esc(x.model) : ''} 完成` : ''}${x.seconds ? ` · ${Math.max(1, Math.round(x.seconds / 60))} 分钟` : ''}</p>
    ${x.hold ? `<p class="small">${esc(x.hold.why)}</p>` : ''}${x.summary ? `<p class="small" style="white-space:pre-line">${esc(x.summary)}</p>` : ''}${x.before && x.status !== 'done' ? `<p class="small muted">上一版：${esc(x.before)}</p>` : ''}
    ${x.check ? `<p class="small">${EXEC[x.check.provider] || 'Claude Code'} 复核：${x.check.verdict === 'pass' ? '✅ 通过' : '↩ 要求修改'} · ${esc(x.check.summary)}</p>` : ''}
    ${v ? `<p class="small">${v.verdict === 'pass' ? '✅ 通过' : '↩ 要求修改'}${v.score != null ? ' · ' + esc(v.score) + '/10' : ''} · ${esc(v.summary)}</p>${(v.issues || []).slice(0, 12).map(i => `<div class="issue ${esc(i.severity)}">${esc(i.detail)}</div>`).join('')}` : ''}
    ${x.status !== 'done' ? (x.problems || []).slice(0, 6).map(p => `<div class="issue blocker">${esc(p)}</div>`).join('') : ''}
    ${(x.folders || []).length ? `<div class="places"><b class="small">结果文件夹</b>${x.folders.map(f => `<div class="row small"><span class="tag">${esc(f.name)}</span><span class="path">${esc(f.path)}</span>${f.ready ? `<button data-open="${esc(f.path)}">打开</button>` : '<span class="muted">还没有结果</span>'}</div>`).join('')}</div>` : ''}
    ${x.files.length ? `<div class="step"><div></div><div class="files">${x.files.map(o => `<a data-file="${esc(o)}">${esc(o.split('/').slice(-2).join('/'))}</a>`).join('')}${x.more ? `<span class="small muted">另有 ${x.more} 个</span>` : ''}</div></div>` : ''}</div>`;
}
function runPage() {
  if (!detailData) return '<p class="muted">正在读取…</p>';
  const {run: s, steps, phases} = detailData, final = ['ACCEPTED', 'CANCELLED'].includes(s.status), at = steps.find(x => x.id === picked), b = [];
  if (s.alive && !s.pause) b.push('<button data-act="pause">做完手上的再暂停</button><button data-act="pauseNow">立即暂停</button>');
  if (s.alive && s.pause) b.push('<span class="small muted">正在暂停…</span>');
  if (!s.alive && ['PAUSED', 'QUEUED', 'RUNNING'].includes(s.status)) b.push(`<button class="primary" data-act="resume">${s.resume_at ? '立即继续' : '继续'}</button>`);
  if (!final) b.push(`<button class="danger" data-act="cancel">${s.revising ? '放弃修订' : '终止'}</button>`);
  b.push('<button data-act="openProject">打开项目目录</button>');
  const need = steps.filter(x => x.status === 'blocked').map(decideCard).join('') + ((s.need || []).length ? needCard(s) : '') + (s.download ? downloadCard(s.download) : '');
  return `<div class="card"><div class="row spread"><div style="flex:1;min-width:300px"><span class="st ${s.status}">${statusText(s)}</span>${s.version > 1 ? ` <span class="tag">第 ${s.version} 版${s.revising ? '（修订中，已发布的版本仍在线）' : ''}</span>` : ''}
    <h1 style="margin-top:8px">${esc(s.direction.slice(0, 160))}</h1><p class="small muted">${esc(s.id)} · ${esc(s.project_name)} · AI 调用 ${s.usage.calls} 次（${s.cap >= 1e6 ? "不限次数" : "上限 " + s.cap}）</p></div><div class="row">${b.join('')}</div></div>
    ${s.status === 'PAUSED' && s.error && !need ? `<p class="small" style="color:var(--warn)">${esc(s.error)}</p>` : ''}
    <p class="small"><b>参考资料</b> ${(s.references || []).map(r => esc(r.name)).join('、') || '<span class="muted">未添加</span>'} ${final ? '' : '<a data-act="addRefs">添加</a>'}</p></div>
    ${need}${s.status === 'WAITING_H1' || steps.some(x => x.id === 'H1' && x.status === 'waiting') ? planCard(s) : ''}${s.status === 'WAITING_H2' ? paperCard(s) : ''}${s.status === 'ACCEPTED' ? acceptedCard(s) : ''}
    <div class="card" style="margin-top:14px"><div class="row spread"><h3>进度</h3><span class="small muted">同一列里没有互相等待的步骤会同时进行。点一步看详情，点 📂 打开这一步的结果文件夹。</span></div>
      <div class="lanes" style="margin-top:8px">${Object.entries(phases).map(([k, t]) => `<div class="lane"><h4>${k} ${esc(t)}</h4>${steps.filter(x => String(x.phase) === k).map(box).join('')}</div>`).join('')}</div>${at ? stepDetail(at) : ''}</div>
    ${final ? '' : (s.status.startsWith('WAITING') ? '' : commentCard()) + talkCard(s)}
    ${(s.open_issues || []).length ? `<div class="card" style="margin-top:14px"><details id="issues"><summary>遗留问题 ${s.open_issues.length} 项</summary>${s.open_issues.map(i => `<div class="issue ${esc(i.severity)}">[${esc((steps.find(x => x.id === i.step) || {}).title || i.step)}] ${esc(i.detail)}</div>`).join('')}</details></div>` : ''}
    ${(s.decisions || []).length ? `<div class="card" style="margin-top:14px"><details id="decisions"><summary>你的决定和意见 ${s.decisions.length} 条</summary>${s.decisions.slice().reverse().map(d => `<p class="small" style="white-space:pre-line"><span class="muted">${when(d.time)} ${esc(d.gate)}</span> ${esc(d.note || '同意')}</p>`).join('')}</details></div>` : ''}
    <div class="card" style="margin-top:14px"><details id="history"><summary>运行记录</summary><div class="log" style="margin-top:8px">${s.history.slice().reverse().map(h => `<div><span class="muted">${when(h.time)}</span> ${esc(h.text)}</div>`).join('')}</div></details></div>`;
}
const para = t => esc(t).replace(/([。；？！])\s*(?=(?:[A-D](?:（[^）]{1,6}）)?|\d)\s*[：:.．、])/g, '$1\n');   // options and numbered questions on their own lines
function decideCard(x) {
  const id = 'note-' + x.id;
  return `<div class="card blocked" style="margin-top:14px"><h3>${x.ask.kind === 'question' ? '需要你决定' : '需要你处理'} · ${esc(x.title)}</h3><p style="white-space:pre-line">${para(x.ask.text)}</p>
    ${x.ask.cause ? `<details id="why-${esc(x.id)}"><summary class="small">为什么停下</summary><p class="small" style="white-space:pre-line">${esc(x.ask.cause)}</p></details>` : ''}
    <p class="small muted">不受影响的步骤会继续做。</p><label>你的意见（R6 先读懂，再安排从哪里继续）</label><textarea id="${esc(id)}" maxlength="4000" placeholder="例：选 A，……"></textarea>
    <div class="row spread" style="margin-top:8px"><div class="row"><button data-act="retryStep" data-id="${esc(x.id)}">不写意见，重新执行</button><button data-act="acceptStep" data-id="${esc(x.id)}">带着问题继续</button></div>
    <button class="primary" data-act="decide" data-id="${esc(x.id)}">提交意见并继续</button></div></div>`;
}
const restartList = (id, first) => `<select id="${id}" style="width:auto">${first ? `<option value="">${first}</option>` : ''}${detailData.redo.map(o => `<option value="${esc(o.id)}">${esc(o.title)}（${esc(o.role)}）</option>`).join('')}</select>`;
function commentCard() {
  return `<div class="card" style="margin-top:14px"><h3>随时写意见</h3><p class="small muted">不用等到停下来。默认之后开始的步骤都会看到；要改已经做过的内容，就选从哪一步重做，只有受影响的步骤会重做。</p>
    <textarea id="comment" maxlength="4000" style="min-height:64px" placeholder="例：主图改用色盲友好的配色。"></textarea>
    <div class="row end" style="margin-top:8px">${restartList('commentStep', '不重做，之后的步骤参考')}<button class="primary" data-act="comment">提交意见</button></div></div>`;
}
const tabs = docs => docs.length ? `<div class="tabs">${docs.map((d, i) => `<button class="${i === docTab ? 'on' : ''}" data-tab="${i}">${esc(d.title)}</button>`).join('')}</div><div class="doc">${esc((docs[docTab] || docs[0]).text || '（空）')}</div>` : '';
function planCard(s) {
  const d = detailData.decisions || [];
  return `<div class="card gate" style="margin-top:14px"><h3>H1 · 确认方案</h3><p class="small muted">确认后不再逐步打断你。拿不准可以先在下面和 AI 讨论。</p>${tabs(detailData.docs || [])}
    ${d.length ? `<h3 style="margin-top:14px">请逐项选择（${d.length} 项）</h3>${d.map(q => `<div class="choice"><b>${esc(q.id)} ${esc(q.question)}</b>${q.why ? `<p class="small muted">${esc(q.why)}</p>` : ''}
      ${q.options.map((o, i) => `<label><input type="radio" class="pick" id="dec-${esc(q.id)}-${i}" name="dec-${esc(q.id)}" data-d="${esc(q.id)}" value="${esc(o.id)}" ${String(o.id) === String(q.recommend) ? 'checked' : ''}><span>${esc(o.id)}：${esc(o.text)}${String(o.id) === String(q.recommend) ? ' <span class="tag">推荐</span>' : ''}</span></label>`).join('')}</div>`).join('')}` : ''}
    <label>你的意见（退回时必填；批准时可选，会交给后面所有步骤）</label><textarea id="note" maxlength="4000"></textarea>
    <div class="row spread" style="margin-top:10px"><div class="row"><span class="small muted">退回后修改：</span>${restartList('restart')}<button data-act="reject" data-gate="H1">退回修改</button></div>
    <button class="primary" data-act="approve" data-gate="H1">同意方案，开始执行</button></div></div>`;
}
function product() {
  const p = detailData.pdf, f = detailData.figures || [], t = [['paper', '论文'], ['figures', `图表 ${f.length}`], ['docs', '审查与核对']], v = t.some(x => x[0] === view) ? view : 'paper';
  const turn = p && p.pages ? `<div class="row spread" style="margin:8px 0"><button data-act="page" data-by="-1" ${pdfPage < 1 ? 'disabled' : ''}>上一页</button><span class="small">第 ${pdfPage + 1} / ${p.pages} 页</span><button data-act="page" data-by="1" ${pdfPage >= p.pages - 1 ? 'disabled' : ''}>下一页</button></div>` : '';
  return `<div class="tabs">${t.map(([k, n]) => `<button class="${v === k ? 'on' : ''}" data-view="${k}">${n}</button>`).join('')}</div>` +
    (v === 'paper' ? (p ? `<div class="paper">${turn}${p.pages ? `<img alt="论文第 ${pdfPage + 1} 页" data-path="${esc(p.path)}" data-page="${pdfPage}" data-mark="${p.mark}">${turn}` : '<p class="small">PDF 无法在这里显示，请用下面的链接打开。</p>'}<p class="small"><a data-act="openPdf">用系统阅读器打开 PDF</a> · <a data-open="${esc(p.path.split('/').slice(0, -1).join('/'))}">打开论文文件夹（DOCX、源稿）</a></p></div>` : '<p class="muted">没有找到论文 PDF</p>')
      : v === 'figures' ? `<div class="figs" style="margin-top:10px">${f.map(x => `<div><img alt="${esc(x.split('/').pop())}" data-path="${esc(x)}"><p class="small muted">${esc(x.split('/').pop())}</p></div>`).join('') || '<p class="muted">没有图表</p>'}</div>` : tabs(detailData.docs || []));
}
function paperCard(s) {
  return `<div class="card gate" style="margin-top:14px"><h3>H2 · 验收论文</h3><p class="small muted">候选成品共 ${detailData.manifest || 0} 个文件。验收后归档到 11_Products，只发布你勾选的内容。</p>${product()}${publishChoice()}
    <label>你的意见（退回时必填）</label><textarea id="note" maxlength="4000"></textarea>
    <div class="row spread" style="margin-top:10px"><div class="row"><span class="small muted">退回后从这一步修改：</span>${restartList('restart', '请选择')}<button data-act="reject" data-gate="H2">退回修改</button></div>
    <button class="primary" data-act="approve" data-gate="H2">验收通过，归档并发布所选内容</button></div></div>`;
}
function publishChoice() {
  return `<h3 style="margin-top:14px">发布（勾选即同意公开；不勾选只归档）</h3>${Object.entries(detailData.preview || {}).map(([c, v]) => `<div class="card" style="margin-top:6px;padding:8px 12px"><label style="margin:0;color:var(--ink)"><input type="checkbox" class="chan" id="ch-${c}" value="${c}" style="width:auto" ${v.problem ? 'disabled' : ''}> <b>${esc(v.name)}</b>
      ${v.problem ? `<span class="small" style="color:var(--warn)">暂不可发布：${esc(v.problem)}</span>` : `<span class="small muted">${v.files.length} 个文件 → ${esc(v.url)}${v.replaces ? '（替换现有版本）' : ''}</span>`}</label>
      ${v.card ? `<p class="small">列表显示：<b>${esc(v.card.title_zh)}</b> ${esc(v.card.summary_zh)}<br><b>${esc(v.card.title_en)}</b> ${esc(v.card.summary_en)}</p>` : ''}
      ${v.problem ? '' : `<details id="pub-${c}"><summary class="small">查看将公开的文件</summary>${v.files.slice(0, 80).map(f => `<p class="small">${esc(f.dest)} <span class="muted">← ${esc(f.path)}</span></p>`).join('')}${v.files.length > 80 ? `<p class="small muted">另有 ${v.files.length - 80} 个文件</p>` : ''}</details>`}</div>`).join('')}`;
}
function acceptedCard(s) {
  const cs = Object.entries((s.publish || {}).channels || {}), redo = cs.some(([, c]) => ['PENDING', 'FAILED'].includes(c.state)), m = ((s.publish || {}).metrics || []).slice(-1)[0];
  return `${cs.length ? `<div class="card" style="margin-top:14px"><div class="row spread"><h3>发布</h3>${redo ? '<button data-act="publishAgain">执行未完成的发布</button>' : ''}</div><table>${cs.map(([k, c]) => `<tr><td><b>${esc(c.name)}</b></td><td>${PUB[c.state] || esc(c.state)}${c.error ? `<div class="issue">${esc(c.error)}</div>` : ''}${c.state === 'UNKNOWN' ? `<div class="row"><button data-act="resolve" data-ch="${k}" data-ok="1">网上已有，标记为已提交</button><button data-act="resolve" data-ch="${k}">网上没有，允许重试</button></div>` : ''}</td><td class="small">${esc(c.url || '')}</td></tr>`).join('')}</table>
      ${m && m.repo_views_14d != null ? `<p class="small muted">代码库 14 天浏览 ${m.repo_views_14d} 次</p>` : ''}</div>` : ''}
    <div class="card" style="margin-top:14px"><h3>成品</h3>${product()}</div>
    <div class="card" style="margin-top:14px"><details id="reviseBox"><summary><b>修订这篇论文</b> <span class="small muted">发现错误或需要补充时使用</span></summary>
      <p class="small muted" style="margin-top:8px">这一步和受影响的步骤会重做，然后再请你验收。${s.online.length ? '验收前，现有版本一直在线。' : ''}只改网页或简介，选「网页和代码库」。</p>
      <label>要更正的内容</label><textarea id="note" maxlength="4000"></textarea><div class="row end" style="margin-top:8px">${restartList('restart', '请选择从哪一步开始')}<button class="primary" data-act="revise">开始修订</button></div></details></div>`;
}
function talkCard(s) {
  const all = s.discussion || [], last = all.map(m => !!m.proposal).lastIndexOf(true);
  return `<div class="card" style="margin-top:14px"><h3>和 AI 讨论</h3><p class="small muted">可以提问或说想法。AI 只读不改文件，每次占用 1 次额度。谈定后点「放入我的意见」再提交。</p>
    ${all.length || s.talking ? `<div id="talk">${all.map((m, i) => `<div class="msg ${esc(m.by)}"><div class="small muted">${m.by === 'phil' ? '你' : m.by === 'error' ? '未能回答' : esc(EXEC[m.by])} · ${when(m.time)}</div>${m.text ? `<div class="say">${esc(m.text)}</div>` : ''}
      ${m.proposal ? `<div class="prop"><div class="row spread"><b class="small">修改意见清单${i === last ? '（最新）' : '（较早）'}</b>${i === last ? `<button data-act="useProposal" data-i="${i}">放入我的意见</button>` : ''}</div><div class="say">${esc(m.proposal)}</div></div>` : ''}</div>`).join('')}
      ${s.talking ? '<div class="msg"><div class="small muted">AI 正在阅读并回答，通常需要 1–5 分钟，可以离开此页…</div></div>' : ''}</div>` : ''}
    <textarea id="ask" maxlength="4000" style="min-height:64px;margin-top:8px" placeholder="例：为什么用这个基线？"></textarea>
    <div class="row end" style="margin-top:8px"><span class="small muted">回答者</span><select id="askTo" style="width:auto">${['claude', 'codex'].map(p => D.settings[p] ? `<option value="${p}">${EXEC[p]}</option>` : '').join('')}</select>
      <button data-act="ask" ${s.talking ? 'disabled' : ''}>${s.talking ? '正在回答…' : '发送'}</button></div></div>`;
}

/* ---------------------------------------------------------------- roles */
const CROSSES = {off: () => '不交叉验证，只用所选平台', fix: o => `出错时由 ${o} 修改`, check: o => `完成后由 ${o} 复核`};
function roleList() {
  const ids = D.roles.map(r => r.id), changed = ids.filter(r => D.settings.role_provider[r] || D.settings.role_cross[r]).length;
  return `<div class="row spread"><p class="small muted">选完立即生效：正在执行的步骤改由新选择接着做。“最强”会随 Claude 和 Codex 更新自动换成最新模型。</p>${changed ? `<button data-act="rolesDefault">全部恢复默认（已改 ${changed} 个）</button>` : ''}</div><div class="grid g3" style="margin-top:12px">${D.roles.map(roleCard).join('')}</div>`;
}
function roleCard(r) {
  const v = D.roleViews[r.id], model = D.settings.role_provider[r.id] || '', cross = D.settings.role_cross[r.id] || '', work = D.runs.flatMap(x => x.acting).filter(a => a.role === r.id);
  const opt = (value, text, now) => `<option value="${esc(value)}" ${value === now ? 'selected' : ''}>${esc(text)}</option>`;
  const models = opt('', v.auto ? '默认：由没有制作它的平台审查' : `默认：${EXEC[v.default]} · 最强`, model) + (!model || D.modelOptions.some(o => o.value === model) ? '' : opt(model, '已不可用，请重选：' + model, model)) +
    ['claude', 'codex'].map(p => `<optgroup label="${EXEC[p]}">${D.modelOptions.filter(o => o.platform === p).map(o => opt(o.value, EXEC[p] + ' · ' + o.label, model)).join('')}</optgroup>`).join('');
  const other = EXEC[v.platform === 'codex' ? 'claude' : 'codex'];
  return `<div class="card role-card"><h3>${esc(r.id)} · ${esc(r.name)}</h3><p class="small">${esc(r.mission)}</p>${work.length ? `<p class="small"><span class="st running">正在做</span> ${esc(work.map(a => a.step).join('、'))}</p>` : ''}
    <div class="picks"><label>模型</label><select id="pick-m-${esc(r.id)}" data-pick="role_provider" data-role="${esc(r.id)}">${models}</select>
      ${v.auto ? '<label>说明</label><span class="small muted">Codex 完成的内容始终由 Claude Code 审查。</span>' : `<label>交叉验证</label><select id="pick-c-${esc(r.id)}" data-pick="role_cross" data-role="${esc(r.id)}">${opt('', '默认：' + CROSSES[v.cross](other), cross)}${Object.entries(CROSSES).map(([k, f]) => opt(k, f(other), cross)).join('')}</select>`}</div>
    <details id="role-${esc(r.id)}"><summary>职责、禁止事项与我的长期要求${D.settings.role_notes[r.id] ? '（已填写）' : ''}</summary>${r.duties.map(d => `<p class="small">· ${esc(d)}</p>`).join('')}<p class="small"><b>禁止</b></p>${r.forbidden.map(d => `<p class="small">· ${esc(d)}</p>`).join('')}
      <label>长期要求（写入该角色每次的任务说明）</label><textarea id="long-${esc(r.id)}" maxlength="1500">${esc(D.settings.role_notes[r.id] || '')}</textarea><div class="row end" style="margin-top:8px"><button data-act="saveRole" data-role="${esc(r.id)}">保存长期要求</button></div></details></div>`;
}

/* ---------------------------------------------------------------- data accounts */
const AUTHS = {bearer: '令牌（Authorization: Bearer）', basic: '用户名和密码，或以密钥作用户名', header: '请求头中的密钥', query: '网址参数中的密钥'};
function needCard(s) {
  return `<div class="card blocked" style="margin-top:14px"><h3>需要你提供数据账号或文件</h3>
    <p class="small muted">账号全部绑定后任务自动继续。注册由你本人完成，密钥只在本机弹出的窗口里填写。</p>
    ${s.need.map(n => `<div class="need"><div><b>${esc(n.name)}</b> <span class="tag">${esc(n.why.length > 20 ? '需要重新绑定' : n.why)}</span>
      ${n.kind === 'account' ? `<p class="small muted">用于 ${esc(n.files)} 个文件 · 密钥只发送给 ${esc(n.host)}</p>` : ''}
      ${n.why.length > 20 ? `<p class="small">${esc(n.why)}</p>` : ''}${n.reason ? `<p class="small">${n.kind === 'manual' ? '取得方法：' : '用途：'}${esc(n.reason)}</p>` : ''}
      ${n.new ? `<p class="small" style="color:var(--warn)">这个网站由 AI 建议，请先核对网址：${esc(n.register)}</p>` : n.hint ? `<p class="small muted">${esc(n.hint)}</p>` : ''}
      ${n.kind === 'manual' ? `<p class="small">放到项目的 <b>${esc(n.path)}</b>，然后点「已放好，继续」</p>` : ''}</div>
      <div class="row">${n.kind === 'account' ? `<button data-act="accountPage" data-id="${esc(n.id)}">打开注册页</button>${n.key_url && !n.new ? `<button data-act="accountPage" data-id="${esc(n.id)}" data-key="1">获取密钥</button>` : ''}
        ${n.new ? `<button class="primary" data-act="addSuggested" data-id="${esc(n.id)}" data-host="${esc(n.host)}">添加这个网站</button>` : `<button class="primary" data-act="bindKey" data-service="data:${esc(n.id)}">绑定密钥</button>`}`
        : `<button data-act="openRaw">打开数据目录</button><button class="primary" data-act="resume">已放好，继续</button>`}
        <button data-act="skipData" data-id="${esc(n.id)}" data-name="${esc(n.name)}">不用这部分数据</button></div></div>`).join('')}</div>`;
}

function downloadCard(d) {
  const pct = d.total ? Math.round(100 * d.done / d.total) : 0;
  const alert = (d.need || []).map(n => `<div class="need"><div><b>${esc(n.name)}</b> <span class="tag">需要重新绑定</span>
      <p class="small">${esc(n.why)}</p><p class="small muted">${esc(n.files)} 个文件在等待，其余数据继续下载。绑定后自动接着下载，不用重启任务。</p>${n.hint ? `<p class="small muted">${esc(n.hint)}</p>` : ''}</div>
      <div class="row">${n.key_url ? `<button data-act="accountPage" data-id="${esc(n.id)}" data-key="1">获取密钥</button>` : ''}<button class="primary" data-act="bindKey" data-service="data:${esc(n.id)}">绑定密钥</button></div></div>`).join('');
  return `<div class="card${alert ? ' blocked' : ''}" style="margin-top:14px">${alert ? '<h3>有密钥需要你处理</h3>' + alert : ''}<h3>正在下载数据</h3><div class="progress"><i style="width:${pct}%"></i></div>
    <p class="small" style="margin-top:8px">${d.done} / ${d.total} 个文件 · ${esc(d.gb)} GB · 平均 ${esc(d.mb_s)} MB/s${d.failed ? ` · ${d.failed} 个失败，之后自动重试` : ''}</p>
    ${d.failed && d.error ? `<p class="small muted">最近一次失败：${esc(d.error)}</p>` : ''}
    <p class="small muted">可以关闭窗口，下载会在后台继续；中断后从断点接着下载。</p></div>`;
}

function accountsPage() {
  const L = D.downloads;
  return `<p class="small muted">有些数据网站要求登录。请你自己注册，再在这里绑定密钥。密钥只保存在本机 Windows 凭据管理器，由本机下载程序使用，AI 看不到。公开数据不需要账号。</p>
    <div class="grid g2" style="margin-top:12px">${D.dataAccounts.map(a => { const soon = a.expires && !a.expired && new Date(a.expires) - Date.now() < 7 * 864e5;
      return `<div class="card"><div class="row spread"><h3>${esc(a.name)}</h3><span class="small">${!a.bound ? '⚪ 未绑定' : a.expired ? '❌ 已过期，请重新绑定' : a.problem ? '❌ 格式不对，请重新绑定' : '✅ 已绑定'}</span></div>
      ${a.use ? `<p class="small">${esc(a.use)}</p>` : ''}<p class="small muted">密钥只发送给 ${esc(a.hosts.join('、'))}${a.custom ? ' · ' + esc(AUTHS[a.auth]) + (a.param ? ' ' + esc(a.param) : '') : ''}</p>
      ${a.problem ? `<p class="small" style="color:var(--warn)">${esc(a.problem)}</p>` : ''}${a.hint ? `<p class="small muted">${esc(a.hint)}</p>` : ''}${a.expires ? `<p class="small" ${soon || a.expired ? 'style="color:var(--warn)"' : ''}>有效期至 ${esc(a.expires.slice(0, 10))}</p>` : ''}
      <div class="row" style="margin-top:8px">${a.register ? `<button data-act="accountPage" data-id="${esc(a.id)}">打开注册页</button>` : ''}${a.key_url && !a.custom ? `<button data-act="accountPage" data-id="${esc(a.id)}" data-key="1">获取密钥</button>` : ''}
        <button class="${a.bound && !a.expired && !a.problem ? '' : 'primary'}" data-act="bindKey" data-service="data:${esc(a.id)}">${a.bound ? '更换密钥' : '绑定密钥'}</button>
        ${a.custom ? `<button class="danger" data-act="removeAccount" data-id="${esc(a.id)}" data-name="${esc(a.name)}">删除网站</button>` : a.bound ? `<button class="danger" data-act="forgetKey" data-id="${esc(a.id)}" data-name="${esc(a.name)}">删除密钥</button>` : ''}</div></div>`; }).join('')}
    <div class="card"><h3>添加其他网站</h3><p class="small muted">适用于用固定密钥直接下载文件的网站。需要提交订单再等待的服务（如 Copernicus CDS、USGS M2M）暂不支持，请手动下载后放进项目的 01_Raw_Data。</p>
      <label>网站名称</label><input id="ac-name" maxlength="60"><label>下载链接的域名</label><input id="ac-host" placeholder="例：data.example.org">
      <label>登录方式（见网站的 API 说明）</label><select id="ac-auth">${Object.entries(AUTHS).map(([k, t]) => `<option value="${k}">${t}</option>`).join('')}</select>
      <label>密钥的参数名（后两种方式填写）</label><input id="ac-param" placeholder="例：X-Api-Key">
      <label>注册网址（可选）</label><input id="ac-register" placeholder="https://">
      <div class="row end" style="margin-top:8px"><button data-act="addAccount">添加</button></div></div>
    <div class="card"><h3>下载方式</h3><div class="kv"><span class="k">保存位置</span><span>各项目的 01_Raw_Data</span><span class="k">同时下载</span><span>${L.parallel} 个文件</span><span class="k">单次上限</span><span>${L.max_total_gb} GB</span><span class="k">硬盘保留</span><span>至少 ${L.min_free_gb} GB</span></div>
      <p class="small muted" style="margin-top:8px">下载在后台进行，不受步骤时限影响，中断后从断点继续。全国范围的大文件只读取研究区。上限在 agents.json → downloads 调整。</p></div></div>`;
}

function syncBox() {
  const g = D.gitSync, line = (name, r) => r ? `<p class="small">${name}：<a href="#" data-act="openSync" data-to="${name === '网站' ? 'site' : 'repo'}">${esc(r.url.replace('https://', ''))}</a> · ${r.files} 个文件，上次更新 ${r.changed} 个${r.removed ? `，删除 ${r.removed} 个` : ''}</p>${(r.skipped || []).slice(0, 5).map(x => `<p class="small muted">未覆盖：${esc(x)}</p>`).join('')}` : '';
  return `<div class="syncbox"><div class="row spread"><b>GitHub 与网站每天更新</b><label class="small"><input type="checkbox" data-act="syncOnOff" ${g.on ? 'checked' : ''}> 开启</label></div>
    <p class="small muted">只更新科研内容：把平台程序、说明文档、项目说明、代码、典型区域图表、运行记录和审核意见同步到科研代码库，并更新网站 Research 栏目的中英文页面（英文由 AI 翻译）。你在 H2 批准发布的论文会自动加入列表。软件由 AI App 更新，不在这里处理。<b>两处都是公开的。</b>原始数据和其他文件不上传。</p>
    ${g.error ? `<p class="small" style="color:var(--bad)">⚠ ${esc(g.error)}</p>` : ''}<p class="small">${g.running ? '⏳ 正在同步…' : g.last_ok ? '✅ 上次成功：' + esc(g.last_ok.slice(5, 16).replace('T', ' ')) : '还没有同步过'}${g.on ? ' · 每天更新一次，下次 ' + esc(g.next.slice(5, 16).replace('T', ' ')) : ''}</p>${(g.notes || []).map(x => `<p class="small muted">${esc(x)}</p>`).join('')}${line('科研代码库', g.repo)}${line('网站', g.site)}
    <button data-act="gitSync" ${g.ready && !g.running ? '' : 'disabled'}>立即同步</button></div>`;
}

/* ---------------------------------------------------------------- settings */
function settingsPage() {
  const s = D.settings, L = D.limits, R = doctorResult;
  return `<div class="grid g2"><div class="card"><h3>平台和额度</h3><p class="small muted">只使用已登录的 Claude Code 与 Codex 订阅，不用付费 API。</p>
    ${['claude', 'codex'].map(p => { const m = D.models[p], u = D.usage[p]; return `<div style="margin-top:10px"><label style="font-size:14px;color:var(--ink)"><input type="checkbox" id="set-${p}" style="width:auto" ${s[p] ? 'checked' : ''}> <b>${EXEC[p]}</b> ${m && m.model ? `<span class="small muted">${esc(m.last_used || m.model)} · ${esc(m.effort)}</span>` : ''}</label>
      <p class="small muted">最近 ${D.window} 小时 ${u.window} 次 · 24 小时 ${u.day} 次 · ${(u.tokens_day / 1e6).toFixed(1)} 百万 token</p></div>`; }).join('')}
    <label><input type="checkbox" id="set-switch" style="width:auto" ${s.switch ? 'checked' : ''}> 一个平台额度用尽时自动换另一个（“不交叉验证”的角色会等待所选平台恢复）</label>
    <label>推理强度（越高越慢，也越快用完额度）</label><select id="set-effort">${EFFORTS.map(([v, t]) => `<option value="${v}" ${(s.effort || '') === v ? 'selected' : ''}>${t}</option>`).join('')}</select>
    <div class="row end" style="margin-top:8px"><button class="primary" data-act="saveSettings">保存</button></div>
    <h3 style="margin-top:12px">运行限制</h3><div class="kv"><span class="k">论文任务</span><span>同时 ${L.runs} 个，其余排队</span><span class="k">AI</span><span>同时最多 ${L.agents} 个</span><span class="k">GPU</span><span>同时 ${L.gpu_slots} 个实验</span><span class="k">审查修改</span><span>最多 ${L.rounds} 轮</span><span class="k">每篇论文</span><span>${L.calls_per_run >= 1e6 ? "不限 AI 调用次数，只受订阅额度限制" : "最多 " + L.calls_per_run + " 次 AI 调用"}</span></div>
    <p class="small muted">这些设置与 AI Workflow 工作台共用；限制在 config/paper.json 中调整。</p></div>
    <div class="card"><h3>发布账号</h3><p class="small muted">密钥只保存在本机 Windows 凭据管理器，AI 看不到。</p>
      <div class="row"><span>网站 OzAtlas ${D.keys.github ? '✅ 已绑定' : '⚪ 未绑定'}</span><button data-act="bindKey" data-service="github">${D.keys.github ? '更换' : '绑定'}令牌</button></div>
      <div class="row" style="margin-top:6px"><span>科研代码库 ${D.keys.research ? '✅ 已绑定' : '⚪ 未绑定'}</span><button data-act="bindKey" data-service="research">${D.keys.research ? '更换' : '绑定'}令牌</button></div>
      <label>科研代码库（用户名/仓库名）</label><div class="row" style="flex-wrap:nowrap"><input id="repo" value="${esc(s.research_repo)}"><button data-act="repo">保存</button></div>${syncBox()}
      <button data-act="conns" style="margin-top:8px">检查连接</button>${conns ? Object.entries(conns.github.repos || {}).filter(([r]) => r !== D.publishing.app.repo).map(([r, v]) => `<p class="small">${esc(r)}：${esc(v)}</p>`).join('') : ''}</div></div>
    <div class="card" style="margin-top:14px"><div class="row spread"><h3>环境检查</h3><div class="row"><button data-act="doctor">检查工具与登录</button><button data-act="doctorLive">实测两个平台（各发一个极小任务）</button></div></div>
      ${R ? `<table>${Object.entries(R.auth).map(([k, v]) => `<tr><td>${esc(EXEC[k])}</td><td>${v.ok ? '✅' : '❌'} ${esc(v.detail)}${R.live && R.live[k] ? ' · 实测 ' + (R.live[k].ok ? '✅' : '❌ ' + esc(R.live[k].detail || '')) : ''}</td></tr>`).join('')}${Object.entries(R.tools).map(([k, v]) => `<tr><td>${esc(k)}</td><td>${v ? '✅ ' + esc(v) : '❌ 未安装'}</td></tr>`).join('')}</table>` : ''}</div>`;
}

/* ---------------------------------------------------------------- events */
const text = id => ($('#' + CSS.escape(id)) || {value: ''}).value.trim();
const clear = (...ids) => ids.forEach(id => { const e = document.getElementById(id); if (e) e.value = ''; });
async function send(t, q, ...ids) {   // one click, one request; the text stays if it fails
  t.disabled = true;
  const r = await act(q, () => clear(...ids));
  if (!r) t.disabled = false;
  return r;
}
document.addEventListener('click', async e => {
  const t = e.target.closest('[data-go],[data-act],[data-run],[data-tab],[data-view],[data-step],[data-file],[data-open]');
  if (!t) return;
  const d = t.dataset, a = d.act;
  if (d.go) return go(d.go);
  if (d.run) return go('run', d.run);
  if (d.step !== undefined) { picked = picked === d.step ? '' : d.step; return render(); }
  if (d.tab) { docTab = +d.tab; return render(); }
  if (d.view) { view = d.view; docTab = 0; return render(); }
  if (d.file) {
    if (/\.(png|jpe?g|pdf|docx)$/i.test(d.file) || !/\.(md|json|csv|txt|bib|srt|py)$/i.test(d.file)) return act({cmd: 'open', id: runId, path: d.file});
    const r = await request({cmd: 'file', id: runId, path: d.file}).catch(() => null);
    if (r) { let v = $('#fileView'); if (!v) { v = document.createElement('div'); v.id = 'fileView'; t.closest('.card').appendChild(v); } v.innerHTML = `<p class="small muted">${esc(d.file)}</p><div class="doc">${esc(r.text || '（空）')}</div>`; }
    return;
  }
  if (d.open) return act({cmd: 'open', id: runId, path: d.open});
  if (a === 'refresh') return load();
  if (a === 'create') {
    const direction = text('direction'), sel = $('#project').value;
    if (direction.length < 4) return toast('请写清研究问题', true);
    const q = {cmd: 'create', direction, refs: newRefs};
    if (sel === '__new') { q.newProject = text('newProject'); if (!q.newProject) return toast('请填写新项目名称', true); } else q.project = sel;
    t.disabled = true;
    const r = await act(q, r => { newRefs = []; clear('direction'); go('run', r.id); });
    if (!r) t.disabled = false;
    return;
  }
  if (a === 'pickRefs' || a === 'addRefs') {
    toast('请在弹出的窗口中选择文件');
    const r = await request({cmd: 'pickFiles'}).catch(() => null);
    if (!r || !r.files.length) return;
    if (a === 'addRefs') return act({cmd: 'addRefs', id: runId, files: r.files});
    newRefs = [...new Set([...newRefs, ...r.files])]; return render();
  }
  if (a === 'dropRef') { newRefs.splice(+d.i, 1); return render(); }
  if (a === 'page') { pdfPage += +d.by; return render(); }
  if (a === 'openPdf') return act({cmd: 'open', id: runId, path: detailData.pdf.path});
  if (a === 'approve') {
    const q = {cmd: 'approve', id: runId, gate: d.gate, note: text('note')};
    if (d.gate === 'H1') {
      q.choices = Object.fromEntries([...document.querySelectorAll('.pick:checked')].map(x => [x.dataset.d, x.value]));
      const open = (detailData.decisions || []).find(x => !q.choices[x.id]);
      if (open) return toast('请先选择 ' + open.id, true);
    } else {
      const chosen = [...document.querySelectorAll('.chan:checked')].map(x => x.value);
      if (chosen.length) {
        if (!confirm('将公开发布到：' + chosen.map(c => detailData.preview[c].name).join('、') + '。确认？')) return;
        q.publish = {channels: chosen};
      }
    }
    return send(t, q, 'note');
  }
  if (['reject', 'revise'].includes(a)) {
    const note = text('note'), restart = $('#restart').value;
    if (note.length < 2) return toast('请写明要改什么', true);
    if (!restart) return toast('请选择从哪一步开始', true);
    return send(t, {cmd: a, id: runId, gate: d.gate, note, restart}, 'note');
  }
  if (a === 'comment') { const note = text('comment'); if (note.length < 2) return toast('请先写下你的意见', true); return send(t, {cmd: a, id: runId, note, restart: $('#commentStep').value}, 'comment'); }
  if (a === 'decide') { const n = 'note-' + d.id, note = text(n); if (note.length < 2) return toast('请先写下你的意见', true); return send(t, {cmd: a, id: runId, step: d.id, note}, n); }
  if (a === 'retryStep') { if (text('note-' + d.id)) return toast('你已写了意见，请点「提交意见并继续」；不需要意见请先清空', true); return send(t, {cmd: 'retry', id: runId, step: d.id}); }
  if (a === 'acceptStep') return send(t, {cmd: 'accept', id: runId, step: d.id, note: text('note-' + d.id)}, 'note-' + d.id);
  if (a === 'ask') { const q = text('ask'); if (q.length < 2) return toast('请先写下你的问题或想法', true); return send(t, {cmd: 'ask', id: runId, text: q, to: $('#askTo').value}, 'ask'); }
  if (a === 'useProposal') {
    const p = detailData.run.discussion[+d.i].proposal, n = $('#note') || $('#comment'); if (!n) return;
    const old = n.value; n.value = putNote && old.includes(putNote) ? old.replace(putNote, () => p) : old.includes(p) ? old : (old.trim() ? old.trimEnd() + '\n\n' : '') + p;
    putNote = p; n.scrollIntoView({block: 'center'}); n.focus();
    return toast(n.value.length > 4000 ? `意见共 ${n.value.length} 字，超过 4000 字，请精简` : '已放入，确认后提交', n.value.length > 4000);
  }
  if (a === 'pause' || a === 'resume') return act({cmd: a, id: runId});
  if (a === 'pauseNow') { if (confirm('立即停止正在工作的 AI？已写好的文件保留，继续时接着做。')) act({cmd: 'pause', id: runId, now: true}); return; }
  if (a === 'cancel') { if (confirm(detailData.run.revising ? '放弃本次修订，恢复为已验收的版本？' : '终止后不再继续（已有文件保留）。确认终止？')) act({cmd: a, id: runId}); return; }
  if (a === 'openProject') return act({cmd: 'open', id: runId, path: ''});
  if (a === 'openRaw') return act({cmd: 'open', id: runId, path: '01_Raw_Data'});
  if (a === 'publishAgain') return act({cmd: a, id: runId});
  if (a === 'resolve') return act({cmd: a, id: runId, channel: d.ch, published: !!d.ok});
  if (a === 'conns') { toast('正在检查…'); const r = await request({cmd: 'connections'}).catch(() => null); if (r) { conns = r.connections; render(); } return; }
  if (a === 'bindKey') return act({cmd: a, service: d.service});
  if (a === 'accountPage') return act({cmd: a, id: page === 'run' ? runId : '', account: d.id, key: !!d.key});
  if (a === 'addAccount') return act({cmd: a, name: text('ac-name'), host: text('ac-host'), auth: $('#ac-auth').value, param: text('ac-param'), register: text('ac-register')}, () => clear('ac-name', 'ac-host', 'ac-param', 'ac-register'));
  if (a === 'addSuggested') { if (confirm('这个网站由 AI 建议。绑定后，密钥会发送给 ' + d.host + '。你已核对网址并信任它？')) act({cmd: 'addAccount', id: runId, need: d.id}); return; }
  if (a === 'removeAccount') { if (confirm('删除「' + d.name + '」和保存在本机的密钥？')) act({cmd: a, account: d.id}); return; }
  if (a === 'forgetKey') { if (confirm('删除「' + d.name + '」保存在本机的密钥？')) act({cmd: a, account: d.id}); return; }
  if (a === 'skipData') { if (confirm('不使用「' + d.name + '」对应的数据？相关分析会缩小范围，并在论文中说明。')) act({cmd: a, id: runId, need: d.id}); return; }
  if (a === 'gitSync') return act({cmd: a});
  if (a === 'syncOnOff') return act({cmd: 'settings', github_sync: t.checked});
  if (a === 'openSync') { e.preventDefault(); return act({cmd: a, to: d.to}); }
  if (a === 'repo') return act({cmd: a, repo: text('repo')});
  if (a === 'saveRole') return act({cmd: 'role', role: d.role, note: text('long-' + d.role)});
  if (a === 'rolesDefault') { if (confirm('把 7 个角色的模型和交叉验证恢复为默认？长期要求不受影响。')) act({cmd: a}); return; }
  if (a === 'saveSettings') return act({cmd: 'settings', claude: $('#set-claude').checked, codex: $('#set-codex').checked, switch: $('#set-switch').checked, effort: $('#set-effort').value});
  if (a === 'doctor' || a === 'doctorLive') {
    if (a === 'doctorLive' && !confirm('将向 Claude Code 和 Codex 各发送一个极小的真实任务（消耗少量订阅额度）。继续？')) return;
    toast('正在检查…');
    const r = await request({cmd: 'doctor', live: a === 'doctorLive'}).catch(() => null);
    if (r) { doctorResult = r.doctor; await load(); }
  }
});
document.addEventListener('change', async e => {
  const t = e.target; if (!t.dataset.pick) return;
  const busy = D.runs.flatMap(r => r.acting).find(x => x.role === t.dataset.role);
  if (busy && t.dataset.pick === 'role_provider' && !confirm(`${t.dataset.role} 正在做「${busy.step}」（${EXEC[busy.provider]}）。\n\n现在更换会停止当前执行，由新选择接着做，已写好的文件保留。确定更换？`)) return render();
  if (!await act({cmd: 'rolePick', role: t.dataset.role, key: t.dataset.pick, value: t.value})) render();
});
setInterval(() => { const f = document.activeElement; if (page !== 'settings' && !composing && !$('#fileView') && !(f && f.matches('select,input:not([type=radio]):not([type=checkbox])'))) load(true); }, 5000);
document.addEventListener('compositionstart', () => composing = true);
document.addEventListener('compositionend', () => composing = false);

window.selfTest = function () {
  const checks = {sidebar: !!$('#side button'), roles: !!D && D.roles.length === 7, phases: !!D && Object.keys(D.phases).length === 5};
  return {passed: Object.values(checks).every(Boolean), checks};
};
if (host) load();
