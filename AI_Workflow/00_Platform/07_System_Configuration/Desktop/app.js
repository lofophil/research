'use strict';
/* AI Workflow 4 workbench. Talks to studio.py through the WebView2 host (one JSON request per message). */
let D = null, page = 'home', runId = '', detailData = null, lineChoice = 'E', docTab = 0, filter = 'ALL', seq = 0;
const pending = new Map();
const $ = s => document.querySelector(s);
const esc = v => String(v ?? '').replace(/[&<>"']/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]));
const LINE = {R: '科研论文', S: 'Windows 软件', E: '课程视频'};
const STATUS = {QUEUED: '排队中', RUNNING: '运行中', WAITING_H1: '待你确认方向', WAITING_H2: '待你验收成品', PAUSED: '已暂停',
  BLOCKED: '需要你决定', ACCEPTED: '已验收', CANCELLED: '已终止'};
const STEP = {pending: '未开始', running: '进行中', done: '完成', failed: '未通过', waiting: '等待你'};
const EXEC = {claude: 'Claude Code', codex: 'Codex', cross: '审查平台随制作方而定', local: '本机程序', phil: 'Phil'};
const PUB = {PENDING: '等待 n8n 执行', SENDING: '发布中', SCHEDULED: '已排期', SUBMITTED: '已提交，待核对上线', ONLINE: '已上线', FAILED: '失败，可重试', UNKNOWN: '结果未知，请先核对', DRYRUN: '演练'};
const SOCIAL = ['youtube', 'x', 'facebook', 'instagram', 'tiktok'];
let conns = null, flowState = null, lastView = '', putNote = '', composing = false, newRefs = [];
const PROV = {claude: 'Claude', codex: 'Codex', local: '本机'};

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
if (host) host.addEventListener('message', e => onReply(e.data));
else { const s = document.createElement('script'); s.src = 'mock.js'; s.onload = () => load(); document.head.appendChild(s); }
window.onReply = onReply;

function toast(text, err) {
  const t = $('#toast'); t.textContent = text; t.className = 'show' + (err ? ' err' : '');
  clearTimeout(toast.h); toast.h = setTimeout(() => t.className = '', err ? 6000 : 2600);
}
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
  } catch (e) { if (page === 'run' && !detailData) page = 'runs'; return; }
  const view = JSON.stringify([D, page === 'run' ? detailData : 0], (k, v) => k === 'req' || k === 'updated' || k === 'heartbeat' ? undefined : v);
  if (quiet && view === lastView) return;   // nothing new: leave the page and what Phil is typing alone
  lastView = view;
  render();
  document.body.dataset.ready = 'yes';
}
function go(p, id) { page = p; $('#content').scrollTop = 0; if (id !== undefined) { runId = id; docTab = 0; } if (p === 'run') detailData = null; render(); if (p === 'run') load(); }
window.go = go;

const needs = r => r.status === 'PAUSED' && (Array.isArray(r.need) ? r.need.length : r.need);
const keyAlert = r => r.status === 'RUNNING' && (r.current === undefined || r.current === 'download') && ((r.download || {}).need || []).length;  // download goes on, one key does not work
const statusText = r => keyAlert(r) ? '下载中，有密钥需要你重新绑定' : needs(r) ? '等你提供数据账号或文件' : r.status === 'PAUSED' && r.resume_at ? (r.waiting_for === 'network' ? '等数据网站恢复，' : '等额度恢复，') + r.resume_at.slice(5, 16).replace('T', ' ') + ' 自动继续' : STATUS[r.status];
const waiting = () => (D ? D.runs.filter(r => ['WAITING_H1', 'WAITING_H2', 'BLOCKED'].includes(r.status) || needs(r) || keyAlert(r)) : []);
const roleById = id => D.roles.find(r => r.id === id) || {};

function keepForm(draw) {
  const key = page + runId, old = {};
  if (keepForm.key === key) document.querySelectorAll('#content [id]').forEach(e => { if (e.matches('input,select:not([data-pick]),textarea')) old[e.id] = e.type === 'checkbox' ? e.checked : e.value; });
  const open = keepForm.key === key ? [...document.querySelectorAll('#content details')].map(d => d.open) : [];
  const same = keepForm.key === key, f = document.activeElement, at = same && f && f.id && f.matches('textarea') ? [f.id, f.selectionStart, f.selectionEnd, f.scrollTop] : null;
  const top = $('#content').scrollTop, docTop = same && keepForm.tab === docTab && $('#content .doc') ? $('#content .doc').scrollTop : 0;
  draw();
  for (const [id, v] of Object.entries(old)) { const e = document.getElementById(id); if (e) { if (e.type === 'checkbox') e.checked = v; else if (e.tagName !== 'SELECT' || [...e.options].some(o => o.value === v)) e.value = v; } }
  document.querySelectorAll('#content details').forEach((d, i) => { if (open[i]) d.open = true; });
  if ($('#content .doc')) $('#content .doc').scrollTop = docTop;
  if (same) $('#content').scrollTop = top;
  const talk = $('#talk'); if (talk) talk.scrollTop = talk.scrollHeight;
  if (at && document.getElementById(at[0])) { const e = document.getElementById(at[0]); e.focus({preventScroll: true}); e.setSelectionRange(at[1], at[2]); e.scrollTop = at[3]; }
  keepForm.key = key; keepForm.tab = docTab;
}
function render() {
  if (!D) return;
  const nav = [['home', '首页'], ['runs', '全部运行'], ['flow', '课程流水线'], ['budget', '额度规划'], ['roles', '角色团队'], ['accounts', '数据账号'], ['settings', '模型与环境']];
  const w = waiting().length;
  $('#side').innerHTML = `<div class="brand">AI Workflow 4<span>课程 智能体工作室</span></div>` +
    nav.map(([k, t]) => `<button data-go="${k}" class="${page === k || (page === 'run' && k === 'runs') ? 'on' : ''}">${t}${k === 'home' && w ? `<span class="count">${w}</span>` : ''}</button>`).join('') + '<button data-act="openPaper">AI Paper · 科研论文 ↗</button><button data-act="openSoftware">AI App · 软件 ↗</button>' +
    `<div class="foot">版本 ${esc(D.version)}<br>你只做两件事：确认方向（H1），验收成品并选择发布渠道（H2）。</div>`;
  const titles = {home: '首页', runs: '全部运行', flow: '课程流水线', budget: '额度规划', roles: '角色团队', accounts: '数据账号', settings: '模型与环境', run: '运行详情'};
  const sv = D.services, up = Object.values(sv).filter(Boolean).length;
  $('#bar').innerHTML = `<div class="title">${titles[page]}</div><span class="small muted">Claude ${D.usage.claude.window}/${D.usage.claude.window_cap} · Codex ${D.usage.codex.window}/${D.usage.codex.window_cap} 次（${D.budget.window_hours} 小时）</span><a data-go="settings" class="small">平台 ${up}/3 在线</a><button data-act="refresh">刷新</button>`;
  keepForm(() => { $('#content').innerHTML = ({home, runs: runList, flow, budget: budgetPage, roles: roleList, accounts: accountsPage, settings: settingsPage, run: runPage})[page](); });
}

/* ---------------------------------------------------------------- home */
function projectOptions(k) {
  if (k === 'auto') return '<option value="">（按问题自动选择流程，使用该流程第一个项目）</option>';
  return D.projects[k].map(p => `<option value="${esc(p.id)}">${esc(p.name)} · ${esc(p.id.split('/')[1])}</option>`).join('') +
    '<option value="__new">＋ 新建项目…</option>';
}
function home() {
  const w = waiting(), live = D.runs.filter(r => ['RUNNING', 'QUEUED', 'PAUSED'].includes(r.status) && !needs(r) && !keyAlert(r));
  return `<div class="hero"><h1>提出你的问题与产品目标</h1>
    <p>AI 团队会写出立项书和方向方案给你确认（H1），然后自动完成制作、互相审查与返工，最后把成品交给你验收并选择发布渠道（H2）。</p>
    <div class="chips" style="margin-top:12px">${[['E', '课程视频']].map(([k, t]) =>
      `<span class="chip ${lineChoice === k ? 'on' : ''}" data-line="${k}">${t}</span>`).join('')}</div>
    <textarea id="direction" maxlength="3000" placeholder="例：做一套 3 集的 QGIS 入门视频课程，面向没有基础的学生。论文请用 AI Paper，软件请用 AI App。"></textarea>
    <div class="opts"><div><label>项目</label><select id="project">${projectOptions(lineChoice)}</select></div>
      <div><label>新项目名称（选择“新建项目”时填写）</label><input id="newProject" maxlength="60" placeholder="例：QGIS 入门课程"></div>
      <button class="primary" data-act="create" style="height:38px">开始</button></div>
      <div class="row" style="margin-top:10px"><button data-act="pickRefs">添加参考资料</button><span class="small">${newRefs.length ? newRefs.map((f, i) => `${esc(f.split(/[\\/]/).pop())} <a data-act="dropRef" data-i="${i}" style="color:#fff;text-decoration:underline">移除</a>`).join('　') : '可选：任务书、论文、已有方案。AI 会先读再写，内容会发送给订阅模型。'}</span></div></div>
    ${w.length ? `<h2>待你处理（${w.length}）</h2><div class="card list">${w.map(item).join('')}</div>` : ''}
    <h2>进行中</h2>${live.length ? `<div class="card list">${live.map(item).join('')}</div>` : '<div class="card empty">暂无进行中的运行</div>'}
    <h2>流水线</h2><div class="grid g2">${['E'].map(lineCard).join('')}</div>`;
}
function lineCard(k) {
  const L = D.lines[k], n = D.runs.filter(r => r.line === k && !['ACCEPTED', 'CANCELLED'].includes(r.status)).length;
  return `<div class="card line-card"><h3><span class="tag ${k}">${k}</span>${esc(L.name)}</h3>
    <p class="small muted">${esc(L.product)}</p>
    <p class="small" style="margin-top:8px">${L.steps.filter(s => ['work', 'review'].includes(s.kind)).length} 个 AI 步骤 · 2 个人工关卡 · 进行中 ${n}</p></div>`;
}
function item(r) {
  const pct = Math.round(100 * r.done / r.total);
  return `<div class="item" data-run="${esc(r.id)}"><span class="tag ${r.line}">${LINE[r.line]}</span>
    <div><b>${esc(r.direction)}</b><div class="small muted">${esc(r.id)} · ${esc(r.project_name)} · 当前：${esc(r.step_title)}${r.role ? ' · ' + esc(r.role) : ''}${r.error ? ' · <span style="color:var(--bad)">' + esc(r.error) + '</span>' : ''}</div>
    <div class="progress"><i style="width:${pct}%"></i></div></div>
    <span class="st ${r.status}">${statusText(r) || r.status}</span></div>`;
}

/* ---------------------------------------------------------------- run list */
function runList() {
  const rows = D.runs.filter(r => filter === 'ALL' || r.line === filter);
  return `<div class="chips">${[['ALL', '全部'], ['E', '课程视频']].map(([k, t]) =>
    `<span class="chip ${filter === k ? 'on' : ''}" data-filter="${k}">${t}</span>`).join('')}</div>
    <div class="card list" style="margin-top:12px">${rows.length ? rows.map(item).join('') : '<div class="empty">还没有运行</div>'}</div>`;
}

/* ---------------------------------------------------------------- run detail */
function runPage() {
  if (!detailData) return '<p class="muted">正在读取…</p>';
  const {run: s, steps, docs, choices, product} = detailData;
  const st = s.status, live = s.alive;
  const actions = [];
  if (live) actions.push('<button data-act="pause">' + (s.current === 'download' ? '暂停下载' : '步骤结束后暂停') + '</button>');
  if (!live && ['PAUSED', 'QUEUED', 'RUNNING'].includes(st)) actions.push('<button class="primary" data-act="resume">' + (s.resume_at ? '立即继续' : '继续') + '</button>');
  if (st === 'PAUSED' && s.resume_at) actions.push('<button data-act="pause">取消自动继续</button>');
  if (!['ACCEPTED', 'CANCELLED'].includes(st)) actions.push(`<button class="danger" data-act="cancel">${s.revising ? '放弃修订' : '终止'}</button>`);
  actions.push('<button data-act="openProject">打开项目目录</button>');
  if (detailData.board) actions.push('<button data-act="openBoard">Paperclip 工单</button>');
  let gate = '';
  if (st === 'WAITING_H1' || st === 'WAITING_H2') {
    const g = st.slice(-2), opts = choices[g];
    gate = `<div class="card gate" style="margin-top:14px"><h3>${g === 'H1' ? 'H1 · 确认研究/产品方向' : 'H2 · 验收最终成品'}</h3>
      <p class="small muted">${g === 'H1' ? '阅读立项书与方向方案。批准后 AI 将自动完成全部制作；退回则按你的意见重写。拿不准可以先在下面讨论。' : '先打开成品目录亲自查看、运行或播放；验收摘要由独立验收官出具。通过后归档到 11_Products，并只发布你勾选的渠道。'}</p>
      ${product && g === 'H2' ? `<p class="small">候选成品 ${product.files} 个文件 · <a data-open="08_Results/${esc(s.id)}/candidate">打开候选清单目录</a></p>` : ''}
      ${s.open_issues && s.open_issues.length ? `<p class="small" style="margin-top:6px"><b>遗留问题 ${s.open_issues.length} 项</b></p>${s.open_issues.slice(0, 8).map(i => `<div class="issue ${esc(i.severity)}">[${esc(i.step)}] ${esc(i.detail)}</div>`).join('')}` : ''}
      ${docs.length ? `<div class="tabs">${docs.map((d, i) => `<button class="${i === docTab ? 'on' : ''}" data-tab="${i}">${esc(d.title)}</button>`).join('')}</div>
      <div class="doc">${esc(docs[docTab] ? docs[docTab].text || '（文件不存在）' : '')}</div>` : ''}
      ${g === 'H2' ? publishChoice() : ''}
      ${g === 'H1' ? talkBox(s) : ''}
      <label>你的意见（退回时必填；批准时可选。写在这里的内容会交给后面所有步骤）</label><textarea id="note" maxlength="4000"></textarea>
      <div class="row spread" style="margin-top:10px"><div class="row"><span class="small muted">退回后从这一步重做：</span>
      <select id="restart" style="width:auto">${opts.map(o => `<option value="${esc(o.id)}">${esc(o.title)}（${esc(o.role)}）</option>`).join('')}</select>
      <button data-act="reject" data-gate="${g}">退回修改</button></div>
      <button class="primary" data-act="approve" data-gate="${g}">${g === 'H1' ? '批准方向，开始制作' : '验收通过，归档并发布所选渠道'}</button></div></div>`;
  }
  if (st === 'ACCEPTED') gate = reviseCard(s, choices.revise || []);
  let blocked = '';
  if (needs(s)) blocked = needCard(s);
  else if (live && s.current === 'download' && s.download) blocked = downloadCard(s.download);
  else if (st === 'BLOCKED') blocked = decideCard(s, steps);
  else if (s.answer && st !== 'PAUSED') blocked = `<div class="card" style="margin-top:14px"><h3>已收到你的意见</h3><p class="small">C04 正在读取并安排从哪一步继续，不用等在这里。</p><p class="small muted" style="white-space:pre-line">${esc(s.answer)}</p></div>`;
  else if (st === 'PAUSED' && s.error) {
    blocked = `<div class="card blocked" style="margin-top:14px"><h3>${s.resume_at ? (s.waiting_for === 'network' ? '等待数据网站恢复，无需操作' : '等待额度恢复，无需操作') : '已暂停'}</h3><p>${esc(s.error || '')}</p>
      <div class="row" style="margin-top:8px"><button class="primary" data-act="resume">继续</button></div></div>`;
  }
  return `<div class="card"><div class="row spread"><div><span class="tag ${s.line}">${LINE[s.line]}</span> <span class="st ${st}">${statusText(s) || st}</span>${(s.revisions || []).length ? ` <span class="tag">第 ${s.revisions.length + 1} 版${s.revising ? '（修订中，已发布的版本仍在线）' : ''}</span>` : ''}
    <h1 style="margin-top:8px">${esc(s.direction.slice(0, 120))}</h1>
    <p class="small muted">${esc(s.id)} · ${esc(s.project_name)}（${esc(s.project)}）· 创建 ${esc(s.created.slice(0, 16).replace('T', ' '))}</p>
    <p class="small muted">用量 ${s.usage.calls} 次（Claude ${s.usage.claude} / Codex ${s.usage.codex}），上限 ${D.budget.per_run_calls[s.line] * (1 + (s.revisions || []).length)} 次 · ${Math.round(s.usage.seconds / 60)} 分钟${s.models ? ' · 模型：' + Object.values(s.models).map(m => esc((m.model === 'opus' ? '最新 Opus' : m.model) + ' ' + m.effort)).join('、') : ''}${(detailData.sync.errors || []).length ? ' · <span style="color:var(--warn)">看板同步：' + esc(detailData.sync.errors.join('；')) + '</span>' : ''}</p></div>
    <div class="row">${actions.join('')}</div></div>
    <p class="small" style="margin-top:8px"><b>参考资料</b> ${(s.references || []).map(r => esc(r.name)).join('、') || '<span class="muted">未添加。AI 只能读本项目里的文件，其他位置的资料请在这里添加。</span>'} ${['ACCEPTED', 'CANCELLED'].includes(st) ? '' : '<a data-act="addRefs">添加</a>'}</p></div>${gate}${blocked}
    ${publishState(s)}
    <div class="grid g2" style="grid-template-columns:minmax(0,1.6fr) minmax(0,1fr);margin-top:14px">
      <div class="card"><h3>流水线</h3><div class="timeline">${steps.map((x, i) => stepRow(x, i, s)).join('')}</div></div>
      <div class="card"><h3>运行记录</h3><div class="log">${(s.history || []).slice(-80).reverse().map(h => `<div><span class="muted">${esc(h.time.slice(11, 16))}</span> ${esc(h.text)}</div>`).join('')}</div></div>
    </div>`;
}
function decideCard(s, steps) {
  const at = steps[s.cursor] || {}, d = (s.diagnosis || {})[at.id] || {}, ask = d.phil_question && s.error && s.error.includes(d.phil_question);
  const para = t => esc(t).replace(/([。；？！])\s*(?=(?:[A-D](?:（[^）]{1,6}）)?|\d)\s*[：:.．、])/g, '$1\n');   // options and numbered questions on their own lines
  return `<div class="card blocked" style="margin-top:14px"><h3>需要你决定 · ${esc(at.title || '')}</h3>
    <p style="white-space:pre-line">${para(ask ? d.phil_question : s.error || '')}</p>
    ${ask && d.root_cause ? `<details style="margin-top:6px"><summary class="small">为什么停下</summary><p class="small" style="white-space:pre-line">${esc(d.root_cause)}</p></details>` : ''}
    <label style="margin-top:10px">你的意见（AI 先读懂再决定从哪一步继续；后面的步骤也会看到）</label><textarea id="note" maxlength="4000" placeholder="例：选 A，……"></textarea>
    <div class="row spread" style="margin-top:8px"><div class="row"><button data-act="retryStep">不写意见，重新执行这一步</button><button data-act="continueIssues">带遗留问题继续往下走</button></div>
    <button class="primary" data-act="decide">提交意见并继续</button></div></div>`;
}
function reviseCard(s, opts) {
  const live = s.online.length > 0;
  return `<div class="card" style="margin-top:14px"><details id="reviseBox"><summary><b>修订${live ? '已发布' : ''}成品</b> <span class="small muted">发现错误或需要补充时使用，由 AI 修改</span></summary>
    <p class="small muted" style="margin-top:8px">写明要更正什么，再选从哪一步开始。这一步和后面的步骤会重做，然后回到 H2 请你验收。${live ? '验收前，现有版本一直在线；你在 H2 勾选网站后，新版才替换旧页，旧版保留在 GitHub 历史中。已发布的视频不能替换。' : ''}</p>
    <label>要更正的内容</label><textarea id="note" maxlength="4000"></textarea>
    <div class="row spread" style="margin-top:10px"><div class="row"><span class="small muted">从这一步开始：</span><select id="restart" style="width:auto"><option value="">请选择</option>${opts.map(o => `<option value="${esc(o.id)}">${esc(o.title)}（${esc(o.role)}）</option>`).join('')}</select></div>
    <button class="primary" data-act="revise">开始修订</button></div>
    <p class="small muted" style="margin-top:6px">只改网页或简介，选「网站页面与开源发布包」；改内容本身，选出错的那一步。</p></details></div>`;
}
function talkBox(s) {
  const all = s.discussion || [], last = all.map(m => !!m.proposal).lastIndexOf(true);
  return `<h3 style="margin-top:14px">和 AI 讨论方案</h3>
    <p class="small muted">可以提问或说出你的想法。AI 会先读方案再回答，只读不改文件；每次发送占用 1 次模型额度。讨论内容本身不会改动方案，谈定后点「放入我的意见」，再退回修改。</p>
    ${all.length || s.talking ? `<div id="talk">${all.map((m, i) => `<div class="msg ${esc(m.by)}"><div class="small muted">${m.by === 'phil' ? '你' : m.by === 'error' ? '未能回答' : esc(EXEC[m.by])} · ${esc(m.time.slice(5, 16).replace('T', ' '))}</div>${m.text ? `<div class="say">${esc(m.text)}</div>` : ''}
      ${m.proposal ? `<div class="prop"><div class="row spread"><b class="small">修改意见清单${i === last ? '（最新）' : '（较早，已被后面的取代）'}</b>${i === last ? `<button data-act="useProposal" data-i="${i}">放入我的意见</button>` : ''}</div><div class="say">${esc(m.proposal)}</div></div>` : ''}</div>`).join('')}
      ${s.talking ? '<div class="msg"><div class="small muted">AI 正在阅读方案并回答，通常需要 1–5 分钟，可以离开此页…</div></div>' : ''}</div>` : ''}
    <textarea id="ask" maxlength="4000" style="min-height:64px;margin-top:8px" placeholder="例：为什么用 NDVI 换算覆盖度，而不是 SEED 原来的植被覆盖度产品？"></textarea>
    <div class="row end" style="margin-top:8px"><span class="small muted">回答者</span><select id="askTo" style="width:auto">${['claude', 'codex'].map(p => D.settings[p] ? `<option value="${p}">${EXEC[p]}</option>` : '').join('')}</select>
      <button data-act="ask" ${s.talking ? 'disabled' : ''}>${s.talking ? '正在回答…' : '发送'}</button></div>`;
}
function makerText(x, s) {   // done: who made it; working: who is on it now; waiting: who will do it with the present choice
  const now = s.alive && s.acting && s.acting.step === x.id ? s.acting : null, name = m => m ? ' · ' + esc(m) : ' · 最强';
  if (now) return '正在由 ' + PROV[now.provider] + name(now.model) + (now.role !== x.role ? `（${esc(now.role)}）` : '') + ' 执行';
  if (x.plan && x.plan.provider && x.status !== 'failed') return '将由 ' + PROV[x.plan.provider] + name(x.plan.model);
  return (x.provider ? PROV[x.provider] || x.provider : '') + (x.model ? ' · ' + esc(x.model) : '');
}
function stepRow(x, i, s) {
  const status = x.status || 'pending';
  const kind = x.kind === 'review' ? '<span class="tag">审查</span>' : x.kind === 'gate' ? '<span class="tag" style="color:var(--wait)">人工关卡</span>' : x.kind === 'package' || x.kind === 'fetch' ? '<span class="tag">本机</span>' : '';
  const v = x.verdict;
  const files = status === 'done' || status === 'failed' ? (x.outputs || []).map(o => `<a data-file="${esc(o)}">${esc(o.split('/').slice(-2).join('/'))}</a>`).join('') : '';
  return `<div class="step ${status}"><div class="no">${i + 1}</div><div>
    <div class="row spread"><div><b>${esc(x.title)}</b> <span class="small muted">${esc(x.role || '')} ${esc(x.role_name)}</span> ${kind}</div>
    <div class="row"><span class="small muted">${makerText(x, s)}${x.cross_from ? ' · 交叉修改（原 ' + PROV[x.cross_from] + '）' : ''}${x.attempts > 1 ? ' · 第 ' + x.attempts + ' 次' : ''}</span><span class="st ${status}">${STEP[status] || status}</span></div></div>
    ${x.summary ? `<p class="small muted">${esc(x.summary)}</p>` : ''}
    ${x.check ? `<p class="small">${EXEC[x.check.provider] || 'Claude Code'} 复核：${x.check.verdict === 'pass' ? '✅ 通过' : '↩ 要求修改'} · ${esc(x.check.summary)}</p>` : ''}
    ${v ? `<p class="small">${v.verdict === 'pass' ? '✅ 通过' : '↩ 要求返工'}${v.score != null ? ' · ' + esc(v.score) + '/10' : ''} · ${esc(v.summary)}</p>${(v.issues || []).slice(0, 5).map(it => `<div class="issue ${esc(it.severity)}">[${esc(it.severity)}→${esc(it.step)}] ${esc(it.detail)}</div>`).join('')}` : ''}
    ${(x.problems || []).length && status !== 'done' ? (x.problems || []).slice(0, 4).map(p => `<div class="issue blocker">${esc(p)}</div>`).join('') : ''}
    ${x.previous && x.previous.summary && status !== 'done' ? `<p class="small muted">上一版：${esc(x.previous.summary)}</p>` : ''}
    ${files ? `<div class="files">${files}</div>` : ''}</div></div>`;
}

/* ---------------------------------------------------------------- publishing */
function publishChoice() {
  const pv = detailData.preview; if (!pv) return '';
  const social = Object.keys(pv).some(c => SOCIAL.includes(c)), profiles = conns && conns.social.profiles || [];
  const local = new Date(Date.now() + 864e5 - new Date().getTimezoneOffset() * 6e4).toISOString().slice(0, 16);
  return `<h3 style="margin-top:14px">发布渠道（勾选即批准公开以下内容，不勾选则只归档）</h3>
    ${Object.entries(pv).map(([c, v]) => `<div class="card" style="margin-top:6px;padding:8px 12px"><label style="margin:0;color:var(--ink)"><input type="checkbox" class="chan" id="ch-${c}" value="${c}" style="width:auto" ${v.problem ? 'disabled' : ''}> <b>${esc(v.name)}</b>
      ${v.problem ? `<span class="small" style="color:var(--warn)">暂不可发布：${esc(v.problem)}</span>` : `<span class="small muted">${v.posts.length ? v.posts.length + ' 条视频' : v.files.length + ' 个文件 → ' + esc(v.url) + (v.replaces ? '（替换现有版本）' : '')}</span>`}</label>
      ${v.card ? `<p class="small">列表显示：<b>${esc(v.card.title_zh)}</b> ${esc(v.card.summary_zh)}<br><b>${esc(v.card.title_en)}</b> ${esc(v.card.summary_en)}</p>` : ''}
      ${v.problem ? '' : `<details><summary class="small">查看将公开的内容</summary>${v.posts.map(p => `<p class="small"><b>${esc(p.key)} ${esc(p.title || '')}</b>（${esc(p.file)}）</p><div class="doc" style="max-height:150px">${esc(p.text)}</div>`).join('')}${v.files.slice(0, 80).map(f => `<p class="small">${esc(f.dest)} <span class="muted">← ${esc(f.path)}</span></p>`).join('')}${v.files.length > 80 ? `<p class="small muted">另有 ${v.files.length - 80} 个文件，见候选清单</p>` : ''}</details>`}</div>`).join('')}
    ${social ? `<div class="grid g2" style="margin-top:8px"><div><label>Socialync 资料组 <a data-act="conns">读取账号</a></label><select id="profile">${profiles.length ? profiles.map(p => `<option value="${esc(p.id)}">${esc(p.name || p.id)}：${esc(Object.entries(p.accounts).map(([k, a]) => k + (a.ok ? ' ' + (a.name || '') : '（需重连）')).join('、') || '无账号')}</option>`).join('') : `<option value="">${D.keys.social ? '点上方「读取账号」' : '尚未绑定，请到「模型与环境」绑定'}</option>`}</select></div>
      <div><label>首集发布时间（本机时间）</label><input id="start" type="datetime-local" value="${local}"></div>
      <div><label>每集间隔（小时）</label><input id="interval" type="number" min="1" max="720" value="24"></div>
      <div><label>TikTok 可见范围</label><select id="privacy"><option value="">请选择</option><option value="PUBLIC_TO_EVERYONE">公开</option><option value="MUTUAL_FOLLOW_FRIENDS">互关好友</option><option value="FOLLOWER_OF_CREATOR">粉丝</option><option value="SELF_ONLY">仅自己</option></select></div></div>` : ''}`;
}
function publishState(s) {
  if (!s.publish) return '';
  const cs = Object.entries(s.publish.channels), redo = cs.some(([, c]) => ['PENDING', 'FAILED'].includes(c.state)), timed = cs.some(([k, c]) => SOCIAL.includes(k) && ['PENDING', 'FAILED'].includes(c.state));
  const m = (s.publish.metrics || []).slice(-1)[0];
  return `<div class="card" style="margin-top:14px"><div class="row spread"><h3>发布</h3><div class="row">${timed ? '<input id="restartAt" type="datetime-local" style="width:auto" title="需要改时间时填写">' : ''}${redo ? '<button data-act="publishAgain">执行未完成的发布</button>' : ''}<button data-act="metrics">同步真实数据</button></div></div>
    <p class="small muted">${esc(s.publish.dispatch ? s.publish.dispatch.note : '')}</p><table>${cs.map(([k, c]) => `<tr><td><b>${esc(c.name)}</b></td><td>${PUB[c.state]}${c.error ? `<div class="issue">${esc(c.error)}</div>` : ''}${c.state === 'UNKNOWN' ? `<div class="row"><button data-act="resolve" data-ch="${k}" data-ok="1">平台上已有，标记为已提交</button><button data-act="resolve" data-ch="${k}">平台上没有，允许重试</button></div>` : ''}</td><td class="small">${c.url ? esc(c.url) : c.posts.map(p => esc(p.key) + ' ' + esc(new Date(p.when).toLocaleString('zh-CN')) + (p.status ? ' · ' + esc(p.status) : '')).join('<br>')}</td></tr>`).join('')}</table>
    ${m ? `<p class="small">第 ${m.day} 天：${m.downloads != null ? '下载 ' + m.downloads + ' 次 · ' : ''}${m.repo_views_14d != null ? '代码库 14 天浏览 ' + m.repo_views_14d + ' 次 · ' : ''}${m.social_account_30d ? '已取得 Socialync 账号级 30 天统计' : ''}${(m.errors || []).map(e => `<span class="issue">${esc(e)}</span>`).join('')}</p>` : ''}
    ${Object.entries(s.publish.checkpoints || {}).map(([d, c]) => `<a class="small" data-file="${esc(c.file)}">第 ${d} 天复盘</a> `).join('')}</div>`;
}

/* ---------------------------------------------------------------- quota plan */
function budgetPage() {
  const b = D.budget;
  return `<div class="grid g2">${['claude', 'codex'].map(p => { const u = D.usage[p], pct = Math.min(100, 100 * u.window / u.window_cap);
    return `<div class="card"><h3>${EXEC[p]}</h3><div class="progress"><i style="width:${pct}%"></i></div><div class="kv" style="margin-top:8px"><span class="k">最近 ${b.window_hours} 小时</span><span>${u.window} / ${u.window_cap} 次</span><span class="k">最近 24 小时</span><span>${u.day} / ${u.day_cap} 次</span><span class="k">24 小时 token</span><span>${u.tokens_day.toLocaleString()}</span></div></div>`; }).join('')}</div>
    <p class="small muted" style="margin:10px 0">次数上限是本机规划值，不是供应商公布的额度；达到上限时普通步骤换平台；设为“不交叉验证”的角色、交叉修改、审查和复核会暂停等待。在 agents.json 的 budget 中调整。</p>
    ${['E'].map(k => { const v = b.plan[k]; return `<div class="card" style="margin-bottom:14px"><h3><span class="tag ${k}">${k}</span> ${esc(D.lines[k].name)} · 一次通过 ${v.base_calls} 次、约 ${(v.base_minutes / 60).toFixed(1)} 小时 · 单次运行上限 ${v.cap} 次</h3>
      <table><tr><th>#</th><th>步骤</th><th>角色</th><th>首选平台</th><th>调用</th><th>预计分钟</th><th>返工最多再加</th></tr>${v.steps.map((x, i) => `<tr><td>${i + 1}</td><td>${esc(x.title)}</td><td>${esc(x.role || 'Phil')} ${esc(roleById(x.role).name || '')}</td><td>${EXEC[x.executor]}${x.solo ? '（不交叉）' : x.check ? '，' + EXEC[x.executor === 'codex' ? 'claude' : 'codex'] + ' 复核' : ''}</td><td>${x.calls || '—'}</td><td>${x.minutes || '—'}</td><td>${x.rework_calls || '—'}</td></tr>`).join('')}</table></div>`; }).join('')}`;
}

/* ---------------------------------------------------------------- flows and roles */
function flow() {
  return ['E'].map(k => {
    const L = D.lines[k];
    return `<div class="card" style="margin-bottom:14px"><h3><span class="tag ${k}">${k}</span> ${esc(L.name)} · 负责人 ${esc(L.chief)} ${esc(roleById(L.chief).name)}</h3>
      <p class="small muted">成品：${esc(L.product)}</p>
      <div class="flow">${L.steps.map((x, i) => `${i ? '<span class="arrow">→</span>' : ''}<span class="node ${x.kind}" title="${esc(x.role || 'Phil')}">${x.kind === 'gate' ? esc(x.gate) + ' Phil' : esc(x.title) + ' · ' + esc(x.role)}</span>`).join('')}</div></div>`;
  }).join('') + `<div class="card"><h3>人工关卡</h3>${Object.entries(D.gates).map(([k, g]) => `<p><b>${k} ${esc(g.name)}</b>：${esc(g.when)}。${esc(g.phil)}</p>`).join('')}</div>`;
}
function roleList() {
  const groups = ['shared', 'business', 'E'].filter(g => D.groups[g]).map(g => [g, D.groups[g]]);
  const changed = new Set([...Object.keys(D.settings.role_provider), ...Object.keys(D.settings.role_cross)]).size;
  return `<div class="row spread"><p class="small muted">每个角色的模型和交叉验证方式都可以在这里改，选完立即生效：正在执行的步骤改由新选择接着做，还没开始的步骤直接使用新选择。“最强”会随 Claude 和 Codex 的更新自动换成最新模型。</p>${changed ? `<button data-act="rolesDefault">全部恢复默认（已改 ${changed} 个）</button>` : ''}</div>` + groups.map(([g, name]) => `<h2><span class="tag ${g}">${esc(name)}</span></h2><div class="grid g3">${D.roles.filter(r => r.group === g).map(roleCard).join('')}</div>`).join('') +
    `<h2>参考的 GitHub 项目</h2><div class="card"><table><tr><th>仓库</th><th>借鉴内容</th></tr>${D.references.map(r => `<tr><td>${esc(r.repo)}</td><td>${esc(r.use)}</td></tr>`).join('')}</table></div>`;
}
const CROSSES = {off: () => '不交叉验证，只用所选平台', fix: o => `出错时由 ${o} 修改`, check: o => `完成后由 ${o} 复核`};
function rolePicks(r) {
  const v = D.roleViews[r.id]; if (!v) return '';
  const model = D.settings.role_provider[r.id] || '', cross = D.settings.role_cross[r.id] || '';
  const opt = (value, text, now) => `<option value="${esc(value)}" ${value === now ? 'selected' : ''}>${esc(text)}</option>`;
  const known = !model || D.modelOptions.some(o => o.value === model);
  const models = opt('', v.default ? `默认：${EXEC[v.default]} · 最强` : '默认：随制作方自动决定', model) + (known ? '' : opt(model, '已不可用，请重选：' + model, model)) +
    ['claude', 'codex'].map(p => `<optgroup label="${EXEC[p]}">${D.modelOptions.filter(o => o.platform === p).map(o => opt(o.value, EXEC[p] + ' · ' + o.label, model)).join('')}</optgroup>`).join('');
  const other = EXEC[v.platform === 'codex' ? 'claude' : 'codex'];
  const fixed = v.reviewer && model;
  const crosses = v.reviewer
    ? (fixed ? opt('', '由上面所选的平台执行', '') : opt('', v.default ? `默认：固定由 ${EXEC[v.default]} 审查` : '默认：由流程决定', cross) + opt('check', '由与制作方不同的平台执行', cross) + opt('off', '由与制作方相同的平台执行（不交叉）', cross))
    : opt('', '默认：' + CROSSES[v.cross](other), cross) + Object.entries(CROSSES).map(([k, f]) => opt(k, f(other), cross)).join('');
  return `<div class="picks"><label>模型</label><select id="pick-m-${esc(r.id)}" data-pick="role_provider" data-role="${esc(r.id)}">${models}</select>
    <label>交叉验证</label><select id="pick-c-${esc(r.id)}" data-pick="role_cross" data-role="${esc(r.id)}" ${fixed ? 'disabled' : ''}>${crosses}</select></div>`;
}
function roleCard(r) {
  const note = D.settings.role_notes[r.id] || '';
  return `<div class="card role-card"><h3>${esc(r.id)} · ${esc(r.name)} <span class="small muted">${esc(r.en)}</span></h3>
    <div class="meta">${r.executor === 'local' ? '<span class="tag">本机程序，不用模型</span>' : ''}${r.network ? '<span class="tag">可联网</span>' : ''}${r.gpu ? '<span class="tag">GPU</span>' : ''}</div>
    ${rolePicks(r)}
    <p class="small">${esc(r.mission)}</p><p class="small muted">参考：${esc((r.refs || []).join('、'))}</p>
    <details><summary>职责、禁止事项与我的长期要求</summary>
      <p class="small"><b>职责</b></p>${(r.duties || []).map(d => `<p class="small">· ${esc(d)}</p>`).join('')}
      <p class="small"><b>禁止</b></p>${(r.forbidden || []).map(d => `<p class="small">· ${esc(d)}</p>`).join('')}
      <label>长期要求（会写入该角色每次的任务说明）</label><textarea id="note-${esc(r.id)}" maxlength="1500">${esc(note)}</textarea>
      <div class="row end" style="margin-top:8px"><button data-act="saveRole" data-role="${esc(r.id)}">保存长期要求</button></div></details></div>`;
}

/* ---------------------------------------------------------------- data accounts and downloads */
const AUTHS = {bearer: '令牌（Authorization: Bearer）', basic: '用户名和密码，或以密钥作用户名', header: '请求头中的密钥', query: '网址参数中的密钥'};
function needCard(s) {
  return `<div class="card blocked" style="margin-top:14px"><h3>下载数据前需要你处理</h3>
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
    <p class="small muted">可以关闭工作台，下载会在后台继续；中断后从断点接着下载。</p></div>`;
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

/* ---------------------------------------------------------------- settings */
let doctorResult = null;
function syncBox() {
  const g = D.gitSync, line = (name, r) => r ? `<p class="small">${name}：<a href="#" data-act="openSync" data-to="${name === '网站' ? 'site' : 'repo'}">${esc(r.url.replace('https://', ''))}</a> · ${r.files} 个文件，上次更新 ${r.changed} 个${r.removed ? `，删除 ${r.removed} 个` : ''}</p>${(r.skipped || []).slice(0, 5).map(x => `<p class="small muted">未覆盖：${esc(x)}</p>`).join('')}` : '';
  return `<div class="syncbox"><div class="row spread"><b>GitHub 与网站每日更新</b><label class="small"><input type="checkbox" data-act="syncOnOff" ${g.on ? 'checked' : ''}> 开启</label></div>
    <p class="small muted">更新分成两部分：AI Paper 更新科研代码库和网站 Research 栏目（下面显示这一部分，开关也只控制它）；AI App 更新软件代码库和网站 Tools 栏目，在 AI App 中查看。你在 H2 批准发布的课程列在 Tools 栏目。「立即同步」两部分都更新。<b>这些位置都是公开的。</b>原始数据和其他文件不上传。</p>
    ${g.error ? `<p class="small" style="color:var(--bad)">⚠ ${esc(g.error)}</p>` : ''}<p class="small">${g.running ? '⏳ 正在同步…' : g.last_ok ? '✅ 上次成功：' + esc(g.last_ok.slice(5, 16).replace('T', ' ')) : '还没有同步过'}${g.on ? ' · 每天更新一次，下次 ' + esc(g.next.slice(5, 16).replace('T', ' ')) : ''}</p>${(g.notes || []).map(x => `<p class="small muted">${esc(x)}</p>`).join('')}${line('代码库', g.repo)}${line('网站', g.site)}
    <button data-act="gitSync" ${g.ready && !g.running ? '' : 'disabled'}>立即同步</button></div>`;
}

function settingsPage() {
  const s = D.settings, L = D.limits;
  const tools = doctorResult ? Object.entries(doctorResult.tools).map(([k, v]) => `<tr><td>${esc(k)}</td><td>${v ? '✅ ' + esc(v) : '❌ 未安装'}</td></tr>`).join('') : '';
  const auth = doctorResult ? Object.entries(doctorResult.auth).map(([k, v]) => `<tr><td>${esc(PROV[k])}</td><td>${v.ok ? '✅' : '❌'} ${esc(v.detail)}${doctorResult.live && doctorResult.live[k] ? ' · 实测 ' + (doctorResult.live[k].ok ? '✅' : '❌ ' + esc(doctorResult.live[k].detail || '')) : ''}</td></tr>`).join('') : '';
  return `<div class="grid g2"><div class="card"><h3>订阅平台</h3>
    <p class="small muted">只使用已登录的 Claude Code 与 Codex 订阅，不配置付费 API。每个角色用哪个模型、是否交叉验证，在「角色团队」中选择。</p>
    <label><input type="checkbox" id="set-claude" style="width:auto" ${s.claude ? 'checked' : ''}> 启用 Claude Code</label>
    <label><input type="checkbox" id="set-codex" style="width:auto" ${s.codex ? 'checked' : ''}> 启用 Codex</label>
    <label><input type="checkbox" id="set-switch" style="width:auto" ${s.switch ? 'checked' : ''}> 一个平台额度用尽时，普通步骤自动切换到另一平台（设为“不交叉验证”的角色会等待所选平台恢复）</label>
    <h3 style="margin-top:12px">使用的模型</h3><p class="small muted">每次启动或继续流程时，自动检索并使用各平台推理最强的模型。新模型随 Claude 和 Codex 桌面应用更新，请保持两个应用自动更新。</p>
    ${['claude', 'codex'].map(p => { const m = (D.models || {})[p]; return `<p class="small"><b>${EXEC[p]}</b>：${m && m.model ? `${esc(m.last_used || m.model)} · 推理强度 ${esc(m.effort)} · CLI ${esc((m.version.match(/\d+\.[\w.-]+/) || [m.version])[0])}` : '启动流程或点「检查工具与登录」后显示'}</p>`; }).join('')}
    <label>推理强度（越高越慢，也越快用完额度）</label><select id="set-effort">${[['', '默认（xhigh）'], ['high', 'high'], ['xhigh', 'xhigh'], ['max', 'max（最深，最耗额度）']].map(([v, t]) => `<option value="${v}" ${(s.effort || '') === v ? 'selected' : ''}>${t}</option>`).join('')}</select>
    <div class="row end"><button class="primary" data-act="saveSettings">保存</button></div></div>
    <div class="card"><h3>运行限制</h3><div class="kv">
      <span class="k">每条流水线</span><span>同时最多 ${L.runs_per_line} 个运行</span><span class="k">全部</span><span>同时最多 ${L.runs_total} 个</span>
      <span class="k">GPU</span><span>同时 ${L.gpu_slots} 个高显存步骤</span><span class="k">自动重试</span><span>每步最多 ${L.work_attempts} 次</span>
      <span class="k">付费 API</span><span>${L.paid_api ? '允许' : '不使用'}，外部支出 ${L.external_spend}</span></div></div></div>
    <div class="grid g2" style="margin-top:14px"><div class="card"><h3>管理与自动化平台</h3>
      <table>${[['paperclip', 'Paperclip', D.integrations.paperclip.role], ['n8n', 'n8n', D.integrations.n8n.role], ['bridge', '本机接口', D.integrations.bridge.role]].map(([k, n, d]) => `<tr><td><b>${n}</b></td><td>${D.services[k] ? '✅ 在线' : '⚪ 离线'}<div class="small muted">${esc(d)}</div></td></tr>`).join('')}</table>
      <div class="row" style="margin-top:8px"><button data-act="svcStart">启动服务</button><button data-act="svcStop">停止服务</button><button data-act="openPaperclip">打开 Paperclip</button><button data-act="openN8n">打开 n8n</button></div>
      <div class="row" style="margin-top:8px"><button data-act="board">同步角色到 Paperclip</button><button data-act="installFlows">安装 n8n 流程（会重启 n8n）</button><button data-act="flows">查看流程状态</button></div>
      ${flowState ? Object.entries(flowState).map(([n, on]) => `<p class="small">${on ? '✅' : '⚪ 未启用'} ${esc(n)}</p>`).join('') : ''}</div>
    <div class="card"><h3>发布账号</h3><p class="small muted">密钥只保存在本机 Windows 凭据管理器，不进入网页、n8n、Paperclip 或 AI 提示。</p>
      <div class="row"><span>Socialync ${D.keys.social ? '✅ 已绑定' : '⚪ 未绑定'}</span><button data-act="bindKey" data-service="social">绑定密钥</button></div>
      <div class="row" style="margin-top:6px"><span>GitHub 网站（ozatlas） ${D.keys.github ? '✅ 已绑定' : '⚪ 未绑定'}</span><button data-act="bindKey" data-service="github">绑定令牌</button></div>
      <div class="row" style="margin-top:6px"><span>GitHub 科研（个人账号） ${D.keys.research ? '✅ 已绑定' : '⚪ 未绑定'}</span><button data-act="bindKey" data-service="research">绑定令牌</button></div>
      <label>科研代码库（用户名/仓库名，只用于论文和每日更新，不是软件的位置）</label><div class="row" style="flex-wrap:nowrap"><input id="repo" value="${esc(s.research_repo)}" placeholder="例：lofophil/research"><button data-act="repo">保存</button></div>
      ${syncBox()}
      <p class="small muted">网站：${esc(D.publishing.site)} · 软件代码库：${esc(D.publishing.app.repo)}</p>
      <button data-act="conns">检查连接</button>${conns ? `<p class="small">${conns.social.bound ? (conns.social.ok ? `Socialync 套餐 ${esc(conns.social.plan)}，${conns.social.canPost ? '可发布' : '不可发布：' + esc(conns.social.reason)}，剩余 ${esc(conns.social.remaining)}` : esc(conns.social.error)) : 'Socialync 未绑定'}</p>${Object.entries(conns.github.repos || {}).map(([r, v]) => `<p class="small">${esc(r)}：${esc(v)}</p>`).join('')}` : ''}</div></div>
    <div class="card" style="margin-top:14px"><div class="row spread"><h3>环境检查</h3><div class="row">
      <button data-act="doctor">检查工具与登录</button><button data-act="doctorLive">实测两个平台（各发一个极小任务）</button></div></div>
      ${doctorResult ? `<table>${auth}${tools}</table>` : '<p class="small muted">点击检查，查看本机工具链和两个 CLI 的登录状态。</p>'}</div>`;
}

/* ---------------------------------------------------------------- events */
document.addEventListener('click', async e => {
  const t = e.target.closest('[data-go],[data-act],[data-run],[data-line],[data-filter],[data-tab],[data-file],[data-open]');
  if (!t) return;
  if (t.dataset.go) return go(t.dataset.go);
  if (t.dataset.run) return go('run', t.dataset.run);
  if (t.dataset.line) { lineChoice = t.dataset.line; const d = $('#direction').value; render(); $('#direction').value = d; return; }
  if (t.dataset.filter) { filter = t.dataset.filter; return render(); }
  if (t.dataset.tab) { docTab = +t.dataset.tab; return render(); }
  if (t.dataset.file) {
    const p = t.dataset.file;
    if (/\.(md|json|csv|txt|bib|srt|py|cs|xaml)$/i.test(p)) {
      const r = await request({cmd: 'file', id: runId, path: p}).catch(() => null);
      if (r) { detailData.docs = [{title: p.split('/').pop(), text: r.text || '（空）'}]; docTab = 0; render(); window.scrollTo(0, 0); $('#content').scrollTop = 0; }
    } else act({cmd: 'open', id: runId, path: p.split('/').slice(0, -1).join('/')});
    return;
  }
  if (t.dataset.open) return act({cmd: 'open', id: runId, path: t.dataset.open});
  const a = t.dataset.act;
  if (a === 'refresh') return load();
  if (a === 'create') {
    const direction = $('#direction').value.trim(), sel = $('#project').value;
    if (direction.length < 4) return toast('请写清问题与产品目标', true);
    const q = {cmd: 'create', line: lineChoice, direction, refs: newRefs};
    if (sel === '__new') { q.newProject = $('#newProject').value.trim(); if (!q.newProject) return toast('请填写新项目名称', true); }
    else if (sel) q.project = sel;
    return act(q, r => { runId = r.id; page = 'run'; newRefs = []; });
  }
  if (a === 'pickRefs' || a === 'addRefs') {
    toast('请在弹出的窗口中选择文件');
    const r = await request({cmd: 'pickFiles'}).catch(() => null);
    if (!r || !r.files.length) return;
    if (a === 'addRefs') return act({cmd: 'addRefs', id: runId, files: r.files});
    newRefs = [...new Set([...newRefs, ...r.files])]; return render();
  }
  if (a === 'dropRef') { newRefs.splice(+t.dataset.i, 1); return render(); }
  if (a === 'approve') {
    const q = {cmd: 'approve', id: runId, gate: t.dataset.gate, note: $('#note').value};
    const chosen = [...document.querySelectorAll('.chan:checked')].map(e => e.value);
    if (chosen.length) {
      q.publish = {channels: chosen};
      if (chosen.some(c => SOCIAL.includes(c))) {
        const prof = (conns && conns.social.profiles || []).find(p => p.id === $('#profile').value);
        if (!prof) return toast('请先读取并选择 Socialync 资料组', true);
        Object.assign(q.publish, {profile: prof.id, start: new Date($('#start').value).toISOString(), interval_hours: +$('#interval').value, tiktok_privacy: $('#privacy').value,
          accounts: Object.fromEntries(Object.entries(prof.accounts).map(([k, v]) => [k, v.id]))});
      }
      if (!confirm('将公开发布到：' + chosen.map(c => D.publishing.channel_names[c]).join('、') + '。公开后撤回需到各平台操作。确认？')) return;
    }
    return act(q);
  }
  if (a === 'conns') { toast('正在读取账号…'); const r = await request({cmd: 'connections'}).catch(() => null); if (r) { conns = r.connections; if (conns.social.error) toast(conns.social.error, true); await load(); } return; }
  if (a === 'publishAgain') { const v = $('#restartAt') && $('#restartAt').value; return act({cmd: 'publishAgain', id: runId, start: v ? new Date(v).toISOString() : '', interval_hours: 24}); }
  if (a === 'resolve') return act({cmd: 'resolve', id: runId, channel: t.dataset.ch, published: !!t.dataset.ok});
  if (a === 'openPaper' || a === 'openSoftware') return act({cmd: a});
  if (a === 'metrics') return act({cmd: 'metrics'});
  if (a === 'openBoard') return act({cmd: 'openApp', app: 'paperclip', id: runId});
  if (a === 'openPaperclip' || a === 'openN8n') return act({cmd: 'openApp', app: a === 'openN8n' ? 'n8n' : 'paperclip'});
  if (a === 'svcStart') { toast('正在启动，约需 1 分钟…'); return act({cmd: 'services', action: 'start'}); }
  if (a === 'svcStop') { if (confirm('停止 Paperclip、n8n 和本机接口？定时同步会停止，流水线不受影响。')) act({cmd: 'services', action: 'stop'}); return; }
  if (a === 'board') { toast('正在同步…'); return act({cmd: 'board'}); }
  if (a === 'flows') return act({cmd: 'flows'}, r => { flowState = r.flows; });
  if (a === 'installFlows') { if (confirm('将备份 n8n 数据库、导入 4 个流程、停用 v3 旧流程并重启 n8n。继续？')) { toast('正在安装，约需 1–2 分钟…'); act({cmd: 'installFlows'}, r => { flowState = r.flows; }); } return; }
  if (a === 'bindKey') return act({cmd: 'bindKey', service: t.dataset.service});
  if (a === 'accountPage') return act({cmd: 'accountPage', id: page === 'run' ? runId : '', account: t.dataset.id, key: !!t.dataset.key});
  if (a === 'addAccount') return act({cmd: 'addAccount', name: $('#ac-name').value, host: $('#ac-host').value, auth: $('#ac-auth').value, param: $('#ac-param').value, register: $('#ac-register').value},
    () => ['name', 'host', 'param', 'register'].forEach(k => { const e = $('#ac-' + k); if (e) e.value = ''; }));
  if (a === 'addSuggested') { if (confirm('这个网站由 AI 建议。绑定后，密钥会发送给 ' + t.dataset.host + '。你已核对网址并信任它？')) act({cmd: 'addAccount', id: runId, need: t.dataset.id}); return; }
  if (a === 'removeAccount') { if (confirm('删除「' + t.dataset.name + '」和保存在本机的密钥？')) act({cmd: 'removeAccount', account: t.dataset.id}); return; }
  if (a === 'forgetKey') { if (confirm('删除「' + t.dataset.name + '」保存在本机的密钥？')) act({cmd: 'forgetKey', account: t.dataset.id}); return; }
  if (a === 'skipData') { if (confirm('不使用「' + t.dataset.name + '」对应的数据？相关分析会缩小范围，并在论文中说明。')) act({cmd: 'skipData', id: runId, need: t.dataset.id}); return; }
  if (a === 'openRaw') return act({cmd: 'open', id: runId, path: '01_Raw_Data'});
  if (a === 'gitSync') return act({cmd: 'gitSync', all: true});
  if (a === 'syncOnOff') return act({cmd: 'settings', github_sync: t.checked});
  if (a === 'openSync') { e.preventDefault(); return act({cmd: 'openSync', to: t.dataset.to}); }
  if (a === 'repo') return act({cmd: 'repo', repo: $('#repo').value});
  if (a === 'ask') {
    const text = $('#ask').value.trim();
    if (text.length < 2) return toast('请先写下你的问题或想法', true);
    t.disabled = true;   // a second click must not send the question twice
    const r = await act({cmd: 'ask', id: runId, text, to: $('#askTo').value}, () => { if ($('#ask')) $('#ask').value = ''; });
    if (!r) t.disabled = false;
    return;
  }
  if (a === 'useProposal') {
    const p = detailData.run.discussion[+t.dataset.i].proposal, n = $('#note'), old = n.value;
    const next = putNote && old.includes(putNote) ? old.replace(putNote, () => p) : old.includes(p) ? old : (old.trim() ? old.trimEnd() + '\n\n' : '') + p;
    n.value = next; putNote = p; n.scrollIntoView({block: 'center'}); n.focus();
    return toast(next.length > 4000 ? `意见共 ${next.length} 字，超过 4000 字，请精简` : '已放入，可以继续修改；确认后点「退回修改」', next.length > 4000);
  }
  if (a === 'revise') {
    const note = $('#note').value.trim(), restart = $('#restart').value;
    if (note.length < 2) return toast('请写明要更正什么', true);
    if (!restart) return toast('请选择从哪一步开始', true);
    return act({cmd: 'revise', id: runId, note, restart});
  }
  if (a === 'reject') {
    const note = $('#note').value.trim();
    if (note.length < 2) return toast('退回时请写明修改意见', true);
    return act({cmd: 'reject', id: runId, gate: t.dataset.gate, note, restart: $('#restart').value});
  }
  if (a === 'decide') {
    const note = $('#note').value.trim();
    if (note.length < 2) return toast('请先写下你的意见', true);
    t.disabled = true;
    const r = await act({cmd: 'decide', id: runId, note}, () => { if ($('#note')) $('#note').value = ''; });
    if (!r) t.disabled = false;
    return;
  }
  if (a === 'retryStep') {
    if ($('#note').value.trim()) return toast('你已写了意见，请点「提交意见并继续」；不需要意见请先清空', true);
    return act({cmd: 'resume', id: runId});
  }
  if (a === 'continueIssues') return act({cmd: a, id: runId, note: $('#note') ? $('#note').value.trim() : ''});
  if (['pause', 'resume'].includes(a)) return act({cmd: a, id: runId});
  if (a === 'cancel') { if (confirm(detailData.run.revising ? '放弃本次修订，恢复为已验收的版本？这次修改的内容不保留。' : '终止后该运行不再继续（已有文件保留）。确认终止？')) act({cmd: 'cancel', id: runId}); return; }
  if (a === 'openProject') return act({cmd: 'open', id: runId, path: ''});
  if (a === 'saveRole') { const id = t.dataset.role; return act({cmd: 'role', role: id, note: $('#note-' + id).value}); }
  if (a === 'rolesDefault') { if (confirm('把所有角色的模型和交叉验证方式恢复为默认？长期要求不受影响。')) act({cmd: 'rolesDefault'}); return; }
  if (a === 'saveSettings') return act({cmd: 'settings', claude: $('#set-claude').checked, codex: $('#set-codex').checked, switch: $('#set-switch').checked, effort: $('#set-effort').value});
  if (a === 'doctor' || a === 'doctorLive') {
    if (a === 'doctorLive' && !confirm('将向 Claude Code 和 Codex 各发送一个极小的真实任务（消耗少量订阅额度）。继续？')) return;
    toast('正在检查…');
    const r = await request({cmd: 'doctor', live: a === 'doctorLive'}).catch(() => null);
    if (r) { doctorResult = r.doctor; await load(); }
  }
});
document.addEventListener('change', async e => {
  if (e.target.dataset.pick) { const t = e.target, busy = D.runs.find(r => r.acting && r.acting.role === t.dataset.role);
    if (busy && t.dataset.pick === 'role_provider' && !confirm(`${t.dataset.role} 正在执行「${busy.step_title}」（${EXEC[busy.acting.provider]}）。\n\n现在更换会停止当前执行，由新选择接着做，已写好的文件保留。确定更换？`)) return render();
    if (!await act({cmd: 'rolePick', role: t.dataset.role, key: t.dataset.pick, value: t.value})) render(); return; }
  if (e.target.id === 'project') $('#newProject').disabled = e.target.value !== '__new';
});
setInterval(() => { if (['home', 'runs', 'run', 'budget', 'accounts'].includes(page) && !composing && (!document.activeElement.matches('textarea,input,select') || talkingNow())) load(true); }, 5000);
const talkingNow = () => page === 'run' && document.activeElement.matches('textarea') && !!(detailData && detailData.run.talking);
document.addEventListener('compositionstart', () => composing = true);
document.addEventListener('compositionend', () => composing = false);

window.selfTest = function () {
  const checks = {sidebar: !!$('#side button'), lines: !!D && Object.keys(D.lines).length === 3, roles: !!D && D.roles.length >= 30};
  return {passed: Object.values(checks).every(Boolean), checks};
};
if (host) load();
