/* ═══════════════════════════════════════════════════════════════════════════
   AI Stock Lab — app.js  (redesigned)
   ══════════════════════════════════════════════════════════════════════════ */

// ─── State ──────────────────────────────────────────────────────────────────
const S = {
  page: 'lists',
  stocks: [],
  stockLists: [],
  prompts: [],
  reports: [],
  activeReport: null,
  activeListId: 'all',
  selectedStocks: new Set(),
  selectedReports: new Set(),
  sortCol: 'generated_at',
  sortDir: 'desc',
  filters: {},
  btSource: 'db',
  btReports: [],
  btSelectedReports: new Set(),
  btResults: null,
  btRunning: false,
  btWeightMode: 'equal',
  btCapital: 100000,
  btSortCol: 'generated_at',
  btSortDir: 'desc',
  activeBatchId: null,
  activeBatchStatus: null,
  batchReports: [],
  batchPoller: null,
  btChart: null,
  btCsvText: '',
  // New state
  analysisStocks: [],              // stocks loaded into analysis page
  analysisSelectedStocks: new Set(), // codes selected for batch run
  importTarget: 'lists',           // 'lists' | 'analysis'
  importFileRows: [],              // rows parsed from selected system file
  importSelectedFile: null,
  readerView: 'report',
  maxBatchAnalyzeStocks: null, // null = 不限制；由 GET /api/app-settings 同步 .env
};

const DEFAULT_REPORT_STATUS_FILTER = 'completed';

// ─── API helpers ─────────────────────────────────────────────────────────────
const BASE = '/api';

/** FastAPI 422 的 detail 常为 {loc,msg,type}[]，直接塞进 Error 会变成 “[object Object]”。 */
function formatHttpErrorDetail(detail, status) {
  if (detail == null || detail === '') return `HTTP ${status}`;
  if (typeof detail === 'string') return detail;
  if (Array.isArray(detail)) {
    const parts = detail.map((item) => {
      if (typeof item === 'string') return item;
      if (item && typeof item === 'object') {
        const msg = item.msg != null ? String(item.msg) : '';
        const loc = Array.isArray(item.loc) ? item.loc.filter(Boolean).join('.') : '';
        if (msg && loc) return `${loc}: ${msg}`;
        if (msg) return msg;
      }
      try {
        return JSON.stringify(item);
      } catch {
        return String(item);
      }
    });
    return parts.join('；') || `HTTP ${status}`;
  }
  if (typeof detail === 'object') {
    if (detail.msg != null) return String(detail.msg);
    try {
      return JSON.stringify(detail);
    } catch {
      return String(detail);
    }
  }
  return String(detail);
}

async function api(method, path, body, opts = {}) {
  const cfg = { method, headers: {} };
  if (body) { cfg.headers['Content-Type'] = 'application/json'; cfg.body = JSON.stringify(body); }
  const res = await fetch(BASE + path, cfg);
  if (opts.blob) return res.ok ? res.blob() : null;
  if (opts.text) return res.ok ? res.text() : null;
  const data = await res.json().catch(() => null);
  if (!res.ok) throw new Error(formatHttpErrorDetail(data?.detail, res.status));
  return data;
}
const GET = (p) => api('GET', p);
const POST = (p, b) => api('POST', p, b);
const PATCH = (p, b) => api('PATCH', p, b);
const DEL = (p) => api('DELETE', p);

// ─── Toast ───────────────────────────────────────────────────────────────────
function toast(msg, type = 'info') {
  const el = document.getElementById('toast');
  el.textContent = msg;
  el.className = 'toast show' + (type === 'error' ? ' error' : '');
  clearTimeout(el._t);
  el._t = setTimeout(() => { el.className = 'toast'; }, 3000);
}

// ─── Router ──────────────────────────────────────────────────────────────────
function navigate(page) {
  S.page = page;
  document.querySelectorAll('.page').forEach(p => p.classList.remove('active'));
  const target = document.getElementById('page-' + page);
  if (target) target.classList.add('active');
  document.querySelectorAll('.page-tabs .tab-btn').forEach(b => {
    b.classList.toggle('active', b.dataset.page === page);
  });
  if (page === 'backtest') renderBtPage();
}

// ─── Data loaders ─────────────────────────────────────────────────────────────
async function loadAll() {
  try {
    const [cfg, stocks, lists, prompts, reports] = await Promise.all([
      GET('/app-settings'),
      GET('/stocks?limit=2000'),
      GET('/stock-lists'),
      GET('/prompts'),
      GET('/reports?limit=500'),
    ]);
    S.maxBatchAnalyzeStocks = cfg && 'max_batch_analyze_stocks' in cfg ? cfg.max_batch_analyze_stocks : null;
    S.stocks = stocks || [];
    S.stockLists = lists || [];
    S.prompts = prompts || [];
    S.reports = reports || [];
    // Ensure default sort is newest-first
    if (!S.sortCol) { S.sortCol = 'generated_at'; S.sortDir = 'desc'; }
    if (!S.sortDir) { S.sortDir = 'desc'; }
    renderStockListNav();
    renderStocksTable();
    populatePromptSelects();

    // Apply default report view: active prompt + completed + newest first.
    const activePrompt = S.prompts.find(p => p.is_active);
    const fpEl = document.getElementById('f-prompt');
    const statusEl = document.getElementById('f-status');
    if (fpEl && !fpEl.value && activePrompt) {
      fpEl.value = String(activePrompt.id);
    }
    if (statusEl && !statusEl.value) {
      statusEl.value = DEFAULT_REPORT_STATUS_FILTER;
    }

    if (!Object.keys(S.filters || {}).length) {
      S.filters = {
        prompt_version_id: fpEl?.value || '',
        status: statusEl?.value || DEFAULT_REPORT_STATUS_FILTER,
      };
    }

    if (!S.sortCol) S.sortCol = 'generated_at';
    if (!S.sortDir) S.sortDir = 'desc';
    renderReportTable();

    // Keep filter controls consistent even after refresh.
    if (activePrompt) {
      if (fpEl && !fpEl.value) fpEl.value = String(activePrompt.id);
    }
    populateAnalysisListSelect();
    await refreshBatchMonitor();
  } catch (e) { toast('加载数据失败：' + e.message, 'error'); }
}

// ─── PAGE 1: Stock Lists ──────────────────────────────────────────────────────

function renderStockListNav() {
  const nav = document.getElementById('list-nav');
  const allCount = S.stocks.length;
  document.getElementById('all-count').textContent = allCount;

  // Remove non-"all" items
  nav.querySelectorAll('[data-list-id]:not([data-list-id="all"])').forEach(el => el.remove());

  S.stockLists.forEach(l => {
    const div = document.createElement('div');
    div.className = 'list-nav-item' + (String(l.id) === String(S.activeListId) ? ' active' : '');
    div.dataset.listId = l.id;
    div.innerHTML = `<span class="list-nav-name">${escHtml(l.name)}</span>
      <span class="list-nav-count">${(l.stocks || []).length}</span>`;
    nav.appendChild(div);
  });

  // Update "all" active state
  const allItem = nav.querySelector('[data-list-id="all"]');
  allItem.classList.toggle('active', S.activeListId === 'all');

  nav.querySelectorAll('.list-nav-item').forEach(item => {
    item.addEventListener('click', () => {
      S.activeListId = item.dataset.listId;
      S.selectedStocks.clear();
      document.querySelectorAll('.list-nav-item').forEach(x => x.classList.remove('active'));
      item.classList.add('active');
      const lst = S.stockLists.find(l => String(l.id) === String(S.activeListId));
      document.getElementById('list-current-title').textContent =
        S.activeListId === 'all' ? '全部股票' : (lst?.name || '');
      const delBtn = document.getElementById('delete-list-btn');
      delBtn.style.display = S.activeListId === 'all' ? 'none' : '';
      renderStocksTable();
    });
  });
}

function filteredStocksForList() {
  const q = (document.getElementById('stock-search')?.value || '').toLowerCase();
  let list = S.stocks;
  if (S.activeListId !== 'all') {
    const lst = S.stockLists.find(l => String(l.id) === String(S.activeListId));
    if (lst) {
      const codes = new Set((lst.stocks || []).map(i => i.code || i.stock_code || i));
      list = list.filter(s => codes.has(s.code));
    }
  }
  if (q) list = list.filter(s => s.code.includes(q) || (s.name || '').toLowerCase().includes(q));
  return list;
}

function renderStocksTable() {
  const stocks = filteredStocksForList();
  const tbody = document.getElementById('stocks-tbody');
  const empty = document.getElementById('stocks-empty');
  if (!stocks.length) {
    tbody.innerHTML = '';
    empty.style.display = '';
    updateBulkBar();
    return;
  }
  empty.style.display = 'none';
  tbody.innerHTML = stocks.map(s => `
    <tr data-code="${s.code}">
      <td><input type="checkbox" class="stk-chk" data-code="${s.code}" ${S.selectedStocks.has(s.code) ? 'checked' : ''}></td>
      <td><b>${s.code}</b></td>
      <td>${escHtml(s.name || '—')}</td>
      <td><button class="sm-btn danger stk-del" data-id="${s.id}" data-code="${s.code}">删除</button></td>
    </tr>`).join('');

  tbody.querySelectorAll('.stk-chk').forEach(chk => {
    chk.addEventListener('change', () => {
      chk.checked ? S.selectedStocks.add(chk.dataset.code) : S.selectedStocks.delete(chk.dataset.code);
      updateBulkBar();
      // sync header checkbox
      const all = document.getElementById('stocks-select-all');
      if (all) all.checked = stocks.every(s => S.selectedStocks.has(s.code));
    });
  });

  tbody.querySelectorAll('.stk-del').forEach(btn => {
    btn.addEventListener('click', async (e) => {
      e.stopPropagation();
      if (!confirm(`删除股票 ${btn.dataset.code}？`)) return;
      try {
        await DEL('/stocks/' + btn.dataset.id);
        S.stocks = S.stocks.filter(s => s.code !== btn.dataset.code);
        S.selectedStocks.delete(btn.dataset.code);
        renderStockListNav();
        renderStocksTable();
        toast('已删除 ' + btn.dataset.code);
      } catch (e) { toast('删除失败：' + e.message, 'error'); }
    });
  });

  updateBulkBar();
}

function updateBulkBar() {
  const n = S.selectedStocks.size;
  const bar = document.getElementById('bulk-bar');
  if (bar) { bar.style.display = n ? 'flex' : 'none'; }
  const cnt = document.getElementById('bulk-count');
  if (cnt) cnt.textContent = n + ' 已选';
}

// ─── PAGE 2: Analysis ─────────────────────────────────────────────────────────

function populateAnalysisListSelect() {
  const sel = document.getElementById('analysis-list-select');
  if (!sel) return;
  sel.innerHTML = '<option value="">-- 选择清单 --</option>' +
    S.stockLists.map(l => `<option value="${l.id}">${escHtml(l.name)} (${(l.stocks||[]).length})</option>`).join('');
  // Also populate analysis filter prompt selects
  const frPrompt = document.getElementById('fr-prompt');
  if (frPrompt) {
    frPrompt.innerHTML = '<option value="">全部版本</option>' + S.prompts.map(p =>
      `<option value="${p.id}">${escHtml(p.version)}</option>`).join('');
  }
}

function loadAnalysisStocksFromList(listId) {
  if (!listId) { S.analysisStocks = []; renderAnalysisStockList(); return; }
  const lst = S.stockLists.find(l => String(l.id) === String(listId));
  if (!lst) return;
  const listStocks = (lst.stocks || []).map(item => {
    if (item && typeof item === 'object') {
      const fallback = S.stocks.find(s => s.code === (item.code || item.stock_code));
      return {
        id: item.id || fallback?.id || null,
        code: item.code || item.stock_code || '',
        name: item.name || fallback?.name || '',
      };
    }
    const fallback = S.stocks.find(s => s.code === item);
    return fallback || { id: null, code: String(item || ''), name: '' };
  }).filter(item => item.code);
  S.analysisStocks = listStocks;
  S.analysisSelectedStocks = new Set(S.analysisStocks.map(s => s.code));
  renderAnalysisStockList();
}

function renderAnalysisStockList() {
  const container = document.getElementById('analysis-stock-list');
  const countEl = document.getElementById('analysis-stock-count');
  const q = (document.getElementById('analysis-stock-search')?.value || '').toLowerCase();
  let stocks = S.analysisStocks;
  if (q) stocks = stocks.filter(s => s.code.includes(q) || (s.name || '').toLowerCase().includes(q));

  if (countEl) {
    countEl.textContent = S.analysisStocks.length
      ? `${S.analysisSelectedStocks.size}/${S.analysisStocks.length} 只`
      : '未加载';
  }

  if (!stocks.length) {
    container.innerHTML = '<div class="empty-state">请选择股票清单或导入CSV</div>';
    return;
  }
  container.innerHTML = stocks.map(s => `
    <div class="analysis-stock-row ${S.analysisSelectedStocks.has(s.code) ? 'selected' : ''}" data-code="${s.code}">
      <input type="checkbox" ${S.analysisSelectedStocks.has(s.code) ? 'checked' : ''} class="astk-chk" data-code="${s.code}">
      <span class="stock-code-badge">${s.code}</span>
      <span class="stock-name-sm">${escHtml(s.name || '')}</span>
    </div>`).join('');

  container.querySelectorAll('.astk-chk').forEach(chk => {
    chk.addEventListener('change', () => {
      chk.checked
        ? S.analysisSelectedStocks.add(chk.dataset.code)
        : S.analysisSelectedStocks.delete(chk.dataset.code);
      const row = chk.closest('.analysis-stock-row');
      if (row) row.classList.toggle('selected', chk.checked);
      if (countEl) countEl.textContent = `${S.analysisSelectedStocks.size}/${S.analysisStocks.length} 只`;
    });
  });
}

// ─── Prompt Selects ───────────────────────────────────────────────────────────
function populatePromptSelects() {
  const opts = '<option value="">请选择</option>' + S.prompts.map(p =>
    `<option value="${p.id}" ${p.is_active ? 'selected' : ''}>${escHtml(p.version)} ${escHtml(p.name || '')}</option>`).join('');
  const lp = document.getElementById('launch-prompt');
  if (lp) lp.innerHTML = opts;
  const fp = document.getElementById('f-prompt');
  if (fp) fp.innerHTML = '<option value="">全部版本</option>' + S.prompts.map(p =>
    `<option value="${p.id}">${escHtml(p.version)}</option>`).join('');
  const btfp = document.getElementById('bt-f-prompt');
  if (btfp) btfp.innerHTML = '<option value="">全部版本</option>' + S.prompts.map(p =>
    `<option value="${p.id}">${escHtml(p.version)}</option>`).join('');
}

// ─── Report Table ─────────────────────────────────────────────────────────────
function updateDeleteSelBtn() {
  const btn = document.getElementById('delete-selected-reports-btn');
  const cnt = document.getElementById('delete-sel-count');
  if (!btn) return;
  const n = S.selectedReports.size;
  btn.style.display = n > 0 ? '' : 'none';
  if (cnt) cnt.textContent = n;
}

function applyFilters() {
  const get = id => document.getElementById(id)?.value || '';
  S.filters = {
    search: get('f-search'),
    signal: get('f-signal'),
    min_score: parseFloat(get('f-min-score')) || '',
    prompt_version_id: get('f-prompt'),
    status: get('f-status'),
    date_from: get('f-date-from'),
    date_to: get('f-date-to'),
  };

  // Ensure numeric filters are valid
  if (S.filters.min_score && isNaN(S.filters.min_score)) {
    toast('最低得分必须是数字', 'error');
    return;
  }

  renderReportTable();
}

function resetFilters() {
  ['f-search','f-signal','f-min-score','f-prompt','f-status','f-date-from','f-date-to']
    .forEach(id => { const el = document.getElementById(id); if (el) el.value = ''; });
  S.filters = {};
  renderReportTable();
}

function filterReports(reports) {
  const f = S.filters;
  return reports.filter(r => {
    if (f.search) {
      const q = f.search.toLowerCase();
      if (!r.stock_code.includes(q) && !(r.stock_name||'').toLowerCase().includes(q) &&
          !(r.raw_report||'').toLowerCase().includes(q)) return false;
    }
    if (f.signal && r.signal !== f.signal) return false;
    if (f.min_score && (r.composite_score == null || r.composite_score < f.min_score)) return false;
    if (f.prompt_version_id && String(r.prompt_version_id) !== f.prompt_version_id) return false;
    if (f.status && r.status !== f.status) return false;
    if (f.date_from && r.generated_at < f.date_from) return false;
    if (f.date_to && r.generated_at > f.date_to + 'T23:59:59') return false;
    return true;
  });
}

function sortReports(reports) {
  const col = S.sortCol;
  const dir = S.sortDir === 'asc' ? 1 : -1;
  return [...reports].sort((a, b) => {
    if (col === 'generated_at') {
      const va = Date.parse(a.generated_at || '') || 0;
      const vb = Date.parse(b.generated_at || '') || 0;
      return va < vb ? -dir : va > vb ? dir : 0;
    }
    if (col === 'composite_score') {
      const va = Number.isFinite(Number(a.composite_score)) ? Number(a.composite_score) : -1;
      const vb = Number.isFinite(Number(b.composite_score)) ? Number(b.composite_score) : -1;
      return va < vb ? -dir : va > vb ? dir : 0;
    }
    const va = (a[col] ?? '').toString();
    const vb = (b[col] ?? '').toString();
    return va.localeCompare(vb, 'zh-Hans-CN') * dir;
  });
}

function renderReportTable() {
  const filtered = sortReports(filterReports(S.reports));
  const tbody = document.getElementById('report-tbody');
  const empty = document.getElementById('report-empty');
  if (!tbody) return;
  const cntEl = document.getElementById('report-count');
  if (cntEl) cntEl.textContent = filtered.length;
  if (!filtered.length) {
    tbody.innerHTML = '';
    if (empty) empty.style.display = '';
    return;
  }
  if (empty) empty.style.display = 'none';
  tbody.innerHTML = filtered.map(r => {
    const sc = r.composite_score != null ? r.composite_score : null;
    const conf = r.confidence != null ? Math.round(r.confidence * 100) + '%' : null;
    const ver = S.prompts.find(p => p.id === r.prompt_version_id);
    const isActive = S.activeReport?.id === r.id;
    return `<tr data-id="${r.id}" class="${isActive ? 'active-row' : ''} ${S.selectedReports.has(r.id) ? 'selected' : ''}">
      <td><input type="checkbox" class="rep-chk" data-rid="${r.id}" ${S.selectedReports.has(r.id) ? 'checked' : ''}></td>
      <td><b>${r.stock_code}</b></td>
      <td>${escHtml(r.stock_name || '—')}</td>
      <td><span class="badge signal-${r.signal || 'na'}">${r.signal || '—'}</span></td>
      <td>${sc != null ? sc : '—'}</td>
      <td>${conf != null ? conf : '—'}</td>
      <td>${escHtml(ver?.version || '—')}</td>
      <td>${fmtDate(r.generated_at)}</td>
      <td><span class="badge ${r.status || ''}">${r.status || '—'}</span></td>
      <td style="white-space:nowrap">
        <button class="sm-btn rep-open-report" data-rid="${r.id}">报告</button>
        <button class="sm-btn rep-open-market" data-rid="${r.id}">行情</button>
        <button class="sm-btn danger rep-del" data-rid="${r.id}">删除</button>
      </td>
    </tr>`;
  }).join('');

  tbody.querySelectorAll('tr[data-id]').forEach(row => {
    row.addEventListener('click', (e) => {
      if (e.target.closest('input,button')) return;
      const id = parseInt(row.dataset.id);
      const rep = S.reports.find(r => r.id === id);
      if (rep) openReportReader(rep);
    });
  });

  tbody.querySelectorAll('.rep-chk').forEach(chk => {
    chk.addEventListener('change', () => {
      const rid = parseInt(chk.dataset.rid);
      chk.checked ? S.selectedReports.add(rid) : S.selectedReports.delete(rid);
      updateDeleteSelBtn();
    });
  });

  tbody.querySelectorAll('.rep-del').forEach(btn => {
    btn.addEventListener('click', async (e) => {
      e.stopPropagation();
      const rid = parseInt(btn.dataset.rid);
      if (!confirm('删除此报告？')) return;
      try {
        await DEL('/reports/' + rid);
        S.reports = S.reports.filter(r => r.id !== rid);
        if (S.activeReport?.id === rid) closeReportReader();
        renderReportTable();
        toast('报告已删除');
      } catch (e) { toast('删除失败：' + e.message, 'error'); }
    });
  });

  tbody.querySelectorAll('.rep-open-report').forEach(btn => {
    btn.addEventListener('click', async (e) => {
      e.stopPropagation();
      const rid = parseInt(btn.dataset.rid);
      let rep = S.reports.find(r => r.id === rid);
      if (!rep || !rep.raw_report || !rep.market_snapshot) rep = await GET('/reports/' + rid);
      if (rep) openReportReader(rep, 'report');
    });
  });

  tbody.querySelectorAll('.rep-open-market').forEach(btn => {
    btn.addEventListener('click', async (e) => {
      e.stopPropagation();
      const rid = parseInt(btn.dataset.rid);
      let rep = S.reports.find(r => r.id === rid);
      if (!rep || !rep.market_snapshot) rep = await GET('/reports/' + rid);
      if (rep) openReportReader(rep, 'market');
    });
  });

  document.querySelectorAll('#report-table th.sortable').forEach(th => {
    th.onclick = () => {
      if (S.sortCol === th.dataset.sort) S.sortDir = S.sortDir === 'asc' ? 'desc' : 'asc';
      else { S.sortCol = th.dataset.sort; S.sortDir = 'desc'; }
      renderReportTable();
    };
  });
}

// ─── Report Reader ────────────────────────────────────────────────────────────
function formatMarketSnapshot(snapshot) {
  if (!snapshot) return '暂无行情归档（AkShare 日线及分析附属字段）';
  try {
    const lines = [];
    lines.push(`股票: ${snapshot.stock_code || '—'} ${snapshot.stock_name || ''}`.trim());
    lines.push(`截止: ${snapshot.cutoff || '—'}`);
    lines.push(`数据源: ${snapshot.data_source || 'unknown'}`);
    if (snapshot.warning) lines.push(`警告: ${snapshot.warning}`);
    const io = snapshot.market_io_paths;
    if (io && (io.raw || io.processed)) {
      lines.push('');
      lines.push('本地落盘（项目根目录下相对路径见绝对路径字段）:');
      if (io.raw) lines.push(`  raw（处理前）: ${io.raw}`);
      if (io.processed) lines.push(`  processed（处理后）: ${io.processed}`);
    }
    if (snapshot.analysis_report_file) {
      lines.push(`AI 全文 txt: ${snapshot.analysis_report_file}`);
    }
    lines.push('');
    if (snapshot.info_fetcher_processed_text) {
      lines.push('─── InfoFetcher 处理后正文（与送入模型的 data_text 一致，对齐 stock_think_ds info.py processed）───');
      lines.push(snapshot.info_fetcher_processed_text);
      lines.push('');
      lines.push('─── 以下为基于 AkShare 日线整理的技术指标与近10日 K 线 ───');
    }
    lines.push('技术指标:');
    lines.push(JSON.stringify(snapshot.technical || {}, null, 2));
    lines.push('');
    lines.push(`基础信息字段数: ${Object.keys(snapshot.basic_info || {}).length}`);
    lines.push(`近10日数据条数: ${(snapshot.recent_prices || []).length}`);
    if ((snapshot.recent_prices || []).length) {
      lines.push('');
      lines.push('近10日样本:');
      lines.push(JSON.stringify(snapshot.recent_prices || [], null, 2));
    }
    if (snapshot.info_fetcher_raw_text) {
      lines.push('');
      lines.push('─── InfoFetcher raw（估值原始表、筹码原始等，对齐 info.py raw）───');
      lines.push(snapshot.info_fetcher_raw_text);
    }
    return lines.join('\n');
  } catch {
    return String(snapshot);
  }
}

function renderReaderContent() {
  const rep = S.activeReport;
  const body = document.getElementById('reader-body');
  if (!body || !rep) return;
  if (S.readerView === 'market') {
    body.textContent = formatMarketSnapshot(rep.market_snapshot);
    return;
  }
  if (rep.raw_report) {
    body.textContent = rep.raw_report;
  } else if (rep.status === 'failed') {
    body.innerHTML = `<span style="color:var(--sell)">分析失败</span>`;
  } else {
    body.innerHTML = `<span class="reader-placeholder">报告内容为空</span>`;
  }
}

function openReportReader(rep, view = 'report') {
  S.activeReport = rep;
  S.readerView = view;
  const reader = document.getElementById('report-reader');
  if (reader) reader.classList.remove('hidden');

  document.getElementById('reader-title').textContent = `${rep.stock_code} ${rep.stock_name || ''}`;
  const ver = S.prompts.find(p => p.id === rep.prompt_version_id);
  document.getElementById('reader-meta').textContent =
    `${fmtDate(rep.generated_at)} · ${ver?.version || '未知版本'} · ${rep.status || ''}`;

  const badges = document.getElementById('reader-badges');
  const sc = rep.composite_score;
  const conf = rep.confidence != null ? Math.round(rep.confidence * 100) + '%' : null;
  badges.innerHTML = `
    <span class="badge signal-${rep.signal}">${rep.signal || '—'}</span>
    ${sc != null ? `<span class="badge" style="background:#0d9488;color:#fff">评分 ${sc}</span>` : ''}
    ${conf ? `<span class="badge" style="background:#6366f1;color:#fff">置信 ${conf}</span>` : ''}
    ${rep.user_note ? `<span class="badge" style="background:#f59e0b;color:#fff">有备注</span>` : ''}
  `;

  renderReaderContent();

  document.getElementById('report-note').value = rep.user_note || '';
  const readerBuyDateEl = document.getElementById('rbt-buy-date');
  if (readerBuyDateEl) {
    const reportDate = (rep.market_data_cutoff || '').slice(0, 10);
    readerBuyDateEl.value = rep.buy_trade_date || reportDate || '';
  }
  const readerExitDateEl = document.getElementById('rbt-exit-date');
  if (readerExitDateEl) readerExitDateEl.value = '';
  loadReaderBacktests(rep.id);

  document.querySelectorAll('#report-tbody tr').forEach(tr => {
    tr.classList.toggle('active-row', parseInt(tr.dataset.id) === rep.id);
  });
}

function closeReportReader() {
  S.activeReport = null;
  S.readerView = 'report';
  const reader = document.getElementById('report-reader');
  if (reader) reader.classList.add('hidden');
  document.querySelectorAll('#report-tbody tr').forEach(tr => tr.classList.remove('active-row'));
}

async function loadReaderBacktests(reportId) {
  const el = document.getElementById('reader-backtests');
  if (!el) return;
  try {
    const report = await GET('/reports/' + reportId);
    const rows = (report && report.backtests) || [];
    if (!rows.length) { el.innerHTML = '<div class="muted">暂无回测记录</div>'; return; }
    el.innerHTML = rows.map(r => {
      const ret = r.return_pct != null ? (r.return_pct > 0 ? '+' : '') + r.return_pct.toFixed(2) + '%' : '—';
      const color = r.return_pct > 0 ? 'var(--buy)' : r.return_pct < 0 ? 'var(--sell)' : '';
      return `<div class="bt-row" style="display:flex;gap:10px;padding:4px 0;font-size:13px">
        <span>${r.holding_period_type === 'trading' ? '交易' : '自然'}日</span>
        <span>${r.holding_period_value}天</span>
        <span style="font-weight:600;color:${color}">${ret}</span>
        <span class="muted">${r.status || ''}</span>
      </div>`;
    }).join('');
  } catch (e) { el.innerHTML = '<div class="muted">加载回测失败</div>'; }
}

// ─── Batch Analysis ───────────────────────────────────────────────────────────
async function runBatchAnalysis() {
  const selectedCodes = [...S.analysisSelectedStocks];
  if (!selectedCodes.length) { toast('请先选中至少一只股票', 'error'); return; }
  const promptId = document.getElementById('launch-prompt').value;
  const cutoff = document.getElementById('launch-cutoff').value;
  if (!promptId) { toast('请选择提示词版本', 'error'); return; }
  const stockIds = S.stocks.filter(s => selectedCodes.includes(s.code)).map(s => s.id);
  const extra = S.analysisStocks.filter(s => selectedCodes.includes(s.code) && s.id);
  const allIds = [...new Set([...stockIds, ...extra.map(s => s.id)])];
  if (!allIds.length) { toast('所选股票未找到可分析的 stock_id，请重新从已有清单加载', 'error'); return; }
  const cap = S.maxBatchAnalyzeStocks;
  if (cap != null && allIds.length > cap) {
    toast(`批量分析最多允许 ${cap} 只股票（可在 .env 中调整 MAX_BATCH_ANALYZE_STOCKS；留空为不限制）`, 'error');
    return;
  }

  const btn = document.getElementById('run-batch-btn');
  if (btn) { btn.disabled = true; }
  try {
    const batch = await POST('/analyze/batch', {
      prompt_version_id: parseInt(promptId),
      stock_ids: allIds,
      analysis_cutoff: cutoff || null,
    });
    S.activeBatchId = batch.id;
    S.activeBatchStatus = batch.status;
    toast(`批量任务已启动 #${batch.id}`);
    if (batch.batch_hint) toast(batch.batch_hint);
    updateBatchStopButtons(batch);
    startBatchPolling();
    await refreshBatchMonitor();
  } catch (e) {
    toast('批量启动失败：' + e.message, 'error');
  } finally {
    if (btn) btn.disabled = false;
  }
}

function startBatchPolling() {
  if (S.batchPoller) clearInterval(S.batchPoller);
  S.batchPoller = setInterval(() => { refreshBatchMonitor(); }, 3000);
}

/** 运行中 / 排队 / 正在停止 时显示停止按钮（与 HTML 初始 hidden 配合）。 */
function updateBatchStopButtons(active) {
  const toolbarBtn = document.getElementById('stop-batch-btn');
  const liveBtn = document.getElementById('batch-live-stop-btn');
  const canStop = active && ['pending', 'running', 'stopping'].includes(active.status);
  [toolbarBtn, liveBtn].forEach((btn) => {
    if (!btn) return;
    if (canStop) {
      btn.classList.remove('hidden');
      const stopping = active.status === 'stopping' || active.stop_requested;
      btn.disabled = stopping;
      if (btn.id === 'stop-batch-btn') {
        btn.textContent = stopping ? '■ 停止中…' : '■ 停止';
      } else {
        btn.textContent = stopping ? '停止中…' : '停止';
      }
    } else {
      btn.classList.add('hidden');
      btn.disabled = false;
      if (btn.id === 'stop-batch-btn') btn.textContent = '■ 停止';
      else btn.textContent = '停止';
    }
  });
}

function stopBatchPolling() {
  if (!S.batchPoller) return;
  clearInterval(S.batchPoller);
  S.batchPoller = null;
}

async function refreshBatchMonitor() {
  const statusEl = document.getElementById('batch-status');
  const metaEl = document.getElementById('batch-live-meta');
  const bodyEl = document.getElementById('batch-live-body');
  if (!metaEl || !bodyEl) return;

  const batches = await GET('/batches');
  const tracked = S.activeBatchId ? (batches || []).find(b => b.id === S.activeBatchId) : null;
  const active = tracked || (batches || []).find(b => ['pending', 'running', 'stopping'].includes(b.status))
    || (batches || []).find(b => ['completed', 'failed', 'stopped'].includes(b.status));
  if (!active) {
    if (statusEl) statusEl.classList.add('hidden');
    metaEl.textContent = '无运行中任务';
    S.activeBatchId = null;
    S.batchReports = [];
    renderBatchLiveTable();
    updateBatchStopButtons(null);
    stopBatchPolling();
    return;
  }

  S.activeBatchId = active.id;
  S.activeBatchStatus = active.status;
  updateBatchStopButtons(active);
  if (statusEl) {
    statusEl.classList.remove('hidden');
    statusEl.textContent = `批量#${active.id} ${active.completed_count}/${active.total_count}`;
  }
  metaEl.textContent = `#${active.id} ${active.status}  ✓${active.success_count} ✗${active.failed_count}  当前:${active.current_stock_code || '-'}${active.completed_count === active.total_count ? '  已完成收尾' : ''}`;

  const reports = await GET('/batches/' + active.id + '/reports');
  S.batchReports = reports || [];
  renderBatchLiveTable();

  const finished = ['completed', 'stopped', 'failed'].includes(active.status) || (active.total_count > 0 && active.completed_count >= active.total_count);
  if (finished) {
    stopBatchPolling();
    updateBatchStopButtons(null);
    const latest = await GET('/reports?limit=500');
    S.reports = latest || [];
    renderReportTable();
    if (statusEl) statusEl.textContent = `批量#${active.id} 已完成 ${active.completed_count}/${active.total_count}`;
  }
}

function renderBatchLiveTable() {
  const tbody = document.getElementById('batch-live-body');
  if (!tbody) return;
  if (!S.batchReports.length) {
    tbody.innerHTML = '<tr><td colspan="6" class="muted center">暂无明细</td></tr>';
    return;
  }
  tbody.innerHTML = S.batchReports.map(r => `
    <tr data-rid="${r.id}" style="cursor:pointer">
      <td>${r.stock_code || '-'}</td>
      <td>${escHtml(r.stock_name || '-')}</td>
      <td><span class="badge ${r.status || ''}">${r.status || '-'}</span></td>
      <td><span class="badge signal-${r.signal}">${r.signal || '-'}</span></td>
      <td>${r.composite_score != null ? r.composite_score : '-'}</td>
      <td style="white-space:nowrap">
        <button class="sm-btn batch-open-report" data-rid="${r.id}">报告</button>
        <button class="sm-btn batch-open-market" data-rid="${r.id}">行情</button>
      </td>
    </tr>
  `).join('');

  const openBatchReport = async (rid, view) => {
    let rep = S.reports.find(x => x.id === rid) || S.batchReports.find(x => x.id === rid);
    if (!rep || !rep.raw_report || !rep.market_snapshot) rep = await GET('/reports/' + rid);
    if (rep) {
      if (!S.reports.find(x => x.id === rid)) S.reports.unshift(rep);
      openReportReader(rep, view);
    }
  };

  tbody.querySelectorAll('.batch-open-report').forEach(btn => {
    btn.addEventListener('click', async (e) => {
      e.stopPropagation();
      await openBatchReport(parseInt(btn.dataset.rid), 'report');
    });
  });

  tbody.querySelectorAll('.batch-open-market').forEach(btn => {
    btn.addEventListener('click', async (e) => {
      e.stopPropagation();
      await openBatchReport(parseInt(btn.dataset.rid), 'market');
    });
  });
}

// ─── Prompt Manager Modal ─────────────────────────────────────────────────────
function openPromptManager() {
  renderPromptManagerList();
  openModal('modal-prompts');
}

function renderPromptManagerList() {
  const el = document.getElementById('prompt-manager-list');
  if (!el) return;
  const q = (document.getElementById('prompt-search')?.value || '').toLowerCase();
  const statusFilter = document.getElementById('prompt-status-filter')?.value || '';
  let prompts = S.prompts;
  if (q) prompts = prompts.filter(p =>
    (p.version || '').toLowerCase().includes(q) || (p.name || '').toLowerCase().includes(q));
  if (statusFilter) prompts = prompts.filter(p => p.status === statusFilter);

  if (!prompts.length) { el.innerHTML = '<div class="empty-state">无匹配提示词</div>'; return; }
  el.innerHTML = prompts.map(p => `
    <div class="prompt-item" data-pid="${p.id}">
      <div class="prompt-item-left">
        <div class="prompt-item-version">${escHtml(p.version)}${p.is_active ? ' ⭐' : ''}</div>
        <div class="prompt-item-name">${escHtml(p.name || '—')}</div>
      </div>
      <span class="badge ${p.status || ''} prompt-item-badge">${p.status || ''}</span>
    </div>`).join('');

  el.querySelectorAll('.prompt-item').forEach(item => {
    item.addEventListener('click', () => {
      el.querySelectorAll('.prompt-item').forEach(x => x.classList.remove('selected'));
      item.classList.add('selected');
      renderPromptEditorPanel(parseInt(item.dataset.pid));
    });
  });
}

function renderPromptEditorPanel(id) {
  const p = id ? S.prompts.find(x => x.id === id) : null;
  const panel = document.getElementById('prompt-editor-panel');
  if (!panel) return;

  panel.innerHTML = `
    <div class="prompt-form-grid">
      <div>
        <label>版本号</label><input id="pe-version" value="${escHtml(p?.version || '')}">
        <label>名称</label><input id="pe-name" value="${escHtml(p?.name || '')}">
        <label>模型</label><input id="pe-model" value="${escHtml(p?.model_name || 'deepseek-chat')}">
        <label>temperature</label><input id="pe-temp" type="number" step="0.1" min="0" max="2" value="${p?.temperature ?? 0.2}">
        <label>top_p</label><input id="pe-topp" type="number" step="0.1" min="0" max="1" value="${p?.top_p ?? 1}">
        <div class="muted small" style="margin:-4px 0 8px">top_p 表示抽样范围。1 代表基本不裁剪候选词，越低越保守；通常与 temperature 二选一微调，默认保持 1 即可。</div>
        <label>max_tokens</label><input id="pe-tokens" type="number" step="1" value="${p?.max_tokens ?? 8192}">
        <label style="display:flex;align-items:center;gap:6px;margin-top:8px">
          <input type="checkbox" id="pe-web-search" ${p?.web_search !== false ? 'checked' : ''}> 开启 web_search
        </label>
        <label style="display:flex;align-items:center;gap:6px;margin-top:8px">
          <input type="checkbox" id="pe-deep-think" ${p?.deep_think !== false ? 'checked' : ''}> 开启 deep_think
        </label>
        <label>状态</label>
        <select id="pe-status">
          <option value="draft" ${p?.status==='draft'?'selected':''}>draft</option>
          <option value="active" ${p?.status==='active'?'selected':''}>active</option>
          <option value="archived" ${p?.status==='archived'?'selected':''}>archived</option>
        </select>
        <label style="display:flex;align-items:center;gap:6px;margin-top:8px">
          <input type="checkbox" id="pe-active" ${p?.is_active?'checked':''}> 设为当前启用版本
        </label>
        <input type="hidden" id="pe-id" value="${p?.id || ''}">
      </div>
      <div>
        <label>提示词模板</label>
        <textarea id="pe-template" rows="22" style="width:100%;padding:8px;border:1px solid var(--border);border-radius:6px;resize:vertical;font-family:monospace;font-size:12px">${escHtml(p?.template || '')}</textarea>
      </div>
    </div>
    <div style="display:flex;justify-content:flex-end;gap:8px;margin-top:12px">
      ${p ? `<button class="btn danger sm-btn" id="pe-archive-btn" style="margin-right:auto">归档</button>` : ''}
      ${p ? `<button class="btn danger sm-btn" id="pe-delete-btn">删除</button>` : ''}
      <button class="btn primary" id="save-prompt-btn">保存</button>
    </div>`;

  document.getElementById('save-prompt-btn').addEventListener('click', savePrompt);
  if (p) {
    document.getElementById('pe-archive-btn').addEventListener('click', async () => {
      if (!confirm('确认归档此版本？')) return;
      try {
        await POST('/prompts/' + p.id + '/archive');
        S.prompts = await GET('/prompts') || [];
        renderPromptManagerList();
        panel.innerHTML = '<div class="empty-state" style="padding:40px 0">版本已归档，请选择其他版本</div>';
        populatePromptSelects(); populateAnalysisListSelect();
        toast('已归档');
      } catch(e) { toast('归档失败：' + e.message, 'error'); }
    });
    document.getElementById('pe-delete-btn').addEventListener('click', async () => {
      if (!confirm('确认删除此提示词版本？已绑定报告/批次的版本不可删除。')) return;
      try {
        await DEL('/prompts/' + p.id);
        S.prompts = await GET('/prompts') || [];
        renderPromptManagerList();
        panel.innerHTML = '<div class="empty-state" style="padding:40px 0">版本已删除，请选择其他版本</div>';
        populatePromptSelects();
        populateAnalysisListSelect();
        toast('提示词已删除');
      } catch (e) {
        toast('删除失败：' + e.message, 'error');
      }
    });
  }
}

async function savePrompt() {
  const id = document.getElementById('pe-id')?.value;
  const tempRaw = parseFloat(String(document.getElementById('pe-temp')?.value ?? '').trim());
  const topPRaw = parseFloat(String(document.getElementById('pe-topp')?.value ?? '').trim());
  const tokensRaw = parseInt(String(document.getElementById('pe-tokens')?.value ?? '').trim(), 10);
  const body = {
    version: document.getElementById('pe-version')?.value || '',
    name: document.getElementById('pe-name')?.value || '',
    model_name: document.getElementById('pe-model')?.value || 'deepseek-chat',
    temperature: Number.isFinite(tempRaw) ? tempRaw : 0.2,
    top_p: Number.isFinite(topPRaw) ? topPRaw : 1,
    max_tokens: Number.isFinite(tokensRaw) ? tokensRaw : 8192,
    web_search: document.getElementById('pe-web-search')?.checked ?? true,
    deep_think: document.getElementById('pe-deep-think')?.checked ?? true,
    status: document.getElementById('pe-status')?.value || 'draft',
    is_active: document.getElementById('pe-active')?.checked || false,
    template: document.getElementById('pe-template')?.value || '',
  };
  try {
    if (id) await api('PUT', '/prompts/' + id, body);
    else await POST('/prompts', body);
    S.prompts = await GET('/prompts') || [];
    renderPromptManagerList();
    populatePromptSelects();
    populateAnalysisListSelect();
    toast('提示词已保存');
  } catch (e) { toast('保存失败：' + e.message, 'error'); }
}

// ─── Smart Import Modal ───────────────────────────────────────────────────────
async function openImportModal(target = 'lists') {
  S.importTarget = target;
  S.importFileRows = [];
  S.importSelectedFile = null;

  // Populate list select
  const listSel = document.getElementById('import-list-select');
  if (listSel) {
    listSel.innerHTML = '<option value="">-- 不加入清单 --</option>' +
      S.stockLists.map(l => `<option value="${l.id}">${escHtml(l.name)}</option>`).join('');
  }

  // Reset preview
  const preview = document.getElementById('import-file-preview');
  if (preview) preview.style.display = 'none';
  document.getElementById('import-text').value = '';

  // Switch to files tab and load
  switchImportTab('files');
  loadImportFileList();
  openModal('modal-import');
}

async function loadImportFileList() {
  const container = document.getElementById('import-file-list');
  if (!container) return;
  container.innerHTML = '<div class="empty-state">加载中…</div>';
  try {
    const files = await fetch('/api/files/batch-results').then(r => r.json());
    if (!files || !files.length) {
      container.innerHTML = '<div class="empty-state">data/batch_results/ 中暂无文件。运行批量分析后会自动生成。</div>';
      return;
    }
    container.innerHTML = files.map(f => `
      <div class="file-list-item" data-filename="${escHtml(f.filename)}">
        <span class="file-name">${escHtml(f.filename)}</span>
        <span class="file-meta">${f.size_kb}KB · ${f.modified}</span>
      </div>`).join('');
    container.querySelectorAll('.file-list-item').forEach(item => {
      item.addEventListener('click', () => {
        container.querySelectorAll('.file-list-item').forEach(x => x.classList.remove('selected'));
        item.classList.add('selected');
        selectImportFile(item.dataset.filename);
      });
    });
  } catch (e) {
    container.innerHTML = '<div class="empty-state">加载失败：' + escHtml(e.message) + '</div>';
  }
}

async function selectImportFile(filename) {
  S.importSelectedFile = filename;
  const nameEl = document.getElementById('import-file-preview-name');
  const preview = document.getElementById('import-file-preview');
  if (nameEl) nameEl.textContent = filename;
  if (preview) preview.style.display = '';

  try {
    const text = await fetch('/api/files/batch-results/' + encodeURIComponent(filename)).then(r => r.text());
    const rows = parseResultCsvRows(text);
    S.importFileRows = rows;
    renderImportPreviewTable(rows);
  } catch (e) { toast('读取文件失败：' + e.message, 'error'); }
}

function renderImportPreviewTable(rows) {
  const q = (document.getElementById('import-preview-search')?.value || '').toLowerCase();
  let filtered = rows;
  if (q) filtered = rows.filter(r => r.symbol.toLowerCase().includes(q) || (r.name || '').toLowerCase().includes(q));

  const tbody = document.getElementById('import-preview-tbody');
  if (!tbody) return;
  tbody.innerHTML = filtered.map(r => `
    <tr>
      <td><input type="checkbox" class="iprev-chk" data-sym="${r.symbol}" checked></td>
      <td>${r.symbol}</td>
      <td>${escHtml(r.name || '')}</td>
      <td>${r.composite_score ?? '—'}</td>
    </tr>`).join('');
}

function switchImportTab(tab) {
  document.querySelectorAll('[data-import-tab]').forEach(b => {
    b.classList.toggle('active', b.dataset.importTab === tab);
  });
  const tabs = ['files', 'upload', 'text'];
  tabs.forEach(t => {
    const el = document.getElementById('import-tab-' + t);
    if (el) el.classList.toggle('hidden', t !== tab);
  });
}

async function doImport() {
  let stocksToAdd = [];
  const activeTab = document.querySelector('[data-import-tab].active')?.dataset.importTab || 'text';

  if (activeTab === 'files') {
    // Get selected from preview table
    const checked = document.querySelectorAll('.iprev-chk:checked');
    if (checked.length) {
      const syms = new Set([...checked].map(c => c.dataset.sym));
      stocksToAdd = S.importFileRows.filter(r => syms.has(r.symbol)).map(r => ({ code: r.symbol, name: r.name || null }));
    } else {
      stocksToAdd = S.importFileRows.map(r => ({ code: r.symbol, name: r.name || null }));
    }
  } else if (activeTab === 'upload') {
    const text = document.getElementById('import-text').value.trim();
    stocksToAdd = parseTextToStocks(text);
  } else {
    const text = document.getElementById('import-text').value.trim();
    stocksToAdd = parseTextToStocks(text);
  }

  if (!stocksToAdd.length) { toast('未解析到有效股票', 'error'); return; }

  // If target is analysis, just load into analysis panel without importing to DB
  if (S.importTarget === 'analysis') {
    const stocks = stocksToAdd.map(s => ({ code: s.code, name: s.name || '', id: null }));
    S.analysisStocks = stocks;
    S.analysisSelectedStocks = new Set(stocks.map(s => s.code));
    renderAnalysisStockList();
    closeModal('modal-import');
    toast(`已加载 ${stocks.length} 只股票到分析列表`);
    return;
  }

  const listId = document.getElementById('import-list-select')?.value || '';
  const listName = document.getElementById('import-list-name')?.value.trim() || '';

  const btn = document.getElementById('do-import-btn');
  if (btn) { btn.disabled = true; btn.textContent = '导入中…'; }
  try {
    const content = stocksToAdd.map(s => s.code + (s.name ? ',' + s.name : '')).join('\n');
    const result = await POST('/stocks/import-text', {
      content,
      list_name: listName || null,
      list_id: listId ? parseInt(listId) : null,
      append_to_list: !!listId && !listName,
    });

    const [freshStocks, freshLists] = await Promise.all([GET('/stocks?limit=2000'), GET('/stock-lists')]);
    S.stocks = freshStocks || [];
    S.stockLists = freshLists || [];
    renderStockListNav();
    renderStocksTable();
    populateAnalysisListSelect();
    closeModal('modal-import');
    const listMsg = result.added_to_list != null ? `，清单新增 ${result.added_to_list} 只` : '';
    toast(`导入完成：${result.created || 0} 新增, ${result.total} 总计${listMsg}`);
  } catch (e) {
    toast('导入失败：' + e.message, 'error');
  } finally {
    if (btn) { btn.disabled = false; btn.textContent = '导入'; }
  }
}

function parseTextToStocks(text) {
  if (!text) return [];
  const rows = parseResultCsvRows(text);
  if (rows.length) return rows.map(r => ({ code: r.symbol, name: r.name || null }));
  // Fallback: line-by-line
  return text.split('\n').map(l => l.trim()).filter(Boolean).map(line => {
    const parts = line.split(/[,\t，]/);
    const code = (parts[0] || '').trim();
    const name = (parts[1] || '').trim();
    return code ? { code, name: name || null } : null;
  }).filter(Boolean);
}

function parseResultCsvRows(text) {
  const lines = (text || '').split('\n').map(l => l.trim()).filter(Boolean);
  if (!lines.length) return [];
  const header = lines[0].split(',').map(x => x.trim().toLowerCase().replace(/"/g,''));
  const symIdx = header.findIndex(h => ['symbol','stock_code','code','证券代码','代码'].includes(h));
  const nameIdx = header.findIndex(h => ['name','stock_name','证券名称','名称'].includes(h));
  const scoreIdx = header.findIndex(h => ['composite_score','score','评分'].includes(h));
  if (symIdx < 0) return [];
  const rows = [];
  for (const line of lines.slice(1)) {
    const cols = line.split(',');
    const code = (cols[symIdx] || '').trim().replace(/"/g,'');
    if (!code) continue;
    rows.push({
      symbol: code,
      name: nameIdx >= 0 ? (cols[nameIdx] || '').trim().replace(/"/g,'') : '',
      composite_score: scoreIdx >= 0 ? Number(cols[scoreIdx]) : null,
    });
  }
  const seen = new Set();
  return rows.filter(r => { if (seen.has(r.symbol)) return false; seen.add(r.symbol); return true; });
}

// ─── New List / Add to List / Save as List ────────────────────────────────────
async function doNewList() {
  const name = document.getElementById('new-list-name').value.trim();
  const desc = document.getElementById('new-list-desc').value.trim();
  if (!name) { toast('请输入列表名称', 'error'); return; }
  try {
    const lst = await POST('/stock-lists', { name, description: desc });
    S.stockLists.push(lst);
    renderStockListNav();
    populateAnalysisListSelect();
    closeModal('modal-new-list');
    toast('列表已创建');
  } catch (e) { toast('创建失败：' + e.message, 'error'); }
}

function openAddToListModal() {
  if (!S.selectedStocks.size) { toast('请先选中股票', 'error'); return; }
  if (!S.stockLists.length) { toast('请先创建清单', 'error'); return; }
  const opts = document.getElementById('add-list-options');
  opts.innerHTML = S.stockLists.map(l => `
    <div style="padding:8px 4px;display:flex;align-items:center;gap:8px">
      <input type="radio" name="add-lst" value="${l.id}" id="alo-${l.id}" ${String(S.activeListId) === String(l.id) ? 'checked' : ''}>
      <label for="alo-${l.id}" style="cursor:pointer;margin:0">${escHtml(l.name)}</label>
    </div>`).join('');
  openModal('modal-add-list');
}

async function doAddToList() {
  const sel = document.querySelector('#add-list-options input[name=add-lst]:checked');
  if (!sel) { toast('请选择列表', 'error'); return; }
  const lstId = sel.value;
  const ids = [...new Set(
    S.stocks
      .filter(s => S.selectedStocks.has(s.code))
      .map(s => s.id)
      .filter(id => Number.isInteger(id) && id > 0)
  )];
  if (!ids.length) { toast('未找到可加入清单的股票', 'error'); return; }

  const btn = document.getElementById('do-add-list-btn');
  if (btn) { btn.disabled = true; btn.textContent = '加入中…'; }
  try {
    const result = await POST('/stock-lists/' + lstId + '/stocks', { stock_ids: ids });
    const lists = await GET('/stock-lists');
    S.stockLists = lists || [];
    S.selectedStocks.clear();
    renderStockListNav();
    renderStocksTable();
    populateAnalysisListSelect();
    closeModal('modal-add-list');
    toast(`已加入清单（新增 ${result?.added ?? 0} 只）`);
  } catch (e) { toast('操作失败：' + e.message, 'error'); }
  finally {
    if (btn) { btn.disabled = false; btn.textContent = '确认加入'; }
  }
}

async function doSaveAsList() {
  const name = document.getElementById('save-list-name').value.trim();
  if (!name) { toast('请输入列表名称', 'error'); return; }
  const filtered = filterReports(S.reports);
  const codes = [...new Set(filtered.map(r => r.stock_code))];
  const ids = S.stocks.filter(s => codes.includes(s.code)).map(s => s.id);
  try {
    const lst = await POST('/stock-lists', { name });
    if (ids.length) await POST('/stock-lists/' + lst.id + '/stocks', { stock_ids: ids });
    S.stockLists.push(lst);
    renderStockListNav();
    populateAnalysisListSelect();
    closeModal('modal-save-list');
    toast('已保存为列表：' + name);
  } catch (e) { toast('保存失败：' + e.message, 'error'); }
}

// ─── Filter from reports ──────────────────────────────────────────────────────
async function doFilterFromReports() {
  const signal = document.getElementById('fr-signal')?.value || '';
  const minScore = parseFloat(document.getElementById('fr-min-score')?.value || '0');
  const resultFilename = document.getElementById('fr-result-file')?.value || '';
  const listName = document.getElementById('fr-list-name')?.value.trim() || '';
  if (!listName) { toast('请输入清单名称', 'error'); return; }
  if (!resultFilename) { toast('请先选择一个批量结果 CSV', 'error'); return; }
  try {
    const result = await POST('/stock-lists/filter-from-reports', {
      name: listName,
      signal: signal || null,
      min_score: minScore > 0 ? minScore : null,
      result_filename: resultFilename,
    });
    S.stockLists = await GET('/stock-lists') || [];
    renderStockListNav();
    populateAnalysisListSelect();
    closeModal('modal-filter-reports');
    toast(`已从 ${resultFilename} 生成清单，包含 ${result.stock_count || 0} 只股票`);
  } catch (e) { toast('操作失败：' + e.message, 'error'); }
}

// ─── Export ───────────────────────────────────────────────────────────────────
async function exportReports() {
  const filtered = filterReports(S.reports);
  const ids = filtered.map(r => r.id);
  if (!ids.length) { toast('无可导出报告', 'error'); return; }
  try {
    const blob = await api('POST', '/reports/export-csv', { report_ids: ids }, { blob: true });
    if (!blob) { toast('导出失败', 'error'); return; }
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a'); a.href = url; a.download = 'reports.csv';
    a.click(); URL.revokeObjectURL(url);
  } catch (e) { toast('导出失败：' + e.message, 'error'); }
}

// ─── Backtest Page ─────────────────────────────────────────────────────────────
function renderBtPage() {
  populatePromptSelects();
}

function btNormalizeCandidate(report, sourceTag = 'db') {
  return {
    report_id: report?.id ?? null,
    stock_code: report?.stock_code || '—',
    stock_name: report?.stock_name || report?.name || '—',
    signal: report?.signal || '—',
    composite_score: report?.composite_score,
    prompt_version: report?.prompt_version || '—',
    generated_at: report?.generated_at || '',
    status: report?.status || 'resolved',
    source_tag: sourceTag,
  };
}

function btSetCandidates(candidates, append = false) {
  const merged = append ? [...S.btReports, ...candidates] : [...candidates];
  const byKey = new Map();
  merged.forEach(item => {
    const key = item.report_id ? `rid:${item.report_id}` : `code:${item.stock_code}`;
    const old = byKey.get(key);
    if (!old) {
      byKey.set(key, item);
      return;
    }
    const oldTs = Date.parse(old.generated_at || '') || 0;
    const newTs = Date.parse(item.generated_at || '') || 0;
    if (newTs >= oldTs) byKey.set(key, item);
  });
  S.btReports = [...byKey.values()];

  const validIds = new Set(S.btReports.map(item => item.report_id).filter(Boolean));
  S.btSelectedReports = new Set([...S.btSelectedReports].filter(id => validIds.has(id)));
  renderBtReportList();
}

function btGetFilteredSortedCandidates() {
  const q = (document.getElementById('bt-search')?.value || '').toLowerCase().trim();
  const col = S.btSortCol;
  const dir = S.btSortDir === 'asc' ? 1 : -1;

  let rows = [...S.btReports];
  if (q) {
    rows = rows.filter(r =>
      String(r.stock_code || '').toLowerCase().includes(q)
      || String(r.stock_name || '').toLowerCase().includes(q)
      || String(r.prompt_version || '').toLowerCase().includes(q)
    );
  }

  rows.sort((a, b) => {
    if (col === 'generated_at') {
      const va = Date.parse(a.generated_at || '') || 0;
      const vb = Date.parse(b.generated_at || '') || 0;
      return va < vb ? -dir : va > vb ? dir : 0;
    }
    if (col === 'composite_score') {
      const va = Number.isFinite(Number(a.composite_score)) ? Number(a.composite_score) : -1;
      const vb = Number.isFinite(Number(b.composite_score)) ? Number(b.composite_score) : -1;
      return va < vb ? -dir : va > vb ? dir : 0;
    }
    const va = String(a[col] ?? '');
    const vb = String(b[col] ?? '');
    return va.localeCompare(vb, 'zh-Hans-CN') * dir;
  });

  return rows;
}

function btUpdateSelectionLabel(extraInfo = '') {
  const text = `${S.btSelectedReports.size} 条已选${extraInfo ? `（${extraInfo}）` : ''}`;
  const el = document.getElementById('bt-sel-count');
  if (el) el.textContent = text;
}

async function btLoadReports() {
  const signal = document.getElementById('bt-f-signal').value;
  const minScore = document.getElementById('bt-f-min-score').value;
  const promptId = document.getElementById('bt-f-prompt').value;
  let params = '/reports?limit=500';
  if (signal) params += '&signal=' + encodeURIComponent(signal);
  if (minScore) params += '&min_score=' + minScore;
  if (promptId) params += '&prompt_version_id=' + promptId;
  try {
    const data = await GET(params);
    const candidates = (data || []).map(item => btNormalizeCandidate(item, 'db'));
    btSetCandidates(candidates, false);
    S.btSelectedReports.clear();
    renderBtReportList();
    const total = (data || []).length;
    const deduped = S.btReports.length;
    btUpdateSelectionLabel(deduped < total ? `已对同一股票取最新报告，${total} -> ${deduped} 只` : '');
  } catch (e) { toast('加载失败：' + e.message, 'error'); }
}

function renderBtReportList() {
  const tbody = document.getElementById('bt-report-tbody');
  if (!tbody) return;
  const rows = btGetFilteredSortedCandidates();
  if (!rows.length) {
    tbody.innerHTML = '<tr><td colspan="8" class="muted center">无匹配报告</td></tr>';
    return;
  }
  tbody.innerHTML = rows.map(r => {
    const checked = r.report_id ? S.btSelectedReports.has(r.report_id) : false;
    const unresolved = !r.report_id;
    return `<tr class="${checked ? 'bt-row-selected' : ''}">
      <td><input type="checkbox" class="bt-rep-chk" data-rid="${r.report_id || ''}" ${checked ? 'checked' : ''} ${unresolved ? 'disabled' : ''}></td>
      <td><b>${escHtml(r.stock_code || '—')}</b></td>
      <td>${escHtml(r.stock_name || '—')}</td>
      <td><span class="badge signal-${r.signal}">${r.signal || '—'}</span></td>
      <td>${r.composite_score != null ? r.composite_score : '—'}</td>
      <td>${escHtml(r.prompt_version || '—')}</td>
      <td>${fmtDate(r.generated_at || '')}</td>
      <td style="white-space:nowrap">${r.report_id ? `<button class="sm-btn bt-open-report" data-rid="${r.report_id}">报告</button>` : '<span class="muted">未匹配report_id</span>'}</td>
    </tr>`;
  }).join('');

  tbody.querySelectorAll('.bt-rep-chk').forEach(chk => {
    chk.addEventListener('change', () => {
      const rid = parseInt(chk.dataset.rid);
      if (!rid) return;
      chk.checked ? S.btSelectedReports.add(rid) : S.btSelectedReports.delete(rid);
      btUpdateSelectionLabel();
      renderBtReportList();
    });
  });

  tbody.querySelectorAll('.bt-open-report').forEach(btn => {
    btn.addEventListener('click', async (e) => {
      e.stopPropagation();
      const rid = parseInt(btn.dataset.rid);
      let rep = S.reports.find(x => x.id === rid);
      if (!rep || !rep.raw_report) rep = await GET('/reports/' + rid);
      navigate('analysis');
      if (rep) openReportReader(rep, 'report');
    });
  });
}

async function btParseCsvCandidates() {
  const text = document.getElementById('bt-csv-text').value.trim();
  const preview = document.getElementById('bt-csv-preview');
  if (!text) {
    preview.innerHTML = '<p class="muted">请先粘贴 CSV 内容</p>';
    return;
  }

  const lines = text.split('\n').map(line => line.trim()).filter(Boolean);
  if (lines.length < 2) {
    preview.innerHTML = '<p class="muted">CSV 至少需要表头 + 1 行数据</p>';
    return;
  }

  const header = lines[0].split(',').map(h => h.trim().toLowerCase());
  const ridIdx = header.findIndex(h => h === 'report_id' || h === '报告编号');
  const codeIdx = header.findIndex(h => ['symbol', 'stock_code', 'code', '代码'].includes(h));
  const nameIdx = header.findIndex(h => ['name', 'stock_name', '名称'].includes(h));

  const rows = lines.slice(1).map(line => line.split(',').map(x => x.trim()));
  const candidates = [];

  const reportData = await GET('/reports?limit=500');
  const byId = new Map((reportData || []).map(item => [item.id, item]));
  const byCode = new Map();
  (reportData || []).forEach(item => {
    const code = item.stock_code;
    const old = byCode.get(code);
    if (!old || item.id > old.id) byCode.set(code, item);
  });

  for (const cols of rows) {
    const rid = ridIdx >= 0 ? parseInt(cols[ridIdx]) : NaN;
    const code = codeIdx >= 0 ? (cols[codeIdx] || '') : '';
    const csvName = nameIdx >= 0 ? (cols[nameIdx] || '') : '';

    let resolved = null;
    if (!Number.isNaN(rid) && byId.has(rid)) {
      resolved = byId.get(rid);
    } else if (code && byCode.has(code)) {
      resolved = byCode.get(code);
    }

    if (resolved) {
      candidates.push(btNormalizeCandidate(resolved, 'csv'));
    } else {
      candidates.push({
        report_id: null,
        stock_code: code || '—',
        stock_name: csvName || '—',
        signal: '—',
        composite_score: null,
        prompt_version: '—',
        generated_at: '',
        status: 'unresolved',
        source_tag: 'csv',
      });
    }
  }

  btSetCandidates(candidates, false);
  S.btSelectedReports.clear();
  S.btSource = 'db';
  document.querySelectorAll('[data-bt-src]').forEach(x => x.classList.remove('active'));
  document.querySelector('[data-bt-src="db"]')?.classList.add('active');
  document.getElementById('bt-src-db')?.classList.remove('hidden');
  document.getElementById('bt-src-csv')?.classList.add('hidden');
  renderBtReportList();

  const resolved = candidates.filter(item => item.report_id).length;
  const unresolved = candidates.length - resolved;
  preview.innerHTML = `<p class="muted">✓ 已解析 ${candidates.length} 行，匹配报告 ${resolved} 行${unresolved ? `，未匹配 ${unresolved} 行` : ''}</p>`;
  btUpdateSelectionLabel(unresolved ? `部分 CSV 行未匹配到报告，无法勾选` : '');
}

async function runBatchBacktest() {
  if (!S.btSelectedReports.size) { toast('请在上方表格中勾选至少一条报告', 'error'); return; }
  const mode = document.getElementById('bt-mode').value;
  const nDays = parseInt(document.getElementById('bt-n-days').value);
  const benchmarkCode = document.getElementById('bt-benchmark-code')?.value || '';
  const buyTradeDate = document.getElementById('bt-buy-date')?.value || null;
  const exitTradeDate = mode === 'fixed' ? (document.getElementById('bt-exit-date')?.value || null) : null;

  if (mode === 'fixed' && !exitTradeDate) {
    toast('选择“指定日期卖出”时必须填写固定卖出日', 'error');
    return;
  }

  S.btWeightMode = document.getElementById('bt-weight-mode')?.value || 'equal';
  S.btCapital = parseFloat(document.getElementById('bt-capital')?.value || '100000');

  const reportIds = [...S.btSelectedReports];

  S.btRunning = true;
  document.getElementById('bt-progress').classList.remove('hidden');
  document.getElementById('bt-empty').style.display = 'none';
  document.getElementById('bt-progress-bar').style.width = '30%';
  document.getElementById('bt-progress-text').textContent = '回测执行中…';
  document.getElementById('run-bt-btn').disabled = true;

  try {
    const res = await POST('/backtests/run-batch', {
      report_ids: reportIds,
      holding_period_type: mode,
      holding_period_value: mode === 'fixed' ? 1 : nDays,
      benchmark_code: benchmarkCode,
      buy_trade_date: buyTradeDate,
      exit_trade_date: exitTradeDate,
      weight_mode: S.btWeightMode,
      initial_capital: S.btCapital,
    });
    document.getElementById('bt-progress-bar').style.width = '100%';
    document.getElementById('bt-progress-text').textContent = '完成';
    S.btResults = res;
    renderBtResults(res);
    toast('回测完成');
  } catch (e) {
    toast('回测失败：' + e.message, 'error');
    document.getElementById('bt-progress').classList.add('hidden');
  } finally {
    S.btRunning = false;
    document.getElementById('run-bt-btn').disabled = false;
  }
}

function renderBtResults(res) {
  const summary = document.getElementById('bt-summary');
  const money = v => v != null ? Number(v).toLocaleString() : '—';
  const pct = v => v != null ? `${Number(v).toFixed(2)}%` : '—';
  const weightLabel = res.weight_mode === 'score' ? '评分加权' : '等权';
  const posClass = v => v > 0 ? 'pos' : v < 0 ? 'neg' : '';
  const rows = res.details || [];
  const hasBenchmarkCurve = (res.curve || []).some(point => point.benchmark_value != null);

  summary.innerHTML = `
    <div class="stat-card" style="border:2px solid var(--primary)">
      <div class="stat-label">组合收益(${weightLabel})</div>
      <div class="stat-value ${posClass(res.final_return_pct)}" style="font-size:1.3rem">${pct(res.final_return_pct)}</div>
    </div>
    <div class="stat-card">
      <div class="stat-label">期末资金(元)</div>
      <div class="stat-value ${posClass((res.final_capital || 0) - (res.initial_capital || 0))}">${money(res.final_capital)}</div>
    </div>
    <div class="stat-card"><div class="stat-label">建仓日期</div><div class="stat-value" style="font-size:1rem">${res.buy_trade_date || '—'}</div></div>
    <div class="stat-card"><div class="stat-label">平仓日期</div><div class="stat-value" style="font-size:1rem">${res.exit_trade_date || '—'}</div></div>
    <div class="stat-card">
      <div class="stat-label">基准收益</div>
      <div class="stat-value ${posClass(res.benchmark_return_pct)}">${pct(res.benchmark_return_pct)}</div>
      <div class="stat-note">${hasBenchmarkCurve ? '基准曲线已加载' : '基准曲线暂无数据'}</div>
    </div>
    <div class="stat-card"><div class="stat-label">最大回撤</div><div class="stat-value ${res.max_drawdown_pct > 15 ? 'neg' : ''}">${pct(res.max_drawdown_pct)}</div></div>
  `;
  summary.classList.remove('hidden');

  renderBtChart(res.curve || [], res.benchmark_code);

  const detail = document.getElementById('bt-detail');
  if (!rows.length) { detail.innerHTML = ''; return; }
  const detailTable = `<div class="bt-detail-block">
    <div class="bt-table-title">逐笔回测明细</div>
    <div class="bt-table-wrap"><table class="data-table" style="margin-top:6px">
    <thead><tr><th>代码</th><th>名称</th><th>信号</th><th>评分</th><th>权重</th><th>买入日</th><th>卖出日</th><th>收益率</th><th>期末资金</th><th>状态</th></tr></thead>
    <tbody>${rows.map(r => {
      const ret = r.return_pct != null ? (r.return_pct > 0 ? '+' : '') + Number(r.return_pct).toFixed(2) + '%' : '—';
      const color = r.return_pct > 0 ? 'color:var(--buy)' : r.return_pct < 0 ? 'color:var(--sell)' : '';
      const wt = r.weight_pct != null ? Number(r.weight_pct).toFixed(2) + '%' : '—';
      return `<tr>
        <td>${r.stock_code}</td>
        <td>${escHtml(r.stock_name || '—')}</td>
        <td><span class="badge signal-${r.signal}">${r.signal || '—'}</span></td>
        <td>${r.composite_score != null ? r.composite_score : '—'}</td>
        <td>${wt}</td>
        <td>${r.buy_trade_date || '—'}</td>
        <td>${r.exit_trade_date || '—'}</td>
        <td style="${color};font-weight:600">${ret}</td>
        <td>${money(r.final_capital)}</td>
        <td><span class="badge ${r.status || ''}">${r.status || '—'}</span></td>
      </tr>`;
    }).join('')}</tbody></table></div>
  </div>`;

  const pnlRows = rows
    .filter(r => r.allocated_capital != null && r.final_capital != null)
    .map(r => {
      const allocated = Number(r.allocated_capital);
      const finalCapital = Number(r.final_capital);
      const pnlAmount = finalCapital - allocated;
      const contributionPct = res.initial_capital ? (pnlAmount / Number(res.initial_capital)) * 100 : null;
      return {
        ...r,
        allocated,
        finalCapital,
        pnlAmount,
        contributionPct,
      };
    })
    .sort((a, b) => b.pnlAmount - a.pnlAmount);

  const pnlTable = `<div class="bt-detail-block">
    <div class="bt-table-title">个股盈亏汇总</div>
    <div class="bt-table-wrap"><table class="data-table" style="margin-top:6px">
      <thead><tr><th>代码</th><th>名称</th><th>权重</th><th>投入资金</th><th>期末资金</th><th>盈亏金额</th><th>收益率</th><th>组合贡献</th><th>状态</th></tr></thead>
      <tbody>${pnlRows.map(r => {
        const pnlColor = r.pnlAmount > 0 ? 'color:var(--buy)' : r.pnlAmount < 0 ? 'color:var(--sell)' : '';
        const ret = r.return_pct != null ? `${r.return_pct > 0 ? '+' : ''}${Number(r.return_pct).toFixed(2)}%` : '—';
        const contrib = r.contributionPct != null ? `${r.contributionPct > 0 ? '+' : ''}${Number(r.contributionPct).toFixed(2)}%` : '—';
        return `<tr>
          <td>${r.stock_code || '—'}</td>
          <td>${escHtml(r.stock_name || '—')}</td>
          <td>${r.weight_pct != null ? Number(r.weight_pct).toFixed(2) + '%' : '—'}</td>
          <td>${money(r.allocated)}</td>
          <td>${money(r.finalCapital)}</td>
          <td style="${pnlColor};font-weight:700">${r.pnlAmount > 0 ? '+' : ''}${money(r.pnlAmount)}</td>
          <td style="${r.return_pct > 0 ? 'color:var(--buy)' : r.return_pct < 0 ? 'color:var(--sell)' : ''}">${ret}</td>
          <td style="${r.contributionPct > 0 ? 'color:var(--buy)' : r.contributionPct < 0 ? 'color:var(--sell)' : ''}">${contrib}</td>
          <td><span class="badge ${r.status || ''}">${r.status || '—'}</span></td>
        </tr>`;
      }).join('')}</tbody>
    </table></div>
  </div>`;

  detail.innerHTML = detailTable + pnlTable;
}

function renderBtChart(curve, benchmarkCode) {
  const canvas = document.getElementById('bt-chart');
  if (!curve.length) { canvas.classList.add('hidden'); return; }
  canvas.classList.remove('hidden');
  if (S.btChart) S.btChart.destroy();

  const labels = curve.map(point => point.date);
  const portfolio = curve.map(point => point.portfolio_value);
  const benchmark = curve.map(point => point.benchmark_value ?? null);
  const hasBenchmark = benchmark.some(v => v != null);

  const datasets = [
    {
      label: '组合资金曲线',
      data: portfolio,
      borderColor: 'rgba(13,148,136,1)',
      backgroundColor: 'rgba(13,148,136,0.12)',
      tension: 0.22,
      fill: false,
      borderWidth: 2.4,
      pointRadius: 0,
      pointHoverRadius: 3,
      cubicInterpolationMode: 'monotone',
    },
  ];

  if (hasBenchmark) {
    datasets.push({
      label: benchmarkCode ? `基准曲线(${benchmarkCode})` : '基准曲线',
      data: benchmark,
      borderColor: 'rgba(245,158,11,1)',
      backgroundColor: 'rgba(245,158,11,0.12)',
      tension: 0.22,
      fill: false,
      borderWidth: 2.1,
      pointRadius: 0,
      pointHoverRadius: 3,
      borderDash: [6, 4],
      spanGaps: true,
      cubicInterpolationMode: 'monotone',
    });
  }

  S.btChart = new Chart(canvas, {
    type: 'line',
    data: {
      labels,
      datasets,
    },
    options: {
      responsive: true,
      maintainAspectRatio: true,
      devicePixelRatio: Math.min((window.devicePixelRatio || 1) * 1.25, 3),
      plugins: {
        legend: { display: true, labels: { usePointStyle: true, boxWidth: 8 } },
        tooltip: { mode: 'index', intersect: false },
      },
      interaction: { mode: 'index', intersect: false },
      scales: {
        y: {
          ticks: { callback: v => Number(v).toLocaleString() },
          grid: { color: '#e2e8f0' },
        },
        x: { ticks: { font: { size: 11 }, maxRotation: 0, autoSkip: true, maxTicksLimit: 10 } },
      },
    },
  });
}

async function readerRunBacktest() {
  if (!S.activeReport) return;
  const type = document.getElementById('rbt-type').value;
  const days = parseInt(document.getElementById('rbt-days').value);
  const buyTradeDate = document.getElementById('rbt-buy-date')?.value || null;
  const exitTradeDate = type === 'fixed' ? (document.getElementById('rbt-exit-date')?.value || null) : null;
  if (type === 'fixed' && !exitTradeDate) {
    toast('指定日期卖出模式需要填写卖出日期', 'error');
    return;
  }
  try {
    await POST('/backtests/run', {
      report_id: S.activeReport.id,
      holding_period_type: type,
      holding_period_value: type === 'fixed' ? 1 : days,
      buy_trade_date: buyTradeDate,
      exit_trade_date: exitTradeDate,
    });
    toast('回测已提交');
    loadReaderBacktests(S.activeReport.id);
  } catch (e) { toast('回测失败：' + e.message, 'error'); }
}

// ─── Modal helpers ─────────────────────────────────────────────────────────────
function openModal(id) { document.getElementById(id)?.classList.remove('hidden'); }
function closeModal(id) { document.getElementById(id)?.classList.add('hidden'); }

// ─── Misc helpers ─────────────────────────────────────────────────────────────
function signalClass(s) {
  if (s === '买入') return 'buy';
  if (s === '持有') return 'hold';
  if (s === '卖出') return 'sell';
  return 'na';
}
function escHtml(s) {
  return String(s).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;');
}
function fmtDate(s) {
  if (!s) return '—';
  return s.replace('T', ' ').substring(0, 16);
}

// ─── Event Bindings ────────────────────────────────────────────────────────────
function bindEvents() {
  // Page tabs
  document.querySelectorAll('.page-tabs .tab-btn').forEach(b => {
    b.addEventListener('click', () => navigate(b.dataset.page));
  });

  // Refresh
  document.getElementById('refresh-all-btn')?.addEventListener('click', loadAll);

  // ── Stock list page ──
  document.getElementById('stock-search')?.addEventListener('input', renderStocksTable);

  document.getElementById('stocks-select-all')?.addEventListener('change', e => {
    const stocks = filteredStocksForList();
    stocks.forEach(s => e.target.checked ? S.selectedStocks.add(s.code) : S.selectedStocks.delete(s.code));
    renderStocksTable();
  });

  document.getElementById('open-import-btn')?.addEventListener('click', () => openImportModal('lists'));
  document.getElementById('new-list-btn')?.addEventListener('click', () => {
    document.getElementById('new-list-name').value = '';
    document.getElementById('new-list-desc').value = '';
    openModal('modal-new-list');
  });

  document.getElementById('filter-from-reports-btn')?.addEventListener('click', () => {
    const fileSelect = document.getElementById('fr-result-file');
    const listName = document.getElementById('fr-list-name');
    if (listName) listName.value = '';
    if (fileSelect) {
      fileSelect.innerHTML = '<option value="">加载中…</option>';
      fetch('/api/files/batch-results')
        .then(r => r.json())
        .then(files => {
          fileSelect.innerHTML = '<option value="">请选择批量结果 CSV</option>' +
            (files || []).map(f => `<option value="${escHtml(f.filename)}">${escHtml(f.filename)} · ${f.modified}</option>`).join('');
        })
        .catch(() => {
          fileSelect.innerHTML = '<option value="">文件列表加载失败</option>';
        });
    }
    openModal('modal-filter-reports');
  });

  document.getElementById('delete-list-btn')?.addEventListener('click', async () => {
    if (S.activeListId === 'all') return;
    const lst = S.stockLists.find(l => String(l.id) === String(S.activeListId));
    if (!confirm(`删除清单「${lst?.name}」？（股票不会被删除）`)) return;
    try {
      await DEL('/stock-lists/' + S.activeListId);
      S.stockLists = S.stockLists.filter(l => String(l.id) !== String(S.activeListId));
      S.activeListId = 'all';
      document.getElementById('list-current-title').textContent = '全部股票';
      document.getElementById('delete-list-btn').style.display = 'none';
      renderStockListNav();
      renderStocksTable();
      populateAnalysisListSelect();
      toast('清单已删除');
    } catch (e) { toast('删除失败：' + e.message, 'error'); }
  });

  // Bulk bar
  document.getElementById('add-to-list-btn')?.addEventListener('click', openAddToListModal);
  document.getElementById('remove-selected-btn')?.addEventListener('click', async () => {
    if (!S.selectedStocks.size) return;
    if (!confirm(`删除选中的 ${S.selectedStocks.size} 只股票？`)) return;
    const toDelete = S.stocks.filter(s => S.selectedStocks.has(s.code));
    for (const s of toDelete) {
      try { await DEL('/stocks/' + s.id); } catch {}
    }
    const fresh = await GET('/stocks?limit=2000');
    S.stocks = fresh || [];
    S.selectedStocks.clear();
    renderStockListNav();
    renderStocksTable();
    toast('已删除选中股票');
  });
  document.getElementById('analyze-selected-btn')?.addEventListener('click', () => {
    // Move selection to analysis page
    const codes = [...S.selectedStocks];
    const stocks = S.stocks.filter(s => codes.includes(s.code));
    S.analysisStocks = stocks;
    S.analysisSelectedStocks = new Set(codes);
    navigate('analysis');
    renderAnalysisStockList();
    toast(`已加载 ${stocks.length} 只到分析台`);
  });
  document.getElementById('clear-sel-btn')?.addEventListener('click', () => {
    S.selectedStocks.clear();
    renderStocksTable();
  });

  // ── Analysis page ──
  document.getElementById('analysis-list-select')?.addEventListener('change', e => {
    loadAnalysisStocksFromList(e.target.value);
  });
  document.getElementById('analysis-import-btn')?.addEventListener('click', () => openImportModal('analysis'));
  document.getElementById('analysis-stock-search')?.addEventListener('input', renderAnalysisStockList);
  document.getElementById('select-all-analysis-btn')?.addEventListener('click', () => {
    S.analysisStocks.forEach(s => S.analysisSelectedStocks.add(s.code));
    renderAnalysisStockList();
  });
  document.getElementById('clear-analysis-selection-btn')?.addEventListener('click', () => {
    S.analysisSelectedStocks.clear();
    renderAnalysisStockList();
  });
  document.getElementById('manage-prompts-btn')?.addEventListener('click', openPromptManager);
  document.getElementById('run-batch-btn')?.addEventListener('click', runBatchAnalysis);
  async function onStopBatchClick() {
    if (!S.activeBatchId) { toast('当前没有可停止的批量任务', 'error'); return; }
    try {
      await POST('/batches/' + S.activeBatchId + '/stop', {});
      toast('已发送停止请求');
      await refreshBatchMonitor();
      if (S.batchPoller) startBatchPolling();
    } catch (e) { toast('停止失败：' + e.message, 'error'); }
  }
  document.getElementById('stop-batch-btn')?.addEventListener('click', onStopBatchClick);
  document.getElementById('batch-live-stop-btn')?.addEventListener('click', onStopBatchClick);
  document.getElementById('export-last-batch-csv-btn')?.addEventListener('click', async () => {
    if (!S.activeBatchId) { toast('当前无可导出的批量任务', 'error'); return; }
    try {
      const blob = await api('GET', '/batches/' + S.activeBatchId + '/snapshot-csv', null, { blob: true });
      if (!blob) throw new Error('导出失败');
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a'); a.href = url; a.download = `results_batch_${S.activeBatchId}.csv`;
      a.click(); URL.revokeObjectURL(url);
      toast('批次CSV已导出');
    } catch (e) { toast('导出失败：' + e.message, 'error'); }
  });

  // Report filters
  document.getElementById('filter-toggle-btn')?.addEventListener('click', () => {
    const panel = document.getElementById('report-filters');
    if (panel) panel.style.display = panel.style.display === 'none' ? '' : 'none';
  });
  document.getElementById('apply-filter-btn')?.addEventListener('click', applyFilters);
  document.getElementById('reset-filter-btn')?.addEventListener('click', resetFilters);
  document.getElementById('f-search')?.addEventListener('keydown', e => { if (e.key === 'Enter') applyFilters(); });
  document.getElementById('export-reports-btn')?.addEventListener('click', exportReports);
  document.getElementById('save-as-list-btn')?.addEventListener('click', () => {
    document.getElementById('save-list-name').value = '';
    openModal('modal-save-list');
  });

  document.getElementById('report-select-all')?.addEventListener('change', e => {
    const checked = e.target.checked;
    document.querySelectorAll('.rep-chk').forEach(chk => {
      chk.checked = checked;
      const rid = parseInt(chk.dataset.rid);
      checked ? S.selectedReports.add(rid) : S.selectedReports.delete(rid);
    });
    updateDeleteSelBtn();
  });

  // Reader
  document.getElementById('close-reader-btn')?.addEventListener('click', closeReportReader);
  document.getElementById('reader-show-report-btn')?.addEventListener('click', () => {
    S.readerView = 'report';
    renderReaderContent();
  });
  document.getElementById('reader-show-market-btn')?.addEventListener('click', async () => {
    if (!S.activeReport) return;
    if (!S.activeReport.market_snapshot) {
      S.activeReport = await GET('/reports/' + S.activeReport.id);
    }
    S.readerView = 'market';
    renderReaderContent();
  });
  document.getElementById('save-note-btn')?.addEventListener('click', async () => {
    if (!S.activeReport) return;
    const note = document.getElementById('report-note').value;
    try {
      await PATCH('/reports/' + S.activeReport.id, { user_note: note });
      S.activeReport.user_note = note;
      const rep = S.reports.find(r => r.id === S.activeReport.id);
      if (rep) rep.user_note = note;
      toast('备注已保存');
    } catch (e) { toast('保存失败', 'error'); }
  });
  document.getElementById('delete-report-btn')?.addEventListener('click', async () => {
    if (!S.activeReport) return;
    if (!confirm('删除此报告？')) return;
    try {
      await DEL('/reports/' + S.activeReport.id);
      S.reports = S.reports.filter(r => r.id !== S.activeReport.id);
      closeReportReader(); renderReportTable();
      toast('报告已删除');
    } catch (e) { toast('删除失败', 'error'); }
  });
  document.getElementById('reader-run-bt-btn')?.addEventListener('click', () => {
    document.getElementById('reader-bt-form').classList.toggle('hidden');
  });
  document.getElementById('rbt-submit-btn')?.addEventListener('click', readerRunBacktest);

  // Bulk delete selected reports
  document.getElementById('delete-selected-reports-btn')?.addEventListener('click', async () => {
    const ids = [...S.selectedReports];
    if (!ids.length) return;
    if (!confirm(`确认删除选中的 ${ids.length} 条报告？此操作不可恢复。`)) return;
    let deleted = 0;
    for (const rid of ids) {
      try { await DEL('/reports/' + rid); deleted++; } catch {}
    }
    S.reports = S.reports.filter(r => !ids.includes(r.id));
    S.selectedReports.clear();
    if (S.activeReport && ids.includes(S.activeReport.id)) closeReportReader();
    renderReportTable();
    toast(`已删除 ${deleted} 条报告`);
  });

  // ── Prompt Manager Modal ──
  document.getElementById('prompt-search')?.addEventListener('input', renderPromptManagerList);
  document.getElementById('prompt-status-filter')?.addEventListener('change', renderPromptManagerList);
  document.getElementById('new-prompt-in-modal-btn')?.addEventListener('click', () => {
    document.querySelectorAll('#prompt-manager-list .prompt-item').forEach(x => x.classList.remove('selected'));
    renderPromptEditorPanel(null);
  });

  // ── Import Modal ──
  document.querySelectorAll('[data-import-tab]').forEach(b => {
    b.addEventListener('click', () => switchImportTab(b.dataset.importTab));
  });
  document.getElementById('import-file-input')?.addEventListener('change', async (e) => {
    const file = e.target.files[0]; if (!file) return;
    const text = await file.text();
    // switch to text tab and fill
    switchImportTab('text');
    document.getElementById('import-text').value = text;
  });
  document.getElementById('import-preview-search')?.addEventListener('input', () => {
    renderImportPreviewTable(S.importFileRows);
  });
  document.getElementById('import-preview-select-all')?.addEventListener('change', e => {
    document.querySelectorAll('.iprev-chk').forEach(chk => { chk.checked = e.target.checked; });
  });
  document.getElementById('do-import-btn')?.addEventListener('click', doImport);

  // ── List modals ──
  document.getElementById('do-new-list-btn')?.addEventListener('click', doNewList);
  document.getElementById('do-add-list-btn')?.addEventListener('click', doAddToList);
  document.getElementById('do-save-list-btn')?.addEventListener('click', doSaveAsList);
  document.getElementById('do-filter-reports-btn')?.addEventListener('click', doFilterFromReports);

  // ── Backtest page ──
  document.querySelectorAll('[data-bt-src]').forEach(b => {
    b.addEventListener('click', () => {
      document.querySelectorAll('[data-bt-src]').forEach(x => x.classList.remove('active'));
      b.classList.add('active');
      S.btSource = b.dataset.btSrc;
      document.getElementById('bt-src-db').classList.toggle('hidden', S.btSource !== 'db');
      document.getElementById('bt-src-csv').classList.toggle('hidden', S.btSource !== 'csv');
    });
  });
  document.getElementById('bt-load-btn')?.addEventListener('click', btLoadReports);
  document.getElementById('bt-select-all-btn')?.addEventListener('click', () => {
    btGetFilteredSortedCandidates().forEach(r => {
      if (r.report_id) S.btSelectedReports.add(r.report_id);
    });
    renderBtReportList();
    btUpdateSelectionLabel();
  });
  document.getElementById('bt-clear-sel-btn')?.addEventListener('click', () => {
    S.btSelectedReports.clear();
    renderBtReportList();
    btUpdateSelectionLabel();
  });
  document.getElementById('bt-select-all-visible')?.addEventListener('change', (e) => {
    const checked = e.target.checked;
    btGetFilteredSortedCandidates().forEach(r => {
      if (!r.report_id) return;
      if (checked) S.btSelectedReports.add(r.report_id);
      else S.btSelectedReports.delete(r.report_id);
    });
    renderBtReportList();
    btUpdateSelectionLabel();
  });
  document.getElementById('bt-search')?.addEventListener('input', () => {
    renderBtReportList();
  });
  document.querySelectorAll('#bt-report-table th.sortable').forEach(th => {
    th.addEventListener('click', () => {
      const col = th.dataset.btSort;
      if (S.btSortCol === col) S.btSortDir = S.btSortDir === 'asc' ? 'desc' : 'asc';
      else {
        S.btSortCol = col;
        S.btSortDir = 'desc';
      }
      renderBtReportList();
    });
  });
  document.getElementById('run-bt-btn')?.addEventListener('click', runBatchBacktest);
  document.getElementById('bt-mode')?.addEventListener('change', toggleBacktestModeFields);
  document.getElementById('rbt-type')?.addEventListener('change', toggleReaderBacktestModeFields);
  document.getElementById('export-bt-btn')?.addEventListener('click', () => {
    if (!S.btResults?.details?.length) { toast('暂无回测结果', 'error'); return; }
    const rows = S.btResults.details;
    const headers = ['stock_code', 'stock_name', 'signal', 'weight_pct', 'buy_trade_date', 'exit_trade_date', 'return_pct', 'final_capital', 'status'];
    const csv = [headers.join(','), ...rows.map(r => headers.map(h => JSON.stringify(r[h] ?? '')).join(','))].join('\n');
    const blob = new Blob(['\uFEFF' + csv], { type: 'text/csv' });
    const a = document.createElement('a'); a.href = URL.createObjectURL(blob); a.download = 'backtest_results.csv';
    a.click();
  });

  const dz = document.getElementById('bt-dropzone');
  if (dz) {
    dz.addEventListener('dragover', e => { e.preventDefault(); dz.classList.add('drag-over'); });
    dz.addEventListener('dragleave', () => dz.classList.remove('drag-over'));
    dz.addEventListener('drop', async e => {
      e.preventDefault(); dz.classList.remove('drag-over');
      const file = e.dataTransfer.files[0];
      if (!file) return;
      document.getElementById('bt-csv-text').value = await file.text();
    });
  }
  document.getElementById('bt-file-input')?.addEventListener('change', async e => {
    const file = e.target.files[0]; if (!file) return;
    document.getElementById('bt-csv-text').value = await file.text();
  });
  document.getElementById('bt-parse-csv-btn')?.addEventListener('click', btParseCsvCandidates);

  // Import dropzone
  const idz = document.getElementById('import-dropzone');
  if (idz) {
    idz.addEventListener('dragover', e => { e.preventDefault(); idz.classList.add('drag-over'); });
    idz.addEventListener('dragleave', () => idz.classList.remove('drag-over'));
    idz.addEventListener('drop', async e => {
      e.preventDefault(); idz.classList.remove('drag-over');
      const file = e.dataTransfer.files[0]; if (!file) return;
      const text = await file.text();
      switchImportTab('text');
      document.getElementById('import-text').value = text;
    });
  }

  // Close modals
  document.querySelectorAll('[data-close-modal]').forEach(b => {
    b.addEventListener('click', () => closeModal(b.dataset.closeModal));
  });
  document.querySelectorAll('.modal-overlay').forEach(overlay => {
    overlay.addEventListener('click', e => { if (e.target === overlay) closeModal(overlay.id); });
  });
}

// ─── Init ──────────────────────────────────────────────────────────────────────
document.addEventListener('DOMContentLoaded', () => {
  bindEvents();
  toggleBacktestModeFields();
  toggleReaderBacktestModeFields();
  loadAll();
});

function toggleBacktestModeFields() {
  const mode = document.getElementById('bt-mode')?.value || 'trading';
  const exitRow = document.getElementById('bt-exit-row');
  const nDaysRow = document.getElementById('bt-n-days-row');
  const exitInput = document.getElementById('bt-exit-date');
  const nDaysInput = document.getElementById('bt-n-days');

  if (!exitRow || !nDaysRow || !exitInput || !nDaysInput) return;

  const fixedMode = mode === 'fixed';
  exitRow.style.opacity = fixedMode ? '1' : '0.55';
  exitInput.disabled = !fixedMode;
  nDaysInput.disabled = fixedMode;
}

function toggleReaderBacktestModeFields() {
  const mode = document.getElementById('rbt-type')?.value || 'trading';
  const exitInput = document.getElementById('rbt-exit-date');
  const nDaysInput = document.getElementById('rbt-days');
  if (!exitInput || !nDaysInput) return;

  const fixedMode = mode === 'fixed';
  exitInput.disabled = !fixedMode;
  nDaysInput.disabled = fixedMode;
}
