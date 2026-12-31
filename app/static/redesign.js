/* AI Stock Lab — V2 UI layer (分析 / 持仓 / 复盘 + 设置)
   Runs on top of legacy app.js: keeps existing APIs/modals/backtest/K-line; rebuilds visible pages. */
(function () {
  'use strict';

  const $ = (s, r = document) => r.querySelector(s);
  const $$ = (s, r = document) => Array.from(r.querySelectorAll(s));
  const esc = (v) => String(v == null ? '' : v).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;').replace(/'/g, '&#39;');
  const inlineMd = (s) => esc(s).replace(/`([^`]+)`/g, '<code>$1</code>').replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>');
  const ICON = {
    close: '<svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"><path d="M6 6l12 12M18 6L6 18"/></svg>',
    chart: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"><path d="M4 19h16"/><path d="M6 15l4-5 3 3 5-7"/><path d="M18 6h-4M18 6v4"/></svg>',
    refresh: '<svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M20 11a8 8 0 1 0-2.3 5.7"/><path d="M20 4v7h-7"/></svg>',
  };

  /* ── API helpers ─────────────────────────────────────────────────────────── */
  async function api(method, path, body, opts = {}) {
    const cfg = { method, headers: {} };
    if (body !== undefined) { cfg.headers['Content-Type'] = 'application/json'; cfg.body = JSON.stringify(body); }
    const res = await fetch('/api' + path, cfg);
    if (opts.blob) {
      if (!res.ok) throw new Error('HTTP ' + res.status);
      return res.blob();
    }
    const data = await res.json().catch(() => null);
    if (!res.ok) {
      let msg = data && data.detail;
      if (Array.isArray(msg)) msg = msg.map(x => (x && x.msg) || JSON.stringify(x)).join('；');
      else if (msg && typeof msg === 'object') msg = JSON.stringify(msg);
      throw new Error(msg || ('HTTP ' + res.status));
    }
    return data;
  }
  const GET = (p) => api('GET', p);
  const POST = (p, b) => api('POST', p, b || {});
  const PATCH = (p, b) => api('PATCH', p, b || {});
  const DEL = (p) => api('DELETE', p);
  function showToast(msg, type = 'info') {
    if (typeof window.toast === 'function') { window.toast(String(msg), type); return; }
    const el = $('#toast');
    if (!el) return;
    el.textContent = String(msg);
    el.className = 'toast show' + (type === 'error' ? ' error' : '');
    clearTimeout(el._t);
    el._t = setTimeout(() => { el.className = 'toast'; }, 2800);
  }
  function downloadText(filename, text, mime = 'text/markdown;charset=utf-8') {
    const blob = new Blob([text], { type: mime });
    const a = document.createElement('a');
    a.href = URL.createObjectURL(blob);
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(a.href), 1000);
    showToast('已导出 ' + filename);
  }

  /* ── formatting ──────────────────────────────────────────────────────────── */
  const nf = (v, d = 2) => Number(v).toLocaleString('en-US', { minimumFractionDigits: d, maximumFractionDigits: d });
  function fmtNum(v, d = 2, signed = false) {
    if (v == null || v === '' || Number.isNaN(Number(v))) return '—';
    const n = Number(v);
    return (signed && n > 0 ? '+' : '') + nf(n, d);
  }
  function fmtScore(v) { return v == null || v === '' || Number.isNaN(Number(v)) ? '—' : Number(v).toFixed(1); }
  function fmtPct(v, d = 2, signed = true) {
    if (v == null || v === '' || Number.isNaN(Number(v))) return '—';
    const n = Number(v);
    return (signed && n > 0 ? '+' : '') + n.toFixed(d) + '%';
  }
  function fmtMoney(v, d = 2, signed = false) {
    if (v == null || v === '' || Number.isNaN(Number(v))) return '—';
    const n = Number(v);
    const sign = n < 0 ? '-' : (signed && n > 0 ? '+' : '');
    return sign + '¥' + Math.abs(n).toLocaleString('en-US', { minimumFractionDigits: d, maximumFractionDigits: d });
  }
  function fmtHkd(v, d = 2, signed = false) {
    if (v == null || v === '' || Number.isNaN(Number(v))) return '—';
    const n = Number(v);
    const sign = n < 0 ? '-' : (signed && n > 0 ? '+' : '');
    return sign + 'HK$' + Math.abs(n).toLocaleString('en-US', { minimumFractionDigits: d, maximumFractionDigits: d });
  }
  function fmtInt(v) { return v == null || v === '' ? '—' : Number(v).toLocaleString('en-US'); }
  function clsSigned(v) { return v == null ? '' : (Number(v) > 0 ? 'up' : (Number(v) < 0 ? 'down' : 'flat')); }
  const normCode = (c) => String(c == null ? '' : c).trim().toUpperCase().replace(/\.(SH|SZ)$/i, '');

  const V_ORDER = { keep: 0, watch: 1, reject: 2 };
  const G_ORDER = { A: 0, B: 1, C: 2 };
  function verdictBadge(v) {
    if (!v) return '<span class="muted">—</span>';
    return `<span class="pill ${esc(v)}">${esc(v)}</span>`;
  }
  function gradeBadge(g) {
    if (!g) return '<span class="muted">—</span>';
    return `<span class="grade ${esc(g)}">${esc(g)}</span>`;
  }
  function signalPill(sig) {
    const s = String(sig || '');
    if (/买入/.test(s)) return `<span class="pill buy">${esc(s)}</span>`;
    if (/持有/.test(s)) return `<span class="pill hold">${esc(s)}</span>`;
    if (/卖出/.test(s)) return `<span class="pill sell">${esc(s)}</span>`;
    if (!s) return '<span class="muted">—</span>';
    return `<span class="pill observe">${esc(s)}</span>`;
  }
  function statusLabel(st) {
    return ({ completed: '已完成', failed: '失败', pending: '排队中', running: '进行中', cancelled: '已取消', stopped: '已停止', stopping: '停止中' })[st] || st || '—';
  }
  function statusPill(st) {
    const cls = st === 'completed' ? 'keep' : (st === 'failed' ? 'reject' : (st === 'running' || st === 'stopping' ? 'observe' : 'neutral'));
    return `<span class="pill ${cls}">${esc(statusLabel(st))}</span>`;
  }
  function bulletList(text, cls = 'dc-list') {
    const parts = String(text || '').split(/[；;\n]+/).map(s => s.replace(/^[\s\-*·•\d.、)）]+/, '').trim()).filter(Boolean);
    if (!parts.length) return '<span class="muted">—</span>';
    return `<ul class="${cls}">${parts.map(p => `<li>${esc(p)}</li>`).join('')}</ul>`;
  }
  function reportSummaryBullets(md) {
    const m = String(md || '').match(/##\s*一句话摘要\s*\n([\s\S]*?)(?=\n##\s|$)/);
    if (!m) return [];
    return m[1].split('\n').map(l => l.trim()).filter(l => l.startsWith('- ')).map(l => l.slice(2).trim());
  }

  /* ── state ───────────────────────────────────────────────────────────────── */
  const V = {
    main: 'analysis',
    atab: 'stocks',
    stocks: {
      loaded: false, loading: false, lists: [], stocks: [], rules: null, reports: [], batches: [], scorecard: [], scorecardMode: 'close',
      activeListId: null, search: '', selected: new Set(), selectionInitFor: null, promptId: '', compareId: '', cutoff: '',
      tab: 'reports', reportSearch: '', reportSignal: '', selectedReports: new Set(),
      runningBatchId: null, pollTimer: null, batchBusy: false, reportFilterOpen: false,
    },
    reports: {
      mode: 'selection', loaded: false,
      wlList: [], wlDocs: { full: null, self: null }, wlId: null,
      version: 'strict', view: 'stock', verdict: '', industry: '', market: 'all', search: '',
      sort: { key: 'rank', dir: 'asc' }, isort: { key: 'count', dir: 'desc' }, expanded: null,
      tasks: [], tasksLoaded: false, taskDetail: null, taskView: 'industry', taskIndustry: '', taskStatus: '',
      taskCompare: null, taskPick: [], taskBusy: false,
    },
    hold: {
      loaded: false, loading: false, loadingHoldings: false, holdings: null, alerts: null, reviewReport: null, reportList: [],
      reportStatuses: {}, reportLabels: {}, proposals: [], pending: null, expandedId: null,
      sort: { key: 'market_value_cny', dir: 'desc' }, alertFilter: 'all', alertExpanded: true, reviewPanel: null,
      contextPrompt: null, pendingReportName: null,
    },
    settings: { loaded: false, policy: null, rules: null, standards: null, contexts: [], promptPlaceholders: {} },
    cards: null,
    drawerCode: null,
    reader: null,
    taskForm: false,
    backtestMoved: false,
  };

  /* ── topbar / routing ────────────────────────────────────────────────────── */
  function updateBell() {
    const n = Number(V.hold.alerts?.unread ?? S?.alerts?.unread ?? 0);
    const el = $('#v2-bell-count');
    if (!el) return;
    el.textContent = n > 99 ? '99+' : String(n);
    el.classList.toggle('hidden', n <= 0);
  }

  function setMain(main) {
    V.main = main;
    const views = { analysis: 'view-analysis', holdings: 'view-holdings', backtest: 'view-backtest', settings: 'view-settings' };
    $$('#main > .view').forEach(v => v.classList.toggle('active', v.id === views[main]));
    $$('#v2-nav .nav-btn').forEach(b => b.classList.toggle('active', main !== 'settings' && b.dataset.v2Main === main));
    const gear = $('#v2-settings-btn');
    if (gear) gear.classList.toggle('active', main === 'settings');
    $('#overlay-root').innerHTML = '';
    V.drawerCode = null; V.reader = null; V.taskForm = false;
    if (main === 'analysis') {
      $('#analysis-stocks').classList.toggle('active', V.atab === 'stocks');
      $('#analysis-report').classList.toggle('active', V.atab === 'report');
      if (V.atab === 'stocks') ensureStocksView(); else { $('#report-picker-wrap')?.classList.remove('hidden'); ensureReportsView(); }
    } else if (main === 'holdings') {
      loadHoldingsViewData();
    } else if (main === 'backtest') {
      showBacktest();
    } else if (main === 'settings') {
      loadSettingsData();
    }
  }

  function setAnalysisTab(tab) {
    V.atab = tab === 'report' ? 'report' : 'stocks';
    $$('#analysis-tabs .subtab').forEach(b => b.classList.toggle('active', b.dataset.atab === V.atab));
    $('#analysis-stocks').classList.toggle('active', V.atab === 'stocks');
    $('#analysis-report').classList.toggle('active', V.atab === 'report');
    const picker = $('#report-picker-wrap');
    if (picker) picker.classList.toggle('hidden', !(V.atab === 'report' && V.reports.mode === 'selection'));
    if (V.atab === 'stocks') ensureStocksView(); else ensureReportsView();
  }

  function setSettingsTab(tab) {
    V.settings.tab = tab;
    $$('#settings-tabs .subtab').forEach(b => b.classList.toggle('active', b.dataset.stab === tab));
    renderSettings();
    const c = $('#settings-content'); if (c) c.scrollTop = 0;
  }

  function jumpSettings(tab) {
    setMain('settings');
    setSettingsTab(tab || 'policy');
  }

  function showBacktest() {
    if (!V.backtestMoved) {
      const page = $('#page-backtest');
      const host = $('#v2-backtest-host');
      if (page && host) { host.appendChild(page); page.classList.add('active'); V.backtestMoved = true; }
    }
    try { if (typeof window.renderBtPage === 'function') window.renderBtPage(); } catch (e) { /* legacy handles */ }
  }

  /* ══════════════════════════════════════════════════════════════════════════
     分析 › 个股分析（清单 + 批量分析 + 规则成绩单）
     ══════════════════════════════════════════════════════════════════════════ */
  // 批量分析 / 对照规则下拉：只列「回测用 / 通用」个股规则（当下用规则不进成绩单）
  function stockRules(includeLive = false) {
    return ((V.stocks.rules || {}).rules || []).filter(r => r.scope === 'stock' && (includeLive || (r.purpose || 'backtest') !== 'live'));
  }
  // 同股票 + 同分析截止日（按日）下，其他规则的已完成报告（只用于展示得分，不做赎回/收益对比）
  function reportPeers(r, reports) {
    const day = String(r.market_data_cutoff || '').slice(0, 10);
    if (!day) return [];
    const code = normCode(r.stock_code);
    return (reports || []).filter(x => x && x.id !== r.id && x.status === 'completed' && x.composite_score != null
      && normCode(x.stock_code) === code && String(x.market_data_cutoff || '').slice(0, 10) === day
      && String(x.prompt_version_id) !== String(r.prompt_version_id));
  }
  function activeRule() {
    const rs = stockRules();
    return rs.find(r => String(r.prompt_id) === String(V.stocks.promptId)) || rs.find(r => r.is_standard) || rs.find(r => r.status === 'active') || rs[0] || null;
  }
  function ensureStocksView() {
    const cont = $('#analysis-stocks');
    if (!V.stocks.loaded && !V.stocks.loading) {
      cont.innerHTML = '<div class="v2-loading">正在加载清单与股票库…</div>';
      loadStocksData();
      return;
    }
    if (V.stocks.loaded) renderStocksView();
  }
  async function loadStocksData(opts = {}) {
    if (V.stocks.loading) return;
    V.stocks.loading = true;
    try {
      const [lists, stocks, rules, reports, batches, scorecard] = await Promise.all([
        GET('/stock-lists'), GET('/stocks'), GET('/rules'), GET('/reports?limit=100000').catch(() => []),
        GET('/batches').catch(() => []), GET('/prompt-scorecard').catch(() => []),
      ]);
      V.stocks.lists = Array.isArray(lists) ? lists : [];
      V.stocks.stocks = Array.isArray(stocks) ? stocks : [];
      V.stocks.rules = rules || { rules: [] };
      V.stocks.reports = Array.isArray(reports) ? reports : [];
      V.stocks.batches = Array.isArray(batches) ? batches : [];
      V.stocks.scorecard = Array.isArray(scorecard) ? scorecard : [];
      V.stocks.loaded = true;
      const rs = stockRules();
      const curOk = rs.some(r => String(r.prompt_id) === String(V.stocks.promptId));
      if (!curOk) {
        const def = rs.find(r => r.is_standard) || rs.find(r => r.status === 'active') || rs[0];
        V.stocks.promptId = def ? String(def.prompt_id) : '';
      }
      if (!V.stocks.activeListId) {
        const preset = V.stocks.lists.find(l => l.source === 'preset' && l.name === '沪深300') || V.stocks.lists.find(l => l.source === 'preset');
        V.stocks.activeListId = preset ? String(preset.id) : 'all';
      }
      const active = V.stocks.lists.find(l => String(l.id) === String(V.stocks.activeListId));
      if (active && active.source === 'preset' && !active.stocks?.length) V.stocks.activeListId = 'all';
      syncStocksSelectionForList();
      renderStocksView();
    } catch (e) {
      V.stocks.loading = false;
      $('#analysis-stocks').innerHTML = `<div class="v2-loading">加载失败：${esc(e.message)} <button class="v2-linklike" data-v2-act="reload-stocks">重试</button></div>`;
      return;
    }
    V.stocks.loading = false;
  }
  function listById(id) {
    if (String(id) === 'all') return null;
    return V.stocks.lists.find(l => String(l.id) === String(id)) || null;
  }
  function activeListStockCodes() {
    const lst = listById(V.stocks.activeListId);
    if (!lst) return V.stocks.stocks.map(s => s.code);
    return (lst.stocks || []).map(s => s.code);
  }
  function stocksInActiveList() {
    const lst = listById(V.stocks.activeListId);
    if (!lst) return V.stocks.stocks.slice();
    const byCode = new Map(V.stocks.stocks.map(s => [s.code, s]));
    return (lst.stocks || []).map(x => byCode.get(x.code) || { id: x.id, code: x.code, name: x.name, latest_report: null });
  }
  function syncStocksSelectionForList(force = false) {
    const key = String(V.stocks.activeListId) + '|' + V.stocks.lists.length + '|' + V.stocks.stocks.length;
    if (!force && V.stocks.selectionInitFor === key) return;
    V.stocks.selectionInitFor = key;
    V.stocks.selected = new Set(activeListStockCodes());
  }
  function switchStockList(id) {
    V.stocks.activeListId = String(id);
    V.stocks.search = '';
    syncStocksSelectionForList(true);
    renderStocksView();
  }
  function stocksVisible() {
    const q = V.stocks.search.trim().toLowerCase();
    return stocksInActiveList().filter(s => !q || (String(s.name || '') + ' ' + s.code).toLowerCase().includes(q));
  }
  function stockSearchBox() { return $('#stocks-search'); }

  function renderStocksView() {
    const cont = $('#analysis-stocks');
    if (!cont || !V.stocks.loaded) return;
    const st = V.stocks;
    const lst = listById(st.activeListId);
    const listStocks = stocksInActiveList();
    const visible = stocksVisible();
    const visibleCodes = visible.map(s => s.code);
    const allChecked = visible.length > 0 && visible.every(s => st.selected.has(s.code));
    const selCount = listStocks.filter(s => st.selected.has(s.code)).length;
    const isAll = !lst;
    const isPreset = Boolean(lst && lst.source === 'preset');
    const presetLists = st.lists.filter(l => l.source === 'preset');
    const myLists = st.lists.filter(l => l.source !== 'preset');

    const sideItem = (l) => {
      const active = String(st.activeListId) === String(l.id);
      const count = (l.stocks || []).length;
      const preset = l.source === 'preset';
      return `<button type="button" class="list-nav-item${active ? ' active' : ''}" data-v2-list-id="${esc(l.id)}" title="${esc(l.description || l.name)}">
        <span class="list-nav-name">${esc(l.name)}</span>${preset ? '<span class="v2-tag preset">预设</span>' : ''}<span class="list-nav-count">${count}</span>
      </button>`;
    };
    const sidebar = `<aside class="lists-sidebar">
      <div class="sidebar-head"><span>我的清单</span><button type="button" class="btn sm" data-v2-act="new-list">+ 新建</button></div>
      <nav class="list-nav" aria-label="股票清单">
        <button type="button" class="list-nav-item${isAll ? ' active' : ''}" data-v2-list-id="all"><span class="list-nav-name">全部股票</span><span class="list-nav-count">${st.stocks.length}</span></button>
        ${presetLists.length ? '<div class="v2-side-label">系统清单 · 预设（只读）</div>' + presetLists.map(sideItem).join('') : ''}
        <div class="v2-side-sep"></div>
        <div class="v2-side-label">我的清单</div>
        ${myLists.length ? myLists.map(sideItem).join('') : '<div class="v2-list-meta">还没有自建清单。可导入股票、新建清单，或复制系统清单。</div>'}
      </nav>
      ${lst ? `<div class="v2-list-meta">${esc(String(lst.description || '').replace(/（[^）]*）/g, '').trim())}</div>` : ''}
    </aside>`;

    const ruleOpts = (selected, includeNone = false) => {
      const rs = stockRules();
      const opts = includeNone ? '<option value="">不启用</option>' : '';
      return opts + rs.map(r => `<option value="${esc(r.prompt_id)}"${String(r.prompt_id) === String(selected) ? ' selected' : ''}>${esc(r.version)} · ${esc(r.name)}${r.is_standard ? '（标准）' : ''}</option>`).join('');
    };

    const rows = visible.map(s => {
      const r = s.latest_report || null;
      return `<tr data-v2-stock-code="${esc(s.code)}" data-v2-report-id="${r ? r.id : ''}">
        <td style="width:34px" class="center"><input type="checkbox" data-v2-stock-check="${esc(s.code)}" ${st.selected.has(s.code) ? 'checked' : ''} aria-label="选择 ${esc(s.name)}"></td>
        <td class="rep-code">${esc(s.code)}</td>
        <td><span class="rep-name">${esc(s.name)}</span></td>
        <td>${r ? signalPill(r.signal) : '<span class="muted">—</span>'}</td>
        <td class="num"><b>${r && r.composite_score != null ? esc(r.composite_score) : '—'}</b></td>
        <td class="num muted">${r && r.return_30d_pct != null ? `<span class="${clsSigned(r.return_30d_pct)}">${fmtPct(r.return_30d_pct, 2)}</span>` : '—'}</td>
        <td class="muted">${r ? esc(r.prompt_version || '—') : '—'}</td>
        <td class="muted nowrap">${r ? esc(String(r.generated_at || '').slice(0, 16)) : '尚未分析'}</td>
      </tr>`;
    }).join('');

    const curTitle = lst ? lst.name : '全部股票';
    const runningBatch = st.batches.find(b => ['pending', 'running', 'stopping'].includes(b.status));

    // Reports tab content
    const q = st.reportSearch.trim().toLowerCase();
    const filteredReports = (st.reports || []).filter(r => {
      if (st.reportSignal && r.signal !== st.reportSignal) return false;
      if (!q) return true;
      return [r.stock_code, r.stock_name, r.prompt_version, r.signal, r.user_note].some(x => String(x || '').toLowerCase().includes(q));
    });
    let reportsBody = '';
    if (st.tab === 'reports') {
      const peersOf = (r) => reportPeers(r, st.reports);
      const peerCell = (r) => {
        const peers = peersOf(r);
        if (!peers.length) return '<span class="muted">—</span>';
        return peers.slice(0, 2).map(p => `<div class="compare-score" title="${esc(p.prompt_version || '')} · 评分 ${esc(p.composite_score)} · ${esc(p.signal || '—')}（同股票 / 同分析截止日）">${esc(p.prompt_version || '')} <b>${fmtNum(p.composite_score, 1)}</b> <span class="muted">${esc(p.signal || '')}</span></div>`).join('');
      };
      const rrows = filteredReports.map(r => `<tr data-v2-analysis-id="${r.id}">
        <td style="width:34px" class="center"><input type="checkbox" data-v2-report-check="${r.id}" ${st.selectedReports.has(r.id) ? 'checked' : ''} aria-label="选择报告"></td>
        <td class="rep-code">${esc(r.stock_code)}</td>
        <td><span class="rep-name">${esc(r.stock_name)}</span></td>
        <td>${signalPill(r.signal)}</td>
        <td class="num"><b>${r.composite_score != null ? esc(r.composite_score) : '—'}</b></td>
        <td class="num">${r.confidence != null ? Math.round(Number(r.confidence) * 100) + '%' : '—'}</td>
        <td class="muted">${esc(r.prompt_version || '—')}</td>
        <td class="muted nowrap">${esc(String(r.generated_at || '').slice(0, 16))}</td>
        <td>${statusPill(r.status)}</td>
        <td class="compare-cell">${peerCell(r)}</td>
      </tr>`).join('');
      const filterPanel = st.reportFilterOpen ? `<div class="filter-panel">
        <input id="v2-rep-search" type="search" placeholder="代码 / 名称 / 规则 / 备注" value="${esc(st.reportSearch)}" aria-label="过滤报告">
        <select id="v2-rep-signal" aria-label="信号"><option value="">全部信号</option>${['买入', '持有', '观察', '卖出'].map(s => `<option value="${s}"${st.reportSignal === s ? ' selected' : ''}>${s}</option>`).join('')}</select>
        <span class="muted small">共 ${filteredReports.length} 条</span>
      </div>` : '';
      reportsBody = `${filterPanel}
        <div class="reports-table-wrap"><table class="data-table rep-table">
          <colgroup><col style="width:34px"><col style="width:64px"><col style="width:92px"><col style="width:62px"><col style="width:46px"><col style="width:52px"><col style="width:52px"><col style="width:118px"><col style="width:66px"><col style="width:120px"></colgroup>
          <thead><tr><th class="center"><input type="checkbox" id="v2-rep-select-all" ${filteredReports.length && filteredReports.every(r => st.selectedReports.has(r.id)) ? 'checked' : ''} aria-label="全选报告"></th><th>代码</th><th>名称</th><th>信号</th><th class="num">评分</th><th class="num">置信</th><th>规则</th><th>时间</th><th>状态</th><th title="同股票 + 同分析截止日下，其他规则的得分（对照分析后自动出现）">对照分</th></tr></thead>
          <tbody>${rrows || '<tr><td colspan="10" class="center muted" style="padding:24px 8px">暂无报告。选择清单与规则后执行批量分析，或先在规则里确认模型已配置。</td></tr>'}</tbody>
        </table></div>`;
    } else if (st.tab === 'batch') {
      const brows = (st.batches || []).map(b => `<tr>
        <td class="rep-code">#${b.id}</td><td>${statusPill(b.status)}</td><td class="muted">${esc(b.prompt_version || '—')}</td>
        <td class="num">${b.completed_count ?? 0}/${b.total_count ?? 0}</td><td class="num">${b.success_count ?? 0} / ${b.failed_count ?? 0}</td>
        <td class="muted nowrap">${esc(String(b.created_at || '').slice(0, 16))}</td>
        <td style="text-align:right">${['pending', 'running', 'stopping'].includes(b.status) ? `<button type="button" class="btn sm danger" data-v2-stop-batch="${b.id}">停止</button>` : `<a class="v2-linklike" href="/api/batches/${b.id}/snapshot-csv" target="_blank">导出 CSV</a>`}</td>
      </tr>`).join('');
      reportsBody = `<div class="batch-empty-toolbar">
          <span class="muted small">${runningBatch ? `运行中 #${runningBatch.id} · ${runningBatch.completed_count || 0}/${runningBatch.total_count || 0}` : '无运行中任务'}</span>
          <span style="flex:1"></span>
          <button type="button" class="btn sm" data-v2-act="reload-batches">刷新批次</button>
        </div>
        <div class="reports-table-wrap"><table class="data-table rep-table">
          <thead><tr><th>批次</th><th>状态</th><th>规则</th><th class="num">进度</th><th class="num">成功 / 失败</th><th>创建时间</th><th></th></tr></thead>
          <tbody>${brows || '<tr><td colspan="7" class="center muted" style="padding:24px 8px">暂无批量任务。勾选股票后点「批量分析」开始。</td></tr>'}</tbody>
        </table></div>`;
    } else {
      const mode = st.scorecardMode || 'close';
      const HORIZONS = [30, 60, 120, 250, 500];
      const modeDefs = [['close', '到期收盘（主）'], ['avg', '区间均价'], ['high', '区间最高（参考）']];
      const meanOf = (x, p, m) => {
        const h = x.horizons && x.horizons[String(p)];
        if (h && h[m]) return h[m].mean;
        if (m === 'close') {
          if (p === 30) return x.buy_mean_return_pct;
          return x['buy_mean_return_' + p + '_pct'];
        }
        return null;
      };
      const modeBar = `<div class="scorecard-modebar">
        <div class="seg" id="v2-scorecard-mode">${modeDefs.map(([k, l]) => `<button type="button" data-v2-scorecard-mode="${k}" class="${mode === k ? 'active' : ''}">${l}</button>`).join('')}</div>
        <span class="scorecard-note">${mode === 'close' ? '主口径：持有到期日收盘卖出；排序 / 胜率 / 95%半宽按此口径。' : (mode === 'avg' ? '参考口径：区间每日收盘价等权平均（等价每天卖 1/N）。' : '参考口径：区间日线最高价（事后理论上限），不参与主排序。')} 档位 30/60/120/250/500 交易日 ≈ 1.5月/3月/6月/1年/2年。</span>
      </div>`;
      const srows = (st.scorecard || []).map(x => {
        const cells = HORIZONS.map(p => {
          const v = meanOf(x, p, mode);
          return `<td class="num ${clsSigned(v)}">${v != null ? fmtPct(v) : '—'}</td>`;
        }).join('');
        const win = x.buy_win_rate_pct != null && mode === 'close' ? fmtPct(x.buy_win_rate_pct, 1, false) : '—';
        const ci = x.buy_ci95_pct != null && mode === 'close' ? '±' + fmtNum(x.buy_ci95_pct, 2) + '%' : '—';
        return `<tr>
          <td><b>${esc(x.prompt_version || x.version || '—')}</b></td>
          <td>${esc(x.prompt_name || x.name || '')}</td>
          <td class="num">${x.completed_n ?? x.completed_count ?? '—'}</td>
          <td class="num">${x.buy_n ?? x.buy_n30 ?? '—'}</td>
          ${cells}
          <td class="num">${win}</td>
          <td class="num muted">${ci}</td>
        </tr>`;
      }).join('');
      reportsBody = `${modeBar}<div class="reports-table-wrap"><table class="data-table rep-table">
        <thead><tr><th>规则</th><th>名称</th><th class="num">完成报告</th><th class="num">买入样本</th>${HORIZONS.map(p => `<th class="num">${p}日</th>`).join('')}<th class="num">30日胜率</th><th class="num">30日±</th></tr></thead>
        <tbody>${srows || `<tr><td colspan="11" class="center muted" style="padding:24px 8px">暂无规则成绩单。标准回测（买入信号；30/60/120/250/500 交易日；基准沪深300）生成后显示。</td></tr>`}</tbody>
      </table></div>`;
    }

    const tabHead = [['reports', '分析报告', st.reports.length], ['batch', '批量任务', st.batches.length], ['scorecard', '规则成绩单', (st.scorecard || []).length]];
    const actions = st.tab === 'reports'
      ? `<span class="card-meta">${filteredReports.length} / ${st.reports.length}</span>
         <button type="button" class="btn sm" data-v2-act="toggle-report-filter">${st.reportFilterOpen ? '收起筛选' : '筛选'}</button>
         <button type="button" class="btn sm" data-v2-act="save-reports-list">保存为清单</button>
         <button type="button" class="btn sm" data-v2-act="export-reports-csv">导出 CSV</button>
         <button type="button" class="btn sm danger${st.selectedReports.size ? '' : ' hidden'}" data-v2-act="delete-selected-reports">删除选中(${st.selectedReports.size})</button>`
      : (st.tab === 'batch' ? `<span class="card-meta">${runningBatch ? '有任务运行中' : '批次记录'}</span>` : '');

    cont.innerHTML = `<div class="stocks-workspace">
      ${sidebar}
      <div class="stocks-main">
        <section class="card stocks-card">
          <div class="stocks-toolbar">
            <span class="list-title">${esc(curTitle)}</span>
            <span class="card-meta">${visible.length} 只${isPreset && lst ? ' · 系统预设 · ' + esc((lst.description || '').match(/·\s*([^·]+)$/)?.[1] || '').trim() : ''}</span>
            ${lst && !isPreset ? '<button type="button" class="v2-linklike" data-v2-act="rename-list">改名</button>' : ''}
            <span class="spacer"></span>
            <input id="stocks-search" class="sm" type="search" placeholder="搜索代码 / 名称…" value="${esc(st.search)}" aria-label="搜索股票">
            <button type="button" class="btn sm" data-v2-act="open-import">导入</button>
            ${lst && isPreset ? '<button type="button" class="btn sm" data-v2-act="copy-preset">复制为我的清单</button>' : ''}
            ${lst && !isPreset ? '<button type="button" class="btn sm" data-v2-act="export-list">导出 CSV</button><button type="button" class="btn sm danger" data-v2-act="delete-list">删除清单</button>' : ''}
          </div>
          <div class="batchbar">
            <label class="field-inline">规则
              <select id="v2-s-prompt" class="sm" aria-label="规则版本">${ruleOpts(st.promptId)}</select>
            </label>
            <label class="field-inline">对照规则
              <select id="v2-s-compare" class="sm" aria-label="对照规则">${ruleOpts(st.compareId, true)}</select>
            </label>
            <label class="field-inline">分析截止
              <input id="v2-s-cutoff" class="sm" type="datetime-local" value="${esc(st.cutoff)}" aria-label="分析截止时间">
            </label>
            <button type="button" class="v2-linklike" data-v2-jump-settings="rules">管理规则</button>
            <span class="spacer"></span>
            <button type="button" class="btn sm" data-v2-act="run-compare">对照分析</button>
            <button type="button" class="btn primary sm" data-v2-act="run-batch">批量分析${selCount ? ' (' + selCount + ')' : ''}</button>
          </div>
          ${runningBatch ? `<div class="batch-running-line">批量任务 #${runningBatch.id} 正在运行（${runningBatch.completed_count || 0}/${runningBatch.total_count || 0}）· ${esc(statusLabel(runningBatch.status))}
            <button type="button" class="btn sm" data-v2-act="view-batch">查看进度</button></div>` : ''}
          <div class="stocks-table-wrap">
            <table class="data-table stocks-table">
              <thead><tr>
                <th style="width:34px" class="center"><input type="checkbox" id="v2-stocks-select-all" ${allChecked ? 'checked' : ''} aria-label="全选当前清单"></th>
                <th style="width:72px">代码</th><th style="width:104px">名称</th><th style="width:74px">最近信号</th><th class="num" style="width:52px">评分</th><th class="num" style="width:62px">30日</th><th style="width:58px">规则</th><th>分析时间</th>
              </tr></thead>
              <tbody>${rows || `<tr><td colspan="8" class="center muted" style="padding:26px 8px">${st.stocks.length ? '没有符合条件的股票。' : '暂无股票。点击「导入」添加股票，或选择系统预设清单。'}</td></tr>`}</tbody>
            </table>
          </div>
          <div class="bulkbar">
            <span class="bulk-count">已选 ${selCount} / ${listStocks.length}</span>
            <button type="button" class="btn sm ghost" data-v2-act="add-to-list">加入清单</button>
            <button type="button" class="btn sm ghost" data-v2-act="remove-selected-stocks">从清单移除</button>
            <button type="button" class="btn sm ghost" data-v2-act="clear-stocks-selection">取消选择</button>
          </div>
        </section>

        <section class="card reports-card">
          <div class="tabs-head">
            <div class="verdict-tabs" role="tablist" aria-label="分析结果">
              ${tabHead.map(([k, l, c]) => `<button type="button" class="vt-btn${st.tab === k ? ' active' : ''}" data-v2-stab="${k}">${l}<span class="vt-count">${c}</span></button>`).join('')}
            </div>
            <div class="head-actions">${actions}</div>
          </div>
          ${reportsBody}
        </section>
      </div>
    </div>`;

    const sb = $('#v2-s-prompt'); if (sb) sb.disabled = !stockRules().length;
  }

  function selectedStockObjects() {
    return stocksInActiveList().filter(s => V.stocks.selected.has(s.code));
  }

  async function runBatch(compare = false) {
    const st = V.stocks;
    const stocks = selectedStockObjects();
    if (!stocks.length) { showToast('请先勾选要分析的股票', 'error'); return; }
    const promptId = st.promptId || activeRule()?.prompt_id;
    if (!promptId) { showToast('请先在「规则」里准备一条个股规则', 'error'); return; }
    if (compare) {
      if (!st.compareId) { showToast('请先选择对照规则', 'error'); return; }
      if (String(st.compareId) === String(promptId)) { showToast('对照规则须与主规则不同', 'error'); return; }
      if (!confirm(`将对 ${stocks.length} 只股票用两条规则各分析一遍（同一截止日），调用次数约两倍。继续？`)) return;
    }
    const cutoff = (st.cutoff || '').trim() || (() => { const d = new Date(); const p = (n) => String(n).padStart(2, '0'); return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}T${p(d.getHours())}:${p(d.getMinutes())}`; })();
    const stockIds = stocks.map(s => s.id).filter(Boolean);
    if (!stockIds.length) { showToast('所选股票缺少股票库编号，请重新导入', 'error'); return; }
    st.batchBusy = true;
    try {
      const first = await POST('/analyze/batch', { prompt_version_id: Number(promptId), stock_ids: stockIds, analysis_cutoff: cutoff });
      let second = null;
      if (compare) second = await POST('/analyze/batch', { prompt_version_id: Number(st.compareId), stock_ids: stockIds, analysis_cutoff: cutoff });
      showToast(compare ? `对照分析已启动：#${first.id}${second ? ' / #' + second.id : ''}（${stocks.length} 只）` : `批量分析已启动 #${first.id}（${stocks.length} 只）`);
      st.tab = 'batch';
      st.runningBatchId = first.id;
      await refreshBatchesAndReports();
      startBatchPolling();
    } catch (e) {
      showToast('批量启动失败：' + e.message, 'error');
    } finally { st.batchBusy = false; }
  }

  async function refreshBatchesAndReports() {
    try {
      const [batches, reports, scorecard] = await Promise.all([GET('/batches'), GET('/reports?limit=100000').catch(() => []), GET('/prompt-scorecard').catch(() => [])]);
      V.stocks.batches = Array.isArray(batches) ? batches : [];
      V.stocks.reports = Array.isArray(reports) ? reports : [];
      V.stocks.scorecard = Array.isArray(scorecard) ? scorecard : [];
      const st = V.stocks;
      if (st.tab === 'batch' || st.tab === 'reports' || V.atab === 'stocks') renderStocksView();
    } catch (e) { /* keep UI */ }
  }
  function startBatchPolling() {
    const st = V.stocks;
    if (st.pollTimer) return;
    st.pollTimer = setInterval(async () => {
      if (st.batchBusy) return;
      st.batchBusy = true;
      try {
        const [batches, reports] = await Promise.all([GET('/batches'), GET('/reports?limit=100000').catch(() => V.stocks.reports)]);
        st.batches = Array.isArray(batches) ? batches : [];
        st.reports = Array.isArray(reports) ? reports : st.reports;
        const running = st.batches.some(b => ['pending', 'running', 'stopping'].includes(b.status));
        if (V.main === 'analysis' && V.atab === 'stocks') renderStocksView();
        if (!running) {
          clearInterval(st.pollTimer); st.pollTimer = null; st.runningBatchId = null;
          GET('/prompt-scorecard').then(sc => { st.scorecard = Array.isArray(sc) ? sc : st.scorecard; if (V.main === 'analysis' && V.atab === 'stocks') renderStocksView(); }).catch(() => {});
          showToast('批量任务已结束，报告列表已刷新');
        }
      } catch (e) { /* transient */ } finally { st.batchBusy = false; }
    }, 2500);
  }
  async function stopBatch(id) {
    try { await POST('/batches/' + id + '/stop', {}); showToast('已请求停止批量 #' + id); await refreshBatchesAndReports(); }
    catch (e) { showToast('停止失败：' + e.message, 'error'); }
  }

  async function doCreateListModalLike(defaultName = '') {
    const name = (prompt('清单名称', defaultName || '') || '').trim();
    if (!name) return null;
    try {
      const created = await POST('/stock-lists', { name, description: '' });
      await loadStocksData();
      V.stocks.activeListId = String(created.id);
      syncStocksSelectionForList(true);
      renderStocksView();
      showToast('清单已创建：' + name);
      return created;
    } catch (e) { showToast('创建失败：' + e.message, 'error'); return null; }
  }
  async function copyPresetList() {
    const lst = listById(V.stocks.activeListId);
    if (!lst) return;
    const name = (prompt('复制为我的清单 — 名称', lst.name + '（我的）') || '').trim();
    if (!name) return;
    try {
      const ids = (lst.stocks || []).map(s => s.id).filter(Boolean);
      const created = await POST('/stock-lists', { name, description: '复制自系统清单：' + lst.name, stock_ids: ids });
      await loadStocksData();
      V.stocks.activeListId = String(created.id);
      syncStocksSelectionForList(true);
      renderStocksView();
      showToast(`已复制为「${name}」（${ids.length} 只）`);
    } catch (e) { showToast('复制失败：' + e.message, 'error'); }
  }
  async function renameActiveList() {
    const lst = listById(V.stocks.activeListId); if (!lst) return;
    const name = (prompt('重命名清单', lst.name) || '').trim(); if (!name || name === lst.name) return;
    try { await PATCH('/stock-lists/' + lst.id, { name, description: lst.description || '' }); await loadStocksData(); showToast('已重命名'); }
    catch (e) { showToast('改名失败：' + e.message, 'error'); }
  }
  async function deleteActiveList() {
    const lst = listById(V.stocks.activeListId); if (!lst) return;
    if (!confirm(`删除清单「${lst.name}」？（只删清单，不删股票与报告）`)) return;
    try { await DEL('/stock-lists/' + lst.id); V.stocks.activeListId = 'all'; V.stocks.selectionInitFor = null; await loadStocksData(); showToast('清单已删除'); }
    catch (e) { showToast('删除失败：' + e.message, 'error'); }
  }
  async function addSelectedToList() {
    const stocks = selectedStockObjects();
    if (!stocks.length) { showToast('请先勾选股票', 'error'); return; }
    const my = V.stocks.lists.filter(l => l.source !== 'preset');
    if (!my.length) { showToast('还没有自建清单，先点「+ 新建」', 'error'); return; }
    const opts = my.map((l, i) => `${i + 1}. ${l.name}`).join('\n');
    const pick = prompt('加入哪个清单？输入序号：\n' + opts, '1');
    const idx = Number(pick) - 1;
    const lst = my[idx]; if (!lst) return;
    try {
      const r = await POST('/stock-lists/' + lst.id + '/stocks', { stock_ids: stocks.map(s => s.id).filter(Boolean) });
      await loadStocksData(); showToast(`已加入「${lst.name}」（新增 ${r.added ?? 0} 只）`);
    } catch (e) { showToast('加入失败：' + e.message, 'error'); }
  }
  async function removeSelectedFromList() {
    const lst = listById(V.stocks.activeListId); if (!lst) { showToast('「全部股票」不能移除，请先切到具体清单', 'error'); return; }
    if (lst.source === 'preset') { showToast('系统预设清单只读；请先「复制为我的清单」', 'error'); return; }
    const stocks = selectedStockObjects(); if (!stocks.length) return;
    if (!confirm(`从「${lst.name}」移除选中的 ${stocks.length} 只？（不删股票与报告）`)) return;
    try {
      for (const s of stocks) await DEL('/stock-lists/' + lst.id + '/stocks/' + s.id);
      V.stocks.selectionInitFor = null; await loadStocksData(); showToast('已从清单移除');
    } catch (e) { showToast('移除失败：' + e.message, 'error'); }
  }
  async function exportReportsCsv() {
    const ids = visibleReportIds();
    if (!ids.length) { showToast('没有可导出的报告', 'error'); return; }
    try {
      const blob = await api('POST', '/reports/export-csv', { report_ids: ids }, { blob: true });
      const a = document.createElement('a'); a.href = URL.createObjectURL(blob); a.download = 'analysis_reports.csv'; document.body.appendChild(a); a.click(); a.remove();
      showToast('已导出报告 CSV（' + ids.length + ' 条）');
    } catch (e) { showToast('导出失败：' + e.message, 'error'); }
  }
  function visibleReportObjects() {
    const st = V.stocks, q = st.reportSearch.trim().toLowerCase();
    return (st.reports || []).filter(r => {
      if (st.reportSignal && r.signal !== st.reportSignal) return false;
      if (!q) return true;
      return [r.stock_code, r.stock_name, r.prompt_version, r.signal, r.user_note].some(x => String(x || '').toLowerCase().includes(q));
    });
  }
  function visibleReportIds() {
    const st = V.stocks, r = visibleReportObjects();
    const sel = r.filter(x => st.selectedReports.has(x.id));
    return (sel.length ? sel : r).map(x => x.id);
  }

  /* ══════════════════════════════════════════════════════════════════════════
     分析 › 报告（选股快照 + 分析任务）
     ══════════════════════════════════════════════════════════════════════════ */
  function selFull() { return V.reports.wlDocs.full; }
  function selSelf() { return V.reports.wlDocs.self; }
  function selIsFull() { return Boolean(selFull() && V.reports.wlId === selFull().id); }
  function selCurrent() { return selIsFull() ? selFull() : selSelf(); }
  function selMaps() {
    const full = selFull(), self = selSelf();
    const strict = new Map(((full && full.strict_top100) || []).map(r => [normCode(r.code), r]));
    const coarse = new Map(((full && full.top100) || []).map(r => [normCode(r.code), r]));
    const audit = new Map(((full && full.audit_top100) || []).map(r => [normCode(r.code), r]));
    const watch = new Map(((self && self.watchlist) || []).map(r => [normCode(r.code), r]));
    return { strict, coarse, audit, watch };
  }
  function ensureReportsView() {
    if (V.reports.mode === 'selection') {
      if (!V.reports.loaded) { loadWatchlistAll(); return; }
      renderReportsPane();
    } else {
      if (!V.reports.tasksLoaded) { loadTasks(); return; }
      renderReportsPane();
    }
  }
  async function loadWatchlistAll() {
    const cont = $('#analysis-report');
    if (cont) cont.innerHTML = '<div class="v2-loading">正在加载报告…</div>';
    try {
      const res = await GET('/api/watchlist/reviews'.replace('/api', ''));
      const list = (res && res.reviews) || [];
      V.reports.wlList = list;
      if (!list.length) { V.reports.loaded = true; V.reports.wlDocs = { full: null, self: null }; V.reports.wlId = null; renderReportsPane(); return; }
      const fullMeta = list.find(r => r.kind === 'full_refresh') || list[0];
      const selfMeta = list.find(r => r.id !== fullMeta.id) || null;
      const [full, self] = await Promise.all([
        GET('/watchlist/reviews/' + encodeURIComponent(fullMeta.id)),
        selfMeta ? GET('/watchlist/reviews/' + encodeURIComponent(selfMeta.id)).catch(() => null) : Promise.resolve(null),
      ]);
      V.reports.wlDocs = { full, self };
      V.reports.wlId = full ? full.id : (self ? self.id : null);
      resetSelectionState(true);
      V.reports.loaded = true;
      updateReportPicker();
      renderReportsPane();
    } catch (e) {
      V.reports.loaded = true;
      $('#analysis-report').innerHTML = `<div class="v2-loading">加载报告失败：${esc(e.message)} <button class="v2-linklike" data-v2-act="reload-reports">重试</button></div>`;
    }
  }
  function resetSelectionState(resetVersion = false) {
    const r = V.reports;
    r.view = 'stock'; r.verdict = ''; r.industry = ''; r.market = 'all'; r.search = ''; r.expanded = null;
    r.sort = { key: 'rank', dir: 'asc' }; r.isort = { key: 'count', dir: 'desc' };
    if (resetVersion) r.version = selIsFull() ? 'strict' : 'watchlist';
  }
  function updateReportPicker() {
    const sel = $('#report-select');
    if (!sel) return;
    const list = V.reports.wlList || [];
    sel.innerHTML = list.map(r => `<option value="${esc(r.id)}">${esc(r.kind === 'full_refresh' ? '全市场 Top100' : '自选股评分')} · ${esc(String(r.as_of || r.generated_at || r.id).slice(0, 10))}</option>`).join('');
    if (V.reports.wlId) sel.value = V.reports.wlId;
  }
  function reportVersionOptions() {
    if (selIsFull()) return [{ v: 'strict', label: '第 1 轮 · 严格版' }, { v: 'coarse', label: '第 1 轮 · 初筛' }];
    return [{ v: 'watchlist', label: '自选评分 · 26' }, { v: 'oldTop100', label: '旧榜 Top100 复核' }, { v: 'combined', label: '合并排名 · 119' }];
  }
  function getSelRows() {
    const r = V.reports, cur = selCurrent();
    if (!cur) return [];
    if (selIsFull()) {
      if (r.version === 'strict') return (cur.strict_top100 || []).map(x => ({ key: normCode(x.code), code: x.code, name: x.name, industry: x.industry || '—', verdict: x.verdict, evidence: x.evidence_grade || '', score: x.strict_final, line: x.one_line || '', raw: x, kind: 'strict', rank: x.strict_rank }));
      return (cur.top100 || []).map(x => ({ key: normCode(x.code), code: x.code, name: x.name, industry: x.industry || '—', verdict: x.verdict, evidence: '', score: x.final_score, line: x.one_line || '', raw: x, kind: 'coarse', rank: x.rank }));
    }
    if (r.version === 'watchlist') return (cur.watchlist || []).map(x => ({ key: normCode(x.code), code: x.code, name: x.name, industry: x.group || '—', verdict: x.verdict, evidence: '', score: x.total, line: x.one_line || '', raw: x, kind: 'watchlist', rank: x.rank }));
    if (r.version === 'oldTop100') return (cur.top100 || []).map(x => ({ key: normCode(x.code), code: x.code, name: x.name, industry: x.industry || '—', verdict: x.verdict, evidence: '', score: x.final_score, line: x.one_line || x.review_note || '', raw: x, kind: 'oldTop100', rank: x.rank }));
    return (cur.combined || []).map(x => ({ key: normCode(x.code), code: x.code, name: x.name, industry: x.group || '—', verdict: x.verdict, evidence: '', score: x.total, line: x.note || x.source_label || '', raw: x, kind: 'combined', rank: x.rank }));
  }
  function rowMatches(r, q) {
    if (!q) return true;
    return [r.name, r.code, r.industry, r.line].some(x => String(x || '').toLowerCase().includes(q));
  }
  function sortSelRows(rows) {
    const { key, dir } = V.reports.sort, mul = dir === 'desc' ? -1 : 1;
    return rows.slice().sort((a, b) => {
      let cmp = 0;
      if (key === 'name') cmp = String(a.name).localeCompare(String(b.name), 'zh-CN');
      else if (key === 'industry') cmp = String(a.industry).localeCompare(String(b.industry), 'zh-CN') || (a.rank - b.rank);
      else if (key === 'verdict') cmp = ((V_ORDER[a.verdict] ?? 9) - (V_ORDER[b.verdict] ?? 9)) || (a.rank - b.rank);
      else if (key === 'evidence') cmp = ((G_ORDER[a.evidence] ?? 9) - (G_ORDER[b.evidence] ?? 9)) || (a.rank - b.rank);
      else if (key === 'score') cmp = ((Number(a.score) || 0) - (Number(b.score) || 0)) || (a.rank - b.rank);
      else cmp = (Number(a.rank) || 0) - (Number(b.rank) || 0);
      return cmp * mul;
    });
  }
  function sortTh(label, key, cls = '') {
    const active = V.reports.sort.key === key;
    const arrow = active ? (V.reports.sort.dir === 'asc' ? '▲' : '▼') : '↕';
    return `<th class="sortable ${cls}${active ? ' sorted' : ''}" data-v2-sort-key="${key}">${label}<span class="sort-arrow">${arrow}</span></th>`;
  }
  function isortTh(label, key, cls = '') {
    const active = V.reports.isort.key === key;
    const arrow = active ? (V.reports.isort.dir === 'asc' ? '▲' : '▼') : '↕';
    return `<th class="sortable ${cls}${active ? ' sorted' : ''}" data-v2-isort-key="${key}">${label}<span class="sort-arrow">${arrow}</span></th>`;
  }
  function selectionDocs() {
    const full = selFull(), self = selSelf(), docs = [];
    if (full) {
      if (full.strict_report_markdown) docs.push({ key: 'strict_report', title: '严格版 Top100 分析报告', meta: `第 1 轮 · ${full.as_of || ''}`, markdown: full.strict_report_markdown, group: 'selection' });
      if (full.report_markdown) docs.push({ key: 'coarse_report', title: '全市场价值筛选刷新报告', meta: `第 1 轮 · 初筛 · ${full.as_of || ''}`, markdown: full.report_markdown, group: 'selection' });
      if (full.audit_report_markdown) docs.push({ key: 'audit_report', title: '严格版 Top100 · 完备性审计报告', meta: 'round_01 锁盘后补读 · 不改分', markdown: full.audit_report_markdown, group: 'selection' });
    }
    if (self && self.report_markdown) docs.push({ key: 'self_report', title: '自选股评分 + 旧榜复核报告', meta: `自选 26 · ${self.as_of || ''}`, markdown: self.report_markdown, group: 'selection' });
    return docs;
  }
  function selectionVersionStrip(r) {
    const maps = selMaps();
    let chips = '';
    if (r.kind === 'strict' || r.kind === 'coarse') {
      const c = maps.coarse.get(normCode(r.code)), s = maps.strict.get(normCode(r.code));
      const items = [];
      if (c) items.push({ v: 'coarse', label: '第 1 轮 · 初筛', score: c.final_score, verdict: c.verdict, cur: r.kind === 'coarse' });
      if (s) items.push({ v: 'strict', label: '第 1 轮 · 严格版', score: s.strict_final, verdict: s.verdict, cur: r.kind === 'strict' });
      chips = items.map((it, i) => `${i ? '<span class="ver-arrow">→</span>' : ''}<button type="button" class="ver-chip${it.cur ? ' current' : ''}" data-v2-switch-version="${it.v}" data-v2-switch-code="${esc(r.code)}" title="切换到该版本并保持本行展开">${it.label} <b>${fmtScore(it.score)}</b> ${verdictBadge(it.verdict)}</button>`).join('');
    } else {
      const label = V.reports.version === 'watchlist' ? '自选评分' : (V.reports.version === 'oldTop100' ? '旧榜 Top100 复核' : '合并排名');
      chips = `<span class="ver-chip current">${label} <b>${fmtScore(r.score)}</b> ${verdictBadge(r.verdict)}</span>`;
    }
    return `<div class="version-strip"><span class="ver-label">版本记录</span>${chips}<button type="button" class="link-btn" data-v2-open-stock="${esc(r.code)}">打开个股档案 →</button></div>`;
  }
  function dcKv(items) {
    return `<div class="dc-kv">${items.map(([k, v]) => `<div><span class="kv-label">${esc(k)}</span><span class="kv-val">${esc(v)}</span></div>`).join('')}</div>`;
  }
  function selectionExpandHtml(r) {
    const raw = r.raw || {};
    const maps = selMaps();
    const code = normCode(r.code);
    let left = '', right = '';
    if (r.kind === 'strict') {
      const a = maps.audit.get(code);
      left = `<div class="dc-block"><div class="dc-label">一句话结论</div><div class="dc-text strong">${esc(raw.one_line || '—')}</div></div>
        <div class="dc-block"><div class="dc-label">逆向思考</div><div class="dc-text clamp-4" title="完整内容见个股档案">${esc(raw.reverse_view || '—')}</div></div>
        <div class="dc-block"><div class="dc-label">证伪信号</div>${bulletList(raw.invalidation_signals)}</div>`;
      right = dcKv([
        ['现价', fmtNum(raw.price, 2)], ['PE / 2026E', `${fmtNum(raw.pe, 1)} / ${fmtNum(raw.implied_pe26, 1)}`], ['股息率', fmtNum(raw.div, 2) + '%'],
        ['研报机构 6M', fmtNum(raw.research_inst_6m, 0) + ' 家'], ['质量 / 价值', `${fmtNum(raw.quality, 0)} / ${fmtNum(raw.value, 0)}`], ['量化 / 外资', `${fmtNum(raw.quant_total, 1)} / ${fmtNum(raw.foreign_ratio, 2)}%`],
      ]) + `<div class="dc-block"><div class="dc-label">关键假设</div><div class="dc-text clamp-3" title="完整内容见个股档案">${esc(raw.key_assumption || '—')}</div></div>
        ${a ? `<div class="audit-line"><b>年报${a.annual_doc_kind === 'full' ? '全文' : '摘要'}</b> ${fmtNum(a.annual_pages_read, 0)}/${fmtNum(a.annual_pages_total, 0)} 页 · ${a.annual_audit_standard ? '标准无保留' : '审计意见未抽取'} · 证据 ${fmtNum(a.dims_hit, 0)}/${fmtNum(a.dims_total, 0)} 维${a.audit_status ? ' · ' + esc(a.audit_status) : ''}</div>` : ''}
        ${raw.gate_notes ? `<div class="audit-line"><b>硬门槛</b> ${esc(raw.gate_notes)}</div>` : ''}`;
    } else if (r.kind === 'coarse') {
      left = `<div class="dc-block"><div class="dc-label">一句话结论</div><div class="dc-text strong">${esc(raw.one_line || '—')}</div></div>
        <div class="dc-block"><div class="dc-label">多头逻辑</div><div class="dc-text clamp-3">${esc(raw.bull || '—')}</div></div>
        <div class="dc-block"><div class="dc-label">空头逻辑</div><div class="dc-text clamp-3">${esc(raw.bear || '—')}</div></div>`;
      right = dcKv([
        ['现价', fmtNum(raw.price, 2)], ['PE / PB', `${fmtNum(raw.pe, 1)} / ${fmtNum(raw.pb, 2)}`], ['股息率', fmtNum(raw.div, 2) + '%'],
        ['质量 / 价值', `${fmtNum(raw.quality, 0)} / ${fmtNum(raw.value, 0)}`], ['agent / 量化', `${fmtNum(raw.agent_total, 1)} / ${fmtNum(raw.quant_total, 1)}`], ['评分来源', raw.score_source || '—'],
      ]) + (raw.flags ? `<div class="dc-block"><div class="dc-label">风险 / 红旗</div><div class="dc-text">${esc(raw.flags)}</div></div>` : '');
    } else if (r.kind === 'watchlist') {
      left = `<div class="dc-block"><div class="dc-label">一句话结论</div><div class="dc-text strong">${esc(raw.one_line || '—')}</div></div>
        <div class="dc-block"><div class="dc-label">多头逻辑</div><div class="dc-text clamp-3">${esc(raw.bull || '—')}</div></div>
        <div class="dc-block"><div class="dc-label">空头逻辑</div><div class="dc-text clamp-3">${esc(raw.bear || '—')}</div></div>`;
      right = dcKv([
        ['现价', fmtNum(raw.price, 2) + ' ' + (raw.ccy || (raw.market === 'H' ? 'HKD' : 'CNY'))], ['PE / PB', `${fmtNum(raw.pe, 1)} / ${fmtNum(raw.pb, 2)}`], ['股息率 TTM', fmtNum(raw.div, 2) + '%'],
        ['ROE', fmtNum(raw.roe, 1) + '%'], ['质量 / 价值', `${fmtNum(raw.quality, 0)} / ${fmtNum(raw.value, 0)}`], ['置信度', Math.round(Number(raw.confidence || 0) * 100) + '%'],
      ]) + (raw.flags ? `<div class="dc-block"><div class="dc-label">风险 / 红旗</div><div class="dc-text">${esc(raw.flags)}</div></div>` : '');
    } else if (r.kind === 'oldTop100') {
      left = `<div class="dc-block"><div class="dc-label">一句话结论</div><div class="dc-text strong">${esc(raw.one_line || '—')}</div></div>
        ${raw.review_note ? `<div class="dc-block"><div class="dc-label">复核提示</div><div class="dc-text">${esc(raw.review_note)}</div></div>` : ''}
        ${raw.red_flags ? `<div class="dc-block"><div class="dc-label">风险 / 红旗</div><div class="dc-text">${esc(raw.red_flags)}</div></div>` : ''}`;
      right = dcKv([
        ['现价 / 旧价', `${fmtNum(raw.price, 2)} / ${fmtNum(raw.old_price, 2)}`], ['榜单后涨跌', fmtPct(raw.chg_pct, 1)], ['PE / PB', `${fmtNum(raw.pe, 1)} / ${fmtNum(raw.pb, 2)}`],
        ['股息率', fmtNum(raw.div, 2) + '%'], ['质量 / 价值', `${fmtNum(raw.quality, 0)} / ${fmtNum(raw.value, 0)}`], ['量化 / 总分', `${fmtNum(raw.quant_total, 1)} / ${fmtNum(raw.final_score, 1)}`],
      ]);
    } else {
      left = `<div class="dc-block"><div class="dc-label">说明</div><div class="dc-text strong">${esc(raw.note || raw.source_label || '—')}</div></div>${raw.source_label ? `<div class="dc-block"><div class="dc-label">来源</div><div class="dc-text">${esc(raw.source_label)}</div></div>` : ''}`;
      right = dcKv([['分组', raw.group || '—'], ['质量 / 价值', `${fmtNum(raw.quality, 0)} / ${fmtNum(raw.value, 0)}`], ['总分', fmtNum(raw.total, 1)], ['置信度', raw.confidence != null ? Math.round(Number(raw.confidence) * 100) + '%' : '—']]);
    }
    return `<div class="expand-inner">${selectionVersionStrip(r)}<div class="decision-grid"><div class="decision-main">${left}</div><div class="decision-side">${right}</div></div></div>`;
  }

  function renderReportsPane() {
    const cont = $('#analysis-report');
    if (!cont) return;
    if (V.reports.mode === 'tasks') { renderTasksPane(cont); return; }
    const cur = selCurrent();
    const picker = $('#report-picker-wrap');
    if (picker) picker.classList.toggle('hidden', V.atab !== 'report');
    updateReportPicker();
    const modeSeg = `<div class="report-modebar"><div class="seg" id="v2-report-mode"><button type="button" data-v2-rmode="selection" class="active">选股快照</button><button type="button" data-v2-rmode="tasks">分析任务</button></div></div>`;
    if (!cur) {
      cont.innerHTML = `<section class="card report-card"><div class="report-toolbar"><div class="report-heading"><h1>报告</h1></div><div class="report-controls">${modeSeg}</div></div><div class="empty-state">暂无选股数据（data/watchlist/review_*.json）。可以先在「分析任务」里按行业新建任务。</div></section>`;
      return;
    }
    const r = V.reports;
    const versions = reportVersionOptions();
    if (!versions.some(x => x.v === r.version)) r.version = versions[0].v;
    const rows = getSelRows();
    const showMarket = !selIsFull() && r.version === 'watchlist';
    if (!showMarket) r.market = 'all';
    const industries = Array.from(new Set(rows.map(x => x.industry).filter(Boolean))).sort((a, b) => a.localeCompare(b, 'zh-CN'));
    if (r.industry && !industries.includes(r.industry)) r.industry = '';
    const q = r.search.trim().toLowerCase();
    const pre = rows.filter(x => (!r.industry || x.industry === r.industry) && rowMatches(x, q) && (!showMarket || r.market === 'all' || (x.raw && x.raw.market === r.market)));
    const counts = { all: pre.length, keep: 0, watch: 0, reject: 0 };
    pre.forEach(x => { if (counts[x.verdict] != null) counts[x.verdict] += 1; });
    const summary = !pre.length ? '—' : (r.version === 'strict'
      ? `证据 A ${pre.filter(x => x.evidence === 'A').length} · B ${pre.filter(x => x.evidence === 'B').length} · C ${pre.filter(x => x.evidence === 'C').length}`
      : (() => { const sc = pre.map(x => Number(x.score)).filter(x => !Number.isNaN(x)); return sc.length ? `评分区间 ${Math.min(...sc).toFixed(1)}–${Math.max(...sc).toFixed(1)}` : '—'; })());
    const vt = [['', '全部'], ['keep', '候选 keep'], ['watch', '观察 watch'], ['reject', '剔除 reject']].map(([v, label]) => `<button type="button" class="vt-btn${r.verdict === v ? ' active' : ''}" data-v2-verdict="${v}">${label}<span class="vt-count">${counts[v || 'all']}</span></button>`).join('');
    const marketSeg = showMarket ? `<div class="seg" id="v2-market-toggle" role="group" aria-label="市场">${[['all', '全部'], ['A', 'A股'], ['H', 'H股']].map(([k, l]) => `<button type="button" data-v2-market="${k}" class="${r.market === k ? 'active' : ''}">${l}</button>`).join('')}</div>` : '';
    const viewOpts = [['stock', '个股'], ['industry', '行业']];
    if (showMarket) viewOpts.push(['pairs', 'A/H 对照']);
    if (!viewOpts.some(x => x[0] === r.view)) r.view = 'stock';
    const vtg = viewOpts.map(([k, l]) => `<button type="button" data-v2-view="${k}" class="${r.view === k ? 'active' : ''}">${l}</button>`).join('');

    let tableHtml = '';
    if (r.view === 'industry') {
      tableHtml = renderSelIndustryTable(rows, q);
    } else if (r.view === 'pairs' && showMarket) {
      tableHtml = renderSelPairsTable(q);
    } else {
      const filtered = r.verdict ? pre.filter(x => x.verdict === r.verdict) : pre;
      const sorted = sortSelRows(filtered);
      if (!sorted.length) tableHtml = '<div class="empty-state">没有符合条件的标的，调整筛选试试。</div>';
      else {
        const showEv = r.version === 'strict';
        const colCount = showEv ? 7 : 6;
        const body = sorted.map(x => {
          const open = r.expanded === x.key;
          return `<tr class="data-row${open ? ' expanded' : ''}" data-v2-sel-row="${esc(x.key)}">
            <td class="center rank-cell">${esc(x.rank)}</td>
            <td><div class="cell-name" title="${esc(x.name)} ${esc(x.code)}">${esc(x.name)}</div><div class="cell-code">${esc(x.code)}</div></td>
            <td><span class="industry-text">${esc(x.industry)}</span></td>
            <td>${verdictBadge(x.verdict)}</td>
            ${showEv ? `<td class="center">${gradeBadge(x.evidence)}</td>` : ''}
            <td class="num score-cell"><b>${fmtScore(x.score)}</b></td>
            <td class="line-cell"><div class="line-text" title="${esc(x.line)}">${esc(x.line || '—')}</div></td>
          </tr>${open ? `<tr class="sel-expand-row"><td colspan="${colCount}">${selectionExpandHtml(x)}</td></tr>` : ''}`;
        }).join('');
        tableHtml = `<table class="data-table sel-table">
          <colgroup><col style="width:54px"><col style="width:174px"><col style="width:104px"><col style="width:74px">${showEv ? '<col style="width:58px">' : ''}<col style="width:64px"><col></colgroup>
          <thead><tr>${sortTh('排名', 'rank', 'center')}${sortTh('名称 / 代码', 'name')}${sortTh('行业', 'industry')}${sortTh('判定', 'verdict')}${showEv ? sortTh('证据', 'evidence', 'center') : ''}${sortTh('评分', 'score', 'num')}<th>一句话</th></tr></thead>
          <tbody>${body}</tbody>
        </table>`;
      }
    }
    const curMeta = selIsFull() ? `全市场 Top100 · ${cur.as_of || ''}` : `自选股评分 · ${cur.as_of || ''}`;
    cont.innerHTML = `<section class="card report-card">
      <div class="report-toolbar">
        <div class="report-heading"><h1>报告</h1><span class="card-meta">${esc(curMeta)}</span></div>
        <div class="report-controls">
          ${modeSeg}
          <span class="field-label">版本</span><select id="v2-version-select" class="sm" aria-label="版本">${versions.map(v => `<option value="${v.v}"${v.v === r.version ? ' selected' : ''}>${esc(v.label)}</option>`).join('')}</select>
          <span class="field-label">行业</span><select id="v2-industry-select" class="sm" aria-label="行业筛选"><option value="">全部行业</option>${industries.map(x => `<option value="${esc(x)}"${x === r.industry ? ' selected' : ''}>${esc(x)}</option>`).join('')}</select>
          <input id="v2-report-search" class="sm" type="search" placeholder="搜索代码 / 名称 / 关键词" value="${esc(r.search)}" aria-label="搜索">
          <button type="button" class="btn sm" data-v2-act="report-original">报告原文</button>
        </div>
      </div>
      <div class="report-subbar">
        <div class="verdict-tabs">${vt}</div>
        <div class="report-side">${marketSeg}<span class="report-summary-text">${summary}</span><div class="seg" id="v2-view-toggle" role="group" aria-label="视图">${vtg}</div></div>
      </div>
      <div class="report-table-wrap" id="report-table-wrap">${tableHtml}</div>
    </section>`;
  }

  function renderSelIndustryTable(rows, q) {
    const r = V.reports;
    const filtered = rows.filter(x => (!r.industry || x.industry === r.industry) && rowMatches(x, q));
    const map = new Map();
    filtered.forEach(x => {
      let g = map.get(x.industry);
      if (!g) { g = { industry: x.industry, count: 0, keep: 0, watch: 0, reject: 0, top: -Infinity, leader: '', leaderCode: '', leaderRank: Infinity }; map.set(x.industry, g); }
      g.count += 1;
      if (g[x.verdict] != null) g[x.verdict] += 1;
      const sc = Number(x.score);
      if (sc > g.top || (sc === g.top && x.rank < g.leaderRank)) { g.top = sc; g.leader = x.name; g.leaderCode = x.code; g.leaderRank = x.rank; }
    });
    const list = Array.from(map.values());
    if (!list.length) return '<div class="empty-state">没有符合条件的行业。</div>';
    const { key, dir } = r.isort, mul = dir === 'desc' ? -1 : 1;
    list.sort((a, b) => {
      let cmp;
      if (key === 'industry') cmp = a.industry.localeCompare(b.industry, 'zh-CN');
      else if (key === 'top') cmp = (a.top - b.top) || (b.count - a.count) || a.industry.localeCompare(b.industry, 'zh-CN');
      else cmp = ((a[key] || 0) - (b[key] || 0)) || (a.top - b.top);
      return cmp * mul;
    });
    const body = list.map(g => `<tr class="data-row" data-v2-industry-row="${esc(g.industry)}">
      <td><span class="industry-text" style="font-weight:600;color:var(--text)">${esc(g.industry)}</span></td>
      <td class="num">${g.count}</td><td class="num">${g.keep}</td><td class="num">${g.watch}</td><td class="num">${g.reject}</td>
      <td class="num score-cell"><b>${fmtScore(g.top)}</b></td>
      <td><div class="cell-name">${esc(g.leader)}</div><div class="cell-code">${esc(g.leaderCode)} · 组内第 1</div></td>
    </tr>`).join('');
    return `<table class="data-table sel-table">
      <colgroup><col style="width:180px"><col style="width:80px"><col style="width:98px"><col style="width:102px"><col style="width:102px"><col style="width:82px"><col></colgroup>
      <thead><tr>${isortTh('行业', 'industry')}${isortTh('入选', 'count', 'num')}${isortTh('候选 keep', 'keep', 'num')}${isortTh('观察 watch', 'watch', 'num')}${isortTh('剔除 reject', 'reject', 'num')}${isortTh('最高分', 'top', 'num')}<th>代表股</th></tr></thead>
      <tbody>${body}</tbody>
    </table>`;
  }
  function renderSelPairsTable(q) {
    const r = V.reports, self = selSelf();
    const pairs = ((self && self.pairs) || []).filter(p => (!q || [p.name, p.a_code, p.h_code, p.note].some(x => String(x || '').toLowerCase().includes(q))) && (!r.verdict || p.a_verdict === r.verdict || p.h_verdict === r.verdict));
    if (!pairs.length) return '<div class="empty-state">没有符合条件的 A/H 对照。</div>';
    const rows = pairs.map(p => `<tr class="data-row" data-v2-pair-code="${esc(p.h_code)}">
      <td><div class="cell-name">${esc(p.name)}</div><div class="cell-code">${esc(p.a_code)} · ${esc(p.h_code)}</div></td>
      <td><span class="score-cell"><b>${fmtScore(p.a_total)}</b></span> ${verdictBadge(p.a_verdict)}</td>
      <td><span class="score-cell"><b>${fmtScore(p.h_total)}</b></span> ${verdictBadge(p.h_verdict)}</td>
      <td class="num"><span class="cell-main ${clsSigned(p.h_discount_pct)}">${fmtPct(p.h_discount_pct, 1)}</span></td>
      <td class="num"><div class="cell-main">${fmtNum(p.a_div, 2)}% / ${fmtNum(p.h_div, 2)}%</div><div class="cell-sub">A 股 / H 股</div></td>
      <td class="num"><div class="cell-main">${fmtNum(p.h_price, 2)} HKD</div><div class="cell-sub">≈ ¥${fmtNum(p.h_price_cny, 2)} · A ${fmtNum(p.a_price, 2)}</div></td>
      <td><span class="industry-text">${esc(p.note || '—')}</span></td>
    </tr>`).join('');
    return `<table class="data-table sel-table">
      <colgroup><col style="width:144px"><col style="width:104px"><col style="width:104px"><col style="width:72px"><col style="width:108px"><col style="width:134px"><col></colgroup>
      <thead><tr><th>公司</th><th>A 股评分</th><th>H 股评分</th><th class="num">H 折价</th><th class="num">股息率 A / H</th><th class="num">H 现价 / A 现价</th><th>结论</th></tr></thead>
      <tbody>${rows}</tbody>
    </table>`;
  }


  /* ── 报告 › 分析任务（行业先判：计划 / 锁定结果 / 对比） ─────────────────── */
  async function loadTasks() {
    const cont = $('#analysis-report');
    if (cont) cont.innerHTML = '<div class="v2-loading">正在加载分析任务…</div>';
    try {
      const res = await GET('/tasks');
      V.reports.tasks = (res && res.tasks) || [];
      V.reports.tasksLoaded = true;
      V.reports.taskPick = (V.reports.taskPick || []).filter(id => V.reports.tasks.some(t => t.task_id === id && t.status === 'locked'));
      renderReportsPane();
    } catch (e) {
      V.reports.tasksLoaded = true;
      if (cont) cont.innerHTML = `<div class="v2-loading">加载分析任务失败：${esc(e.message)} <button class="v2-linklike" data-v2-act="reload-tasks">重试</button></div>`;
    }
  }
  function reportModeSeg() {
    return `<div class="report-modebar"><div class="seg" id="v2-report-mode"><button type="button" data-v2-rmode="selection" class="${V.reports.mode === 'selection' ? 'active' : ''}">选股快照</button><button type="button" data-v2-rmode="tasks" class="${V.reports.mode === 'tasks' ? 'active' : ''}">分析任务</button></div></div>`;
  }
  function taskStatusPill(st) {
    return st === 'locked' ? '<span class="v2-tag locked">已锁定</span>' : (st === 'planned' ? '<span class="v2-tag planned">待分析</span>' : `<span class="v2-tag">${esc(st || '—')}</span>`);
  }
  function taskFlowText(t) {
    const f = (t.flow || {});
    return `${f.name || '行业选优 → 个股判定'} · 单对话≤${(f.params || {}).per_dialog_max || 3} · 单行业≤${(f.params || {}).max_dialogs_per_industry || 2} 对话`;
  }
  function renderTasksPane(cont) {
    const picker = $('#report-picker-wrap'); if (picker) picker.classList.add('hidden');
    if (V.reports.taskCompare) { cont.innerHTML = renderTaskCompareHtml(); return; }
    if (V.reports.taskDetail) { cont.innerHTML = renderTaskDetailHtml(); return; }
    const tasks = V.reports.tasks || [];
    const rows = tasks.map(t => {
      const locked = t.status === 'locked';
      const picked = V.reports.taskPick.includes(t.task_id);
      return `<tr data-v2-task-row="${esc(t.task_id)}">
        <td style="width:34px" class="center"><input type="checkbox" data-v2-task-pick="${esc(t.task_id)}" ${picked ? 'checked' : ''} ${locked ? '' : 'disabled title="锁定后才能对比"'} aria-label="选择任务对比"></td>
        <td><div class="task-title-cell">${esc(t.title || t.task_id)}</div><div class="task-sub">${esc(t.task_id)} · ${esc(t.as_of || '')}</div></td>
        <td>${esc((t.list || {}).name || '—')}<div class="task-sub">${esc((t.rule || {}).version || '')} ${esc((t.rule || {}).name || '')}</div></td>
        <td><span class="industry-text">${esc((t.flow || {}).name || '—')}</span><div class="task-sub">${esc((t.context || {}).hash || '')}</div></td>
        <td>${taskStatusPill(t.status)}</td>
        <td class="nowrap">${t.status === 'locked'
          ? `行业 ${t.industry_done || 0}${t.industry_skipped ? '（跳过 ' + t.industry_skipped + '）' : ''}<div class="task-sub">已判定 ${t.judged || 0} · 跳过 ${t.skipped || 0} · 未入选 ${t.unselected || 0}</div>`
          : `<span class="muted">计划 ${t.industry_total || 0} 个行业</span>`}</td>
        <td class="num">${t.dialog_count || 0}</td>
        <td class="num">${t.avg_score != null ? fmtScore(t.avg_score) : '—'}</td>
      </tr>`;
    }).join('');
    const pickN = V.reports.taskPick.length;
    cont.innerHTML = `<section class="card report-card">
      <div class="report-toolbar">
        <div class="report-heading"><h1>报告</h1><span class="card-meta">分析任务 · 行业选优 → 2–3 只/对话判定</span></div>
        <div class="report-controls">${reportModeSeg()}
          <button type="button" class="btn primary sm" data-v2-act="new-task">+ 新建分析任务</button>
          <button type="button" class="btn sm" data-v2-act="reload-tasks">刷新</button>
          <button type="button" class="btn sm" data-v2-act="compare-picked-tasks" ${pickN === 2 ? '' : 'disabled'}>对比所选 (${pickN}/2)</button>
        </div>
      </div>
      <div class="task-detail-body">
        ${tasks.length ? `<div class="report-table-wrap" style="max-height:none"><table class="data-table task-table">
          <colgroup><col style="width:34px"><col><col style="width:180px"><col style="width:150px"><col style="width:76px"><col style="width:170px"><col style="width:56px"><col style="width:64px"></colgroup>
          <thead><tr><th class="center"></th><th>任务</th><th>清单 / 规则</th><th>流程 / 上下文</th><th>状态</th><th>行业 / 判定</th><th class="num">对话</th><th class="num">均分</th></tr></thead>
          <tbody>${rows}</tbody>
        </table></div>` : `<div class="empty-state">暂无行业先判任务。点「+ 新建分析任务」，按清单 + 申万行业生成分组计划；由执行分析的其他 AI 提交结果并锁定后，就能在这里看行业视图与对比。</div>`}
      </div>
    </section>`;
  }

  function renderTaskDetailHtml() {
    const t = V.reports.taskDetail;
    if (!t) return '';
    const locked = t.status === 'locked';
    const view = V.reports.taskView;
    const tabBtn = (k, l, c) => `<button type="button" class="vt-btn${view === k ? ' active' : ''}" data-v2-task-view="${k}">${l}${c != null ? `<span class="vt-count">${c}</span>` : ''}</button>`;
    let body = '';
    if (!locked) {
      const inds = ((t.plan || {}).industries) || [];
      const prow = inds.map(x => `<tr><td><b>${esc(x.industry)}</b></td><td class="num">${x.count}</td><td class="num">${x.planned_industry_dialogs || 1} 个行业选优对话</td><td class="num">最多 ${x.max_judgment_dialogs} 个判定对话 / ${x.max_judgment_stocks} 只</td><td class="muted">待外部 AI 提交</td></tr>`).join('');
      body = `<div class="task-plan-note">
        <b>分组计划已生成（${esc(t.as_of || '')}）。</b>按申万行业分组，每行业 1 个轻量「行业选优」对话；入选行业最多 ${esc((t.flow.params || {}).max_dialogs_per_industry || 2)} 个个股判定对话（每对话 ${esc((t.flow.params || {}).per_dialog_default || 2)} 只、上限 ${esc((t.flow.params || {}).per_dialog_max || 3)} 只）。<br>
        工具不调用模型：请把这份计划交给执行分析的其他 AI（按 <code>python -m app.cli task show ${esc(t.task_id)}</code>），完成后用 <code>python -m app.cli task submit 结果.json</code> 或 <code>POST /api/tasks/submit</code> 提交；校验通过即锁定，可在这里查看与对比。<br>
        流程参数：行业预算 ≤ ${esc((t.flow.params || {}).max_industries)} 个 · 判定对话 ≤ ${esc((t.flow.params || {}).max_dialogs)} 个 · 跳过条件：${esc(((t.flow.params || {}).skip_verdicts || []).join('、') || '不跳过')}。
      </div>
      <div class="report-table-wrap" style="max-height:none"><table class="data-table task-table">
        <thead><tr><th>计划行业</th><th class="num">标的数</th><th class="num">行业选优</th><th class="num">判定名额（上限）</th><th>状态</th></tr></thead>
        <tbody>${prow || '<tr><td colspan="5" class="center muted">无行业计划</td></tr>'}</tbody>
      </table></div>`;
    } else if (view === 'industry') {
      const irBy = new Map((t.industry_results || []).map(x => [x.industry, x]));
      const sv = t.stock_verdicts || [];
      const rows = ((t.plan || {}).industries || []).map(p => {
        const x = irBy.get(p.industry);
        if (!x) return '';
        const judged = sv.filter(s => s.industry === p.industry && s.status === '已判定').length;
        const skippedInd = x.status === 'skipped';
        const vcls = x.verdict === '看好' ? 'keep' : (x.verdict === '中性' ? 'watch' : 'reject');
        return `<tr class="data-row" data-v2-task-industry="${esc(p.industry)}">
          <td><b>${esc(p.industry)}</b></td><td class="num">${p.count}</td>
          <td><span class="pill ${vcls}">${esc(x.verdict || '—')}</span></td>
          <td class="num"><b>${x.score != null ? fmtScore(x.score) : '—'}</b></td>
          <td class="num">${x.slots ?? 0}</td>
          <td class="num">${judged} / ${(x.selected_codes || []).length || 0}</td>
          <td>${skippedInd ? `<span class="v2-tag">行业跳过</span> <span class="muted small">${esc(x.skip_reason || x.rationale || '')}</span>` : `<span class="v2-tag locked">已判定</span> <span class="muted small">${esc((x.rationale || '').slice(0, 46))}</span>`}</td>
        </tr>`;
      }).join('');
      body = `<div class="report-table-wrap" style="max-height:none"><table class="data-table task-table">
        <colgroup><col style="width:120px"><col style="width:66px"><col style="width:74px"><col style="width:66px"><col style="width:58px"><col style="width:86px"><col></colgroup>
        <thead><tr><th>行业</th><th class="num">标的数</th><th>行业判断</th><th class="num">行业分</th><th class="num">名额</th><th class="num">已判定 / 入选</th><th>状态 / 理由</th></tr></thead>
        <tbody>${rows || '<tr><td colspan="7" class="center muted">无行业结果</td></tr>'}</tbody>
      </table></div>`;
    } else if (view === 'stocks') {
      const sv = (t.stock_verdicts || []).filter(x => !V.reports.taskIndustry || x.industry === V.reports.taskIndustry)
        .filter(x => !V.reports.taskStatus || x.status === V.reports.taskStatus);
      const scls = { '已判定': 'keep', '行业跳过': 'reject', '未入选': 'neutral', '待补数据': 'watch' };
      const rows = sv.map(x => `<tr class="data-row" data-v2-task-stock="${esc(x.code)}" data-v2-task-dialog="${esc(x.dialog_id || '')}">
        <td><div class="cell-name">${esc(x.name || x.code)}</div><div class="cell-code">${esc(x.code)}</div></td>
        <td><span class="industry-text">${esc(x.industry || '—')}</span></td>
        <td><span class="pill ${scls[x.status] || 'neutral'}">${esc(x.status)}</span></td>
        <td>${x.verdict ? verdictBadge(x.verdict) : '<span class="muted">—</span>'}</td>
        <td class="num score-cell"><b>${x.score != null ? fmtScore(x.score) : '—'}</b></td>
        <td><div class="line-text" style="white-space:normal">${esc(x.one_line || '—')}</div></td>
      </tr>`).join('');
      const chips = ['', '已判定', '行业跳过', '未入选', '待补数据'].map(s => `<button type="button" class="vt-btn${V.reports.taskStatus === s ? ' active' : ''}" data-v2-task-status="${s}">${s || '全部'}<span class="vt-count">${(t.stock_verdicts || []).filter(x => (!V.reports.taskIndustry || x.industry === V.reports.taskIndustry) && (!s || x.status === s)).length}</span></button>`).join('');
      body = `<div class="compare-pickbar">${V.reports.taskIndustry ? `<span class="v2-pager-chip">行业：${esc(V.reports.taskIndustry)} <button type="button" data-v2-task-industry-clear="1" title="清除行业筛选">×</button></span>` : ''}<div class="verdict-tabs">${chips}</div></div>
        <div class="report-table-wrap" style="max-height:none"><table class="data-table task-table">
          <colgroup><col style="width:150px"><col style="width:100px"><col style="width:86px"><col style="width:74px"><col style="width:62px"><col></colgroup>
          <thead><tr><th>标的</th><th>行业</th><th>状态</th><th>判定</th><th class="num">分数</th><th>一句话</th></tr></thead>
          <tbody>${rows || '<tr><td colspan="6" class="center muted" style="padding:24px">没有符合条件的标的</td></tr>'}</tbody>
        </table></div>`;
    } else {
      const dls = t.dialogs || [];
      const rows = dls.map(d => `<tr class="data-row" data-v2-task-dialog-open="${esc(d.dialog_id)}">
        <td><span class="v2-tag ${d.kind === 'industry' ? 'preset' : 'standard'}">${d.kind === 'industry' ? '行业选优' : '个股判定'}</span></td>
        <td><b>${esc(d.title || d.dialog_id)}</b><div class="task-sub">${esc(d.dialog_id)}</div></td>
        <td>${esc(d.industry || '—')}</td>
        <td>${esc((d.codes || []).join('、') || '—')}</td>
        <td class="muted">${esc(d.rule_version || '')}</td>
        <td class="muted">${esc(d.status || '')}</td>
        <td class="num">${d.report_markdown ? '有原文' : '—'}</td>
      </tr>`).join('');
      body = `<div class="report-table-wrap" style="max-height:none"><table class="data-table task-table">
        <thead><tr><th>类型</th><th>对话</th><th>行业</th><th>涉及股票</th><th>规则</th><th>状态</th><th class="num">原文</th></tr></thead>
        <tbody>${rows || '<tr><td colspan="7" class="center muted" style="padding:24px">暂无对话记录</td></tr>'}</tbody>
      </table></div>`;
    }
    const tabs = locked ? `<div class="task-detail-tabs">
      ${tabBtn('industry', '行业视图', ((t.plan || {}).industries || []).length)}
      ${tabBtn('stocks', '全部标的', (t.stock_verdicts || []).length)}
      ${tabBtn('dialogs', '判定对话', (t.dialogs || []).length)}
      <div class="head-actions"><span class="muted small">${esc(taskFlowText(t))}</span></div>
    </div>` : '';
    return `<section class="card report-card">
      <div class="task-detail-head">
        <button type="button" class="btn sm" data-v2-act="task-back">← 任务列表</button>
        <div class="grow"><h2>${esc(t.title || t.task_id)} ${taskStatusPill(t.status)}</h2>
          <div class="task-detail-meta">清单「${esc((t.list || {}).name || '—')}」· 规则 ${esc((t.rule || {}).version || '')} ${esc((t.rule || {}).name || '')} · 数据日 ${esc(t.as_of || '')} · 上下文 <code>${esc((t.context || {}).hash || '')}</code>${t.locked_at ? ` · 锁定 ${esc(t.locked_at)} · hash <code>${esc(String(t.locked_hash || '').slice(0, 12))}…</code>` : ''}</div>
        </div>
        <div class="head-actions">${locked ? `<button type="button" class="btn sm" data-v2-act="task-copy-summary">复制摘要</button>` : ''}</div>
      </div>
      ${tabs}
      <div class="task-detail-body">${body}</div>
    </section>`;
  }

  function renderTaskCompareHtml() {
    const c = V.reports.taskCompare;
    if (!c) return '';
    const a = c.a || {}, b = c.b || {};
    const rows = (c.rows || []).filter(r => {
      if (!r.delta) return false;
      return true;
    });
    const rowHtml = (c.rows || []).map(r => `<tr class="data-row" data-v2-open-stock="${esc(r.code)}">
      <td><div class="cell-name">${esc(r.name || r.code)}</div><div class="cell-code">${esc(r.code)} · ${esc(r.industry || '')}</div></td>
      <td class="num">${r.score_a != null ? fmtScore(r.score_a) : '—'} ${r.verdict_a ? verdictBadge(r.verdict_a) : ''}<div class="cell-sub">${esc(r.status_a || '')}</div></td>
      <td class="num">${r.score_b != null ? fmtScore(r.score_b) : '—'} ${r.verdict_b ? verdictBadge(r.verdict_b) : ''}<div class="cell-sub">${esc(r.status_b || '')}</div></td>
      <td class="num ${r.delta > 0 ? 'delta-up' : (r.delta < 0 ? 'delta-down' : '')}"><b>${r.delta != null ? (r.delta > 0 ? '+' : '') + fmtScore(r.delta) : '—'}</b></td>
      <td>${r.verdict_changed ? `<span class="v2-tag planned">${esc(r.verdict_a || '—')} → ${esc(r.verdict_b || '—')}</span>` : '<span class="muted">—</span>'}</td>
      <td><div class="line-text" style="white-space:normal">${esc(r.one_line_a || '—')}</div></td>
      <td><div class="line-text" style="white-space:normal">${esc(r.one_line_b || '—')}</div></td>
    </tr>`).join('');
    const indRows = (c.by_industry || []).map(g => `<tr><td><b>${esc(g.industry)}</b></td><td class="num">${g.n}</td><td class="num ${g.avg_delta > 0 ? 'delta-up' : (g.avg_delta < 0 ? 'delta-down' : '')}"><b>${(g.avg_delta > 0 ? '+' : '') + fmtScore(g.avg_delta)}</b></td><td class="num">${g.up}</td><td class="num">${g.down}</td><td class="num">${g.verdict_changed || 0}</td></tr>`).join('');
    return `<section class="card report-card">
      <div class="task-detail-head">
        <button type="button" class="btn sm" data-v2-act="compare-back">← 任务列表</button>
        <div class="grow"><h2>任务对比 <span class="muted small" style="font-weight:400">数值由工具机械计算；定性“为什么变”由其他 AI 补</span></h2>
          <div class="task-detail-meta">A 基准：<b>${esc(a.title || a.task_id)}</b>（${esc(a.as_of || '')}）　vs　B 对比：<b>${esc(b.title || b.task_id)}</b>（${esc(b.as_of || '')}）</div>
        </div>
      </div>
      <div class="compare-summary">
        共同 ${c.common_count} 只 · 双方已判定 <b>${c.compared_count}</b> 只（单侧 A ${c.only_a?.length || 0} / B ${c.only_b?.length || 0}）· 平均分 ${c.avg_score_a != null ? fmtScore(c.avg_score_a) : '—'} → ${c.avg_score_b != null ? fmtScore(c.avg_score_b) : '—'}（<b class="${(c.avg_delta || 0) > 0 ? 'delta-up' : ((c.avg_delta || 0) < 0 ? 'delta-down' : '')}">${c.avg_delta != null ? (c.avg_delta > 0 ? '+' : '') + fmtScore(c.avg_delta) : '—'}</b>）· 上调 ${c.up || 0} / 下调 ${c.down || 0} / 持平 ${c.flat || 0} · 判定变化 ${c.verdict_changed || 0}<br>
        <span class="muted small">跳过 / 未判定不算 0 分，不计入平均分；按 Δ 分从高到低。</span>
      </div>
      <div class="report-table-wrap" style="max-height:none"><table class="data-table task-table">
        <colgroup><col style="width:140px"><col style="width:104px"><col style="width:104px"><col style="width:58px"><col style="width:100px"><col><col></colgroup>
        <thead><tr><th>标的</th><th class="num">A 分 / 判定</th><th class="num">B 分 / 判定</th><th class="num">Δ分</th><th>判定变化</th><th>A 一句话</th><th>B 一句话</th></tr></thead>
        <tbody>${rowHtml || '<tr><td colspan="7" class="center muted" style="padding:24px">没有双方都已判定的共同标的</td></tr>'}</tbody>
      </table></div>
      ${indRows ? `<div class="task-detail-tabs" style="border-top:1px solid var(--border);border-bottom:none"><b style="font-size:12.5px">按行业</b><span class="muted small">仅统计双方都“已判定”的共同标的</span></div>
        <table class="data-table task-table"><thead><tr><th>行业</th><th class="num">共同已判定</th><th class="num">平均 Δ分</th><th class="num">上调</th><th class="num">下调</th><th class="num">判定变化</th></tr></thead><tbody>${indRows}</tbody></table>` : ''}
    </section>`;
  }
  async function openTaskDetail(id) {
    try {
      const t = await GET('/tasks/' + encodeURIComponent(id));
      V.reports.taskDetail = t; V.reports.taskCompare = null; V.reports.taskView = 'industry'; V.reports.taskIndustry = ''; V.reports.taskStatus = '';
      renderReportsPane();
    } catch (e) { showToast('加载任务失败：' + e.message, 'error'); }
  }
  async function comparePickedTasks() {
    const ids = V.reports.taskPick || [];
    if (ids.length !== 2) { showToast('请勾选两个已锁定任务', 'error'); return; }
    try {
      const res = await GET(`/tasks/compare?a=${encodeURIComponent(ids[0])}&b=${encodeURIComponent(ids[1])}`);
      V.reports.taskCompare = res; V.reports.taskDetail = null; renderReportsPane();
    } catch (e) { showToast('对比失败：' + e.message, 'error'); }
  }

  /* ══════════════════════════════════════════════════════════════════════════
     持仓（我的持仓 + 提醒 + 持仓分析 同页）
     ══════════════════════════════════════════════════════════════════════════ */
  async function loadHoldingsViewData() {
    const cont = $('#holdings-scroll');
    if (!cont) return;
    if (!V.hold.loaded) cont.innerHTML = '<div class="v2-loading">正在加载持仓、提醒与持仓分析…（实时行情可能需要几秒）</div>';
    else if (!V.hold.holdings) renderHoldingsView();
    V.hold.loading = true;
    try {
      const [alerts, repRes, pending, proposals, holdRes] = await Promise.all([
        GET('/alerts').catch(() => V.hold.alerts),
        GET('/analysis/reports').catch(() => ({ reports: V.hold.reportList || [], latest_statuses: V.hold.reportStatuses || {}, status_labels: V.hold.reportLabels || {} })),
        GET('/analysis/pending').catch(() => V.hold.pending),
        GET('/proposals?status=pending').catch(() => ({ proposals: V.hold.proposals || [] })),
        GET('/holdings').catch((e) => ({ __error: e.message })),
      ]);
      if (alerts && !alerts.__error) { V.hold.alerts = alerts; if (typeof S !== 'undefined') S.alerts = alerts; }
      if (repRes) {
        V.hold.reportList = repRes.reports || [];
        V.hold.reportStatuses = repRes.latest_statuses || {};
        V.hold.reportLabels = repRes.status_labels || {};
      }
      if (pending) V.hold.pending = pending;
      if (proposals) V.hold.proposals = proposals.proposals || [];
      if (holdRes && !holdRes.__error) { V.hold.holdings = holdRes; if (typeof S !== 'undefined') S.holdings = holdRes; }
      else if (holdRes && holdRes.__error && V.hold.holdings == null) showToast('加载持仓失败：' + holdRes.__error, 'error');
      else if (holdRes && holdRes.__error) showToast('刷新持仓失败：' + holdRes.__error, 'error');
      const firstReport = V.hold.reportList[0];
      if (firstReport && (!V.hold.reviewReport || V.hold.reviewReport.name !== firstReport.name)) {
        try { V.hold.reviewReport = await GET('/analysis/reports/' + encodeURIComponent(firstReport.name)); }
        catch (e) { V.hold.reviewReport = null; }
      } else if (!firstReport) V.hold.reviewReport = null;
      V.hold.loaded = true;
      updateBell();
      renderHoldingsView();
    } finally { V.hold.loading = false; }
  }
  async function ensureReviewPrompt() {
    if (V.hold.contextPrompt) return V.hold.contextPrompt;
    try { const res = await POST('/analysis/context', {}); V.hold.contextPrompt = res.prompt || ''; return V.hold.contextPrompt; }
    catch (e) { return ''; }
  }
  async function reloadAlertsAndReview() {
    try {
      const [alerts, repRes, pending, proposals] = await Promise.all([
        GET('/alerts').catch(() => V.hold.alerts),
        GET('/analysis/reports').catch(() => null), GET('/analysis/pending').catch(() => V.hold.pending), GET('/proposals?status=pending').catch(() => null),
      ]);
      if (alerts) { V.hold.alerts = alerts; if (typeof S !== 'undefined') S.alerts = alerts; }
      if (repRes) { V.hold.reportList = repRes.reports || []; V.hold.reportStatuses = repRes.latest_statuses || {}; V.hold.reportLabels = repRes.status_labels || {}; }
      if (pending) V.hold.pending = pending;
      if (proposals) V.hold.proposals = proposals.proposals || [];
      updateBell();
      if (V.main === 'holdings') renderHoldingsView();
    } catch (e) { /* ignore */ }
  }

  function holdSortValue(it, key) {
    switch (key) {
      case 'name': return it.name || '';
      case 'price': return it.price == null ? -Infinity : Number(it.price);
      case 'change_pct': return it.change_pct == null ? -Infinity : Number(it.change_pct);
      case 'shares': return Number(it.shares) || 0;
      case 'cost': return it.pnl_pct == null ? -Infinity : Number(it.pnl_pct);
      case 'market_value_cny': return Number(it.market_value_cny) || 0;
      case 'today_pnl_cny': return Number(it.today_pnl_cny) || 0;
      case 'weight_pct': return Number(it.weight_pct) || 0;
      case 'drawdown_pct': return it.drawdown_pct == null ? -Infinity : Number(it.drawdown_pct);
      default: return Number(it.market_value_cny) || 0;
    }
  }
  function alertLimitFor(code) {
    const key = normCode(code);
    const a = ((V.hold.alerts || {}).alerts || []).find(x => x.rule_type === 'weight_cap' && normCode(x.code) === key);
    return a && a.facts ? Number(a.facts.limit_pct) : null;
  }
  function holdSortTh(label, key, cls = '') {
    const active = V.hold.sort.key === key;
    const arrow = active ? (V.hold.sort.dir === 'asc' ? '▲' : '▼') : '↕';
    return `<th class="sortable ${cls}${active ? ' sorted' : ''}" data-v2-hold-sort="${key}">${label}<span class="sort-arrow">${arrow}</span></th>`;
  }
  function renderHoldingsView() {
    const cont = $('#holdings-scroll');
    if (!cont) return;
    const top = cont.scrollTop;
    const h = V.hold;
    if (!h.holdings) {
      if (!h.loading) cont.innerHTML = '<div class="v2-loading">暂无持仓数据。<button class="v2-linklike" data-v2-act="reload-holdings">重新加载</button></div>';
      return;
    }
    const snap = h.holdings, sm = snap.summary || {}, fx = snap.fx || {};
    const items = (snap.items || []).slice().sort((a, b) => {
      const { key, dir } = h.sort, mul = dir === 'desc' ? -1 : 1;
      if (key === 'name') return String(a.name).localeCompare(String(b.name), 'zh-CN') * mul;
      return (((holdSortValue(a, key) - holdSortValue(b, key)) || ((Number(b.market_value_cny) || 0) - (Number(a.market_value_cny) || 0))) * mul);
    });
    const alertsAll = (h.alerts && h.alerts.alerts) || [];
    const unread = Number((h.alerts && h.alerts.unread) ?? alertsAll.filter(a => a.status === 'unread').length ?? 0);
    const pendingAlerts = alertsAll.filter(a => a.status !== 'acked').length;
    const todayPct = sm.total_assets && sm.today_pnl != null ? (Number(sm.today_pnl) / (Number(sm.total_assets) - Number(sm.today_pnl))) * 100 : null;
    const rvMap = h.reportStatuses || {};
    const summaryBar = `<div class="summary-bar">
      <div class="sum-cell"><div class="sum-label">总资产</div><div class="sum-value">${fmtMoney(sm.total_assets)}</div><div class="sum-note">持仓 ${sm.count || 0} 只 · 仓位 ${fmtNum(sm.position_pct, 1)}%</div></div>
      <div class="sum-cell"><div class="sum-label">持仓市值</div><div class="sum-value">${fmtMoney(sm.market_value)}</div><div class="sum-note">${sm.cost_missing ? sm.cost_missing + ' 只未填成本' : '人民币口径'}</div></div>
      <div class="sum-cell"><div class="sum-label">可用资金</div><div class="sum-value">${fmtMoney(sm.cash)}</div><div class="sum-note">银证转账转入 / 转出</div></div>
      <div class="sum-cell"><div class="sum-label">持仓盈亏</div><div class="sum-value">${sm.total_cost > 0 ? fmtMoney(sm.total_pnl, 2, true) : '—'}</div><div class="sum-note">${sm.total_cost > 0 && sm.total_pnl_pct != null ? '盈亏比例 ' + fmtPct(sm.total_pnl_pct) : '成本价未填，暂不计算'}</div></div>
      <div class="sum-cell"><div class="sum-label">今日盈亏</div><div class="sum-value ${clsSigned(sm.today_pnl)}">${fmtMoney(sm.today_pnl, 2, true)}</div><div class="sum-note ${clsSigned(sm.today_pnl)}">${fmtPct(todayPct)}</div></div>
    </div>`;

    const rows = items.map(it => {
      const open = h.expandedId === it.id;
      const isHk = it.currency === 'HKD';
      const limit = alertLimitFor(it.code);
      const over = limit != null && it.weight_pct != null && Number(it.weight_pct) > limit;
      const costMissing = it.cost_price == null;
      const rv = rvMap[it.code];
      const sharesDigits = Number.isInteger(Number(it.shares)) ? 0 : 2;
      const main = `<tr class="data-row${open ? ' expanded' : ''}" data-v2-hold-row="${it.id}">
        <td><div class="hd-name">${esc(it.name)}</div><div class="hd-code">${esc(it.code)}</div></td>
        <td class="num"><div class="cell-main">${fmtNum(it.price, 2)}<span class="ccy">${esc(it.currency || 'CNY')}</span></div></td>
        <td class="num"><span class="cell-main ${clsSigned(it.change_pct)}">${fmtPct(it.change_pct)}</span></td>
        <td class="num"><div class="cell-main">${fmtNum(it.shares, sharesDigits)}<span class="ccy">股</span></div></td>
        <td class="num">${costMissing ? '<div class="cell-main muted">—</div><div class="cell-sub">未填成本</div>' : `<div class="cell-main">${fmtNum(it.cost_price, 3)}</div><div class="cell-sub ${clsSigned(it.pnl_pct)}">${fmtPct(it.pnl_pct)}</div>`}</td>
        <td class="num"><div class="cell-main">${fmtNum(it.market_value_cny, 2)}</div>${isHk ? `<div class="cell-sub">${fmtHkd(it.market_value)}</div>` : ''}</td>
        <td class="num"><div class="cell-main ${clsSigned(it.today_pnl_cny)}">${fmtMoney(it.today_pnl_cny, 2, true)}</div>${isHk && it.today_pnl != null ? `<div class="cell-sub ${clsSigned(it.today_pnl)}">${fmtHkd(it.today_pnl, 2, true)}</div>` : ''}</td>
        <td class="num"><div class="weight-line"><span class="cell-main">${fmtNum(it.weight_pct, 2)}%</span>${over ? '<span class="weight-pill">超限</span>' : ''}</div></td>
        <td class="num"><span class="cell-main ${clsSigned(it.drawdown_pct)}">${it.drawdown_pct == null ? '—' : fmtPct(it.drawdown_pct, 1, false)}</span></td>
        <td class="center"><span class="caret">›</span></td>
      </tr>`;
      if (!open) return main;
      const expand = `<tr class="hd-expand-row"><td colspan="10"><div class="hd-expand-inner">
        <div class="kv-grid">
          <div class="kv-item"><span class="k">成本价</span><span class="v">${costMissing ? '— <span class="muted small">未填</span>' : fmtNum(it.cost_price, 3)}</span></div>
          <div class="kv-item"><span class="k">持仓盈亏</span><span class="v ${clsSigned(it.pnl_cny)}">${it.pnl_cny == null ? '—' : fmtMoney(it.pnl_cny, 2, true)}</span></div>
          <div class="kv-item"><span class="k">盈亏比例</span><span class="v ${clsSigned(it.pnl_pct)}">${it.pnl_pct == null ? '—' : fmtPct(it.pnl_pct)}</span></div>
          <div class="kv-item"><span class="k">持有期最高 / 回撤</span><span class="v">${it.peak_price == null ? '—' : fmtNum(it.peak_price, 2)}${it.peak_date ? ` <span class="muted small">${esc(it.peak_date)}</span>` : ''}${it.drawdown_pct == null ? '' : ` <span class="${clsSigned(it.drawdown_pct)}">${fmtPct(it.drawdown_pct, 1, false)}</span>`}</span></div>
          <div class="kv-item"><span class="k">买入日</span><span class="v">${it.buy_date ? esc(it.buy_date) : '—'}</span></div>
          <div class="kv-item"><span class="k">资产类别</span><span class="v">${it.asset_class === 'bond' ? '债券' : '股票'}</span></div>
          <div class="kv-item"><span class="k">最近复核</span><span class="v">${rv ? `<span class="pill neutral">${esc(rv.label || rv.status)}</span> <span class="muted small">${esc(rv.date || '')}</span>` : '—'}</span></div>
          <div class="kv-item"><span class="k">备注</span><span class="v">${esc(it.note || '—')}</span></div>
        </div>
        <div class="hd-expand-actions">
          <button type="button" class="btn sm" data-v2-hold-act="kline" data-v2-hold-id="${it.id}">K线</button>
          <button type="button" class="btn sm" data-v2-hold-act="edit" data-v2-hold-id="${it.id}">编辑持仓</button>
          <button type="button" class="btn sm" data-v2-hold-act="thesis" data-v2-hold-id="${it.id}">逻辑档案</button>
          <button type="button" class="btn sm" data-v2-hold-act="sell" data-v2-hold-id="${it.id}">卖出</button>
          <button type="button" class="btn sm ghost" data-v2-hold-act="delete" data-v2-hold-id="${it.id}">删除</button>
          <button type="button" class="link-btn" data-v2-open-stock="${esc(it.code)}">个股档案 →</button>
        </div>
      </div></td></tr>`;
      return main + expand;
    }).join('');
    const holdingsTable = `<table class="data-table hd-table">
      <colgroup><col style="width:154px"><col style="width:86px"><col style="width:74px"><col style="width:80px"><col style="width:94px"><col style="width:112px"><col style="width:104px"><col style="width:104px"><col style="width:80px"><col style="width:26px"></colgroup>
      <thead><tr>${holdSortTh('名称 / 代码', 'name')}${holdSortTh('现价', 'price', 'num')}${holdSortTh('涨跌', 'change_pct', 'num')}${holdSortTh('持仓', 'shares', 'num')}${holdSortTh('成本 / 盈亏', 'cost', 'num')}${holdSortTh('市值 (CNY)', 'market_value_cny', 'num')}${holdSortTh('今日盈亏', 'today_pnl_cny', 'num')}${holdSortTh('占比', 'weight_pct', 'num')}${holdSortTh('自高点回撤', 'drawdown_pct', 'num')}<th></th></tr></thead>
      <tbody>${rows || '<tr><td colspan="10" class="center muted" style="padding:24px 8px">暂无持仓，点击「添加持仓」或「买入」开始记录。</td></tr>'}</tbody>
    </table>`;

    // review card
    const rep = h.reviewReport || {};
    const md = rep.markdown || rep.body || '';
    const bullets = reportSummaryBullets(md).slice(0, 3);
    const pendingProposals = (h.proposals || []).filter(p => p.status === 'pending');
    const pendingTasks = (h.pending && h.pending.tasks) || [];
    const reportsIdx = h.reportList || [];
    const extra = renderReviewExtraV2(h.reviewPanel, pendingProposals, pendingTasks, reportsIdx);
    const reviewName = rep.name || (reportsIdx[0] && reportsIdx[0].name) || '';
    const reviewCard = `<section class="card review-card">
      <div class="card-head">
        <span class="card-title">持仓分析</span>
        <span class="card-meta">最近报告 · ${esc(rep.date || (reportsIdx[0] && reportsIdx[0].date) || '')} ${esc(String(rep.updated_at || (reportsIdx[0] && reportsIdx[0].updated_at) || '').slice(11, 16))}</span>
        <div class="head-actions">
          <button type="button" class="btn sm" data-v2-act="review-export">导出上下文</button>
          <button type="button" class="btn sm" data-v2-act="review-copy-prompt">复制给 Agent 的提示词</button>
          <button type="button" class="btn sm" data-v2-act="review-read-full" ${md ? '' : 'disabled'}>阅读全文</button>
        </div>
      </div>
      <div class="review-body">
        <div class="report-title-row"><span class="report-title">${esc(rep.title || '持仓分析报告')}</span><span class="report-byline">${esc((rep.meta || {}).model || '')}</span></div>
        <ul class="review-bullets">${bullets.map(b => `<li>${inlineMd(b)}</li>`).join('') || `<li>${md ? '暂无摘要，点击「阅读全文」查看报告。' : '暂无持仓分析报告。点「导出上下文」后让 Agent 按规则生成报告，再点刷新。'}</li>`}</ul>
        <div class="review-tabs">
          <button type="button" class="review-tab${h.reviewPanel === 'proposals' ? ' active' : ''}" data-v2-hpanel="proposals">待确认提案 ${pendingProposals.length}${pendingProposals.length ? '<span class="amber-dot"></span>' : ''}</button>
          <button type="button" class="review-tab${h.reviewPanel === 'pending' ? ' active' : ''}" data-v2-hpanel="pending">待办 ${pendingTasks.length}</button>
          <button type="button" class="review-tab${h.reviewPanel === 'reports' ? ' active' : ''}" data-v2-hpanel="reports">历史报告 ${reportsIdx.length}</button>
          <button type="button" class="review-tab${h.reviewPanel === 'context' ? ' active' : ''}" data-v2-hpanel="context">上下文</button>
        </div>
        ${extra}
      </div>
    </section>`;

    // alerts card
    const p = (h.alerts && h.alerts.policy) || {}, warnings = (h.alerts && h.alerts.warnings) || [];
    const shownAlerts = alertsAll.filter(a => h.alertFilter === 'unread' ? a.status === 'unread' : (h.alertFilter === 'pending' ? a.status !== 'acked' : true));
    const filterTab = (k, label, count) => `<button type="button" class="vt-btn${h.alertFilter === k ? ' active' : ''}" data-v2-alert-filter="${k}">${label}<span class="vt-count">${count}</span></button>`;
    const alertCards = shownAlerts.map(a => {
      const sev = ['P0', 'P1', 'P2'].includes(a.severity) ? a.severity : 'P2';
      const ackLabel = ({ sold: '已卖出', hold: '继续持有', ignored: '忽略', resolved: '已解除（自动）' })[a.ack_action] || a.ack_action || '';
      const statusTxt = a.status === 'unread' ? '未读' : (a.status === 'read' ? '已读' : `已处理 · ${ackLabel}`);
      const facts = a.facts || {};
      const factItems = [['实际权重', fmtNum(facts.weight_pct, 2) + '%'], ['上限', fmtNum(facts.limit_pct, 1) + '%'], ['目标权重', fmtNum(facts.target_weight_pct, 2) + '%'], ['当前市值', fmtMoney(facts.market_value_cny, 0)], ['目标市值', fmtMoney(facts.target_value_cny, 0)], ['超出目标金额', facts.excess_over_target_cny != null ? '+' + fmtMoney(facts.excess_over_target_cny, 0) : '—']];
      let detailHtml = '';
      if (h.alertExpanded) {
        if (a.rule_type === 'weight_cap') {
          detailHtml = `<div class="alert-facts">${factItems.map(([k, v]) => `<div class="fact"><span class="k">${k}</span><span class="v">${esc(v)}</span></div>`).join('')}</div>`;
        } else if (a.rule_type === 'rebalance') {
          const rws = Array.isArray(facts.rows) ? facts.rows : [];
          const lines = rws.slice(0, 8).map(x => `<tr><td>${esc(x.name || '')} <span class="muted small">${esc(x.code || '')}</span></td><td class="num">${fmtNum(x.current_weight_pct, 1)}% → ${fmtNum(x.target_weight_pct, 1)}%</td><td>${esc(x.action || '')}${x.order_shares != null ? ' ' + fmtInt(x.order_shares) + ' 股' : ''}</td><td class="num ${clsSigned(x.delta_cny)}">${x.delta_cny != null ? fmtMoney(x.delta_cny, 0, true) : '—'}</td></tr>`).join('');
          const ns = facts.non_stock || {};
          detailHtml = `<div class="alert-rebalance"><div class="muted small" style="margin-bottom:4px">总资产 ${fmtMoney(facts.total_assets_cny, 0)} · 股票目标 ${fmtNum(facts.stock_target_pct, 0)}% / 债券现金 ${fmtNum(facts.bond_target_pct, 0)}%</div>
            <table class="data-table alert-mini-table"><thead><tr><th>标的</th><th class="num">权重 当前→目标</th><th>动作</th><th class="num">差额</th></tr></thead><tbody>${lines}${ns.target_value_cny != null ? `<tr><td>债券 / 现金</td><td class="num">${fmtNum(ns.current_value_cny, 0)} → ${fmtNum(ns.target_value_cny, 0)} 元</td><td>${esc(ns.action || '')}</td><td class="num">${ns.delta_cny != null ? fmtMoney(ns.delta_cny, 0, true) : '—'}</td></tr>` : ''}</tbody></table></div>`;
        } else if (a.rule_type === 'ex_dividend') {
          const evs = Array.isArray(facts.events) ? facts.events : (Array.isArray(facts.rows) ? facts.rows : []);
          detailHtml = `<div class="alert-msg">${evs.slice(0, 8).map(x => `<div>· ${esc(x.name || '')} ${esc(x.code || '')}：${esc(x.ex_date || x.date || '')}${x.cash_per_share != null ? ' · 每股 ' + fmtNum(x.cash_per_share, 3) + ' 元' : ''}</div>`).join('') || '<span class="muted">无明细</span>'}</div>`;
        } else {
          const flat = Object.entries(facts).filter(([, v]) => ['string', 'number'].includes(typeof v)).slice(0, 6);
          if (flat.length) detailHtml = `<div class="alert-facts">${flat.map(([k, v]) => `<div class="fact"><span class="k">${esc(k)}</span><span class="v">${esc(v)}</span></div>`).join('')}</div>`;
        }
      }
      return `<div class="alert-item${a.status === 'unread' ? ' unread' : ''}">
        <div class="alert-head" data-v2-alert-toggle="1" title="点击展开 / 收起详情">
          <span class="sev ${sev}">${esc(a.severity)}</span><span class="rule-chip">${esc(a.rule_label || a.rule_type || '')}</span><span class="alert-title">${esc(a.title)}</span><span class="alert-status">${esc(statusTxt)}</span>
        </div>
        <div class="alert-msg">${esc(a.message)}</div>
        ${detailHtml}
        ${a.status !== 'acked' ? `<div class="alert-actions">${a.status === 'unread' ? `<button type="button" class="btn sm" data-v2-alert-act="read" data-v2-alert-id="${a.id}">标为已读</button>` : ''}<button type="button" class="btn sm" data-v2-alert-act="ack" data-v2-alert-ack="sold" data-v2-alert-id="${a.id}">已卖出</button><button type="button" class="btn sm" data-v2-alert-act="ack" data-v2-alert-ack="hold" data-v2-alert-id="${a.id}">继续持有</button><button type="button" class="btn sm" data-v2-alert-act="ack" data-v2-alert-ack="ignored" data-v2-alert-id="${a.id}">忽略</button></div>` : ''}
      </div>`;
    }).join('');
    const alertCard = `<section class="card alerts-panel" id="holdings-alerts">
      <div class="card-head"><span class="card-title">提醒</span><span class="card-meta">${unread} 未读 · ${alertsAll.length} 条</span>
        <div class="head-actions"><button type="button" class="btn sm" data-v2-act="alerts-evaluate">立即检查</button></div></div>
      <div class="alerts-body">
        <div class="policy-mini">股票目标 <b>${fmtNum(p.stock_target_pct, 0)}%</b><span class="sep">/</span>债券现金 <b>${fmtNum(p.bond_target_pct, 0)}%</b><span class="sep">·</span>单票上限 <b>max(${fmtNum(p.single_stock_cap_pct, 0)}%, 目标×${fmtNum(p.single_stock_cap_multiple, 1)})</b><span class="sep">·</span>除权提前 <b>${esc(p.ex_dividend_lookahead_days ?? '—')}</b> 天<br>下次再平衡日 <b>${esc((h.alerts && h.alerts.next_rebalance) || '—')}</b><span class="sep">·</span><button type="button" class="link-btn" data-v2-jump-settings="policy">编辑政策</button></div>
        ${warnings.map(w => `<div class="policy-warning">${esc(w)}</div>`).join('')}
        <div class="alert-filter-row">${filterTab('all', '全部', alertsAll.length)}${filterTab('unread', '未读', unread)}${filterTab('pending', '待处理', pendingAlerts)}</div>
        ${alertCards || '<div class="empty-inline">没有符合条件的提醒。</div>'}
      </div>
    </section>`;

    const trades = snap.trades || [];
    const tradeRows = trades.map(t => `<tr><td>${esc(t.trade_date || '')}</td><td>${t.side === 'sell' ? '卖出' : '买入'}</td><td>${esc(t.code || '')}</td><td>${esc(t.name || '')}</td><td class="num">${fmtNum(t.price, 3)}</td><td class="num">${fmtNum(t.shares, 0)}</td><td class="num">${fmtNum(t.amount, 2)}</td><td class="num">${fmtNum(t.fee, 2)}</td><td class="num">${t.realized_pnl == null ? '—' : fmtNum(t.realized_pnl, 2, true)}</td><td>${esc(t.note || '')}</td></tr>`).join('');
    const tradesCard = `<section class="card trades-card"><div class="card-head"><span class="card-title">交易记录</span><span class="card-meta">${trades.length ? trades.length + ' 条' : '暂无记录'}</span></div>
      <div class="trades-table-wrap"><table class="data-table"><thead><tr><th>成交日</th><th>方向</th><th>代码</th><th>名称</th><th class="num">成交价</th><th class="num">数量</th><th class="num">成交金额</th><th class="num">费用</th><th class="num">已实现盈亏</th><th>备注</th></tr></thead>
      <tbody>${tradeRows || '<tr><td colspan="10" class="center muted" style="padding:18px 8px">暂无交易记录。买入 / 卖出后在这里留下流水。</td></tr>'}</tbody></table></div></section>`;

    cont.innerHTML = `<div class="page-inner">
      <div class="page-head">
        <div><h1>持仓</h1><div class="page-meta">${esc(snap.as_of || '')} · 现价用腾讯实时行情，取不到退回日线收盘 · HKD → CNY ${fmtNum(fx.HKDCNY, 4)}${fx.source ? '（' + esc(fx.source) + '）' : ''}</div></div>
        <div class="page-actions">
          <button type="button" class="btn" data-v2-act="reload-holdings">${ICON.refresh} 刷新</button>
          <button type="button" class="btn" data-v2-jump-settings="policy">投资政策</button>
          <button type="button" class="btn" data-v2-act="hold-cash">银证转账</button>
          <button type="button" class="btn" data-v2-act="hold-add">添加持仓</button>
          <button type="button" class="btn" data-v2-act="hold-sell">卖出</button>
          <button type="button" class="btn primary" data-v2-act="hold-buy">买入</button>
        </div>
      </div>
      ${summaryBar}
      <section class="card holdings-card"><div class="card-head"><span class="card-title">我的持仓</span><span class="card-meta">${items.length} 只 · 点行展开明细</span></div><div class="table-wrap">${holdingsTable}</div></section>
      <div class="holdings-bottom">${reviewCard}${alertCard}</div>
      ${tradesCard}
    </div>`;
    cont.scrollTop = top;
  }
  function renderReviewExtraV2(panel, pendingProposals, tasks, reports) {
    if (!panel) return '';
    let inner = '';
    if (panel === 'proposals') {
      inner = pendingProposals.length ? pendingProposals.map(p => `<div class="proposal-item"><div class="proposal-title">${esc(p.kind === 'policy_update' ? '组合政策提案' : '逻辑档案提案')}${p.code ? ' · ' + esc(p.code) : ''}</div><div class="proposal-text">${esc(p.rationale || '')}</div><div class="alert-actions"><button type="button" class="btn sm primary" data-v2-proposal-act="accept" data-v2-proposal-id="${p.id}">采纳并应用</button><button type="button" class="btn sm" data-v2-proposal-act="reject" data-v2-proposal-id="${p.id}">拒绝</button></div></div>`).join('') : '<div class="empty-inline">暂无待确认提案。Agent 想改投资政策或逻辑档案时，会先提交到这里由你确认。</div>';
    } else if (panel === 'pending') {
      inner = `<div class="extra-scroll">${tasks.map(t => `<div class="task-row"><span class="prio-dot ${esc(t.priority || 'low')}"></span><div><div class="task-title">${esc(t.title)}</div><div class="task-detail">${esc(t.detail || '')}</div></div></div>`).join('') || '<div class="empty-inline">暂无待办。</div>'}</div>`;
    } else if (panel === 'reports') {
      inner = `<div class="extra-scroll">${reports.map(r => `<div class="doc-link-row"><div><div class="doc-link-title">${esc(r.title || r.name)}</div><div class="doc-link-meta">${esc(r.updated_at || r.date || '')} · ${esc(r.model || '')} · ${esc(r.size_kb)} KB</div></div><div class="doc-link-actions"><button type="button" class="btn sm" data-v2-review-read="${esc(r.name)}">阅读</button><button type="button" class="btn sm danger" data-v2-review-delete="${esc(r.name)}">删除</button></div></div>`).join('') || '<div class="empty-inline">暂无历史报告。</div>'}</div>`;
    } else if (panel === 'context') {
      const md = V.hold.reviewContextMd || '';
      inner = md ? `<pre class="context-pre">${esc(md)}</pre>` : `<div class="empty-inline">今日上下文尚未导出。点上方「导出上下文」生成 <code>context_YYYY-MM-DD.md/.json</code>；也可以在 <button type="button" class="link-btn" data-v2-jump-settings="contexts">设置 › 上下文</button> 里管理历史快照。</div>`;
    }
    return `<div class="review-extra">${inner}</div>`;
  }


  /* ══════════════════════════════════════════════════════════════════════════
     设置（投资政策 / 标准与版本 / 规则 / 上下文 / 数据与缓存）
     ══════════════════════════════════════════════════════════════════════════ */
  async function loadSettingsData(force = false) {
    const cont = $('#settings-content');
    if (!cont) return;
    if (!V.settings.loaded || force) cont.innerHTML = '<div class="v2-loading">正在加载设置与规则…</div>';
    try {
      const [policy, rules, standards, ctxRes] = await Promise.all([
        GET('/policy').catch(() => null), GET('/rules'), GET('/standards').catch(() => null), GET('/contexts').catch(() => ({ contexts: [] })),
      ]);
      V.settings.policy = policy;
      V.settings.rules = rules;
      V.settings.standards = standards;
      V.settings.contexts = (ctxRes && ctxRes.contexts) || [];
      V.settings.loaded = true;
      if (!V.stocks.rules) V.stocks.rules = rules;
      renderSettings();
    } catch (e) {
      cont.innerHTML = `<div class="v2-loading">加载设置失败：${esc(e.message)} <button class="v2-linklike" data-v2-act="reload-settings">重试</button></div>`;
    }
  }
  function renderSettings() {
    const cont = $('#settings-content');
    if (!cont) return;
    const tab = V.settings.tab;
    let html = '';
    if (tab === 'policy') html = settingsPolicyHtml();
    else if (tab === 'standards') html = settingsStandardsHtml();
    else if (tab === 'rules') html = settingsRulesHtml();
    else if (tab === 'contexts') html = settingsContextsHtml();
    else html = settingsDataHtml();
    cont.innerHTML = `<div class="settings-inner">${html}</div>`;
  }
  function settingsPolicyHtml() {
    const p = V.settings.policy;
    if (!p) return '<div class="v2-loading">暂无政策数据。</div>';
    return `<section class="card">
      <div class="settings-card-head"><h2>投资政策</h2><p>用于持仓提醒与再平衡计算；与研究标准中的 POLICY 分开管理。</p></div>
      <div class="settings-card-body v2-settings-form">
        <div class="form-grid">
          <div class="form-field"><label for="v2-set-stock-target">股票目标 %</label><input id="v2-set-stock-target" type="number" step="1" value="${esc(fmtNum(p.stock_target_pct, 0, false))}"></div>
          <div class="form-field"><label for="v2-set-bond-target">债券 / 现金目标 %（自动 = 100 − 股票）</label><input id="v2-set-bond-target" type="number" value="${esc(fmtNum(p.bond_target_pct, 0, false))}" disabled></div>
          <div class="form-field"><label for="v2-set-single-cap">单票上限 %（占总资产）</label><input id="v2-set-single-cap" type="number" step="1" value="${esc(fmtNum(p.single_stock_cap_pct, 0, false))}"></div>
          <div class="form-field"><label for="v2-set-single-mult">单票上限倍数（× 目标权重）</label><input id="v2-set-single-mult" type="number" step="0.5" value="${esc(fmtNum(p.single_stock_cap_multiple, 1, false))}"></div>
          <div class="form-field"><label for="v2-set-exdays">除权除息提醒提前天数</label><input id="v2-set-exdays" type="number" step="1" value="${esc(p.ex_dividend_lookahead_days ?? 14)}"></div>
        </div>
        <div class="form-actions"><button type="button" class="btn primary" data-v2-act="save-policy">保存政策</button><button type="button" class="btn" data-v2-jump-settings="standards">查看研究标准</button></div>
        <div class="helper-text">单票超限 = 实际权重 &gt; max(<b>单票上限</b>, <b>上限倍数 × 目标权重</b>)。目标权重默认按股票仓位等权（1/N），可在每只股票的「逻辑」里单独设置。<br>再平衡日固定为每季度最后一个交易日（本地交易日历）；除权除息提醒读取本地分红事件表。</div>
      </div>
    </section>`;
  }
  function stdDocsList() {
    const std = V.settings.standards;
    if (!std) return [];
    return (std.docs || []).map(d => ({
      key: d.key, title: d.title, meta: `v${d.version || '—'} · ${d.status === 'pending_user_signature' ? '待你签字' : '生效'} · 更新 ${d.updated_at || ''}`,
      markdown: d.markdown, group: 'standards',
    }));
  }
  function settingsStandardsHtml() {
    const std = V.settings.standards;
    if (!std) return '<div class="v2-loading">暂无标准数据。</div>';
    const v = std.versions || {}, pol = v.policy || {}, meth = v.method || {}, pro = v.protocol || {}, sch = v.schemas || {};
    const rows = [
      { code: 'POLICY', name: '投资政策（研究标准）', desc: '研究门槛、仓位上限、集中度与再平衡口径；由你签字后生效', ver: 'v' + (pol.version || '—'), status: pol.status === 'pending_user_signature' ? '未签字' : '已生效', cls: pol.status === 'pending_user_signature' ? 'warn' : 'accent', doc: 'std_policy' },
      { code: 'METHOD', name: '研究方法', desc: '证据 S1–S4、决策卡 0–7 段、行业指标与数据口径', ver: 'v' + (meth.version || '—'), status: '生效', cls: 'accent', doc: 'std_method' },
      { code: 'PROTOCOL', name: 'Agent 协作协议', desc: '与 agent 交互的原则、角色顺序与反方纪律', ver: 'v' + (pro.version || '—'), status: '生效', cls: 'accent', doc: 'std_protocol' },
    ];
    return `<section class="card">
      <div class="settings-card-head"><h2>标准与版本</h2><p>研究标准（<code>standards/</code>）当前版本与原文；AI 不自动修改 POLICY，是否签字由你决定。</p></div>
      <div class="settings-card-body">
        <div class="std-list">${rows.map(r => `<div class="std-row">
          <div class="std-code">${r.code}</div>
          <div><div class="std-name">${esc(r.name)}</div><div class="std-desc">${esc(r.desc)}</div></div>
          <div class="std-ver">${esc(r.ver)}</div><div class="std-status"><span class="pill ${r.cls}">${r.status}</span></div>
          <div class="std-act"><button type="button" class="btn sm" data-v2-open-std="${r.doc}">阅读</button></div>
        </div>`).join('')}</div>
        <div class="helper-text">${pol.status === 'pending_user_signature' ? '<b>POLICY 尚未签字</b>：当前门槛 / 仓位只是临时口径，不应当作你的政策。<br>' : ''}当前轮次 <code>rounds/${esc((v.pilot_round || {}).round_id || '2026-12-30')}/manifest.json</code> · schema v${esc(sch.version || '0.2.0')} · 更新 ${esc(v.updated_at || '2026-12-30')}</div>
      </div>
    </section>`;
  }
  function settingsRulesHtml() {
    const data = V.settings.rules;
    if (!data) return '<div class="v2-loading">暂无规则数据。</div>';
    const rules = data.rules || [];
    const purposeOf = (r) => {
      const p = r.purpose || (r.scope === 'stock' ? 'backtest' : 'live');
      return (p === 'backtest' || p === 'live' || p === 'both') ? p : 'backtest';
    };
    const pLabel = { backtest: '回测用', live: '当下用', both: '通用' };
    const kindLabel = { standard: '标准 · 锁定', preset: '预设', custom: '自建' };
    const row = (r) => {
      const purpose = purposeOf(r);
      const scopeTxt = r.scope === 'stock' ? '' : ` · ${esc(r.scope_label || r.scope)}`;
      const pCls = purpose === 'live' ? 'preset' : (purpose === 'both' ? 'standard' : 'custom');
      return `<div class="rule-row">
      <div class="rule-scope"><span class="v2-tag ${pCls}" title="规则用途：${esc(pLabel[purpose])}">${esc(pLabel[purpose])}</span><span class="v2-tag ${r.is_standard ? 'standard' : (r.kind === 'preset' ? 'preset' : 'custom')}" style="margin-left:4px">${esc(kindLabel[r.kind] || r.kind)}</span></div>
      <div><div class="rule-name">${esc(r.name)} <span class="muted" style="font-weight:400">${esc(r.version || '—')}</span>${r.scope === 'stock' && r.status === 'active' ? '<span class="pill accent">启用</span>' : ''}${r.scope === 'stock' && r.report_count ? `<span class="muted small">${r.report_count} 份报告</span>` : ''}${scopeTxt ? `<span class="muted small">${scopeTxt}</span>` : ''}</div>
        <div class="rule-desc">${esc(r.summary || '')}${r.scope === 'stock' && r.model_name ? ` · ${esc(r.model_name)} · 温度 ${esc(r.temperature ?? '—')} · 最大 ${esc(r.max_tokens ?? '—')} tokens` : ''}</div></div>
      <div class="rule-act">
        <button type="button" class="btn sm" data-v2-rule-view="${esc(r.id)}">查看</button>
        ${r.scope === 'stock' && !r.is_standard ? `<button type="button" class="btn sm" data-v2-act="open-prompt-manager">在编辑器中编辑</button>` : ''}
      </div>
    </div>`;
    };
    const backtestRules = rules.filter(r => { const p = purposeOf(r); return p === 'backtest' || (p === 'both' && r.scope === 'stock'); });
    const liveRules = rules.filter(r => { const p = purposeOf(r); return p === 'live' || (p === 'both' && r.scope !== 'stock'); });
    const flows = data.flow_presets || [];
    return `<section class="card">
      <div class="settings-card-head"><h2>规则</h2><p>按用途分组：<b>回测用</b>规则可做批量分析与规则成绩单（只用输入数据 + 固定输出合同，版本冻结）；<b>当下用</b>规则是外部 agent 的研究流程（可联网 / 工具 / 多步，不进成绩单）。也可以把一条个股规则设为「通用」。</p></div>
      <div class="settings-card-body">
        <div class="head-actions" style="margin:0 0 8px"><button type="button" class="btn sm primary" data-v2-act="open-prompt-manager">打开规则编辑器（新建 / 克隆 / 归档 / 删除个股规则）</button><button type="button" class="btn sm" data-v2-act="reload-settings">刷新</button></div>
        <div class="rule-group-title">回测用规则（批量分析 / 规则成绩单）<span class="muted" style="font-weight:400">${backtestRules.length} 条</span></div>
        ${backtestRules.length ? backtestRules.map(row).join('') : '<div class="empty-inline">暂无回测用规则。可在规则编辑器新建一条个股规则并把用途设为回测用/通用。</div>'}
        <div class="rule-group-title" style="margin-top:16px">当下用规则（外部 agent / 研究流程）<span class="muted" style="font-weight:400">${liveRules.length} 条</span></div>
        ${liveRules.length ? liveRules.map(row).join('') : '<div class="empty-inline">暂无当下用规则。</div>'}
        <div class="rule-group-title" style="margin-top:16px">流程预设（新建分析任务时可选 · 当下用）</div>
        ${flows.map(f => `<div class="rule-desc" style="padding:5px 0"><b>${esc(f.name)}</b>（${esc(f.id)}）：每对话上限 ${esc((f.params || {}).per_dialog_max)} 只 · 单行业判定对话 ≤ ${esc((f.params || {}).max_dialogs_per_industry)} · 行业预算 ≤ ${esc((f.params || {}).max_industries)} · 判定对话 ≤ ${esc((f.params || {}).max_dialogs)} · 跳过条件：${esc(((f.params || {}).skip_verdicts || []).join('、') || '不跳过')}</div>`).join('')}
        <div class="helper-text">「批量分析 / 对照规则」下拉只列出回测用与通用规则；当下用规则（含选股 / 持仓流程规则）由外部 agent 执行，不进入成绩单。</div>
      </div>
    </section>`;
  }
  function settingsContextsHtml() {
    const ctxs = V.settings.contexts || [];
    const rows = ctxs.map(c => `<div class="ctx-row">
      <div><div class="ctx-title"><b>context_${esc(c.date)}</b><span class="v2-tag">持仓分析</span><span class="muted small">${fmtNum(c.size_kb, 1)} KB</span></div>
        <div class="ctx-meta">更新 ${esc(c.updated_at || '')} · 文件 ${esc((c.files || []).map(f => f.filename).join(' / ') || '—')}${(c.used_by || []).length ? ` · 被 ${esc(c.used_by.join('、'))} 引用` : ' · 暂无报告引用'}</div></div>
      <div class="ctx-actions"><button type="button" class="btn sm" data-v2-context-view="${esc(c.date)}">查看</button><button type="button" class="btn sm" data-v2-context-download="${esc(c.date)}">导出 .md</button></div>
    </div>`).join('');
    return `<section class="card">
      <div class="settings-card-head"><h2>上下文</h2><p>持仓分析用的只读事实快照（政策 + 持仓快照 + 逻辑档案 + 提醒 + 除权 + 数据缺口 + 待办）。上下文是「输入事实」，规则是「分析方法」，报告是「按某规则对某上下文的输出」。</p></div>
      <div class="settings-card-body">
        <div class="head-actions" style="margin:0 0 8px;justify-content:flex-start"><button type="button" class="btn sm primary" data-v2-act="context-export">生成今日上下文</button><button type="button" class="btn sm" data-v2-act="reload-contexts">刷新</button></div>
        ${rows || '<div class="empty-inline">暂无上下文快照。点「生成今日上下文」创建 <code>context_YYYY-MM-DD.md/.json</code>。</div>'}
        <div class="helper-text">历史上下文只读保留，不提供手改；新的分析任务 / 持仓报告会引用对应日期的上下文与哈希。删除报告不会删除上下文。</div>
      </div>
    </section>`;
  }
  function settingsDataHtml() {
    return `<section class="card">
      <div class="settings-card-head"><h2>数据与缓存</h2><p>导入导出入口、本地数据目录与行情缓存规则。页面不修改数据库结构。</p></div>
      <div class="settings-card-body">
        <div class="settings-section"><div class="settings-section-label">导入</div>
          <div class="settings-row"><div><div class="settings-row-title">股票清单</div><div class="settings-row-desc">从 CSV / TXT / Excel 文件或粘贴文本导入，可同时加入已有清单或新建清单。</div></div><button type="button" class="btn sm" data-v2-act="data-import">导入股票</button></div>
          <div class="settings-row"><div><div class="settings-row-title">回测 CSV</div><div class="settings-row-desc">在「复盘 → 选股 → CSV」中拖放或粘贴，解析后勾选标的。</div></div><button type="button" class="btn sm" data-v2-main="backtest">去复盘</button></div>
        </div>
        <div class="settings-section"><div class="settings-section-label">导出</div>
          <div class="settings-row"><div><div class="settings-row-title">选股报告原文</div><div class="settings-row-desc">第 1 轮 · 严格版 Top100 分析报告（Markdown）。</div></div><button type="button" class="btn sm" data-v2-act="data-export-selection-md">导出 .md</button></div>
          <div class="settings-row"><div><div class="settings-row-title">持仓分析上下文</div><div class="settings-row-desc">政策、持仓快照、逻辑档案、提醒与待办（Markdown）。生成后自动下载。</div></div><button type="button" class="btn sm" data-v2-act="data-export-context-md">导出 .md</button></div>
          <div class="settings-row"><div><div class="settings-row-title">股票清单 / 批量报告 / 回测结果</div><div class="settings-row-desc">分别在「个股分析」与「复盘」页面内用「导出 CSV」导出。</div></div><button type="button" class="btn sm" data-v2-main="analysis">去个股分析</button></div>
        </div>
        <div class="settings-section"><div class="settings-section-label">本地数据与缓存</div>
          <div class="kv-path">
            <span class="k">生产数据库</span><span><code>data/app.db</code> — 持仓、提醒、提案、策略版本、股票清单（含系统预设清单）</span>
            <span class="k">分析报告</span><span><code>data/analysis/report_*.md</code> · <code>context_YYYY-MM-DD.md/.json</code></span>
            <span class="k">选股快照</span><span><code>data/watchlist/review_*.json</code> — 只读展示</span>
            <span class="k">分析任务</span><span><code>data/tasks/task_*.json</code> — 行业先判任务计划 / 锁定结果</span>
            <span class="k">预设清单</span><span><code>data/preset_lists/*.json</code> — 指数成分 / 基金重仓快照</span>
            <span class="k">标准与决策卡</span><span><code>standards/</code> — POLICY / METHOD / PROTOCOL / examples</span>
            <span class="k">行情缓存</span><span><code>data/cache/history/</code> — 跨上海自然日或 15:30 自动失效</span>
          </div>
        </div>
      </div>
    </section>`;
  }
  async function savePolicyV2() {
    const val = (id) => Number($('#' + id)?.value || '');
    const stock = val('v2-set-stock-target'), cap = val('v2-set-single-cap'), mult = val('v2-set-single-mult'), days = val('v2-set-exdays');
    if (!(stock > 0 && stock < 100)) { showToast('股票目标须在 1~99% 之间', 'error'); return; }
    if (!(cap > 0 && cap <= 100)) { showToast('单票上限须在 1~100% 之间', 'error'); return; }
    if (!(mult >= 1 && mult <= 10)) { showToast('单票上限倍数须在 1~10 之间', 'error'); return; }
    if (!(Number.isInteger(days) && days >= 1 && days <= 60)) { showToast('除权提醒提前天数须为 1~60 的整数', 'error'); return; }
    try {
      const p = await PATCH('/policy', { stock_target: stock / 100, single_stock_cap: cap / 100, single_stock_cap_multiple: mult, ex_dividend_lookahead_days: Math.round(days) });
      V.settings.policy = p;
      showToast('投资政策已保存');
      await reloadAlertsAndReview();
    } catch (e) { showToast('保存失败：' + e.message, 'error'); }
  }

  /* ══════════════════════════════════════════════════════════════════════════
     统一阅读器 + 个股抽屉 + 新建任务弹层
     ══════════════════════════════════════════════════════════════════════════ */
  function mdToHtml(md) {
    const inline = (s) => esc(s).replace(/`([^`]+)`/g, '<code>$1</code>').replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>');
    const lines = String(md || '').replace(/^\ufeff/, '').replace(/\r\n?/g, '\n').split('\n');
    const out = [];
    let inCode = false, codeBuf = [], tableBuf = [], listType = '', listBuf = [], quoteBuf = [];
    const flushList = () => { if (!listBuf.length) return; out.push(`<${listType}>` + listBuf.map(x => `<li>${inline(x)}</li>`).join('') + `</${listType}>`); listBuf = []; listType = ''; };
    const flushQuote = () => { if (!quoteBuf.length) return; out.push(`<blockquote>${quoteBuf.map(inline).join('<br>')}</blockquote>`); quoteBuf = []; };
    const flushTable = () => {
      if (!tableBuf.length) return;
      const isSep = (r) => /^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$/.test(r);
      const rows = tableBuf.filter(r => !isSep(r));
      const cells = (r) => r.trim().replace(/^\|/, '').replace(/\|$/, '').split('|').map(c => c.trim());
      if (rows.length) {
        const head = cells(rows[0]); const body = rows.slice(1).map(cells);
        out.push('<div class="md-table-wrap"><table><thead><tr>' + head.map(c => `<th>${inline(c)}</th>`).join('') + '</tr></thead><tbody>' + body.map(r => '<tr>' + r.map(c => `<td>${inline(c)}</td>`).join('') + '</tr>').join('') + '</tbody></table></div>');
      }
      tableBuf = [];
    };
    for (const raw of lines) {
      const line = raw.replace(/\s+$/, '');
      if (/^\s*```/.test(line)) { flushList(); flushTable(); flushQuote(); if (inCode) { out.push(`<pre><code>${esc(codeBuf.join('\n'))}</code></pre>`); codeBuf = []; inCode = false; } else inCode = true; continue; }
      if (inCode) { codeBuf.push(raw); continue; }
      if (/^\s*\|.*\|\s*$/.test(line)) { flushList(); flushQuote(); tableBuf.push(line); continue; }
      flushTable();
      if (/^\s*$/.test(line)) { flushList(); flushQuote(); continue; }
      if (/^\s*>\s?/.test(line)) { flushList(); quoteBuf.push(line.replace(/^\s*>\s?/, '')); continue; }
      flushQuote();
      if (/^\s*(-{3,}|\*{3,}|_{3,})\s*$/.test(line)) { flushList(); out.push('<hr>'); continue; }
      const h = line.match(/^(#{1,6})\s+(.*)$/);
      if (h) { flushList(); const lv = Math.min(h[1].length, 4); out.push(`<h${lv}>${inline(h[2].trim())}</h${lv}>`); continue; }
      const ul = line.match(/^\s*[-*+]\s+(.*)$/);
      if (ul) { if (listType && listType !== 'ul') flushList(); listType = 'ul'; listBuf.push(ul[1]); continue; }
      const ol = line.match(/^\s*\d+[.)]\s+(.*)$/);
      if (ol) { if (listType && listType !== 'ol') flushList(); listType = 'ol'; listBuf.push(ol[1]); continue; }
      flushList(); out.push(`<p>${inline(line.trim())}</p>`);
    }
    flushList(); flushTable(); flushQuote();
    if (inCode) out.push(`<pre><code>${esc(codeBuf.join('\n'))}</code></pre>`);
    return out.join('\n');
  }

  function openReaderDocs(docs, activeKey) {
    const list = (docs || []).filter(d => d && d.key && d.markdown != null);
    if (!list.length) { showToast('没有可阅读的正文', 'error'); return; }
    let key = activeKey && list.some(d => d.key === activeKey) ? activeKey : list[0].key;
    V.reader = { docs: list, activeKey: key };
    renderOverlays();
    const c = $('#reader-content'); if (c) c.scrollTop = 0;
  }
  function openStdReader(key) {
    let docs = stdDocsList();
    if (!docs.length) { showToast('标准文档尚未加载', 'error'); return; }
    openReaderDocs(docs, key && docs.some(d => d.key === key) ? key : docs[0].key);
  }
  function openSelectionReader(key) {
    const docs = selectionDocs();
    if (!docs.length) { showToast('暂无选股报告原文', 'error'); return; }
    let k = key;
    if (!k) k = selIsFull() ? (V.reports.version === 'strict' ? 'strict_report' : 'coarse_report') : 'self_report';
    if (!docs.some(d => d.key === k)) k = docs[0].key;
    openReaderDocs(docs, k);
  }
  function openRuleReader(ruleId) {
    const rules = ((V.settings.rules || V.stocks.rules || {}).rules) || [];
    const r = rules.find(x => String(x.id) === String(ruleId));
    if (!r) return;
    const md = r.template ? r.template : `# ${r.name}\n\n- 适用范围：${r.scope_label || r.scope}\n- 版本：v${r.version}\n- 类型：${r.kind === 'standard' ? '标准规则（锁定）' : (r.kind === 'preset' ? '预设规则' : '自建规则')}\n\n${r.summary || ''}`;
    openReaderDocs([{ key: 'rule_' + r.id, title: `${r.name} · v${r.version}`, meta: `${r.scope_label || r.scope} · ${r.kind === 'standard' ? '标准 · 锁定' : r.kind}`, markdown: md, group: 'rules' }], 'rule_' + r.id);
  }
  async function openHoldingsReader(name) {
    let rep = V.hold.reviewReport;
    if (name && (!rep || rep.name !== name)) {
      try { rep = await GET('/analysis/reports/' + encodeURIComponent(name)); V.hold.pendingReportName = name; } catch (e) { showToast('读取报告失败：' + e.message, 'error'); return; }
    }
    if (!rep) { showToast('暂无持仓分析报告', 'error'); return; }
    openReaderDocs([{ key: 'holdings_report', title: rep.title || ('持仓分析报告 · ' + (rep.date || '')), meta: `${rep.date || ''} · ${(rep.meta || {}).model || 'agent'} · ${rep.size_kb || ''} KB`, markdown: rep.body || rep.markdown || '', group: 'holdings' }], 'holdings_report');
  }
  async function openAnalysisReport(id) {
    try {
      const rep = await GET('/reports/' + id);
      let pool = V.stocks.reports || [];
      if (!pool.length) { try { pool = await GET('/reports?limit=200'); } catch (e) { pool = []; } }
      const peers = reportPeers(rep, pool);
      const doc = {
        key: 'analysis_' + rep.id, title: `${rep.stock_code} ${rep.stock_name || ''} · ${rep.signal || ''}`,
        meta: `${String(rep.generated_at || '').slice(0, 16)} · ${rep.prompt_version || ''} · 评分 ${rep.composite_score ?? '—'} · 置信 ${rep.confidence != null ? Math.round(Number(rep.confidence) * 100) + '%' : '—'}`,
        markdown: rep.raw_report || '_暂无报告正文_', group: 'analysis', kind: 'analysis_report', report: rep, peers,
      };
      openReaderDocs([doc], doc.key);
    } catch (e) { showToast('读取报告失败：' + e.message, 'error'); }
  }
  function openTaskDialog(dialogId) {
    const t = V.reports.taskDetail; if (!t) return;
    const d = (t.dialogs || []).find(x => x.dialog_id === dialogId); if (!d) return;
    openReaderDocs([{ key: 'task_dialog_' + d.dialog_id, title: d.title || d.dialog_id, meta: `${(t.title || t.task_id)} · ${d.kind === 'industry' ? '行业选优' : '个股判定'} · ${(d.codes || []).join('、') || d.industry || ''}${d.rule_version ? ' · 规则 ' + d.rule_version : ''}`, markdown: d.report_markdown || '_该对话未提交原文（仅结构化结果）。_', group: 'task' }], 'task_dialog_' + d.dialog_id);
  }
  async function openContextView(date) {
    try {
      const ctx = await GET('/contexts/' + encodeURIComponent(date));
      const md = ctx.markdown || ('```json\n' + JSON.stringify(ctx.json || {}, null, 2) + '\n```');
      openReaderDocs([{ key: 'context_' + date, title: `持仓上下文 · ${date}`, meta: `context_${date}.md / .json · 只读事实快照`, markdown: md, group: 'context' }], 'context_' + date);
    } catch (e) { showToast('读取上下文失败：' + e.message, 'error'); }
  }

  async function openPromptManagerV2() {
    try {
      if (typeof window.openPromptManager === 'function') { window.openPromptManager(); return; }
    } catch (e) { /* fallthrough */ }
    showToast('规则编辑器暂不可用', 'error');
  }

  function renderTaskFormHtml() {
    const lists = (V.stocks.lists || []).filter(l => (l.stocks || []).length > 0);
    const rs = stockRules(true);
    const flows = ((V.settings.rules || V.stocks.rules || {}).flow_presets) || [];
    const activeRuleId = (activeRule() || {}).prompt_id;
    const defList = lists.find(l => String(l.id) === String(V.stocks.activeListId)) || lists.find(l => l.source === 'preset' && l.name === '沪深300') || lists.find(l => l.source === 'preset') || lists[0];
    const today = (() => { const d = new Date(); const p = (n) => String(n).padStart(2, '0'); return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}`; })();
    return `<div class="overlay" data-v2-overlay="taskForm">
      <div class="overlay-backdrop" data-v2-overlay-close="taskForm"></div>
      <section class="reader-panel" style="height:auto;max-height:90vh;width:min(760px,94vw)" role="dialog" aria-label="新建分析任务">
        <div class="reader-head"><div><h2>新建分析任务</h2><div class="reader-head-meta">按清单 + 申万行业分组；默认 2 只/对话、上限 3 只；先行业选优，差的行业跳过，其余 2–3 只/对话一次判定。</div></div><button type="button" class="icon-btn" data-v2-overlay-close="taskForm" title="关闭">${ICON.close}</button></div>
        <div class="reader-content" style="padding:16px 20px 20px">
          <div class="task-form-grid">
            <div class="form-field"><label for="v2-tf-list">清单</label><select id="v2-tf-list">${lists.map(l => `<option value="${esc(l.id)}"${defList && String(defList.id) === String(l.id) ? ' selected' : ''}>${esc(l.name)}（${(l.stocks || []).length} 只${l.source === 'preset' ? ' · 系统预设' : ''}）</option>`).join('') || '<option value="">暂无可用清单</option>'}</select></div>
            <div class="form-field"><label for="v2-tf-rule">规则</label><select id="v2-tf-rule">${rs.map(r => `<option value="${esc(r.prompt_id)}"${String(r.prompt_id) === String(activeRuleId) ? ' selected' : ''}>${esc(r.version)} · ${esc(r.name)}${r.is_standard ? '（标准）' : ''}</option>`).join('')}</select></div>
            <div class="form-field full"><label for="v2-tf-title">任务名称</label><input id="v2-tf-title" type="text" value="${esc(today)} ${esc(defList ? defList.name : '清单')} · 行业先判"></div>
            <div class="form-field"><label for="v2-tf-asof">数据日</label><input id="v2-tf-asof" type="date" value="${today}"></div>
            <div class="form-field"><label for="v2-tf-flow">流程</label><select id="v2-tf-flow">${(flows.length ? flows : [{ id: 'industry_first', name: '行业选优 → 个股判定' }]).map(f => `<option value="${esc(f.id)}">${esc(f.name)}</option>`).join('')}</select></div>
          </div>
          <div class="task-flow-grid">
            <div class="form-field"><label for="v2-tf-permax">单对话股票上限</label><input id="v2-tf-permax" type="number" min="1" max="3" step="1" value="3"><div class="hint">硬上限 3；成组默认每对话 2 只</div></div>
            <div class="form-field"><label for="v2-tf-maxind">单行业判定对话上限</label><input id="v2-tf-maxind" type="number" min="1" max="6" step="1" value="2"></div>
            <div class="form-field"><label for="v2-tf-maxinds">行业预算（个）</label><input id="v2-tf-maxinds" type="number" min="1" max="99" step="1" value="8"></div>
            <div class="form-field"><label for="v2-tf-maxdlg">判定对话总预算</label><input id="v2-tf-maxdlg" type="number" min="1" max="99" step="1" value="12"></div>
          </div>
          <div class="helper-text">名额（规则机械执行）：<b>看好</b> → 2 个判定对话（≤6 只）· <b>中性</b> → 1 个对话（≤3 只）· <b>回避</b> → 跳过，保留行业结论和理由。工具只生成「分组计划」与校验门，不调用模型；结果由执行分析的其他 AI 用 <code>python -m app.cli task submit</code> 提交，校验通过后锁定、可对比。</div>
          <div class="form-actions"><button type="button" class="btn primary" data-v2-act="task-create">生成分组计划</button><button type="button" class="btn" data-v2-overlay-close="taskForm">取消</button></div>
        </div>
      </section>
    </div>`;
  }
  async function createTaskFromForm() {
    const listId = $('#v2-tf-list')?.value;
    if (!listId) { showToast('请选择有股票的清单', 'error'); return; }
    const lst = listById(listId);
    const rs = stockRules();
    const rule = rs.find(r => String(r.prompt_id) === String($('#v2-tf-rule')?.value)) || activeRule();
    const flowId = $('#v2-tf-flow')?.value || 'industry_first';
    const int = (id, d) => { const v = parseInt($('#' + id)?.value, 10); return Number.isFinite(v) ? v : d; };
    const params = { per_dialog_max: int('v2-tf-permax', 3), max_dialogs_per_industry: int('v2-tf-maxind', 2), max_industries: int('v2-tf-maxinds', 8), max_dialogs: int('v2-tf-maxdlg', 12) };
    const body = {
      title: ($('#v2-tf-title')?.value || '').trim(), scope: 'stock', list_id: Number(listId), as_of: $('#v2-tf-asof')?.value || null,
      rule: rule ? { id: rule.prompt_id, name: rule.name, version: rule.version } : null,
      flow: { id: flowId, params },
    };
    try {
      const task = await POST('/tasks', body);
      V.taskForm = false; V.reader = null; renderOverlays();
      V.reports.mode = 'tasks'; V.reports.taskDetail = null; V.reports.taskCompare = null;
      if (V.atab !== 'report') setAnalysisTab('report');
      V.reports.tasksLoaded = false;
      await loadTasks();
      await openTaskDetail(task.task_id);
      showToast(`已生成分组计划：${task.task_id}（${task.plan.industries.length} 个行业）`);
    } catch (e) { showToast('创建失败：' + e.message, 'error'); }
  }

  function renderOverlays() {
    const root = $('#overlay-root');
    if (!root) return;
    let html = '';
    if (V.taskForm) html += renderTaskFormHtml();
    if (V.drawerCode) html += renderDrawerHtml();
    if (V.reader) html += renderReaderHtml();
    root.innerHTML = html;
  }
  function renderReaderHtml() {
    const r = V.reader;
    if (!r) return '';
    const doc = r.docs.find(d => d.key === r.activeKey) || r.docs[0];
    if (!doc) return '';
    const multi = r.docs.length > 1;
    const groups = new Set(r.docs.map(d => d.group));
    const navLabel = groups.size === 1 ? ({ selection: '选股报告原文', standards: '研究标准', analysis: '个股分析报告', holdings: '持仓分析报告', task: '任务对话', context: '上下文' }[doc.group] || '文档列表') : '相关文档';
    const nav = multi ? `<nav class="reader-nav" aria-label="文档列表"><div class="reader-nav-label">${navLabel}</div>${r.docs.map(d => `<button type="button" class="reader-nav-item${d.key === doc.key ? ' active' : ''}" data-v2-reader-doc="${esc(d.key)}"><div class="rni-title">${esc(d.title)}</div><div class="rni-meta">${esc(d.meta || '')}</div></button>`).join('')}</nav>` : '';
    let tools = '';
    if (doc.kind === 'analysis_report' && doc.report) {
      const rep = doc.report;
      const peers = doc.peers || [];
      const cmp = peers.length ? `<div class="reader-compare"><span class="muted small">同日其他规则得分（对照）</span>${peers.map(p => `<span class="reader-compare-item">${esc(p.prompt_version || '')} <b>${fmtNum(p.composite_score, 1)}</b> ${signalPill(p.signal)}</span>`).join('')}</div>` : '';
      tools = `${cmp}<div class="reader-tools">
        <span class="muted small">备注</span><input type="text" id="v2-reader-note" placeholder="记录分析笔记…" value="${esc(rep.user_note || '')}">
        <button type="button" class="btn sm primary" data-v2-reader-note-save="${rep.id}">保存备注</button>
        <button type="button" class="btn sm" data-v2-reader-bt="${rep.id}">手动回测 30 日</button>
        <button type="button" class="btn sm danger" data-v2-reader-delete="${rep.id}">删除报告</button>
      </div>`;
    }
    return `<div class="overlay" data-v2-overlay="reader"><div class="overlay-backdrop" data-v2-overlay-close="reader"></div>
      <section class="reader-panel" role="dialog" aria-label="报告阅读器">
        <div class="reader-head"><div><h2>${esc(doc.title)}</h2><div class="reader-head-meta">${esc(doc.meta || '')}</div></div><button type="button" class="icon-btn" data-v2-overlay-close="reader" title="关闭">${ICON.close}</button></div>
        <div class="reader-main">${nav}<div class="reader-content" id="reader-content"><article class="reader-doc">${mdToHtml(doc.markdown)}</article>${tools}</div></div>
      </section>
    </div>`;
  }

  function drawerVersionsSection(maps, key) {
    const w = maps.watch.get(key), c = maps.coarse.get(key), s = maps.strict.get(key), a = maps.audit.get(key);
    const items = [];
    if (w) items.push({ label: '自选评分 · 2026-12-30', score: w.total, verdict: w.verdict, rank: w.rank, sub: `质量 ${fmtNum(w.quality, 0)} · 价值 ${fmtNum(w.value, 0)} · 置信 ${Math.round(Number(w.confidence || 0) * 100)}%`, current: false });
    if (c) items.push({ label: '第 1 轮 · 初筛', score: c.final_score, verdict: c.verdict, rank: c.rank, sub: `质量 ${fmtNum(c.quality, 0)} · 价值 ${fmtNum(c.value, 0)} · 量化 ${fmtNum(c.quant_total, 1)} · ${c.score_source || '—'}`, current: !s });
    if (s) {
      const delta = c ? Number(s.strict_final) - Number(c.final_score) : null;
      items.push({ label: '第 1 轮 · 严格版', score: s.strict_final, verdict: s.verdict, rank: s.strict_rank, sub: `证据 ${s.evidence_grade} · 质量 ${fmtNum(s.quality, 0)} / 价值 ${fmtNum(s.value, 0)}${delta != null ? ` · 较初筛 ${delta > 0 ? '+' : ''}${delta.toFixed(1)}` : ''}${a ? ' · ' + esc(a.audit_status) : ''}`, current: true });
    }
    if (!items.length) return `<section class="drawer-section"><div class="drawer-section-title">评分与版本</div><div class="empty-inline">暂无评分或版本记录。</div></section>`;
    return `<section class="drawer-section"><div class="drawer-section-title">评分与版本</div>${items.map(it => `<div class="tl-item${it.current ? ' current' : ''}"><span class="tl-dot"></span><div><div class="tl-label">${esc(it.label)}</div><div class="tl-sub">${it.sub}</div></div><div class="tl-right"><span class="tl-score">${fmtScore(it.score)}</span>${verdictBadge(it.verdict)}<div class="tl-rank">排名 #${esc(it.rank)}</div></div></div>`).join('')}</section>`;
  }
  function drawerDecisionSection(key, maps) {
    const s = maps.strict.get(key), c = maps.coarse.get(key);
    const card = V.cards ? V.cards[key] : null;
    let inner = '';
    if (card) {
      const actMap = { HOLD: ['持有 HOLD', 'hold'], WAIT: ['等待 WAIT', 'wait'], BUY: ['买入 BUY', 'buy'] };
      const [al, ac] = actMap[card.action] || [String(card.action || '—'), 'neutral'];
      const badges = [`<span class="action-badge ${ac}">${esc(al)}</span>`];
      if (card.new_money_action) badges.push(`<span class="action-badge ${card.new_money_action === 'BUY' ? 'buy' : 'wait'}">${card.new_money_action === 'WAIT' ? '新资金等待 WAIT' : card.new_money_action === 'BUY' ? '新资金买入 BUY' : esc('新资金 ' + card.new_money_action)}</span>`);
      if (card.portfolio_action) badges.push(`<span class="action-badge reduce">${card.portfolio_action === 'REDUCE_IF_OVER_POLICY_CAP' ? '超限时减仓' : esc(card.portfolio_action)}</span>`);
      const metrics = [['现价', fmtNum(card.price, 2)], ['买入价', card.buy_price == null ? '—' : fmtNum(card.buy_price, 2)], ['概率加权年化', card.weighted_annualized_pct == null ? '—' : fmtNum(card.weighted_annualized_pct, 1, true) + '%'], ['期限', card.horizon_years ? card.horizon_years + ' 年' : '—']];
      const block = (title, text) => text ? `<div class="drawer-block"><div class="drawer-block-title">${title}</div><div class="drawer-text">${esc(text)}</div></div>` : '';
      const listBlock = (title, arr) => (Array.isArray(arr) && arr.length) ? `<div class="drawer-block"><div class="drawer-block-title">${title}</div><ul class="drawer-list">${arr.map(x => `<li>${esc(x)}</li>`).join('')}</ul></div>` : '';
      inner = `<div class="action-row">${badges.join('')}</div><div class="metric-grid">${metrics.map(([k, v]) => `<div><span class="k">${k}</span><span class="v">${esc(v)}</span></div>`).join('')}</div>${block('核心逻辑', card.thesis)}${block('最大风险', card.max_risk)}${listBlock('一票否决', card.vetoes)}${listBlock('证伪 / 降级线', card.kill_switch)}${listBlock('数据缺口', card.data_gaps)}${block('备注', card.notes)}`;
    } else if (s) {
      const block = (title, text, cls = 'drawer-text') => `<div class="drawer-block"><div class="drawer-block-title">${title}</div><div class="${cls}">${esc(text || '—')}</div></div>`;
      inner = `${block('一句话结论', s.one_line)}${block('逆向思考', s.reverse_view)}<div class="drawer-block"><div class="drawer-block-title">证伪信号</div>${bulletList(s.invalidation_signals, 'drawer-list')}</div>${block('关键假设', s.key_assumption)}<div class="drawer-hint">尚无完整决策卡；以上为第 1 轮严格版字段。</div>`;
    } else if (c) {
      const block = (title, text) => `<div class="drawer-block"><div class="drawer-block-title">${title}</div><div class="drawer-text">${esc(text || '—')}</div></div>`;
      inner = `${block('一句话结论', c.one_line)}${block('多头逻辑', c.bull)}${block('空头逻辑', c.bear)}<div class="drawer-hint">尚无完整决策卡；以上为第 1 轮初筛字段。</div>`;
    } else inner = '<div class="empty-inline">暂无决策卡。</div>';
    return `<section class="drawer-section"><div class="drawer-section-title">决策卡</div>${inner}</section>`;
  }
  function drawerAuditSection(a) {
    const kind = a.annual_doc_kind === 'full' ? '全文' : '摘要';
    const kv = [['年报', `${kind} ${fmtNum(a.annual_pages_read, 0)}/${fmtNum(a.annual_pages_total, 0)} 页`], ['审计意见', a.annual_audit_standard ? '标准无保留' : '未抽取'], ['证据覆盖', `${fmtNum(a.dims_hit, 0)}/${fmtNum(a.dims_total, 0)} 维${a.dims_missing ? ' · 缺 ' + a.dims_missing : ''}`], ['审计状态', a.audit_status || '—'], ['OCF / 归母 (2025)', a.ocf_to_np_2025 == null ? '—' : fmtNum(a.ocf_to_np_2025, 2)], ['前五客户 / 供应商', `${a.top5_customers_pct == null ? '—' : fmtNum(a.top5_customers_pct, 1) + '%'} / ${a.top5_suppliers_pct == null ? '—' : fmtNum(a.top5_suppliers_pct, 1) + '%'}`], ['研发占比', a.rd_ratio_pct == null ? '—' : fmtNum(a.rd_ratio_pct, 1) + '%'], ['财务提示', a.audit_flags || '无']];
    const block = (title, text) => text ? `<div class="drawer-block"><div class="drawer-block-title">${title}</div><div class="drawer-text">${esc(String(text).slice(0, 500))}</div></div>` : '';
    return `<section class="drawer-section"><details class="drawer-details"><summary>完备性审计 <span class="muted">· 年报${kind} ${fmtNum(a.annual_pages_read, 0)}/${fmtNum(a.annual_pages_total, 0)} 页 · 证据 ${fmtNum(a.dims_hit, 0)}/${fmtNum(a.dims_total, 0)} 维${a.audit_status ? ' · ' + esc(a.audit_status) : ''}</span></summary><div class="drawer-details-body"><div class="drawer-kv">${kv.map(([k, v]) => `<div class="kv-item"><span class="k">${k}</span><span class="v">${esc(v)}</span></div>`).join('')}</div>${block('审计意见摘录', a.annual_audit_snippet)}${block('风险原文摘录', a.risk_snippet)}${a.annual_fallback_reason ? `<div class="drawer-hint">摘要替代原因：${esc(a.annual_fallback_reason)}</div>` : ''}<div class="drawer-hint">审计为 round_01 锁盘后补读，不修改评分；完整内容见「完备性审计报告」。</div></div></details></section>`;
  }
  function renderDrawerHtml() {
    const code = V.drawerCode;
    if (!code) return '';
    const key = normCode(code), maps = selMaps();
    const h = ((V.hold.holdings || {}).items || []).find(it => normCode(it.code) === key);
    const w = maps.watch.get(key), c = maps.coarse.get(key), s = maps.strict.get(key), a = maps.audit.get(key);
    const card = V.cards ? V.cards[key] : null;
    const stockMeta = (V.stocks.stocks || []).find(x => normCode(x.code) === key);
    const name = (h && h.name) || (s && s.name) || (c && c.name) || (w && w.name) || (card && card.name) || (stockMeta && stockMeta.name) || code;
    const verdict = (s && s.verdict) || (c && c.verdict) || (w && w.verdict);
    const grade = (s && s.evidence_grade) || (w && w.evidence_grade) || (card && card.evidence_grade) || (a && a.evidence_grade);
    const industry = (s && s.industry) || (c && c.industry) || (w && w.group) || (stockMeta && stockMeta.industry) || '';
    const price = h ? h.price : ((s && s.price) || (c && c.price) || (w && w.price) || (card && card.price));
    const ccy = h ? (h.currency || 'CNY') : ((w && (w.ccy || (w.market === 'H' ? 'HKD' : 'CNY'))) || (card && card.currency) || 'CNY');
    const subBits = [];
    if (industry) subBits.push(`<span>${esc(industry)}</span>`);
    if (price != null) subBits.push(`<span>现价 <b style="color:var(--text);font-weight:600">${fmtNum(price, 2)} ${esc(ccy)}</b>${h && h.change_pct != null ? ` <span class="${clsSigned(h.change_pct)}">${fmtPct(h.change_pct)}</span>` : ''}</span>`);
    // docs links
    const links = [];
    const full = selFull(), self = selSelf();
    if (full) {
      if (s) links.push({ doc: 'strict_report', title: '严格版 Top100 分析报告', meta: `第 1 轮 · ${full.as_of || ''}` });
      if (c) links.push({ doc: 'coarse_report', title: '全市场价值筛选刷新报告', meta: `第 1 轮 · 初筛 · ${full.as_of || ''}` });
      if (a) links.push({ doc: 'audit_report', title: '完备性审计报告', meta: '锁盘后补读 · 不改分' });
    }
    if (w && self) links.push({ doc: 'self_report', title: '自选股评分 + 旧榜复核报告', meta: `自选 26 · ${self.as_of || ''}` });
    if (h) links.push({ doc: 'holdings_report', title: (V.hold.reviewReport || {}).title || '持仓分析报告', meta: `${(V.hold.reviewReport || {}).date || ''} · 当前持仓分析` });
    (V.drawerReports || []).forEach(r => links.push({ doc: 'analysis:' + r.id, title: `${r.stock_code} ${r.stock_name} · ${r.signal || ''}`, meta: `${String(r.generated_at || '').slice(0, 16)} · 规则 ${r.prompt_version || '—'} · 评分 ${r.composite_score ?? '—'}` }));
    const docsHtml = links.length ? links.map(d => `<div class="doc-link-row"><div><div class="doc-link-title">${esc(d.title)}</div><div class="doc-link-meta">${esc(d.meta)}</div></div><button type="button" class="btn sm" data-v2-stock-doc="${esc(d.doc)}" data-v2-stock-code="${esc(code)}">阅读</button></div>`).join('') : '<div class="empty-inline">暂无相关报告。</div>';
    let holdingHtml = '';
    if (h) {
      const limit = alertLimitFor(h.code), over = limit != null && h.weight_pct != null && Number(h.weight_pct) > limit;
      const rv = (V.hold.reportStatuses || {})[h.code];
      holdingHtml = `<section class="drawer-section"><div class="drawer-section-title">持仓</div><div class="drawer-kv">
        <div class="kv-item"><span class="k">持仓市值</span><span class="v">${fmtMoney(h.market_value_cny)}</span></div>
        <div class="kv-item"><span class="k">占比</span><span class="v">${fmtNum(h.weight_pct, 2)}% ${over ? '<span class="pill reject">超限</span>' : ''}</span></div>
        <div class="kv-item"><span class="k">今日盈亏</span><span class="v ${clsSigned(h.today_pnl_cny)}">${fmtMoney(h.today_pnl_cny, 2, true)}</span></div>
        <div class="kv-item"><span class="k">持仓股数</span><span class="v">${fmtInt(h.shares)} 股</span></div>
        <div class="kv-item"><span class="k">成本价 / 盈亏</span><span class="v">${h.cost_price == null ? '— <span class="muted small">未填</span>' : `${fmtNum(h.cost_price, 3)} / <span class="${clsSigned(h.pnl_pct)}">${fmtPct(h.pnl_pct)}</span>`}</span></div>
        <div class="kv-item"><span class="k">持有期最高</span><span class="v">${h.peak_price == null ? '—' : fmtNum(h.peak_price, 2)}</span></div>
        <div class="kv-item"><span class="k">自高点回撤</span><span class="v ${clsSigned(h.drawdown_pct)}">${h.drawdown_pct == null ? '—' : fmtPct(h.drawdown_pct, 1, false)}</span></div>
        <div class="kv-item"><span class="k">最近复核</span><span class="v">${rv ? `<span class="pill neutral">${esc(rv.label || rv.status)}</span> <span class="muted small">${esc(rv.date || '')}</span>` : '—'}</span></div>
        <div class="kv-item"><span class="k">逻辑档案</span><span class="v">可用「逻辑」查看/编辑</span></div></div>
        <div class="drawer-actions"><button type="button" class="btn sm" data-v2-drawer-act="kline" data-v2-hold-id="${h.id}">K线</button><button type="button" class="btn sm" data-v2-drawer-act="edit" data-v2-hold-id="${h.id}">编辑持仓</button><button type="button" class="btn sm" data-v2-drawer-act="thesis" data-v2-hold-id="${h.id}">逻辑档案</button></div></section>`;
    } else if (stockMeta) {
      holdingHtml = `<section class="drawer-section"><div class="drawer-section-title">持仓</div><div class="empty-inline">当前未持有 ${esc(name)}（${esc(stockMeta.industry || '行业未分类')}）。</div></section>`;
    }
    return `<div class="overlay" data-v2-overlay="drawer"><div class="overlay-backdrop" data-v2-overlay-close="drawer"></div>
      <aside class="drawer-panel" role="dialog" aria-label="${esc(name)} 个股档案">
        <div class="drawer-head"><div class="drawer-title-row"><h2>${esc(name)}</h2><span class="drawer-code">${esc(code)}</span>${h ? '<span class="pill accent">持仓</span>' : ''}${verdict ? verdictBadge(verdict) : ''}${grade ? gradeBadge(grade) : ''}</div>
          <div class="drawer-sub">${subBits.join('<span style="color:var(--border-strong)">·</span>')}</div>
          <button type="button" class="icon-btn drawer-close" data-v2-overlay-close="drawer" title="关闭">${ICON.close}</button></div>
        <div class="drawer-body" id="drawer-body">${holdingHtml}${drawerVersionsSection(maps, key)}${drawerDecisionSection(key, maps)}${a ? drawerAuditSection(a) : ''}
          <section class="drawer-section"><div class="drawer-section-title">相关报告 <span class="muted" style="font-weight:400;letter-spacing:0">${links.length} 篇</span></div>${docsHtml}</section>
        </div>
      </aside>
    </div>`;
  }
  async function ensureSelectionData() {
    if (V.reports.loaded) return;
    try {
      const res = await GET('/watchlist/reviews');
      const list = (res && res.reviews) || [];
      V.reports.wlList = list;
      if (!list.length) { V.reports.wlDocs = { full: null, self: null }; return; }
      const fullMeta = list.find(r => r.kind === 'full_refresh') || list[0];
      const selfMeta = list.find(r => r.id !== fullMeta.id) || null;
      const [full, self] = await Promise.all([GET('/watchlist/reviews/' + encodeURIComponent(fullMeta.id)), selfMeta ? GET('/watchlist/reviews/' + encodeURIComponent(selfMeta.id)).catch(() => null) : Promise.resolve(null)]);
      V.reports.wlDocs = { full, self };
      V.reports.wlId = full ? full.id : (self ? self.id : null);
      V.reports.loaded = true;
    } catch (e) { /* ignore */ }
  }
  async function openStockDrawer(code) {
    if (!code) return;
    V.drawerCode = code;
    V.drawerReports = [];
    renderOverlays();
    try {
      const need = [];
      if (!V.cards) need.push(GET('/decision-cards').then(r => { V.cards = {}; ((r && r.cards) || []).forEach(c => { V.cards[String(c.code || c._code || '').toUpperCase()] = c; }); }).catch(() => { V.cards = {}; }));
      if (!V.hold.holdings) need.push(GET('/holdings').then(r => { V.hold.holdings = r; if (typeof S !== 'undefined') S.holdings = r; }).catch(() => {}));
      if (!V.hold.alerts) need.push(GET('/alerts').then(r => { V.hold.alerts = r; if (typeof S !== 'undefined') S.alerts = r; updateBell(); }).catch(() => {}));
      if (!V.hold.reportList.length) need.push(GET('/analysis/reports').then(async r => { V.hold.reportList = (r && r.reports) || []; V.hold.reportStatuses = (r && r.latest_statuses) || {}; if (V.hold.reportList[0] && !V.hold.reviewReport) { try { V.hold.reviewReport = await GET('/analysis/reports/' + encodeURIComponent(V.hold.reportList[0].name)); } catch (e) {} } }).catch(() => {}));
      need.push(ensureSelectionData());
      need.push(GET('/reports?limit=50&stock_search=' + encodeURIComponent(String(code).replace(/\.HK$/i, ''))).then(r => {
        const key = normCode(code);
        V.drawerReports = (Array.isArray(r) ? r : []).filter(x => normCode(x.stock_code) === key).slice(0, 8);
      }).catch(() => {}));
      await Promise.all(need);
    } catch (e) { /* best effort */ }
    if (V.drawerCode === code) { renderOverlays(); const b = $('#drawer-body'); if (b) b.scrollTop = 0; }
  }
  async function openStockDoc(code, docKey) {
    if (docKey === 'holdings_report') { await openHoldingsReader((V.hold.reportList[0] || {}).name); return; }
    if (docKey.startsWith('analysis:')) { await openAnalysisReport(Number(docKey.split(':', 2)[1])); return; }
    await ensureSelectionData();
    const docs = selectionDocs();
    if (docs.some(d => d.key === docKey)) openReaderDocs(docs, docKey);
    else showToast('该报告原文不可用', 'error');
  }

  /* ── overlay helpers ─────────────────────────────────────────────────────── */
  function closeOverlay(which) {
    if (which === 'reader') V.reader = null;
    else if (which === 'drawer') V.drawerCode = null;
    else if (which === 'taskForm') V.taskForm = false;
    renderOverlays();
  }
  async function handleAct(act, el, e) {
    const st = V.stocks, h = V.hold, r = V.reports;
    switch (act) {
      case 'reload-stocks': await loadStocksData(); break;
      case 'new-list': await doCreateListModalLike(); break;
      case 'rename-list': await renameActiveList(); break;
      case 'delete-list': await deleteActiveList(); break;
      case 'copy-preset': await copyPresetList(); break;
      case 'open-import': try { if (typeof window.openImportModal === 'function') window.openImportModal(); } catch (err) { showToast('导入弹窗不可用', 'error'); } break;
      case 'export-list': { const lst = listById(st.activeListId); if (lst) window.open('/api/stock-lists/' + lst.id + '/export', '_blank'); break; }
      case 'add-to-list': await addSelectedToList(); break;
      case 'remove-selected-stocks': await removeSelectedFromList(); break;
      case 'clear-stocks-selection': st.selected.clear(); renderStocksView(); break;
      case 'run-batch': await runBatch(false); break;
      case 'run-compare': await runBatch(true); break;
      case 'view-batch': st.tab = 'batch'; renderStocksView(); break;
      case 'reload-batches': await refreshBatchesAndReports(); showToast('批次已刷新'); break;
      case 'toggle-report-filter': st.reportFilterOpen = !st.reportFilterOpen; renderStocksView(); break;
      case 'export-reports-csv': await exportReportsCsv(); break;
      case 'delete-selected-reports': {
        const ids = [...st.selectedReports];
        if (!ids.length) break;
        if (!confirm(`删除选中的 ${ids.length} 份报告？（连带其回测）`)) break;
        try { await POST('/reports/bulk-delete', { report_ids: ids }); st.selectedReports.clear(); showToast('已删除选中报告'); await refreshBatchesAndReports(); }
        catch (err) { showToast('删除失败：' + err.message, 'error'); }
        break;
      }
      case 'save-reports-list': {
        const codes = [...new Set(visibleReportObjects().map(x => x.stock_code).filter(Boolean))];
        if (!codes.length) { showToast('当前筛选结果为空', 'error'); break; }
        const name = (prompt('保存为清单 — 名称', '报告筛选 ' + new Date().toISOString().slice(0, 10)) || '').trim();
        if (!name) break;
        const ids = st.stocks.filter(s => codes.includes(s.code)).map(s => s.id).filter(Boolean);
        try { await POST('/stock-lists', { name, description: '来自报告筛选', stock_ids: ids }); await loadStocksData(); showToast(`已保存为清单「${name}」（${ids.length} 只）`); }
        catch (err) { showToast('保存失败：' + err.message, 'error'); }
        break;
      }
      case 'reload-reports': V.reports.loaded = false; loadWatchlistAll(); break;
      case 'reload-tasks': await loadTasks(); break;
      case 'new-task': await openTaskFormV2(); break;
      case 'task-back': r.taskDetail = null; r.taskCompare = null; renderReportsPane(); break;
      case 'compare-back': r.taskCompare = null; renderReportsPane(); break;
      case 'compare-picked-tasks': await comparePickedTasks(); break;
      case 'task-create': await createTaskFromForm(); break;
      case 'task-copy-summary': {
        const t = r.taskDetail; if (!t) break;
        const lines = [`${t.title || t.task_id}（${t.status}）`, `清单：${(t.list || {}).name} · 规则：${(t.rule || {}).name} ${(t.rule || {}).version} · 数据日：${t.as_of}`, `上下文 hash：${(t.context || {}).hash}`];
        ((t.industry_results || [])).forEach(x => lines.push(`- ${x.industry}：${x.verdict} ${x.score != null ? x.score : ''} · 名额 ${x.slots} · 入选 ${(x.selected_codes || []).join(',') || '—'}${x.skip_reason ? ' · ' + x.skip_reason : ''}`));
        try { await navigator.clipboard.writeText(lines.join('\n')); showToast('任务摘要已复制'); } catch (err) { showToast('剪贴板不可用', 'error'); }
        break;
      }
      case 'hold-add': try { window.openHoldingModal(null); } catch (err) { showToast('弹窗不可用', 'error'); } break;
      case 'hold-buy': try { window.openTradeModal('buy', null); } catch (err) { showToast('弹窗不可用', 'error'); } break;
      case 'hold-sell': try { window.openTradeModal('sell', null); } catch (err) { showToast('弹窗不可用', 'error'); } break;
      case 'hold-cash': try { window.openCashModal(); } catch (err) { showToast('弹窗不可用', 'error'); } break;
      case 'reload-holdings': await loadHoldingsViewData(); break;
      case 'alerts-evaluate': {
        try { const res = await POST('/alerts/evaluate', {}); const parts = []; if (res.created) parts.push(`新增 ${res.created} 条`); if (res.updated) parts.push(`更新 ${res.updated} 条`); if (res.resolved) parts.push(`自动解除 ${res.resolved} 条`); showToast(parts.length ? parts.join('，') : '没有新的提醒'); await reloadAlertsAndReview(); }
        catch (err) { showToast('评估失败：' + err.message, 'error'); }
        break;
      }
      case 'review-export': {
        try { const res = await POST('/analysis/context', {}); h.contextPrompt = res.prompt || ''; h.reviewContextMd = res.markdown || ''; h.contextExportedAt = new Date().toISOString(); if (h.reviewPanel === null) h.reviewPanel = 'context'; showToast(`上下文已导出：${res.context_rel}`); renderHoldingsView(); const c = GET('/contexts').then(x => { V.settings.contexts = (x && x.contexts) || []; }).catch(() => {}); }
        catch (err) { showToast('导出失败：' + err.message, 'error'); }
        break;
      }
      case 'review-copy-prompt': {
        const text = h.contextPrompt || await ensureReviewPrompt();
        if (!text) { showToast('尚未能生成提示词，请先点导出上下文', 'error'); break; }
        try { await navigator.clipboard.writeText(text); showToast('已复制给 Agent 的提示词'); } catch (err) { showToast('浏览器不支持剪贴板', 'error'); }
        break;
      }
      case 'review-read-full': await openHoldingsReader((h.reportList[0] || {}).name); break;
      case 'save-policy': await savePolicyV2(); break;
      case 'open-prompt-manager': await openPromptManagerV2(); break;
      case 'reload-settings': await loadSettingsData(true); break;
      case 'context-export': {
        try { const res = await POST('/analysis/context', {}); h.contextPrompt = res.prompt || ''; h.reviewContextMd = res.markdown || ''; showToast(`已生成上下文：${res.context_rel}`); const x = await GET('/contexts'); V.settings.contexts = x.contexts || []; renderSettings(); }
        catch (err) { showToast('生成失败：' + err.message, 'error'); }
        break;
      }
      case 'reload-contexts': { const x = await GET('/contexts'); V.settings.contexts = x.contexts || []; renderSettings(); break; }
      case 'data-import': setMain('analysis'); V.atab = 'stocks'; setAnalysisTab('stocks'); setTimeout(() => { try { window.openImportModal(); } catch (err) {} }, 250); break;
      case 'data-export-selection-md': {
        await ensureSelectionData();
        const full = selFull();
        if (full && full.strict_report_markdown) downloadText('STRICT_TOP100_REPORT_2026-12-30.md', full.strict_report_markdown);
        else showToast('暂无选股报告原文', 'error');
        break;
      }
      case 'data-export-context-md': {
        try { const res = await POST('/analysis/context', {}); h.contextPrompt = res.prompt || ''; h.reviewContextMd = res.markdown || ''; downloadText('context_' + (res.date || new Date().toISOString().slice(0, 10)) + '.md', res.markdown || ''); }
        catch (err) { showToast('导出失败：' + err.message, 'error'); }
        break;
      }
      default: break;
    }
  }
  async function openTaskFormV2() {
    if (!V.stocks.loaded) await loadStocksData();
    if (!V.settings.rules) { try { V.settings.rules = await GET('/rules'); } catch (e) {} }
    V.taskForm = true; V.reader = null; renderOverlays();
  }
  async function onTaskCreateFromOverlay() { await createTaskFromForm(); }


  /* ══════════════════════════════════════════════════════════════════════════
     事件绑定（统一委托，避免重组 DOM 后丢监听）
     ══════════════════════════════════════════════════════════════════════════ */
  let legacyRefreshTimer = null;
  function scheduleLegacyRefresh(delay = 1100) {
    clearTimeout(legacyRefreshTimer);
    legacyRefreshTimer = setTimeout(async () => {
      try {
        const promptsOpen = $('#modal-prompts') && !$('#modal-prompts').classList.contains('hidden');
        if (promptsOpen) return;
        if (V.main === 'holdings') await loadHoldingsViewData();
        else if (V.main === 'analysis' && V.atab === 'stocks') await loadStocksData();
        else if (V.main === 'settings') await loadSettingsData(true);
      } catch (e) { /* ignore */ }
    }, delay);
  }

  async function onReaderDocSwitch(key) {
    if (!V.reader) return;
    V.reader.activeKey = key; renderOverlays();
    const c = $('#reader-content'); if (c) c.scrollTop = 0;
  }

  async function handleClick(e) {
    const t = e.target;
    if (!(t instanceof Element)) return;

    // overlay close buttons / backdrops
    const closeEl = t.closest('[data-v2-overlay-close]');
    if (closeEl) { closeOverlay(closeEl.dataset.v2OverlayClose); return; }

    // legacy modal actions → schedule refresh of V2 after they finish
    if (t.closest('#do-hd-holding-btn, #do-hd-trade-btn, #do-hd-cash-btn, #do-thesis-btn, #do-policy-btn, #do-import-btn')) { scheduleLegacyRefresh(1400); }
    const legacyClose = t.closest('[data-close-modal]');
    if (legacyClose) {
      const mid = legacyClose.dataset.closeModal || '';
      if (mid === 'modal-import' || mid === 'modal-hd-holding' || mid === 'modal-hd-trade' || mid === 'modal-hd-cash' || mid === 'modal-thesis' || mid === 'modal-prompts') scheduleLegacyRefresh(800);
    }

    // topbar
    if (t.closest('#v2-brand-btn')) { setMain('analysis'); return; }
    if (t.closest('#v2-settings-btn')) { setMain('settings'); return; }
    if (t.closest('#v2-bell-btn')) { V.scrollToAlerts = true; setMain('holdings'); return; }
    const mainBtn = t.closest('[data-v2-main]');
    if (mainBtn) { setMain(mainBtn.dataset.v2Main); return; }
    const jump = t.closest('[data-v2-jump-settings]');
    if (jump) { jumpSettings(jump.dataset.v2JumpSettings); return; }
    const atab = t.closest('[data-atab]');
    if (atab) { setAnalysisTab(atab.dataset.atab); return; }
    const stab = t.closest('#settings-tabs [data-stab]');
    if (stab) { setSettingsTab(stab.dataset.stab); return; }

    if (t.closest('#report-picker-wrap')) return; // select handled by change

    // reader tools / nav
    const rdoc = t.closest('[data-v2-reader-doc]');
    if (rdoc) { await onReaderDocSwitch(rdoc.dataset.v2ReaderDoc); return; }
    const noteSave = t.closest('[data-v2-reader-note-save]');
    if (noteSave) {
      const id = Number(noteSave.dataset.v2ReaderNoteSave);
      const note = ($('#v2-reader-note')?.value || '').trim() || null;
      try {
        await PATCH('/reports/' + id, { user_note: note });
        if (V.reader) { const d = V.reader.docs.find(x => x.key === V.reader.activeKey); if (d && d.report) d.report.user_note = note; }
        V.stocks.reports = (V.stocks.reports || []).map(r => r.id === id ? { ...r, user_note: note } : r);
        showToast('备注已保存');
      } catch (err) { showToast('保存备注失败：' + err.message, 'error'); }
      return;
    }
    const btBtn = t.closest('[data-v2-reader-bt]');
    if (btBtn) {
      const id = Number(btBtn.dataset.v2ReaderBt);
      try {
        const res = await POST('/backtests/run', { report_id: id, holding_period_type: 'trading', holding_period_value: 30 });
        const ret = res && (res.return_pct ?? res.result?.return_pct);
        showToast(ret != null ? `30 日回测：${fmtPct(ret, 2)} · 基准 ${fmtPct(res.benchmark_return_pct ?? res.result?.benchmark_return_pct, 2)}` : '已执行 30 日手动回测');
      } catch (err) { showToast('回测失败：' + err.message, 'error'); }
      return;
    }
    const delRep = t.closest('[data-v2-reader-delete]');
    if (delRep) {
      const id = Number(delRep.dataset.v2ReaderDelete);
      if (!confirm('删除这份个股分析报告？（连带其回测，不能恢复）')) return;
      try { await DEL('/reports/' + id); V.reader = null; V.stocks.selectedReports.delete(id); renderOverlays(); showToast('报告已删除'); await refreshBatchesAndReports(); }
      catch (err) { showToast('删除失败：' + err.message, 'error'); }
      return;
    }

    // stock drawer / docs
    const docBtn = t.closest('[data-v2-stock-doc]');
    if (docBtn) { await openStockDoc(docBtn.dataset.v2StockCode || V.drawerCode, docBtn.dataset.v2StockDoc); return; }
    const openStockEl = t.closest('[data-v2-open-stock]');
    if (openStockEl) { await openStockDrawer(openStockEl.dataset.v2OpenStock); return; }
    const drawerAct = t.closest('[data-v2-drawer-act]');
    if (drawerAct) {
      const item = ((V.hold.holdings || {}).items || []).find(x => String(x.id) === String(drawerAct.dataset.v2HoldId));
      const act = drawerAct.dataset.v2DrawerAct;
      closeOverlay('drawer');
      if (!item) return;
      try {
        if (act === 'kline') window.openKline(item);
        else if (act === 'edit') window.openHoldingModal(item);
        else if (act === 'thesis') window.openThesisModal(item);
      } catch (err) { showToast('打开失败：' + err.message, 'error'); }
      return;
    }

    // report mode / tasks
    const rm = t.closest('[data-v2-rmode]');
    if (rm) {
      V.reports.mode = rm.dataset.v2Rmode === 'tasks' ? 'tasks' : 'selection';
      V.reports.taskDetail = null; V.reports.taskCompare = null;
      if (V.reports.mode === 'selection') { $('#report-picker-wrap')?.classList.remove('hidden'); if (!V.reports.loaded) loadWatchlistAll(); else { resetSelectionState(false); renderReportsPane(); } }
      else { $('#report-picker-wrap')?.classList.add('hidden'); if (!V.reports.tasksLoaded) loadTasks(); else renderReportsPane(); }
      return;
    }
    const taskRow = t.closest('tr[data-v2-task-row]');
    if (taskRow) { if (t.closest('input, button, a')) return; await openTaskDetail(taskRow.dataset.v2TaskRow); return; }
    const tView = t.closest('[data-v2-task-view]');
    if (tView) { V.reports.taskView = tView.dataset.v2TaskView; V.reports.taskIndustry = ''; V.reports.taskStatus = ''; renderReportsPane(); return; }
    const tInd = t.closest('tr[data-v2-task-industry]');
    if (tInd) { V.reports.taskIndustry = tInd.dataset.v2TaskIndustry; V.reports.taskView = 'stocks'; V.reports.taskStatus = ''; renderReportsPane(); return; }
    const tIndClear = t.closest('[data-v2-task-industry-clear]');
    if (tIndClear) { V.reports.taskIndustry = ''; renderReportsPane(); return; }
    const tStatus = t.closest('[data-v2-task-status]');
    if (tStatus) { V.reports.taskStatus = tStatus.dataset.v2TaskStatus; renderReportsPane(); return; }
    const tDialogRow = t.closest('tr[data-v2-task-dialog-open]');
    if (tDialogRow) { openTaskDialog(tDialogRow.dataset.v2TaskDialogOpen); return; }
    const tStock = t.closest('tr[data-v2-task-stock]');
    if (tStock) {
      const dlg = tStock.dataset.v2TaskDialog;
      if (dlg) openTaskDialog(dlg); else await openStockDrawer(tStock.dataset.v2TaskStock);
      return;
    }

    // selection snapshot controls
    const vbtn = t.closest('[data-v2-verdict]');
    if (vbtn) { V.reports.verdict = vbtn.dataset.v2Verdict; V.reports.expanded = null; renderReportsPane(); return; }
    const mbtn = t.closest('[data-v2-market]');
    if (mbtn) { V.reports.market = mbtn.dataset.v2Market; V.reports.expanded = null; V.reports.verdict = ''; renderReportsPane(); return; }
    const viewBtn = t.closest('[data-v2-view]');
    if (viewBtn) { V.reports.view = viewBtn.dataset.v2View; V.reports.expanded = null; renderReportsPane(); return; }
    const sTh = t.closest('[data-v2-sort-key]');
    if (sTh) {
      const key = sTh.dataset.v2SortKey;
      if (V.reports.sort.key === key) V.reports.sort.dir = V.reports.sort.dir === 'asc' ? 'desc' : 'asc';
      else V.reports.sort = { key, dir: key === 'score' ? 'desc' : 'asc' };
      renderReportsPane(); return;
    }
    const isTh = t.closest('[data-v2-isort-key]');
    if (isTh) {
      const key = isTh.dataset.v2IsortKey;
      if (V.reports.isort.key === key) V.reports.isort.dir = V.reports.isort.dir === 'asc' ? 'desc' : 'asc';
      else V.reports.isort = { key, dir: key === 'industry' ? 'asc' : 'desc' };
      renderReportsPane(); return;
    }
    const sw = t.closest('[data-v2-switch-version]');
    if (sw) {
      V.reports.version = sw.dataset.v2SwitchVersion; V.reports.verdict = ''; V.reports.industry = ''; V.reports.search = ''; V.reports.view = 'stock';
      V.reports.sort = { key: 'rank', dir: 'asc' }; V.reports.expanded = normCode(sw.dataset.v2SwitchCode);
      renderReportsPane(); return;
    }
    const indRow = t.closest('tr[data-v2-industry-row]');
    if (indRow) { V.reports.industry = indRow.dataset.v2IndustryRow; V.reports.view = 'stock'; V.reports.verdict = ''; V.reports.expanded = null; renderReportsPane(); return; }
    const pairRow = t.closest('tr[data-v2-pair-code]');
    if (pairRow) { if (t.closest('button, a, input, select')) return; await openStockDrawer(pairRow.dataset.v2PairCode); return; }
    const selRow = t.closest('tr[data-v2-sel-row]');
    if (selRow) { if (t.closest('button, a, input, select')) return; const k = selRow.dataset.v2SelRow; V.reports.expanded = V.reports.expanded === k ? null : k; renderReportsPane(); return; }

    // stocks workspace
    const listBtn = t.closest('[data-v2-list-id]');
    if (listBtn) { switchStockList(listBtn.dataset.v2ListId); return; }
    const sTab = t.closest('[data-v2-stab]');
    if (sTab) { V.stocks.tab = sTab.dataset.v2Stab; renderStocksView(); return; }
    const scMode = t.closest('[data-v2-scorecard-mode]');
    if (scMode) { V.stocks.scorecardMode = scMode.dataset.v2ScorecardMode || 'close'; renderStocksView(); return; }
    const stopBtn = t.closest('[data-v2-stop-batch]');
    if (stopBtn) { await stopBatch(Number(stopBtn.dataset.v2StopBatch)); return; }
    const stockRow = t.closest('tr[data-v2-stock-code]');
    if (stockRow) {
      if (t.closest('button, a, input, select')) return;
      const rid = stockRow.dataset.v2ReportId;
      if (rid) await openAnalysisReport(Number(rid)); else showToast('该股票尚无已完成报告');
      return;
    }
    const anaRow = t.closest('tr[data-v2-analysis-id]');
    if (anaRow) { if (t.closest('button, a, input, select')) return; await openAnalysisReport(Number(anaRow.dataset.v2AnalysisId)); return; }

    // holdings
    const hs = t.closest('[data-v2-hold-sort]');
    if (hs) {
      const key = hs.dataset.v2HoldSort;
      if (V.hold.sort.key === key) V.hold.sort.dir = V.hold.sort.dir === 'asc' ? 'desc' : 'asc';
      else V.hold.sort = { key, dir: key === 'name' ? 'asc' : 'desc' };
      renderHoldingsView(); return;
    }
    const hrow = t.closest('tr[data-v2-hold-row]');
    if (hrow) {
      if (t.closest('button, a, input, select')) return;
      const id = Number(hrow.dataset.v2HoldRow);
      V.hold.expandedId = V.hold.expandedId === id ? null : id;
      renderHoldingsView(); return;
    }
    const hact = t.closest('[data-v2-hold-act]');
    if (hact) {
      const item = ((V.hold.holdings || {}).items || []).find(x => String(x.id) === String(hact.dataset.v2HoldId));
      const act = hact.dataset.v2HoldAct;
      if (!item) return;
      try {
        if (act === 'kline') window.openKline(item);
        else if (act === 'edit') window.openHoldingModal(item);
        else if (act === 'thesis') window.openThesisModal(item);
        else if (act === 'sell') window.openTradeModal('sell', item);
        else if (act === 'delete') window.deleteHolding(item);
      } catch (err) { showToast('操作失败：' + err.message, 'error'); }
      return;
    }
    const hpanel = t.closest('[data-v2-hpanel]');
    if (hpanel) { V.hold.reviewPanel = V.hold.reviewPanel === hpanel.dataset.v2Hpanel ? null : hpanel.dataset.v2Hpanel; renderHoldingsView(); return; }
    const revRead = t.closest('[data-v2-review-read]');
    if (revRead) { await openHoldingsReader(revRead.dataset.v2ReviewRead); return; }
    const revDel = t.closest('[data-v2-review-delete]');
    if (revDel) {
      const name = revDel.dataset.v2ReviewDelete;
      if (!confirm(`删除分析报告「${name}」？（只删这个本地文件，不影响持仓/逻辑档案）`)) return;
      try { await DEL('/analysis/reports/' + encodeURIComponent(name)); if (V.hold.reviewReport && V.hold.reviewReport.name === name) V.hold.reviewReport = null; showToast('报告已删除'); await loadHoldingsViewData(); }
      catch (err) { showToast('删除失败：' + err.message, 'error'); }
      return;
    }
    const propAct = t.closest('[data-v2-proposal-act]');
    if (propAct) {
      const id = propAct.dataset.v2ProposalId, act = propAct.dataset.v2ProposalAct;
      try {
        if (act === 'accept') {
          const res = await POST('/proposals/' + id + '/accept', {});
          const ev = res.evaluate || {}; const parts = []; if (ev.created) parts.push(`新增 ${ev.created} 条提醒`); if (ev.updated) parts.push(`更新 ${ev.updated} 条`); if (ev.resolved) parts.push(`自动解除 ${ev.resolved} 条`);
          showToast('提案已采纳并应用' + (parts.length ? '；' + parts.join('，') : ''));
        } else {
          if (!confirm('拒绝这条提案？（不改动逻辑档案/政策）')) return;
          let note = ''; try { note = prompt('拒绝理由（可选）') || ''; } catch (err) { note = ''; }
          await POST('/proposals/' + id + '/reject', { note: note || null }); showToast('已拒绝该提案');
        }
        await reloadAlertsAndReview();
      } catch (err) { showToast('操作失败：' + err.message, 'error'); }
      return;
    }
    const af = t.closest('[data-v2-alert-filter]');
    if (af) { V.hold.alertFilter = af.dataset.v2AlertFilter; renderHoldingsView(); return; }
    const at = t.closest('[data-v2-alert-toggle]');
    if (at) { V.hold.alertExpanded = !V.hold.alertExpanded; renderHoldingsView(); return; }
    const aAct = t.closest('[data-v2-alert-act]');
    if (aAct) {
      const id = aAct.dataset.v2AlertId;
      try {
        if (aAct.dataset.v2AlertAct === 'read') { await POST('/alerts/' + id + '/read', {}); showToast('已标为已读'); }
        else {
          const action = aAct.dataset.v2AlertAck;
          await POST('/alerts/' + id + '/ack', { action });
          showToast(action === 'sold' ? '已记录：已卖出' : (action === 'hold' ? '已记录：继续持有' : '已忽略'));
        }
        await reloadAlertsAndReview();
      } catch (err) { showToast('操作失败：' + err.message, 'error'); }
      return;
    }

    // settings specifics
    const openStd = t.closest('[data-v2-open-std]');
    if (openStd) { openStdReader(openStd.dataset.v2OpenStd); return; }
    const ruleView = t.closest('[data-v2-rule-view]');
    if (ruleView) { openRuleReader(ruleView.dataset.v2RuleView); return; }
    const ctxView = t.closest('[data-v2-context-view]');
    if (ctxView) { await openContextView(ctxView.dataset.v2ContextView); return; }
    const ctxDl = t.closest('[data-v2-context-download]');
    if (ctxDl) {
      const date = ctxDl.dataset.v2ContextDownload;
      try { const ctx = await GET('/contexts/' + encodeURIComponent(date)); downloadText(`context_${date}.md`, ctx.markdown || ''); }
      catch (err) { showToast('导出失败：' + err.message, 'error'); }
      return;
    }

    // generic acts
    const actEl = t.closest('[data-v2-act]');
    if (actEl) { await handleAct(actEl.dataset.v2Act, actEl, e); return; }
  }

  async function handleChange(e) {
    const t = e.target;
    if (!(t instanceof Element)) return;
    if (t.id === 'report-select') {
      V.reports.wlId = t.value;
      const docs = V.reports.wlDocs;
      if (!(docs.full && docs.full.id === t.value) && !(docs.self && docs.self.id === t.value)) {
        try { const d = await GET('/watchlist/reviews/' + encodeURIComponent(t.value)); if (d.kind === 'full_refresh') docs.full = d; else docs.self = d; } catch (err) { showToast('加载报告失败：' + err.message, 'error'); }
      }
      resetSelectionState(true); renderReportsPane(); return;
    }
    if (t.id === 'v2-version-select') {
      V.reports.version = t.value; V.reports.verdict = ''; V.reports.industry = ''; V.reports.expanded = null; V.reports.view = 'stock';
      V.reports.sort = { key: 'rank', dir: 'asc' }; V.reports.market = 'all'; renderReportsPane(); return;
    }
    if (t.id === 'v2-industry-select') { V.reports.industry = t.value; V.reports.expanded = null; renderReportsPane(); return; }
    if (t.id === 'v2-s-prompt') { V.stocks.promptId = t.value; return; }
    if (t.id === 'v2-s-compare') { V.stocks.compareId = t.value; return; }
    if (t.id === 'v2-s-cutoff') { V.stocks.cutoff = t.value; return; }
    if (t.id === 'v2-stocks-select-all') {
      const vis = stocksVisible();
      vis.forEach(s => { if (t.checked) V.stocks.selected.add(s.code); else V.stocks.selected.delete(s.code); });
      renderStocksView(); return;
    }
    if (t.matches('[data-v2-stock-check]')) {
      if (t.checked) V.stocks.selected.add(t.dataset.v2StockCheck); else V.stocks.selected.delete(t.dataset.v2StockCheck);
      renderStocksView(); return;
    }
    if (t.matches('[data-v2-report-check]')) {
      const id = Number(t.dataset.v2ReportCheck);
      if (t.checked) V.stocks.selectedReports.add(id); else V.stocks.selectedReports.delete(id);
      renderStocksView(); return;
    }
    if (t.id === 'v2-rep-select-all') {
      visibleReportObjects().forEach(r => { if (t.checked) V.stocks.selectedReports.add(r.id); else V.stocks.selectedReports.delete(r.id); });
      renderStocksView(); return;
    }
    if (t.id === 'v2-rep-signal') { V.stocks.reportSignal = t.value; renderStocksView(); return; }
    if (t.matches('[data-v2-task-pick]')) {
      const id = t.dataset.v2TaskPick;
      if (t.checked) {
        if (V.reports.taskPick.includes(id)) return;
        if (V.reports.taskPick.length >= 2) { t.checked = false; showToast('最多勾选两个已锁定任务进行对比', 'error'); return; }
        V.reports.taskPick.push(id);
      } else V.reports.taskPick = V.reports.taskPick.filter(x => x !== id);
      renderReportsPane(); return;
    }
  }

  function handleInput(e) {
    const t = e.target;
    if (!(t instanceof Element)) return;
    if (t.id === 'stocks-search') {
      V.stocks.search = t.value; renderStocksView();
      const el = $('#stocks-search'); if (el) { el.focus(); try { el.setSelectionRange(el.value.length, el.value.length); } catch (err) {} }
      return;
    }
    if (t.id === 'v2-rep-search') {
      V.stocks.reportSearch = t.value; renderStocksView();
      const el = $('#v2-rep-search'); if (el) { el.focus(); try { el.setSelectionRange(el.value.length, el.value.length); } catch (err) {} }
      return;
    }
    if (t.id === 'v2-report-search') {
      V.reports.search = t.value; V.reports.expanded = null; renderReportsPane();
      const el = $('#v2-report-search'); if (el) { el.focus(); try { el.setSelectionRange(el.value.length, el.value.length); } catch (err) {} }
      return;
    }
    if (t.id === 'v2-set-stock-target') {
      const st = Number(t.value || ''); const b = $('#v2-set-bond-target');
      if (b) b.value = (Number.isFinite(st) && st > 0 && st < 100) ? String(Math.round((100 - st) * 10) / 10) : '';
    }
  }

  function handleKeydown(e) {
    if (e.key !== 'Escape') return;
    if (V.reader) { closeOverlay('reader'); return; }
    if (V.taskForm) { closeOverlay('taskForm'); return; }
    if (V.drawerCode) { closeOverlay('drawer'); return; }
  }

  // overlay backdrop clicks: route through data-v2-overlay-close; reader overlays sit above drawer.
  document.addEventListener('click', (e) => {
    const t = e.target;
    if (t instanceof Element && t.classList.contains('overlay-backdrop') && !t.hasAttribute('data-v2-overlay-close')) {
      const ov = t.closest('[data-v2-overlay]');
      if (ov) closeOverlay(ov.dataset.v2Overlay);
    }
  });

  let V2_BOUND = false;
  function initV2() {
    if (V2_BOUND) return;
    V2_BOUND = true;
    document.addEventListener('click', handleClick);
    document.addEventListener('change', handleChange);
    document.addEventListener('input', handleInput);
    document.addEventListener('keydown', handleKeydown);
    // 关闭旧规则/提示词弹窗后刷新规则页
    document.addEventListener('click', (e) => {
      const c = e.target instanceof Element && e.target.closest('[data-close-modal="modal-prompts"]');
      if (c) setTimeout(() => { if (V.main === 'settings') loadSettingsData(true).catch(() => {}); }, 300);
    });
    if (typeof window.navigate === 'function') {
      try {
        window.navigate = function (page) {
          if (page === 'holdings' || page === 'alerts' || page === 'review') setMain('holdings');
          else if (page === 'backtest') setMain('backtest');
          else if (page === 'watchlist') { setMain('analysis'); setAnalysisTab('report'); }
          else if (page === 'analysis' || page === 'lists') { setMain('analysis'); setAnalysisTab('stocks'); }
        };
      } catch (e) { /* ignore */ }
    }
    V.hold.contextPrompt = null;
    updateBell();
    setMain('analysis');
    setAnalysisTab('stocks');
    GET('/alerts').then(r => { V.hold.alerts = r; if (typeof S !== 'undefined') S.alerts = r; updateBell(); }).catch(() => {});
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', initV2);
  else initV2();
})();
