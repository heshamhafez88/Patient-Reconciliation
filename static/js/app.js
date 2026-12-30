(() => {
  const MONTHS_AR = {
    1: 'يناير', 2: 'فبراير', 3: 'مارس', 4: 'أبريل',
    5: 'مايو', 6: 'يونيو', 7: 'يوليو', 8: 'أغسطس',
    9: 'سبتمبر', 10: 'أكتوبر', 11: 'نوفمبر', 12: 'ديسمبر',
  };

  const ROLE_LABELS = {
    admin: 'مدير النظام',
    collector: 'موظف متابعة / تحصيل',
    readonly: 'عرض فقط',
  };

  const STATUS_CLASS = {
    'قيد المتابعة': 'st-pending',
    'تحتاج مراجعة تاريخ': 'st-defaulted',
    'تم مراجعة الرصيد': 'st-reviewed',
    'تم التواصل': 'st-contacted',
    'وعد بالسداد': 'st-promised',
    'تم السداد جزئياً': 'st-partial',
    'تم السداد بالكامل': 'st-paid',
    'تعثر': 'st-defaulted',
    'تحويل للشؤون القانونية': 'st-legal',
  };

  const CATEGORY_OPTIONS = ['تعهدات', 'وفاة', 'الهلال الأحمر', 'مضاعفات', 'شكوى'];

  const CATEGORY_STYLE_MAP = {
    'وفاة': 'death',
    'الهلال الأحمر': 'red_crescent',
    'مضاعفات': 'complication',
    'شكوى': 'complaint',
  };

  function catStyleKey(catVal) {
    return CATEGORY_STYLE_MAP[(catVal || '').trim()] || 'normal';
  }

  function getCategoryOptions() {
    if (state.categoriesMeta && state.categoriesMeta.length) {
      return state.categoriesMeta.map(c => c.name);
    }
    return CATEGORY_OPTIONS;
  }

  function getCategoryMeta(catVal) {
    const name = (catVal || 'تعهدات').trim();
    const found = (state.categoriesMeta || []).find(c => c.name === name);
    if (found) return found;
    return { name, bg_color: '#ffffff', border_color: '', is_default: 0, count: 0 };
  }

  function getRowCategoryStyle(catVal) {
    const m = getCategoryMeta(catVal);
    const bg = (m.bg_color || '').trim();
    const br = (m.border_color || '').trim();
    const hasCustomBg = bg && bg.toLowerCase() !== '#ffffff';
    return {
      bg: hasCustomBg ? bg : '',
      border: br,
      trStyle: hasCustomBg ? `background-color:${bg} !important;-webkit-print-color-adjust:exact;print-color-adjust:exact;` : '',
      firstTdStyle: br ? `border-right:4px solid ${br} !important;` : '',
      badgeStyle: (hasCustomBg || br)
        ? `background:${hasCustomBg ? bg : '#f1f5f9'};color:#0f172a;border:1px solid ${br || '#cbd5e1'};`
        : '',
    };
  }

  const state = {
    user: null,
    meta: { statuses: [], categories: CATEGORY_OPTIONS },
    categoriesMeta: [],
    cases: [],
    kpis: {},
    categoryCounts: {},
    summary: { monthly: [], yearly: [], by_status: [], duplicates: [] },
    users: [],
    activeView: 'dashboard',
    activeCase: null,
    filters: {
      search: '',
      year: '',
      month: '',
      category: '',
      followup_status: '',
      duplicates_only: false,
      missing_only: false,
      include_deleted: false,
      sort_by: 'remaining',
      sort_dir: 'desc',
    },
    filterOptionsInitialized: false,
  };

  const $ = (id) => document.getElementById(id);

  function fmt(n) {
    return Number(n || 0).toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  }

  function fmtDateDMY(iso) {
    if (!iso) return '-';
    const s = String(iso).split(' ')[0].split('T')[0];
    const m = s.match(/^(\d{4})-(\d{2})-(\d{2})$/);
    if (m) return `${m[3]}/${m[2]}/${m[1]}`;
    return s;
  }

  function esc(str) {
    if (str === null || str === undefined) return '';
    return String(str)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');
  }

  function toast(msg, type = 'info') {
    const el = document.createElement('div');
    el.className = `toast ${type}`;
    el.textContent = msg;
    $('toast-container').appendChild(el);
    setTimeout(() => {
      el.style.opacity = '0';
      el.style.transition = 'opacity 0.25s';
      setTimeout(() => el.remove(), 260);
    }, 3400);
  }

  function openModal(id) {
    $('backdrop').classList.remove('hidden');
    $(id).classList.remove('hidden');
  }

  function closeModal(id) {
    $(id).classList.add('hidden');
    if ($('case-drawer').classList.contains('hidden') && !document.querySelector('.modal:not(.hidden)')) {
      $('backdrop').classList.add('hidden');
    }
  }

  function closeAllOverlays() {
    $('case-drawer').classList.add('hidden');
    document.querySelectorAll('.modal').forEach(m => m.classList.add('hidden'));
    $('backdrop').classList.add('hidden');
  }

  // ─── Auth UI ─────────────────────────────────────────
  function showLogin() {
    state.user = null;
    $('app-shell').classList.add('hidden');
    $('login-screen').classList.remove('hidden');
    $('login-username').value = '';
    $('login-password').value = '';
    $('login-error').classList.add('hidden');
    closeAllOverlays();
    setTimeout(() => $('login-username').focus(), 60);
  }

  window.onUnauthorized = showLogin;

  function applyRBAC() {
    const u = state.user;
    if (!u) return;
    const p = u.permissions || {};

    $('user-display-name').textContent = u.display_name || u.username;
    $('user-role-label').textContent = ROLE_LABELS[u.role] || u.role;
    $('user-avatar').textContent = (u.display_name || u.username || 'U').trim().charAt(0);

    $('btn-open-import').classList.toggle('hidden', !p.can_import);
    $('btn-open-reconcile').classList.toggle('hidden', !(p.can_import && p.can_edit_amounts));
    $('btn-open-undo-import').classList.toggle('hidden', u.role !== 'admin');
    $('btn-open-reset-all').classList.toggle('hidden', u.role !== 'admin');
    $('btn-open-add-case').classList.toggle('hidden', !p.can_add_manual_case);
    $('btn-open-categories').classList.toggle('hidden', !p.can_manage_categories);
    $('btn-export-excel').classList.toggle('hidden', !p.can_export);
    $('btn-open-print').classList.toggle('hidden', !p.can_print);
    $('btn-print-cat-summary').classList.toggle('hidden', !p.can_print);
    $('btn-print-yearly-discharge').classList.toggle('hidden', !(p.can_print && p.can_view_reports));
    $('nav-reports').classList.toggle('hidden', !p.can_view_reports);
    $('kpi-grid').classList.toggle('hidden', !p.can_view_dashboard_kpis);
    $('btn-open-backup').classList.toggle('hidden', !p.can_backup);
    $('nav-users').classList.toggle('hidden', !p.can_manage_users);

    // Hide monthly/yearly options inside print modal when user lacks can_view_reports
    document.querySelectorAll('#print-scope option[value="monthly"], #print-scope option[value="yearly_discharge"]').forEach(opt => {
      opt.hidden = !p.can_view_reports;
      opt.disabled = !p.can_view_reports;
    });
    $('admin-deleted-wrap').classList.toggle('hidden', u.role !== 'admin');

    $('pwd-reminder-banner').classList.toggle('hidden', !u.must_change_password);
  }

  async function enterApp(user) {
    state.user = user;
    $('login-screen').classList.add('hidden');
    $('app-shell').classList.remove('hidden');
    applyRBAC();

    try {
      state.meta = await API.get('/api/meta');
      populateStatusSelect('dr-status', state.meta.statuses, false);
      populateStatusSelect('ac-status', state.meta.statuses, false);
    } catch (_) {}

    await switchView('dashboard');
  }

  function populateStatusSelect(selectId, statuses, withAll = true) {
    const sel = $(selectId);
    const prev = sel.value;
    let html = withAll ? '<option value="">الكل</option>' : '';
    (statuses || []).forEach(s => {
      html += `<option value="${esc(s)}">${esc(s)}</option>`;
    });
    sel.innerHTML = html;
    if (prev) sel.value = prev;
  }

  // ─── Navigation ──────────────────────────────────────
  const VIEW_META = {
    dashboard: { title: 'لوحة التحكم والحالات', sub: 'متابعة مستحقات وتحصيلات مرضى التعهدات' },
    duplicates: { title: 'المرضى المكررون (Duplicates Alert)', sub: 'أرقام الملفات الطبية MRN المتكررة عبر أكثر من حلقة علاجية EPS' },
    reports: { title: 'التقرير الشهري والسنوي', sub: 'توزيع المديونية والتحصيل حسب تاريخ الخروج' },
    audit: { title: 'سجل الحركات التاريخي (Audit Log)', sub: 'تتبع كافة عمليات التحديث والسداد والاستيراد والإدارة' },
    users: { title: 'إدارة المستخدمين والصلاحيات', sub: 'التحكم في الحسابات والأدوار والصلاحيات الفردية' },
  };

  async function switchView(viewName) {
    if (viewName === 'users' && !state.user?.permissions?.can_manage_users) {
      viewName = 'dashboard';
    }
    if (viewName === 'reports' && !state.user?.permissions?.can_view_reports) {
      viewName = 'dashboard';
    }
    state.activeView = viewName;
    document.querySelectorAll('.nav-item').forEach(b => {
      b.classList.toggle('active', b.dataset.view === viewName);
    });
    document.querySelectorAll('.view-section').forEach(s => {
      s.classList.toggle('hidden', s.id !== `view-${viewName}`);
    });
    $('view-title').textContent = VIEW_META[viewName]?.title || '';
    $('view-subtitle').textContent = VIEW_META[viewName]?.sub || '';

    if (viewName === 'dashboard') {
      await loadDashboard();
    } else if (viewName === 'duplicates') {
      await loadDashboard();
      renderDuplicates();
    } else if (viewName === 'reports') {
      await loadDashboard();
      renderReports();
    } else if (viewName === 'audit') {
      await loadAuditLogs();
    } else if (viewName === 'users') {
      await loadUsers();
    }
  }

  // ─── Data Loading ────────────────────────────────────
  function currentFilterParams() {
    return {
      search: state.filters.search,
      year: state.filters.year,
      month: state.filters.month,
      category: state.filters.category,
      followup_status: state.filters.followup_status,
      duplicates_only: state.filters.duplicates_only ? 'true' : '',
      missing_only: state.filters.missing_only ? 'true' : '',
      include_deleted: state.filters.include_deleted ? 'true' : '',
      sort_by: state.filters.sort_by || 'remaining',
      sort_dir: state.filters.sort_dir || 'desc',
    };
  }

  function updateSortUI() {
    const sel = $('f-sort');
    if (sel) sel.value = `${state.filters.sort_by}:${state.filters.sort_dir}`;
    const arrow = $('remaining-sort-arrow');
    if (arrow) {
      if (state.filters.sort_by === 'remaining') {
        arrow.textContent = state.filters.sort_dir === 'asc' ? '↑' : '↓';
        arrow.style.opacity = '1';
      } else {
        arrow.textContent = '↕';
        arrow.style.opacity = '0.45';
      }
    }
  }

  async function loadDashboard() {
    try {
      const qs = API.qs(currentFilterParams());
      const [casesRes, sumRes] = await Promise.all([
        API.get(`/api/cases${qs}`),
        API.get(`/api/reports/summary${qs}`),
      ]);
      state.cases = casesRes.cases || [];
      state.kpis = casesRes.kpis || null;
      state.missingDataCount = casesRes.missing_data_count ?? (state.kpis ? state.kpis.missing_data_count : 0);
      state.categoryCounts = casesRes.category_counts || {};
      state.categoriesMeta = casesRes.categories_meta || [];
      state.summary = sumRes || {};

      // Populate filter dropdowns once (or refresh values preserving selection)
      updateFilterSelect('f-year', casesRes.filters?.years || [], v => v);
      updateFilterSelect('f-month', casesRes.filters?.months || [], v => `${v} - ${MONTHS_AR[v] || ''}`);
      updateFilterSelect('f-category', getCategoryOptions(), v => v);
      populateStatusSelect('f-status', casesRes.filters?.statuses || state.meta.statuses, true);
      $('f-status').value = state.filters.followup_status;
      $('f-category').value = state.filters.category;

      renderKPIs();
      updateSortUI();
      renderCategoryLegend();
      renderCasesTable();
      renderDuplicatesBadge();
      if (state.activeView === 'dashboard') {
        const metaMap = {};
        (state.categoriesMeta || []).forEach(m => { metaMap[m.name] = m; });
        Charts.renderTopRemaining('chart-top-remaining', state.summary.top_remaining || [], (cid) => openCaseDrawer(cid), metaMap);
        Charts.renderCategorySummary('chart-category-summary', state.summary.by_category || [], (cat) => {
          state.filters.category = (state.filters.category === cat ? '' : cat);
          $('f-category').value = state.filters.category;
          loadDashboard();
        });
      }
      if (state.activeView === 'duplicates') renderDuplicates();
      if (state.activeView === 'reports') renderReports();
    } catch (err) {
      toast(err.message, 'error');
    }
  }

  function updateFilterSelect(id, values, labelFn) {
    const sel = $(id);
    const cur = sel.value;
    let html = '<option value="">الكل</option>';
    values.forEach(v => {
      html += `<option value="${esc(v)}">${esc(labelFn(v))}</option>`;
    });
    sel.innerHTML = html;
    if (cur) sel.value = cur;
  }

  function renderKPIs() {
    const mb = $('missing-count-badge');
    if (mb) mb.textContent = state.missingDataCount || 0;
    const grid = $('kpi-grid');
    if (!state.user?.permissions?.can_view_dashboard_kpis || !state.kpis) {
      grid.classList.add('hidden');
      grid.innerHTML = '';
      return;
    }
    grid.classList.remove('hidden');
    const k = state.kpis;
    const cards = [
      { lbl: 'إجمالي الحالات', val: k.total_cases || 0, cls: '' },
      { lbl: 'المرضى الفريدون', val: k.unique_patients || 0, cls: 'teal' },
      { lbl: 'MRN المكررة', val: k.duplicate_mrns || 0, cls: 'amber', sub: 'أكثر من حلقة EPS' },
      { lbl: 'إجمالي المستحق', val: fmt(k.total_due), cls: '' },
      { lbl: 'إجمالي المحصّل', val: fmt(k.total_collected), cls: 'green' },
      { lbl: 'إجمالي المتبقي', val: fmt(k.total_remaining), cls: 'red' },
      { lbl: 'نسبة التحصيل', val: `${k.collection_rate || 0}%`, cls: 'purple' },
    ];
    $('kpi-grid').innerHTML = cards.map(c => `
      <div class="kpi-card ${c.cls}">
        <div class="kpi-label">${c.lbl}</div>
        <div class="kpi-value">${c.val}</div>
        ${c.sub ? `<div class="kpi-sub">${c.sub}</div>` : ''}
      </div>
    `).join('');
  }

  function renderDuplicatesBadge() {
    const cnt = state.kpis ? (state.kpis.duplicate_mrns || 0) : 0;
    const b = $('nav-dup-badge');
    b.textContent = cnt;
    b.classList.toggle('hidden', cnt === 0 || !state.user?.permissions?.can_view_dashboard_kpis);
  }

  function renderCategoryLegend() {
    const el = $('category-legend');
    if (!el) return;
    const metas = state.categoriesMeta || [];
    const active = state.filters.category;
    const totalAll = metas.reduce((a, b) => a + Number(b.count || 0), 0);

    const chips = [
      `<button type="button" class="legend-chip ${active === '' ? 'active' : ''}" data-cat-filter="">
         <span class="legend-swatch" style="background:#cbd5e1;"></span>
         <span>الكل: <strong>${totalAll}</strong></span>
       </button>`,
    ];
    metas.forEach(m => {
      const bg = m.bg_color && m.bg_color.toLowerCase() !== '#ffffff' ? m.bg_color : '#ffffff';
      const br = m.border_color || '#cbd5e1';
      const chipStyle = bg !== '#ffffff' ? `background:${bg};border-color:${br};color:#0f172a;` : '';
      chips.push(`
        <button type="button" class="legend-chip ${active === m.name ? 'active' : ''}" data-cat-filter="${esc(m.name)}" style="${chipStyle}">
          <span class="legend-swatch" style="background:${m.border_color || '#ffffff'};"></span>
          <span>${esc(m.name)}: <strong>${m.count || 0}</strong></span>
        </button>
      `);
    });
    el.innerHTML = `<span style="font-weight:700;color:#475569;margin-left:4px;">دليل الألوان:</span>` + chips.join('');

    el.querySelectorAll('.legend-chip').forEach(btn => {
      btn.addEventListener('click', () => {
        state.filters.category = btn.dataset.catFilter;
        $('f-category').value = state.filters.category;
        loadDashboard();
      });
    });
  }

  function renderCasesTable() {
    $('cases-count-label').textContent = state.cases.length;
    const tbody = $('cases-tbody');
    if (!state.cases.length) {
      tbody.innerHTML = '<tr><td colspan="15" class="empty-state">لا توجد حالات مطابقة للفلاتر الحالية</td></tr>';
      return;
    }

    const canEdit = Boolean(state.user?.permissions?.can_edit_followup);
    const canEditCat = Boolean(state.user?.permissions?.can_edit_category);

    tbody.innerHTML = state.cases.map((c, idx) => {
      const isDup = Number(c.mrn_count || 1) > 1;
      const stCls = STATUS_CLASS[c.followup_status] || 'st-pending';
      const catVal = (c.category || 'تعهدات').trim();
      const catStyle = getRowCategoryStyle(catVal);
      const rowClasses = [];
      if (c.is_deleted) rowClasses.push('row-deleted');
      else if (isDup && !catStyle.bg) rowClasses.push('row-dup');
      const remCls = Number(c.remaining_amount) <= 0 ? 'amount-rem zero' : 'amount-rem';

      const allCatOpts = getCategoryOptions();
      const opts = allCatOpts.includes(catVal) ? allCatOpts : [catVal, ...allCatOpts];
      const catCellHtml = (canEditCat && !c.is_deleted)
        ? `<select class="cat-select" data-case-id="${c.id}" style="${catStyle.badgeStyle}">
             ${opts.map(o => `<option value="${esc(o)}" ${catVal === o ? 'selected' : ''}>${esc(o)}</option>`).join('')}
           </select>`
        : `<span class="cat-badge" style="${catStyle.badgeStyle}">${esc(catVal)}</span>`;

      const noteText = (c.notes || '').trim();
      const notesHtml = noteText
        ? `<div class="notes-cell-text" title="${esc(noteText)}">${esc(noteText)}</div>`
        : `<span class="notes-cell-empty">${canEdit && !c.is_deleted ? 'اضغط لإضافة ملاحظة' : '-'}</span>`;

      const phoneText = (c.phone || '').trim();
      const phoneHtml = phoneText
        ? `<span class="num" dir="ltr" style="display:inline-block;">${esc(phoneText)}</span>`
        : `<span class="notes-cell-empty">${canEdit && !c.is_deleted ? 'إضافة' : '-'}</span>`;

      const isTotalRow = Boolean(Number(c.is_total_row || 0));
      const hasMissing = Boolean(Number(c.has_missing_data || 0));
      const mrnDisplay = c.mrn ? esc(c.mrn) : '<span class="badge badge-inactive">بدون MRN</span>';
      const epsDisplay = c.eps ? esc(c.eps) : '<span style="color:#94a3b8;">-</span>';
      const admDisplay = c.adm_date ? esc(fmtDateDMY(c.adm_date)) : (c.raw_adm_date ? `<span style="color:#b91c1c;" title="تاريخ خام غير مفهوم">${esc(c.raw_adm_date)}</span>` : '-');
      const dischDisplay = c.disch_date ? esc(fmtDateDMY(c.disch_date)) : (c.raw_disch_date ? `<span style="color:#b91c1c;" title="تاريخ خام غير مفهوم">${esc(c.raw_disch_date)}</span>` : '-');

      return `
        <tr class="${rowClasses.join(' ')}" data-case-id="${c.id}" style="cursor:pointer;${isTotalRow ? 'background:#e6f0f8;font-weight:700;' : catStyle.trStyle}">
          <td class="num" style="${isTotalRow ? '' : catStyle.firstTdStyle}">${idx + 1}</td>
          <td class="num" style="font-weight:700;">
            ${isTotalRow ? '<span class="badge" style="background:#0f4c81;color:#fff;">صف إجمالي</span>' : mrnDisplay}
            ${isDup && !isTotalRow ? `<div style="margin-top:2px;"><span class="badge badge-dup" title="إجمالي مديونية المريض: ${fmt(c.mrn_total_bal)}">مكرر - ${c.mrn_count} حالات</span></div>` : ''}
            ${hasMissing && !isTotalRow ? `<div style="margin-top:2px;"><span class="badge badge-inactive" title="حقول ناقصة: ${esc(c.missing_fields || '')}">بيانات ناقصة</span></div>` : ''}
          </td>
          <td class="num">${epsDisplay}</td>
          <td class="text-right" style="font-weight:600;">
            ${esc(c.patient_name || (isTotalRow ? 'صف إجمالي من الملف' : '-'))}
            ${c.is_deleted ? '<span class="badge badge-inactive" style="margin-right:4px;">محذوف</span>' : ''}
          </td>
          <td class="num">${admDisplay}</td>
          <td class="num">
            ${dischDisplay}
            ${c.date_fixed ? `<div><span class="badge badge-fix" title="${esc(c.date_fix_note)}">${(c.date_fix_note || '').includes('هجري') ? 'هجري→ميلادي' : 'تاريخ مصحح'}</span></div>` : ''}
          </td>
          <td class="num" style="font-weight:700;">${fmt(c.bal_to_be_paid)}</td>
          <td class="num amount-col">${fmt(c.collected_amount)}</td>
          <td class="num ${remCls}">${fmt(c.remaining_amount)}${(Number(c.attachments_count || 0) > 0) ? ` <span title="عدد مرفقات أوراق الخصم: ${Number(c.attachments_count)}" style="font-size:11.5px;color:#0f4c81;font-weight:700;">📎 ${Number(c.attachments_count)}</span>` : (c.discount_attachment_name ? ` <span title="مرفق ورقة خصم: ${esc(c.discount_attachment_name)}" style="font-size:12px;">📎</span>` : '')}${Number(c.discount || 0) > 0.005 ? `<div style="font-size:10px;color:#9a3412;">خصم: ${fmt(c.discount)}</div>` : ''}</td>
          <td><span class="status-pill ${stCls}">${esc(c.followup_status)}</span></td>
          <td class="no-row-open">${catCellHtml}</td>
          <td class="notes-cell ${canEdit && !c.is_deleted ? 'editable' : ''}" data-note-case-id="${c.id}" data-note-val="${esc(noteText)}">${notesHtml}</td>
          <td class="phone-cell ${canEdit && !c.is_deleted ? 'editable' : ''}" data-phone-case-id="${c.id}" data-phone-val="${esc(phoneText)}" style="white-space:nowrap;">${phoneHtml}</td>
          <td class="num">${esc(c.next_followup_date || '-')}</td>
          <td><button class="btn btn-outline btn-sm btn-open-case" data-case-id="${c.id}">متابعة</button></td>
        </tr>
      `;
    }).join('');

    tbody.querySelectorAll('tr[data-case-id]').forEach(tr => {
      tr.addEventListener('click', (e) => {
        if (e.target.closest('.no-row-open') || e.target.closest('.notes-cell.editable') || e.target.closest('.phone-cell.editable') || e.target.closest('.inline-note-input')) return;
        openCaseDrawer(tr.dataset.caseId);
      });
    });

    // Inline category dropdown change
    tbody.querySelectorAll('.cat-select').forEach(sel => {
      sel.addEventListener('click', (e) => e.stopPropagation());
      sel.addEventListener('change', async (e) => {
        e.stopPropagation();
        const cid = sel.dataset.caseId;
        const newVal = sel.value;
        try {
          const res = await fetch(`/api/cases/${cid}/quick`, {
            method: 'PATCH',
            headers: {
              'Content-Type': 'application/json',
              'Authorization': `Bearer ${API.getToken()}`,
            },
            body: JSON.stringify({ category: newVal }),
            credentials: 'same-origin',
          });
          if (!res.ok) {
            const err = await res.json().catch(() => ({}));
            throw new Error(err.detail || 'تعذر تحديث التصنيف');
          }
          toast(`تم تحديث التصنيف إلى: ${newVal}`, 'success');
          await loadDashboard();
        } catch (err) {
          toast(err.message, 'error');
          await loadDashboard();
        }
      });
    });

    // Inline click-to-edit notes
    if (canEdit) {
      tbody.querySelectorAll('.notes-cell.editable').forEach(cell => {
        cell.addEventListener('click', (e) => {
          e.stopPropagation();
          if (cell.querySelector('input')) return;
          const cid = cell.dataset.noteCaseId;
          const oldVal = cell.dataset.noteVal || '';
          const inp = document.createElement('input');
          inp.type = 'text';
          inp.className = 'inline-note-input';
          inp.value = oldVal;
          inp.placeholder = 'اكتب ملاحظة واضغط Enter';
          cell.innerHTML = '';
          cell.appendChild(inp);
          inp.focus();
          inp.select();

          let saved = false;
          const saveNote = async () => {
            if (saved) return;
            saved = true;
            const newVal = inp.value.trim();
            if (newVal === oldVal.trim()) {
              await loadDashboard();
              return;
            }
            try {
              const res = await fetch(`/api/cases/${cid}/quick`, {
                method: 'PATCH',
                headers: {
                  'Content-Type': 'application/json',
                  'Authorization': `Bearer ${API.getToken()}`,
                },
                body: JSON.stringify({ notes: newVal }),
                credentials: 'same-origin',
              });
              if (!res.ok) {
                const err = await res.json().catch(() => ({}));
                throw new Error(err.detail || 'تعذر حفظ الملاحظة');
              }
              toast('تم حفظ الملاحظة وتسجيلها في السجل', 'success');
            } catch (err) {
              toast(err.message, 'error');
            }
            await loadDashboard();
          };

          inp.addEventListener('keydown', (ev) => {
            if (ev.key === 'Enter') { ev.preventDefault(); saveNote(); }
            if (ev.key === 'Escape') { saved = true; loadDashboard(); }
          });
          inp.addEventListener('blur', saveNote);
        });
      });

      // Inline click-to-edit phone number
      tbody.querySelectorAll('.phone-cell.editable').forEach(cell => {
        cell.addEventListener('click', (e) => {
          e.stopPropagation();
          if (cell.querySelector('input')) return;
          const cid = cell.dataset.phoneCaseId;
          const oldVal = cell.dataset.phoneVal || '';
          const inp = document.createElement('input');
          inp.type = 'text';
          inp.dir = 'ltr';
          inp.className = 'inline-note-input';
          inp.style.minWidth = '110px';
          inp.value = oldVal;
          inp.placeholder = '05XXXXXXXX';
          cell.innerHTML = '';
          cell.appendChild(inp);
          inp.focus();
          inp.select();

          let saved = false;
          const savePhone = async () => {
            if (saved) return;
            saved = true;
            const newVal = inp.value.trim();
            if (newVal === oldVal.trim()) {
              await loadDashboard();
              return;
            }
            try {
              const res = await fetch(`/api/cases/${cid}/quick`, {
                method: 'PATCH',
                headers: {
                  'Content-Type': 'application/json',
                  'Authorization': `Bearer ${API.getToken()}`,
                },
                body: JSON.stringify({ phone: newVal }),
                credentials: 'same-origin',
              });
              if (!res.ok) {
                const err = await res.json().catch(() => ({}));
                throw new Error(err.detail || 'تعذر حفظ رقم الجوال');
              }
              toast('تم حفظ رقم الجوال وتسجيله في السجل', 'success');
            } catch (err) {
              toast(err.message, 'error');
            }
            await loadDashboard();
          };

          inp.addEventListener('keydown', (ev) => {
            if (ev.key === 'Enter') { ev.preventDefault(); savePhone(); }
            if (ev.key === 'Escape') { saved = true; loadDashboard(); }
          });
          inp.addEventListener('blur', savePhone);
        });
      });
    }
  }

  function renderDuplicates() {
    const dups = state.summary.duplicates || [];
    $('dup-summary-label').textContent = `إجمالي المرضى المكررين: ${dups.length}`;
    const tbody = $('duplicates-tbody');
    if (!dups.length) {
      tbody.innerHTML = '<tr><td colspan="9" class="empty-state">لا توجد أرقام ملفات مكررة ضمن الفلاتر الحالية</td></tr>';
      return;
    }
    tbody.innerHTML = dups.map((d, i) => `
      <tr>
        <td class="num">${i + 1}</td>
        <td class="num" style="font-weight:700;">${esc(d.mrn)}</td>
        <td class="text-right" style="font-weight:600;">${esc(d.patient_name)}</td>
        <td><span class="badge badge-dup">${d.count} حالات</span></td>
        <td class="num">${esc((d.eps_list || []).join(' , '))}</td>
        <td class="num" style="font-weight:700;">${fmt(d.total_due)}</td>
        <td class="num amount-col">${fmt(d.total_collected)}</td>
        <td class="num amount-rem">${fmt(d.total_remaining)}</td>
        <td><button class="btn btn-outline btn-sm btn-filter-mrn" data-mrn="${esc(d.mrn)}">عرض الحالات</button></td>
      </tr>
    `).join('');

    tbody.querySelectorAll('.btn-filter-mrn').forEach(btn => {
      btn.addEventListener('click', () => {
        state.filters.search = btn.dataset.mrn;
        state.filters.duplicates_only = true;
        $('f-search').value = btn.dataset.mrn;
        $('f-dups').checked = true;
        $('dup-toggle-label').classList.add('active');
        switchView('dashboard');
      });
    });
  }

  function renderReports() {
    const yearly = state.summary.yearly || [];
    const monthly = state.summary.monthly || [];

    $('yearly-tbody').innerHTML = yearly.length
      ? yearly.map(y => `
          <tr>
            <td class="num" style="font-weight:700;">${y.year ? y.year : 'غير محدد / تحتاج مراجعة تاريخ'}</td>
            <td class="num">${y.count}</td>
            <td class="num">${y.unique_patients ?? 0}</td>
            <td class="num" style="font-weight:700;">${fmt(y.total_due)}</td>
            <td class="num amount-col">${fmt(y.total_collected)}</td>
            <td class="num amount-rem">${fmt(y.total_remaining)}</td>
            <td class="num" style="font-weight:700;">${y.collection_rate}%</td>
            <td class="num" style="font-weight:700;">${y.remaining_share_pct ?? 0}%</td>
          </tr>`).join('')
      : '<tr><td colspan="8" class="empty-state">لا توجد بيانات</td></tr>';

    if (!monthly.length) {
      $('monthly-tbody').innerHTML = '<tr><td colspan="7" class="empty-state">لا توجد بيانات</td></tr>';
      $('monthly-tfoot').innerHTML = '';
      return;
    }

    let tCnt = 0, tDue = 0, tCol = 0, tRem = 0;
    $('monthly-tbody').innerHTML = monthly.map(m => {
      tCnt += m.count; tDue += m.total_due; tCol += m.total_collected; tRem += m.total_remaining;
      return `
        <tr>
          <td class="num">${m.year || '-'}</td>
          <td style="font-weight:600;">${esc(m.month_name)} (${m.month || '-'})</td>
          <td class="num">${m.count}</td>
          <td class="num" style="font-weight:700;">${fmt(m.total_due)}</td>
          <td class="num amount-col">${fmt(m.total_collected)}</td>
          <td class="num amount-rem">${fmt(m.total_remaining)}</td>
          <td class="num" style="font-weight:700;">${m.collection_rate}%</td>
        </tr>`;
    }).join('');
    const tRate = tDue > 0 ? ((tCol / tDue) * 100).toFixed(1) : '0.0';
    $('monthly-tfoot').innerHTML = `
      <tr>
        <td colspan="2">الإجمالي الكلي</td>
        <td class="num">${tCnt}</td>
        <td class="num">${fmt(tDue)}</td>
        <td class="num">${fmt(tCol)}</td>
        <td class="num">${fmt(tRem)}</td>
        <td class="num">${tRate}%</td>
      </tr>`;
  }

  // ─── Follow-up Drawer ────────────────────────────────
  async function openCaseDrawer(caseId) {
    try {
      const data = await API.get(`/api/cases/${caseId}`);
      const c = data.case;
      state.activeCase = c;

      $('dr-patient-name').textContent = c.patient_name || '-';
      $('dr-patient-meta').textContent = `MRN: ${c.mrn} | EPS: ${c.eps} | التصنيف: ${c.category}`;
      $('dr-adm').textContent = fmtDateDMY(c.adm_date);
      $('dr-disch').textContent = fmtDateDMY(c.disch_date);
      $('dr-phone-display').textContent = c.phone || '-';
      $('dr-bal').textContent = fmt(c.bal_to_be_paid);
      $('dr-cur-col').textContent = fmt(c.collected_amount);
      $('dr-cur-rem').textContent = fmt(c.remaining_amount);

      const fixBox = $('dr-date-fix-note');
      if (c.date_fixed && c.date_fix_note) {
        fixBox.textContent = `تصحيح تاريخ تلقائي من Excel: ${c.date_fix_note}`;
        fixBox.classList.remove('hidden');
      } else {
        fixBox.classList.add('hidden');
      }

      const dupBox = $('dr-dup-box');
      const related = data.related_cases || [];
      if (related.length > 1) {
        dupBox.innerHTML = `
          <h4>تنبيه تكرار: هذا المريض لديه ${related.length} حلقات علاجية — إجمالي المستحق: ${fmt(c.mrn_total_bal)} | المتبقي: ${fmt(c.mrn_total_remaining)}</h4>
          <div style="display:flex;flex-direction:column;gap:4px;">
            ${related.map(r => `
              <div style="display:flex;justify-content:space-between;font-size:11.5px;${r.id === c.id ? 'font-weight:700;color:#0f4c81;' : ''}">
                <span>EPS ${esc(r.eps)} — خروج: ${esc(r.disch_date || '-')} (${esc(r.followup_status)})</span>
                <span class="num">${fmt(r.bal_to_be_paid)}</span>
              </div>
            `).join('')}
          </div>
        `;
        dupBox.classList.remove('hidden');
      } else {
        dupBox.classList.add('hidden');
      }

      $('dr-mrn').value = c.mrn || '';
      $('dr-eps').value = c.eps || '';
      $('dr-edit-name').value = c.patient_name || '';
      $('dr-adm-input').value = c.adm_date ? fmtDateDMY(c.adm_date) : (c.raw_adm_date || '');
      $('dr-disch-input').value = c.disch_date ? fmtDateDMY(c.disch_date) : (c.raw_disch_date || '');
      $('dr-bal-input').value = Number(c.bal_to_be_paid || 0);

      $('dr-status').value = c.followup_status || 'قيد المتابعة';
      const curCat = (c.category || 'تعهدات').trim();
      const drCatSel = $('dr-category');
      const allCatOpts = getCategoryOptions();
      const drOpts = allCatOpts.includes(curCat) ? allCatOpts : [curCat, ...allCatOpts];
      drCatSel.innerHTML = drOpts.map(o => `<option value="${esc(o)}">${esc(o)}</option>`).join('');
      drCatSel.value = curCat;
      const prevRem = round2(c.remaining_amount ?? Math.max(0, (c.bal_to_be_paid || 0) - (c.collected_amount || 0)));
      const prevDisc = round2(c.discount || 0);
      state.activeCase.prev_remaining = prevRem;
      state.activeCase.prev_discount = prevDisc;

      $('dr-collected').value = '0.00';
      $('dr-system-remaining').value = prevRem.toFixed(2);
      if (prevRem > 0) {
        $('dr-collected').max = prevRem;
        $('dr-system-remaining').max = prevRem;
      } else {
        $('dr-collected').removeAttribute('max');
        $('dr-system-remaining').removeAttribute('max');
      }
      const prevDiscNote = $('dr-prev-discount-note');
      const prevDiscVal = $('dr-prev-discount-val');
      if (prevDiscNote && prevDiscVal) {
        prevDiscVal.textContent = prevDisc.toFixed(2);
        prevDiscNote.classList.toggle('hidden', prevDisc <= 0.005);
      }
      $('dr-last-contact').value = c.last_contact_date || '';
      $('dr-next-followup').value = c.next_followup_date || '';
      $('dr-assigned').value = c.assigned_to || '';
      $('dr-phone').value = c.phone || '';
      $('dr-notes').value = c.notes || '';
      updateRemainingPreview('init');

      const canEdit = Boolean(state.user?.permissions?.can_edit_followup) && !c.is_deleted;
      const canEditCat = Boolean(state.user?.permissions?.can_edit_category) && !c.is_deleted;
      const canEditAmounts = Boolean(state.user?.permissions?.can_edit_amounts) && canEdit;
      ['dr-mrn', 'dr-eps', 'dr-edit-name', 'dr-adm-input', 'dr-disch-input', 'dr-status', 'dr-last-contact', 'dr-next-followup', 'dr-assigned', 'dr-phone', 'dr-notes', 'dr-save-btn'].forEach(id => {
        $(id).disabled = !canEdit;
      });
      ['dr-bal-input', 'dr-collected', 'dr-system-remaining'].forEach(id => {
        $(id).disabled = !canEditAmounts;
      });
      $('dr-btn-full-paid').disabled = !canEditAmounts;
      $('dr-btn-full-paid').classList.toggle('hidden', !canEditAmounts);
      ['lock-bal', 'lock-col', 'lock-rem', 'lock-disc'].forEach(id => {
        if ($(id)) $(id).classList.toggle('hidden', canEditAmounts);
      });
      $('dr-category').disabled = !canEditCat;
      const canManageDiscountAtt = Boolean(state.user?.role === 'admin' || state.user?.permissions?.can_edit_amounts) && !c.is_deleted;
      const attActions = $('dr-discount-att-actions');
      if (attActions) attActions.classList.toggle('hidden', !canManageDiscountAtt);
      const scanProg = $('dr-scan-progress');
      if (scanProg) scanProg.classList.add('hidden');
      state.activeAttachments = data.attachments || [];
      renderDiscountAttachments(state.activeAttachments, canManageDiscountAtt);
      $('dr-save-btn').classList.toggle('hidden', !canEdit);

      const isAdmin = state.user?.role === 'admin';
      $('dr-delete-btn').classList.toggle('hidden', !(isAdmin && !c.is_deleted));
      $('dr-restore-btn').classList.toggle('hidden', !(isAdmin && c.is_deleted));

      const logs = data.audit_logs || [];
      $('dr-timeline').innerHTML = logs.length
        ? logs.map(l => `
            <div class="timeline-item">
              <div class="meta">
                <strong>${esc(l.action)} — ${esc(l.display_name || l.username)}</strong>
                <span>${esc(l.created_at)}</span>
              </div>
              <div>${esc(l.details)}</div>
            </div>
          `).join('')
        : '<div style="font-size:12px;color:#64748b;">لا توجد حركات مسجلة لهذه الحالة بعد.</div>';

      $('backdrop').classList.remove('hidden');
      $('case-drawer').classList.remove('hidden');
    } catch (err) {
      toast(err.message, 'error');
    }
  }

  function renderDiscountAttachments(attachments, canManage) {
    const wrap = $('dr-discount-att-list-wrap');
    const listEl = $('dr-discount-att-list');
    const countEl = $('dr-att-count');
    const modalPrintBtn = $('dp-print-btn');
    const canPrint = Boolean(state.user?.role === 'admin' || state.user?.permissions?.can_print);
    if (!wrap || !listEl || !countEl) return;

    const items = Array.isArray(attachments) ? attachments : [];
    state.activeAttachments = items;
    countEl.textContent = String(items.length);

    if (!items.length) {
      wrap.classList.add('hidden');
      listEl.innerHTML = '';
      if (modalPrintBtn) modalPrintBtn.classList.add('hidden');
      return;
    }

    wrap.classList.remove('hidden');
    listEl.innerHTML = items.map((att, idx) => {
      const isPdf = att.file_type === 'pdf' || (att.file_name || '').toLowerCase().endsWith('.pdf');
      const badge = isPdf
        ? '<span style="background:#fee2e2;color:#b91c1c;padding:0 5px;border-radius:4px;font-size:10px;font-weight:700;">PDF</span>'
        : '<span style="background:#e0f2fe;color:#0369a1;padding:0 5px;border-radius:4px;font-size:10px;font-weight:700;">صورة</span>';
      const srcTag = att.source === 'scanner' ? '🖨 ' : '';
      const dlUrl = `/api/attachments/${att.id}?download=1`;
      return `
        <div style="display:flex;align-items:center;justify-content:space-between;gap:6px;flex-wrap:wrap;background:#f8fafc;border:1px solid #e2e8f0;border-radius:6px;padding:5px 7px;font-size:11px;">
          <div style="min-width:0;flex:1;">
            <div style="font-weight:600;color:#0f4c81;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;" title="${esc(att.file_name)}">${srcTag}${esc(att.file_name)} ${badge}</div>
            <div style="font-size:10px;color:#64748b;">${esc(att.uploaded_at || '')}${att.uploaded_by ? ` • ${esc(att.uploaded_by)}` : ''}</div>
          </div>
          <div style="display:flex;gap:3px;flex-shrink:0;">
            <button type="button" class="btn btn-outline btn-sm btn-att-preview" data-idx="${idx}" style="padding:2px 6px;font-size:10.5px;">معاينة</button>
            ${canPrint ? `<button type="button" class="btn btn-primary btn-sm btn-att-print" data-idx="${idx}" style="padding:2px 6px;font-size:10.5px;">طباعة</button>` : ''}
            <a class="btn btn-outline btn-sm" href="${dlUrl}" download style="padding:2px 6px;font-size:10.5px;text-decoration:none;">تحميل</a>
            ${canManage ? `<button type="button" class="btn btn-danger btn-sm btn-att-delete" data-att-id="${att.id}" data-att-name="${esc(att.file_name)}" style="padding:2px 6px;font-size:10.5px;">حذف</button>` : ''}
          </div>
        </div>
      `;
    }).join('');

    listEl.querySelectorAll('.btn-att-preview').forEach(b => {
      b.addEventListener('click', () => openAttachmentPreview(Number(b.dataset.idx)));
    });
    listEl.querySelectorAll('.btn-att-print').forEach(b => {
      b.addEventListener('click', () => printSingleAttachment(items[Number(b.dataset.idx)]));
    });
    listEl.querySelectorAll('.btn-att-delete').forEach(b => {
      b.addEventListener('click', async () => {
        const attId = Number(b.dataset.attId);
        const attName = b.dataset.attName || 'المرفق';
        if (!confirm(`هل تريد حذف المرفق (${attName})؟`)) return;
        try {
          const res = await fetch(`/api/attachments/${attId}`, {
            method: 'DELETE',
            headers: { 'Authorization': `Bearer ${API.getToken()}` },
            credentials: 'same-origin',
          });
          const data = await res.json().catch(() => ({}));
          if (!res.ok) throw new Error(data.detail || 'تعذر حذف المرفق');
          state.activeCase = { ...state.activeCase, ...data.case };
          renderDiscountAttachments(data.attachments || [], canManage);
          toast('تم حذف المرفق بنجاح', 'success');
          await loadDashboard();
        } catch (err) {
          toast(err.message, 'error');
        }
      });
    });
  }

  function openAttachmentPreview(idx) {
    const items = state.activeAttachments || [];
    if (!items.length) return;
    const safeIdx = Math.max(0, Math.min(idx, items.length - 1));
    state.previewAttIndex = safeIdx;
    const att = items[safeIdx];
    const url = `/api/attachments/${att.id}`;
    const isPdf = att.file_type === 'pdf' || (att.file_name || '').toLowerCase().endsWith('.pdf');
    $('dp-modal-title').textContent = `معاينة المرفق: ${att.file_name}`;
    $('dp-download-link').href = `${url}?download=1`;
    $('dp-modal-body').innerHTML = isPdf
      ? `<iframe id="dp-pdf-iframe" src="${url}" style="width:100%;height:68vh;border:0;border-radius:6px;background:#fff;"></iframe>`
      : `<img src="${url}?t=${Date.now()}" alt="${esc(att.file_name)}" style="max-width:100%;max-height:68vh;border-radius:6px;box-shadow:0 2px 10px rgba(0,0,0,0.12);" />`;

    const canPrint = Boolean(state.user?.role === 'admin' || state.user?.permissions?.can_print);
    if ($('dp-print-btn')) $('dp-print-btn').classList.toggle('hidden', !canPrint);

    const multi = items.length > 1;
    if ($('dp-prev-btn')) {
      $('dp-prev-btn').classList.toggle('hidden', !multi);
      $('dp-prev-btn').disabled = safeIdx <= 0;
    }
    if ($('dp-next-btn')) {
      $('dp-next-btn').classList.toggle('hidden', !multi);
      $('dp-next-btn').disabled = safeIdx >= items.length - 1;
    }
    if ($('dp-counter')) {
      $('dp-counter').classList.toggle('hidden', !multi);
      $('dp-counter').textContent = `${safeIdx + 1} / ${items.length}`;
    }
    openModal('discount-preview-modal');
  }

  async function printSingleAttachment(att) {
    if (!att || !att.id) return;
    const canPrint = Boolean(state.user?.role === 'admin' || state.user?.permissions?.can_print);
    if (!canPrint) {
      toast('ليس لديك صلاحية للطباعة', 'error');
      return;
    }
    try {
      await API.get('/api/print/check');
    } catch (err) {
      toast(err.message, 'error');
      return;
    }

    const url = `/api/attachments/${att.id}`;
    const name = att.file_name || '';
    const isPdf = att.file_type === 'pdf' || name.toLowerCase().endsWith('.pdf');

    if (isPdf) {
      const previewFrame = document.getElementById('dp-pdf-iframe');
      if (previewFrame && !$('discount-preview-modal').classList.contains('hidden')) {
        try {
          previewFrame.contentWindow.focus();
          previewFrame.contentWindow.print();
          return;
        } catch (_) {}
      }
      const win = window.open(url, '_blank');
      if (win) {
        win.addEventListener('load', () => {
          try { win.focus(); win.print(); } catch (_) {}
        });
      } else {
        toast('يرجى السماح بالنوافذ المنبثقة لطباعة ملف PDF', 'error');
      }
      return;
    }

    let iframe = document.getElementById('discount-print-iframe');
    if (iframe) iframe.remove();
    iframe = document.createElement('iframe');
    iframe.id = 'discount-print-iframe';
    iframe.style.position = 'fixed';
    iframe.style.right = '0';
    iframe.style.bottom = '0';
    iframe.style.width = '0';
    iframe.style.height = '0';
    iframe.style.border = '0';
    document.body.appendChild(iframe);

    const doc = iframe.contentWindow.document;
    doc.open();
    doc.write(`<!DOCTYPE html>
<html dir="rtl" lang="ar">
<head>
  <meta charset="utf-8" />
  <title>${esc(name)}</title>
  <style>
    @page { margin: 5mm; size: auto; @top-left{content:none;} @top-center{content:none;} @top-right{content:none;} @bottom-left{content:none;} @bottom-center{content:none;} @bottom-right{content:none;} }
    html, body { margin: 0; padding: 0; width: 100%; height: 100%; background: #fff; }
    body { display: flex; align-items: center; justify-content: center; }
    img { max-width: 100%; max-height: 100vh; width: auto; height: auto; object-fit: contain; display: block; }
  </style>
</head>
<body>
  <img id="att-img" src="${url}?t=${Date.now()}" alt="${esc(name)}" />
</body>
</html>`);
    doc.close();

    const img = doc.getElementById('att-img');
    img.onload = () => {
      try {
        iframe.contentWindow.focus();
        iframe.contentWindow.print();
      } catch (err) {
        toast('تعذر فتح نافذة الطباعة للصورة', 'error');
      }
    };
    img.onerror = () => {
      toast('تعذر تحميل صورة المرفق للطباعة', 'error');
    };
  }

  function round2(n) {
    return Math.round((Number(n) || 0) * 100) / 100;
  }

  function updateRemainingPreview() {
    if (!state.activeCase) return;
    const colInp = $('dr-collected');
    const sysRemInp = $('dr-system-remaining');
    const warnEl = $('dr-rem-warning');
    const discBox = $('dr-discount-box');
    const discVal = $('dr-discount-display');
    const discPct = $('dr-discount-pct');
    const previewBox = $('dr-rem-preview-box');
    const previewVal = $('dr-rem-preview');

    const prevRem = round2(state.activeCase.prev_remaining ?? Number(state.activeCase.remaining_amount || 0));
    if (prevRem > 0) {
      colInp.max = prevRem;
      sysRemInp.max = prevRem;
    } else {
      colInp.removeAttribute('max');
      sysRemInp.removeAttribute('max');
    }

    // Incremental calculation strictly against prev_remaining:
    // new_discount = prev_remaining - new_paid - new_remaining
    const newPaid = round2(colInp.value === '' ? 0 : Number(colInp.value));
    const newRem = round2(sysRemInp.value === '' ? 0 : Number(sysRemInp.value));
    const isUnchangedCreditBalance = prevRem < 0 && Math.abs(newPaid) < 0.005 && Math.abs(newRem - prevRem) < 0.005;
    let newDiscount = isUnchangedCreditBalance ? 0 : round2(prevRem - newPaid - newRem);
    if (Math.abs(newDiscount) < 0.005) newDiscount = 0;

    const isNegativeDiscount = newDiscount < -0.005;
    if (warnEl) {
      warnEl.classList.toggle('hidden', !isNegativeDiscount);
    }

    if (discVal) {
      discVal.textContent = newDiscount.toFixed(2);
    }
    if (discBox) {
      if (isNegativeDiscount) {
        discBox.style.background = '#fee2e2';
        discBox.style.borderColor = '#fca5a5';
        discBox.style.color = '#b91c1c';
      } else if (newDiscount > 0.005) {
        discBox.style.background = '#fff7ed';
        discBox.style.borderColor = '#fb923c';
        discBox.style.color = '#9a3412';
      } else {
        discBox.style.background = '#f8fafc';
        discBox.style.borderColor = '#cbd5e1';
        discBox.style.color = '#475569';
      }
    }
    if (discPct) {
      if (newDiscount > 0.005 && prevRem > 0) {
        discPct.textContent = `${((newDiscount / prevRem) * 100).toFixed(1)}%`;
        discPct.classList.remove('hidden');
      } else {
        discPct.textContent = '';
        discPct.classList.add('hidden');
      }
    }

    if (Math.abs(newRem) < 0.005) {
      previewVal.textContent = '0.00 (مسدد بالكامل)';
      previewVal.style.color = '#15803d';
      if (previewBox) {
        previewBox.style.background = '#dcfce7';
        previewBox.style.borderColor = '#86efac';
        previewBox.style.color = '#166534';
      }
    } else if (newRem < -0.005) {
      previewVal.textContent = `${fmt(newRem)} (رصيد دائن / سالب)`;
      previewVal.style.color = '#0369a1';
      if (previewBox) {
        previewBox.style.background = '#e0f2fe';
        previewBox.style.borderColor = '#7dd3fc';
        previewBox.style.color = '#075985';
      }
    } else {
      previewVal.textContent = fmt(newRem);
      previewVal.style.color = isNegativeDiscount ? '#b91c1c' : 'var(--red)';
      if (previewBox) {
        previewBox.style.background = isNegativeDiscount ? '#fef2f2' : '#f0f9ff';
        previewBox.style.borderColor = isNegativeDiscount ? '#fca5a5' : '#bae6fd';
        previewBox.style.color = isNegativeDiscount ? '#991b1b' : 'var(--primary)';
      }
    }
  }

  // ─── Audit Logs ──────────────────────────────────────
  async function loadAuditLogs() {
    try {
      const cat = $('audit-filter-cat').value;
      const res = await API.get(`/api/audit${API.qs({ category: cat, limit: 250 })}`);
      const logs = res.logs || [];
      $('audit-tbody').innerHTML = logs.length
        ? logs.map(l => `
            <tr>
              <td class="num">${esc(l.created_at)}</td>
              <td><strong>${esc(l.display_name || l.username)}</strong><div style="font-size:10.5px;color:#64748b;">${esc(l.username)}</div></td>
              <td><span class="status-pill st-contacted">${esc(l.action)}</span></td>
              <td class="num">${l.mrn ? `${esc(l.mrn)} / ${esc(l.eps)}` : '-'}</td>
              <td class="text-right">${esc(l.details)}</td>
            </tr>`).join('')
        : '<tr><td colspan="5" class="empty-state">لا توجد حركات مسجلة</td></tr>';
    } catch (err) {
      toast(err.message, 'error');
    }
  }

  // ─── Users Management ────────────────────────────────
  async function loadUsers() {
    try {
      const [res, netInfo] = await Promise.all([
        API.get('/api/users'),
        API.get('/api/system/network-info').catch(() => null),
      ]);
      if (netInfo && $('lan-url-display')) {
        $('lan-url-display').textContent = netInfo.lan_url;
      }
      state.users = res.users || [];
      $('active-sessions-label').textContent = `الجلسات النشطة حالياً: ${res.active_sessions || 0}`;
      $('users-tbody').innerHTML = state.users.map(u => {
        const perms = [];
        if (u.role === 'admin') {
          perms.push('كامل الصلاحيات');
        } else if (u.role === 'readonly') {
          perms.push('عرض فقط');
        } else {
          if (u.can_import) perms.push('استيراد Excel');
          if (u.can_edit_followup) perms.push('تعديل المتابعة');
          if (u.can_edit_category) perms.push('تعديل التصنيف');
          if (u.can_manage_categories) perms.push('إدارة التصنيفات');
          if (u.can_view_reports) perms.push('التقارير الشهرية والسنوية');
          if (u.can_add_manual_case) perms.push('إضافة حالة يدوياً');
          if (u.can_view_dashboard_kpis) perms.push('مؤشرات الداشبورد');
          if (u.can_edit_amounts) perms.push('تعديل المبالغ');
          if (u.can_print) perms.push('طباعة');
          if (u.can_export) perms.push('تصدير Excel');
        }
        return `
          <tr>
            <td style="font-weight:700;">${esc(u.username)}</td>
            <td>${esc(u.display_name)}</td>
            <td><span class="status-pill st-contacted">${esc(ROLE_LABELS[u.role] || u.role)}</span></td>
            <td><span class="badge ${u.is_active ? 'badge-active' : 'badge-inactive'}">${u.is_active ? 'نشط' : 'موقوف'}</span></td>
            <td style="font-size:11.5px;">${perms.length ? perms.join(' • ') : 'بدون صلاحيات إضافية'}</td>
            <td class="num">${esc(u.last_login || 'لم يسجل دخول بعد')}</td>
            <td>
              <div style="display:flex;gap:5px;justify-content:center;">
                <button class="btn btn-outline btn-sm btn-edit-user" data-uid="${u.id}">تعديل</button>
                <button class="btn btn-outline btn-sm btn-reset-user-pwd" data-uid="${u.id}">كلمة مرور</button>
              </div>
            </td>
          </tr>
        `;
      }).join('');

      $('users-tbody').querySelectorAll('.btn-edit-user').forEach(b => {
        b.addEventListener('click', () => openUserModal(Number(b.dataset.uid)));
      });
      $('users-tbody').querySelectorAll('.btn-reset-user-pwd').forEach(b => {
        b.addEventListener('click', () => {
          const u = state.users.find(x => x.id === Number(b.dataset.uid));
          if (!u) return;
          $('rp-user-id').value = u.id;
          $('rp-user-label').textContent = `المستخدم: ${u.username} (${u.display_name})`;
          $('rp-new-password').value = '';
          openModal('reset-pwd-modal');
        });
      });
    } catch (err) {
      toast(err.message, 'error');
    }
  }

  function syncUserPermsDisabled() {
    const role = $('u-role').value;
    const isCollector = role === 'collector';
    ['u-can-import', 'u-can-edit', 'u-can-edit-category', 'u-can-manage-categories', 'u-can-view-reports', 'u-can-add-manual-case', 'u-can-view-kpis', 'u-can-edit-amounts', 'u-can-print', 'u-can-export'].forEach(id => {
      $(id).disabled = !isCollector;
      if (role === 'admin') $(id).checked = true;
      if (role === 'readonly') $(id).checked = false;
    });
  }

  function openUserModal(uid = null) {
    const u = uid ? state.users.find(x => x.id === uid) : null;
    $('user-modal-title').textContent = u ? `تعديل المستخدم: ${u.username}` : 'إضافة مستخدم جديد';
    $('u-id').value = u ? u.id : '';
    $('u-username').value = u ? u.username : '';
    $('u-username').disabled = Boolean(u);
    $('u-display-name').value = u ? u.display_name : '';
    $('u-role').value = u ? u.role : 'collector';
    $('u-active').checked = u ? u.is_active : true;
    $('u-active').disabled = u && u.username.toUpperCase() === 'HISHAM';
    $('u-role').disabled = u && u.username.toUpperCase() === 'HISHAM';
    $('u-pwd-wrap').classList.toggle('hidden', Boolean(u));
    $('u-password').required = !u;
    $('u-password').value = '';
    $('u-can-import').checked = u ? u.can_import : false;
    $('u-can-edit').checked = u ? u.can_edit_followup : true;
    $('u-can-edit-category').checked = u ? u.can_edit_category : false;
    $('u-can-manage-categories').checked = u ? u.can_manage_categories : false;
    $('u-can-view-reports').checked = u ? u.can_view_reports : false;
    $('u-can-add-manual-case').checked = u ? u.can_add_manual_case : false;
    $('u-can-view-kpis').checked = u ? u.can_view_dashboard_kpis : false;
    $('u-can-edit-amounts').checked = u ? u.can_edit_amounts : false;
    $('u-can-print').checked = u ? u.can_print : false;
    $('u-can-export').checked = u ? u.can_export : false;
    syncUserPermsDisabled();
    openModal('user-modal');
  }

  // ─── Import Handler ──────────────────────────────────
  async function handleImportFile(file) {
    if (!file) return;
    const box = $('import-status');
    box.classList.remove('hidden');
    box.innerHTML = '<div style="padding:10px;text-align:center;color:#0f4c81;font-weight:700;">جاري استيراد الملف ومعالجة التواريخ...</div>';

    const fd = new FormData();
    fd.append('file', file);
    try {
      const res = await API.upload('/api/import', fd);
      const r = res.report;
      const matched = r.source_non_empty_rows === r.saved_rows;
      const unparsed = r.unparsed_dates || [];
      const totalRowsDetected = r.total_rows_detected || [];
      const unparsedHtml = unparsed.length ? `
        <div style="margin-top:10px;background:#fff7ed;border:1px solid #fdba74;border-radius:8px;padding:10px;font-size:12px;">
          <div style="font-weight:700;color:#9a3412;margin-bottom:6px;">صفوف تحتاج مراجعة تاريخ (${unparsed.length}) — تم حفظها دون حذف:</div>
          <div style="max-height:110px;overflow:auto;">
            ${unparsed.map(u => `<div>صف ${u.row} | MRN: ${esc(u.mrn || 'بدون')} | EPS: ${esc(u.eps || '-')} (${esc(u.patient_name || '-')}) — دخول: <code>${esc(u.raw_adm || '-')}</code> / خروج: <code>${esc(u.raw_disch || '-')}</code></div>`).join('')}
          </div>
        </div>` : '';
      const totalRowHtml = totalRowsDetected.length ? `
        <div style="margin-top:10px;background:#e6f0f8;border:1px solid #93c5fd;border-radius:8px;padding:9px 11px;font-size:12px;color:#0f4c81;">
          <strong>تم رصد ${totalRowsDetected.length} صف إجمالي</strong> في الملف وتم حفظه بعلامة <em>"صف إجمالي"</em> (ولا يُحسب مرتين في إجمالي المؤشرات):
          ${totalRowsDetected.map(t => `<div class="num">صف ${t.row}: ${esc(t.label)} — المبلغ: ${fmt(t.amount)}</div>`).join('')}
        </div>` : '';
      const missingBtnHtml = (r.missing_data_count > 0) ? `
        <div style="margin-top:10px;text-align:center;">
          <button type="button" class="btn btn-danger btn-sm" id="btn-view-missing-after-import">
            عرض الصفوف ذات البيانات الناقصة (${r.missing_data_count})
          </button>
        </div>` : '';

      box.innerHTML = `
        <div style="background:${matched ? '#dcfce7' : '#fef3c7'};color:${matched ? '#15803d' : '#92400e'};padding:10px 12px;border-radius:8px;font-weight:700;">
          تم استيراد "${esc(r.filename)}" — صفوف الملف: ${r.source_non_empty_rows} | تم حفظها فعلياً: ${r.saved_rows} ${matched ? '✓ (مطابقة تامة 100%)' : ''}
        </div>
        <div class="import-stats">
          <div class="stat-box"><div class="n" style="color:var(--green);">${r.added}</div><div class="l">جديدة مضافة</div></div>
          <div class="stat-box"><div class="n" style="color:var(--primary);">${r.updated}</div><div class="l">محدّثة</div></div>
          <div class="stat-box"><div class="n" style="color:#64748b;">${r.skipped}</div><div class="l">متطابقة متخطاة</div></div>
          <div class="stat-box"><div class="n" style="color:var(--red);">${r.missing_data_count || 0}</div><div class="l">بيانات ناقصة (محفوظة)</div></div>
          <div class="stat-box"><div class="n" style="color:var(--purple);">${r.hijri_converted || 0}</div><div class="l">هجري → ميلادي</div></div>
          <div class="stat-box"><div class="n" style="color:var(--amber);">${r.empty_skipped || 0}</div><div class="l">صفوف فارغة 100%</div></div>
        </div>
        <div style="margin-top:8px;font-size:11.5px;color:#475569;text-align:center;">
          تفاصيل الناقص: بدون MRN: <strong>${r.missing_mrn_count || 0}</strong> | بدون/خطأ تاريخ: <strong>${r.missing_date_count || 0}</strong> | بدون/نص مبلغ: <strong>${r.missing_amount_count || 0}</strong>
        </div>
        <div style="margin-top:8px;background:#f0f9ff;border:1px solid #bae6fd;border-radius:8px;padding:7px 10px;font-size:12px;color:#0f4c81;text-align:center;">
          <div>
            ربط رقم الجوال:
            ${r.phone_col_mapped
              ? `<strong>${esc(r.phone_col_name || 'phone')} ← رقم الجوال</strong> | تم إدراج <strong>${r.phone_imported_count || 0}</strong> صف`
              : '<span style="color:#64748b;">لا يوجد عمود جوال بالملف</span>'}
            ${(r.phone_samples && r.phone_samples.length)
              ? `<div style="margin-top:4px;font-size:11.5px;color:#0369a1;">أمثلة مستوردة: ${r.phone_samples.map(p => `<code dir="ltr" style="background:#e0f2fe;padding:1px 6px;border-radius:4px;margin:0 2px;">${esc(p)}</code>`).join(' ')}</div>`
              : ''}
          </div>
          <div style="margin-top:4px;">
            الملاحظات:
            ${r.notes_col_mapped
              ? `مستوردة لـ <strong>${r.notes_imported_count || 0}</strong> صف`
              : '<span style="color:#64748b;">لا يوجد عمود ملاحظات بالملف</span>'}
          </div>
        </div>
        ${totalRowHtml}
        ${unparsedHtml}
        ${missingBtnHtml}
      `;
      const btnMissing = document.getElementById('btn-view-missing-after-import');
      if (btnMissing) {
        btnMissing.addEventListener('click', () => {
          closeModal('import-modal');
          state.filters.missing_only = true;
          $('f-missing').checked = true;
          $('missing-toggle-label').classList.add('active');
          loadDashboard();
        });
      }
      toast(`تم الاستيراد: +${r.added} مضاف، ${r.updated} محدّث، ${r.skipped} متخطى`, 'success');
      await loadDashboard();
    } catch (err) {
      box.innerHTML = `<div class="login-error">${esc(err.message)}</div>`;
      toast(err.message, 'error');
    } finally {
      $('import-file-input').value = '';
    }
  }

  // ─── Backup List ─────────────────────────────────────
  async function loadBackupsList() {
    const el = $('backups-list');
    try {
      const res = await API.get('/api/backup/list');
      const items = res.backups || [];
      el.innerHTML = items.length
        ? items.map(b => `
            <div style="display:flex;justify-content:space-between;padding:7px 9px;border:1px solid var(--border);border-radius:6px;margin-bottom:5px;background:var(--surface-alt);">
              <span class="num" style="font-weight:600;">${esc(b.filename)}</span>
              <span class="num" style="color:#64748b;">${b.size_kb} KB • ${esc(b.created_at)}</span>
            </div>`).join('')
        : '<div style="color:#64748b;">لا توجد نسخ احتياطية محفوظة بعد.</div>';
    } catch (err) {
      el.innerHTML = `<div class="login-error">${esc(err.message)}</div>`;
    }
  }

  // ─── Print Report Builder ────────────────────────────
  async function runPrint(orientation) {
    try {
      await API.get('/api/print/check');
    } catch (err) {
      toast(err.message, 'error');
      return;
    }

    const scope = $('print-scope').value;
    $('dynamic-print-orientation').textContent = `@media print { @page { size: A4 ${orientation}; margin: 8mm; @top-left{content:none;} @top-center{content:none;} @top-right{content:none;} @bottom-left{content:none;} @bottom-center{content:none;} @bottom-right{content:none;} } }`;

    let title = 'تقرير متابعة مرضى التعهدات';
    let tableHtml = '';

    if (scope === 'categories_summary') {
      title = 'تقرير ملخص التصنيفات — متابعة مرضى التعهدات';
      const cats = state.summary.by_category || [];
      const grandRem = cats.reduce((a, b) => a + Number(b.total_remaining || 0), 0);
      let tCount = 0, tDue = 0, tCol = 0, tRem = 0;
      const bodyRows = cats.map(c => {
        const cnt = Number(c.count || 0);
        const due = Number(c.total_due || 0);
        const col = Number(c.total_collected || 0);
        const rem = Number(c.total_remaining || 0);
        tCount += cnt; tDue += due; tCol += col; tRem += rem;
        const pct = grandRem > 0 ? ((rem / grandRem) * 100).toFixed(1) : '0.0';
        const bg = (c.bg_color && c.bg_color.toLowerCase() !== '#ffffff') ? c.bg_color : '';
        const br = c.border_color || '';
        const tdBg = bg ? `background:${bg} !important;-webkit-print-color-adjust:exact;print-color-adjust:exact;` : '';
        const firstBr = br ? `border-right:4px solid ${br} !important;` : '';
        return `
          <tr>
            <td style="${tdBg}${firstBr}text-align:right;font-weight:700;padding:7px 8px;">${esc(c.category)}</td>
            <td style="${tdBg}font-weight:600;padding:7px 8px;">${cnt}</td>
            <td style="${tdBg}padding:7px 8px;">${fmt(due)}</td>
            <td style="${tdBg}padding:7px 8px;">${fmt(col)}</td>
            <td style="${tdBg}font-weight:700;padding:7px 8px;">${fmt(rem)}</td>
            <td style="${tdBg}font-weight:700;padding:7px 8px;">${pct}%</td>
          </tr>`;
      }).join('');

      tableHtml = `
        <table class="print-table" style="font-size:9.5pt;">
          <thead>
            <tr>
              <th>اسم التصنيف</th>
              <th>عدد الحالات</th>
              <th>إجمالي المبلغ المستحق</th>
              <th>إجمالي المبلغ المحصّل</th>
              <th>إجمالي الرصيد المتبقي</th>
              <th>النسبة من إجمالي المتبقي (%)</th>
            </tr>
          </thead>
          <tbody>
            ${bodyRows || '<tr><td colspan="6" style="padding:14px;">لا توجد بيانات ضمن الفلاتر الحالية</td></tr>'}
          </tbody>
          <tfoot>
            <tr style="background:#e6f0f8 !important;-webkit-print-color-adjust:exact;print-color-adjust:exact;font-weight:800;">
              <td style="text-align:right;padding:8px;font-weight:800;color:#0f4c81;">الإجمالي الكلي</td>
              <td style="padding:8px;font-weight:800;color:#0f4c81;">${tCount}</td>
              <td style="padding:8px;font-weight:800;color:#0f4c81;">${fmt(tDue)}</td>
              <td style="padding:8px;font-weight:800;color:#0f4c81;">${fmt(tCol)}</td>
              <td style="padding:8px;font-weight:800;color:#0f4c81;">${fmt(tRem)}</td>
              <td style="padding:8px;font-weight:800;color:#0f4c81;">${grandRem > 0 ? '100.0%' : '0.0%'}</td>
            </tr>
          </tfoot>
        </table>`;
    } else if (scope === 'yearly_discharge') {
      title = 'التوزيع السنوي لمرضى التعهدات حسب سنة الخروج';
      const yearly = state.summary.yearly || [];
      let tCount = 0, tDue = 0, tCol = 0, tRem = 0;
      const bodyRows = yearly.map(y => {
        const cnt = Number(y.count || 0);
        const uniq = Number(y.unique_patients || 0);
        const due = Number(y.total_due || 0);
        const col = Number(y.total_collected || 0);
        const rem = Number(y.total_remaining || 0);
        tCount += cnt; tDue += due; tCol += col; tRem += rem;
        const yrLabel = y.year ? String(y.year) : 'غير محدد / تحتاج مراجعة تاريخ';
        return `
          <tr>
            <td style="text-align:right;font-weight:700;padding:7px 8px;">${esc(yrLabel)}</td>
            <td style="padding:7px 8px;font-weight:600;">${cnt}</td>
            <td style="padding:7px 8px;">${uniq}</td>
            <td style="padding:7px 8px;">${fmt(due)}</td>
            <td style="padding:7px 8px;">${fmt(col)}</td>
            <td style="padding:7px 8px;font-weight:700;">${fmt(rem)}</td>
            <td style="padding:7px 8px;font-weight:700;">${Number(y.collection_rate || 0).toFixed(1)}%</td>
            <td style="padding:7px 8px;font-weight:700;">${Number(y.remaining_share_pct || 0).toFixed(1)}%</td>
          </tr>`;
      }).join('');
      const grandRate = tDue > 0 ? ((tCol / tDue) * 100).toFixed(1) : '0.0';
      const totalUniqueAll = state.kpis?.unique_patients ?? 0;

      tableHtml = `
        <table class="print-table" style="font-size:9pt;">
          <thead>
            <tr>
              <th>سنة الخروج</th>
              <th>عدد الحالات</th>
              <th>المرضى الفريدين (MRN)</th>
              <th>إجمالي المستحق</th>
              <th>إجمالي المحصّل</th>
              <th>إجمالي المتبقي</th>
              <th>نسبة التحصيل (%)</th>
              <th>نسبة من إجمالي المتبقي (%)</th>
            </tr>
          </thead>
          <tbody>
            ${bodyRows || '<tr><td colspan="8" style="padding:14px;">لا توجد بيانات ضمن الفلاتر الحالية</td></tr>'}
          </tbody>
          <tfoot>
            <tr style="background:#e6f0f8 !important;-webkit-print-color-adjust:exact;print-color-adjust:exact;font-weight:800;">
              <td style="text-align:right;padding:8px;font-weight:800;color:#0f4c81;">الإجمالي الكلي</td>
              <td style="padding:8px;font-weight:800;color:#0f4c81;">${tCount}</td>
              <td style="padding:8px;font-weight:800;color:#0f4c81;">${totalUniqueAll}</td>
              <td style="padding:8px;font-weight:800;color:#0f4c81;">${fmt(tDue)}</td>
              <td style="padding:8px;font-weight:800;color:#0f4c81;">${fmt(tCol)}</td>
              <td style="padding:8px;font-weight:800;color:#0f4c81;">${fmt(tRem)}</td>
              <td style="padding:8px;font-weight:800;color:#0f4c81;">${grandRate}%</td>
              <td style="padding:8px;font-weight:800;color:#0f4c81;">${tRem > 0 ? '100.0%' : '0.0%'}</td>
            </tr>
          </tfoot>
        </table>`;
    } else if (scope === 'monthly') {
      title = 'التقرير الشهري والسنوي لمديونية مرضى التعهدات';
      const monthly = state.summary.monthly || [];
      tableHtml = `
        <table class="print-table">
          <thead><tr><th>السنة</th><th>الشهر</th><th>عدد الحالات</th><th>المستحق</th><th>المحصّل</th><th>المتبقي</th><th>نسبة التحصيل</th></tr></thead>
          <tbody>
            ${monthly.map(m => `
              <tr>
                <td>${m.year || '-'}</td>
                <td>${esc(m.month_name)}</td>
                <td>${m.count}</td>
                <td>${fmt(m.total_due)}</td>
                <td>${fmt(m.total_collected)}</td>
                <td>${fmt(m.total_remaining)}</td>
                <td>${m.collection_rate}%</td>
              </tr>`).join('')}
          </tbody>
        </table>`;
    } else if (scope === 'duplicates') {
      title = 'تقرير المرضى ذوي أرقام الملفات المكررة (MRN)';
      const dups = state.summary.duplicates || [];
      tableHtml = `
        <table class="print-table">
          <thead><tr><th>#</th><th>MRN</th><th>اسم المريض</th><th>عدد الحالات</th><th>الحلقات (EPS)</th><th>إجمالي المستحق</th><th>المحصّل</th><th>المتبقي</th></tr></thead>
          <tbody>
            ${dups.map((d, i) => `
              <tr>
                <td>${i + 1}</td>
                <td>${esc(d.mrn)}</td>
                <td style="text-align:right;">${esc(d.patient_name)}</td>
                <td>${d.count}</td>
                <td>${esc((d.eps_list || []).join(', '))}</td>
                <td>${fmt(d.total_due)}</td>
                <td>${fmt(d.total_collected)}</td>
                <td>${fmt(d.total_remaining)}</td>
              </tr>`).join('')}
          </tbody>
        </table>`;
    } else {
      const hasDiscounts = state.cases.some(c => Number(c.discount || 0) > 0.005);
      tableHtml = `
        <table class="print-table">
          <thead>
            <tr>
              <th>#</th><th>MRN</th><th>EPS</th><th>اسم المريض</th>
              <th>الدخول</th><th>الخروج</th><th>المستحق</th><th>المحصّل</th>${hasDiscounts ? '<th>الخصم</th>' : ''}<th>المتبقي</th>
              <th>حالة المتابعة</th><th>التصنيف</th><th>الملاحظات</th><th>رقم الجوال</th><th>تكرار</th><th>المتابعة القادمة</th>
            </tr>
          </thead>
          <tbody>
            ${state.cases.map((c, i) => {
              const catVal = (c.category || 'تعهدات').trim();
              const cs = getRowCategoryStyle(catVal);
              const tdBg = cs.bg ? `background:${cs.bg} !important;-webkit-print-color-adjust:exact;print-color-adjust:exact;` : '';
              return `
              <tr>
                <td style="${tdBg}${cs.firstTdStyle}">${i + 1}</td>
                <td style="${tdBg}">${esc(c.mrn || '-')}</td>
                <td style="${tdBg}">${esc(c.eps || '-')}</td>
                <td style="${tdBg}text-align:right;">${esc(c.patient_name)}</td>
                <td style="${tdBg}">${esc(fmtDateDMY(c.adm_date))}</td>
                <td style="${tdBg}">${esc(fmtDateDMY(c.disch_date))}</td>
                <td style="${tdBg}">${fmt(c.bal_to_be_paid)}</td>
                <td style="${tdBg}">${fmt(c.collected_amount)}</td>
                ${hasDiscounts ? `<td style="${tdBg}">${fmt(c.discount || 0)}</td>` : ''}
                <td style="${tdBg}">${fmt(c.remaining_amount)}</td>
                <td style="${tdBg}">${esc(c.followup_status)}</td>
                <td style="${tdBg}">${esc(catVal)}</td>
                <td style="${tdBg}text-align:right;">${esc(c.notes || '-')}</td>
                <td style="${tdBg}" dir="ltr">${esc(c.phone || '-')}</td>
                <td style="${tdBg}">${c.mrn_count > 1 ? `مكرر (${c.mrn_count})` : '-'}</td>
                <td style="${tdBg}">${esc(c.next_followup_date || '-')}</td>
              </tr>`;
            }).join('')}
          </tbody>
        </table>`;
    }

    $('print-area').innerHTML = `
      <div class="print-header">
        <h1>${title}</h1>
      </div>
      ${tableHtml}
      <div class="print-signature">إعداد محاسب / هشام مجدي</div>
    `;

    closeModal('print-modal');
    setTimeout(() => window.print(), 120);
  }

  // ─── Event Binding ───────────────────────────────────
  let searchTimer = null;

  function bindEvents() {
    $('toggle-login-pwd').addEventListener('click', () => {
      const inp = $('login-password');
      inp.type = inp.type === 'password' ? 'text' : 'password';
    });

    $('login-form').addEventListener('submit', async (e) => {
      e.preventDefault();
      $('login-error').classList.add('hidden');
      const btn = $('login-submit');
      btn.disabled = true;
      btn.textContent = 'جاري التحقق...';
      try {
        const res = await API.post('/api/auth/login', {
          username: $('login-username').value.trim(),
          password: $('login-password').value,
        });
        API.setToken(res.token);
        await enterApp(res.user);
      } catch (err) {
        $('login-error').textContent = err.message;
        $('login-error').classList.remove('hidden');
      } finally {
        btn.disabled = false;
        btn.textContent = 'تسجيل الدخول';
      }
    });

    $('btn-logout').addEventListener('click', async () => {
      try { await API.post('/api/auth/logout'); } catch (_) {}
      API.setToken('');
      showLogin();
    });

    document.querySelectorAll('.nav-item').forEach(btn => {
      btn.addEventListener('click', () => switchView(btn.dataset.view));
    });

    // Filters
    $('f-search').addEventListener('input', (e) => {
      clearTimeout(searchTimer);
      searchTimer = setTimeout(() => {
        state.filters.search = e.target.value.trim();
        loadDashboard();
      }, 220);
    });
    ['f-year', 'f-month', 'f-category', 'f-status'].forEach(id => {
      $(id).addEventListener('change', (e) => {
        const key = id === 'f-status' ? 'followup_status' : id.slice(2);
        state.filters[key] = e.target.value;
        loadDashboard();
      });
    });
    $('f-sort').addEventListener('change', (e) => {
      const [sb, sd] = (e.target.value || 'remaining:desc').split(':');
      state.filters.sort_by = sb || 'remaining';
      state.filters.sort_dir = sd || 'desc';
      updateSortUI();
      loadDashboard();
    });
    $('th-sort-remaining').addEventListener('click', () => {
      if (state.filters.sort_by === 'remaining') {
        state.filters.sort_dir = state.filters.sort_dir === 'desc' ? 'asc' : 'desc';
      } else {
        state.filters.sort_by = 'remaining';
        state.filters.sort_dir = 'desc';
      }
      updateSortUI();
      loadDashboard();
    });
    $('f-dups').addEventListener('change', (e) => {
      state.filters.duplicates_only = e.target.checked;
      $('dup-toggle-label').classList.toggle('active', e.target.checked);
      loadDashboard();
    });
    $('f-missing').addEventListener('change', (e) => {
      state.filters.missing_only = e.target.checked;
      $('missing-toggle-label').classList.toggle('active', e.target.checked);
      loadDashboard();
    });
    $('f-deleted').addEventListener('change', (e) => {
      state.filters.include_deleted = e.target.checked;
      loadDashboard();
    });
    $('btn-reset-filters').addEventListener('click', () => {
      state.filters = {
        search: '', year: '', month: '', category: '',
        followup_status: '', duplicates_only: false, missing_only: false, include_deleted: false,
        sort_by: 'remaining', sort_dir: 'desc',
      };
      $('f-search').value = '';
      $('f-year').value = '';
      $('f-month').value = '';
      $('f-category').value = '';
      $('f-status').value = '';
      $('f-sort').value = 'remaining:desc';
      $('f-dups').checked = false;
      $('f-missing').checked = false;
      $('f-deleted').checked = false;
      $('dup-toggle-label').classList.remove('active');
      $('missing-toggle-label').classList.remove('active');
      updateSortUI();
      loadDashboard();
    });

    // ─── Undo Last Import Modal (Admin Only) ────────────────
    async function loadLegacyGroupsUI() {
      const sec = $('ui-legacy-section');
      const listEl = $('ui-legacy-list');
      const prevEl = $('ui-legacy-preview');
      prevEl.classList.add('hidden');
      try {
        const res = await API.get('/api/imports/legacy-groups');
        const groups = res.groups || [];
        if (!groups.length) {
          sec.classList.add('hidden');
          return;
        }
        sec.classList.remove('hidden');
        listEl.innerHTML = groups.map(g => `
          <div style="display:flex;align-items:center;justify-content:space-between;gap:8px;padding:7px 9px;border:1px solid var(--border);border-radius:7px;background:#f8fafc;font-size:11.5px;flex-wrap:wrap;">
            <div>
              <strong>${esc(g.source_file)}</strong>
              <span class="num" style="color:#64748b;margin-right:6px;">(${esc(g.created_min)})</span>
              <div style="color:#334155;">عدد السجلات: <strong>${g.cnt}</strong> | الإجمالي: <strong class="num">${fmt(g.total_bal)}</strong></div>
            </div>
            <div style="display:flex;gap:6px;">
              <button type="button" class="btn btn-outline btn-sm btn-prev-legacy" data-sf="${esc(g.source_file)}" data-cm="${esc(g.created_min)}">معاينة</button>
              <button type="button" class="btn btn-danger btn-sm btn-del-legacy" data-sf="${esc(g.source_file)}" data-cm="${esc(g.created_min)}" data-cnt="${g.cnt}">حذف هذه المجموعة فقط</button>
            </div>
          </div>
        `).join('');

        listEl.querySelectorAll('.btn-prev-legacy').forEach(b => {
          b.addEventListener('click', async () => {
            try {
              const qs = API.qs({ source_file: b.dataset.sf, created_min: b.dataset.cm });
              const p = await API.get(`/api/imports/legacy-group/preview${qs}`);
              const items = p.samples || [];
              prevEl.innerHTML = `<strong>أمثلة من "${esc(b.dataset.sf)}" (${esc(b.dataset.cm)}):</strong>` +
                items.map(s => `<div>• MRN: ${esc(s.mrn || 'بدون')} | EPS: ${esc(s.eps || '-')} | ${esc(s.patient_name || '-')} — <span class="num">${fmt(s.bal_to_be_paid)}</span></div>`).join('');
              prevEl.classList.remove('hidden');
            } catch (err) {
              toast(err.message, 'error');
            }
          });
        });

        listEl.querySelectorAll('.btn-del-legacy').forEach(b => {
          b.addEventListener('click', async () => {
            if (!confirm(`سيتم حذف ${b.dataset.cnt} سجل من "${b.dataset.sf}" (${b.dataset.cm}) فقط مع أخذ نسخة احتياطية تلقائية قبل الحذف. هل تريد المتابعة؟`)) return;
            try {
              const qs = API.qs({ source_file: b.dataset.sf, created_min: b.dataset.cm });
              const r = await API.del(`/api/imports/legacy-group${qs}`);
              toast(`تم حذف ${r.deleted_count} سجل من المجموعة بنجاح (نسخة الأمان: ${r.safety_backup})`, 'success');
              await loadLegacyGroupsUI();
              await loadDashboard();
            } catch (err) {
              toast(err.message, 'error');
            }
          });
        });
      } catch (_) {
        sec.classList.add('hidden');
      }
    }

    $('btn-open-undo-import').addEventListener('click', async () => {
      $('ui-loading').classList.remove('hidden');
      $('ui-empty').classList.add('hidden');
      $('ui-content').classList.add('hidden');
      $('btn-confirm-undo-import').classList.add('hidden');
      openModal('undo-import-modal');
      loadLegacyGroupsUI();
      try {
        const res = await API.get('/api/imports/last');
        $('ui-loading').classList.add('hidden');
        if (!res.has_last || !res.batch) {
          $('ui-empty').classList.remove('hidden');
          return;
        }
        const b = res.batch;
        $('ui-filename').textContent = b.filename || '-';
        $('ui-uploaded-at').textContent = b.uploaded_at || '-';
        $('ui-uploaded-by').textContent = b.uploaded_by || '-';
        $('ui-linked-count').textContent = res.linked_cases_count || 0;
        $('ui-linked-amount').textContent = fmt(res.linked_total_amount || 0);

        const updCnt = Number(b.updated_count || 0);
        const warnBox = $('ui-updated-warning');
        if (updCnt > 0) {
          $('ui-updated-count').textContent = updCnt;
          $('ui-restore-option').classList.toggle('hidden', !res.has_backup);
          $('ui-backup-name').textContent = b.backup_filename || '';
          warnBox.classList.remove('hidden');
        } else {
          warnBox.classList.add('hidden');
        }
        const defRadio = document.querySelector('input[name="ui-mode"][value="delete_added"]');
        if (defRadio) defRadio.checked = true;

        $('ui-content').classList.remove('hidden');
        $('btn-confirm-undo-import').classList.remove('hidden');
      } catch (err) {
        $('ui-loading').classList.add('hidden');
        closeModal('undo-import-modal');
        toast(err.message, 'error');
      }
    });

    $('btn-confirm-undo-import').addEventListener('click', async () => {
      const checkedRadio = document.querySelector('input[name="ui-mode"]:checked');
      const mode = checkedRadio ? checkedRadio.value : 'delete_added';
      const btn = $('btn-confirm-undo-import');
      btn.disabled = true;
      btn.textContent = 'جاري التنفيذ...';
      try {
        const res = await API.del(`/api/imports/last?mode=${encodeURIComponent(mode)}`);
        closeModal('undo-import-modal');
        if (res.mode === 'restore_backup') {
          toast(`تمت استعادة النسخة السابقة لملف "${res.filename}" بنجاح`, 'success');
        } else {
          toast(`تم حذف آخر ملف Excel "${res.filename}" (${res.deleted_count} سجل) بنجاح`, 'success');
        }
        await loadDashboard();
        if (state.activeView === 'audit') await loadAuditLogs();
      } catch (err) {
        toast(err.message, 'error');
      } finally {
        btn.disabled = false;
        btn.textContent = 'تأكيد حذف آخر نسخة';
      }
    });

    // ─── Reconciliation Modal (Preview & Apply) ──────────────
    let recState = { filename: '', items: [] };

    function resetReconcileUI() {
      recState = { filename: '', items: [] };
      $('rec-file-input').value = '';
      $('rec-loading').classList.add('hidden');
      $('rec-error').classList.add('hidden');
      $('rec-preview-area').classList.add('hidden');
      $('btn-apply-reconcile').disabled = true;
      $('rec-selected-count').textContent = '0';
    }

    function updateRecSelectedCount() {
      const checked = document.querySelectorAll('.rec-row-check:checked');
      $('rec-selected-count').textContent = checked.length;
      $('btn-apply-reconcile').disabled = checked.length === 0;
    }

    async function handleReconcileFile(file) {
      if (!file) return;
      $('rec-error').classList.add('hidden');
      $('rec-preview-area').classList.add('hidden');
      $('rec-loading').classList.remove('hidden');
      $('btn-apply-reconcile').disabled = true;

      const fd = new FormData();
      fd.append('file', file);
      try {
        const res = await API.upload('/api/reconcile/preview', fd);
        recState = { filename: res.filename, items: res.items || [] };
        const s = res.summary || {};

        $('rec-extra-banner').textContent =
          `الملف: "${res.filename}" — تم تجاهل ${s.extra_in_file_count || 0} صف غير موجود بالنظام (لم يتم إضافة أي مريض جديد).`;

        $('rec-summary-stats').innerHTML = `
          <div class="stat-box"><div class="n" style="color:var(--primary);">${s.changed_count || 0}</div><div class="l">سيتغير رصيدها</div></div>
          <div class="stat-box"><div class="n" style="color:var(--teal);font-size:17px;">${fmt(s.expected_newly_collected || 0)}</div><div class="l">إجمالي المحصّل الجديد المتوقع</div></div>
          <div class="stat-box"><div class="n" style="color:#64748b;">${s.unchanged_count || 0}</div><div class="l">مطابقة بدون تغيير</div></div>
          <div class="stat-box"><div class="n" style="color:var(--amber);">${s.unmatched_in_db_count || 0}</div><div class="l">في النظام وغير موجودة بالملف</div></div>
          <div class="stat-box"><div class="n" style="color:var(--red);">${s.negative_count || 0}</div><div class="l">فرق سالب يحتاج مراجعة</div></div>
          ${s.suggested_count ? `<div class="stat-box"><div class="n" style="color:#b45309;">${s.suggested_count}</div><div class="l">مطابقة مقترحة (MRN فقط)</div></div>` : ''}
        `;

        const tbody = $('rec-preview-tbody');
        if (!recState.items.length) {
          tbody.innerHTML = '<tr><td colspan="9" class="empty-state">لا توجد أي تغييرات أرصدة مطابقة بين الملف والنظام.</td></tr>';
        } else {
          tbody.innerHTML = recState.items.map((it, idx) => {
            const trStyle = it.kind === 'negative'
              ? 'background:#fee2e2;'
              : (it.kind === 'suggested' ? 'background:#fef9c3;' : '');
            const diffColor = it.delta_collected >= 0 ? 'var(--teal)' : 'var(--red)';
            return `
              <tr style="${trStyle}">
                <td><input type="checkbox" class="rec-row-check" data-idx="${idx}" data-kind="${it.kind}" ${it.default_checked ? 'checked' : ''} /></td>
                <td class="num" style="font-weight:700;">${esc(it.mrn)}</td>
                <td class="num">${esc(it.eps || '-')}</td>
                <td class="text-right" style="font-weight:600;">${esc(it.patient_name || '-')}</td>
                <td class="num">${fmt(it.original_balance)}</td>
                <td class="num">${fmt(it.old_remaining)}</td>
                <td class="num" style="font-weight:700;color:var(--primary);">${fmt(it.new_remaining)}</td>
                <td class="num" style="font-weight:700;color:${diffColor};">${fmt(it.new_collected)} <small>(${it.delta_collected >= 0 ? '+' : ''}${fmt(it.delta_collected)})</small></td>
                <td class="text-right" style="font-size:11.5px;${it.kind === 'negative' ? 'color:#991b1b;font-weight:700;' : ''}">${esc(it.note)}</td>
              </tr>
            `;
          }).join('');
          tbody.querySelectorAll('.rec-row-check').forEach(chk => {
            chk.addEventListener('change', updateRecSelectedCount);
          });
        }
        $('rec-preview-area').classList.remove('hidden');
        updateRecSelectedCount();
      } catch (err) {
        $('rec-error').textContent = err.message;
        $('rec-error').classList.remove('hidden');
      } finally {
        $('rec-loading').classList.add('hidden');
        $('rec-file-input').value = '';
      }
    }

    $('btn-open-reconcile').addEventListener('click', () => {
      resetReconcileUI();
      openModal('reconcile-modal');
    });

    const recDz = $('rec-dropzone');
    recDz.addEventListener('click', () => $('rec-file-input').click());
    $('rec-file-input').addEventListener('change', (e) => handleReconcileFile(e.target.files[0]));
    recDz.addEventListener('dragover', (e) => { e.preventDefault(); recDz.classList.add('dragover'); });
    recDz.addEventListener('dragleave', () => recDz.classList.remove('dragover'));
    recDz.addEventListener('drop', (e) => {
      e.preventDefault();
      recDz.classList.remove('dragover');
      handleReconcileFile(e.dataTransfer.files[0]);
    });

    $('rec-select-exact').addEventListener('click', () => {
      document.querySelectorAll('.rec-row-check').forEach(chk => {
        chk.checked = chk.dataset.kind === 'changed';
      });
      updateRecSelectedCount();
    });
    $('rec-unselect-all').addEventListener('click', () => {
      document.querySelectorAll('.rec-row-check').forEach(chk => { chk.checked = false; });
      updateRecSelectedCount();
    });

    $('btn-apply-reconcile').addEventListener('click', async () => {
      const selected = [];
      document.querySelectorAll('.rec-row-check:checked').forEach(chk => {
        const it = recState.items[Number(chk.dataset.idx)];
        if (it) selected.push(it);
      });
      if (!selected.length) return;
      if (!confirm(`سيتم تحديث أرصدة ${selected.length} حالة وأخذ نسخة احتياطية تلقائية قبل الحفظ. هل تريد المتابعة؟`)) return;

      const btn = $('btn-apply-reconcile');
      btn.disabled = true;
      btn.textContent = 'جاري التطبيق...';
      try {
        const res = await API.post('/api/reconcile/apply', {
          filename: recState.filename,
          items: selected,
        });
        closeModal('reconcile-modal');
        toast(`تمت المطابقة وتحديث ${res.updated_count} حالة بنجاح (نسخة الأمان: ${res.safety_backup})`, 'success');
        await loadDashboard();
      } catch (err) {
        toast(err.message, 'error');
      } finally {
        btn.textContent = 'اعتماد وتطبيق المطابقة';
        updateRecSelectedCount();
      }
    });

    // Topbar actions
    $('btn-open-import').addEventListener('click', () => {
      $('import-status').classList.add('hidden');
      openModal('import-modal');
    });
    $('btn-export-excel').addEventListener('click', async () => {
      try {
        const qs = API.qs(currentFilterParams());
        await API.download(`/api/export/excel${qs}`, 'undertakings_report.xlsx');
        toast('تم تصدير ملف Excel بنجاح', 'success');
      } catch (err) {
        toast(err.message, 'error');
      }
    });
    $('btn-open-print').addEventListener('click', () => {
      $('print-scope').value = 'cases';
      openModal('print-modal');
    });
    $('btn-print-cat-summary').addEventListener('click', () => {
      $('print-scope').value = 'categories_summary';
      openModal('print-modal');
    });
    $('btn-print-yearly-discharge').addEventListener('click', () => {
      $('print-scope').value = 'yearly_discharge';
      openModal('print-modal');
    });
    $('btn-print-portrait').addEventListener('click', () => runPrint('portrait'));
    $('btn-print-landscape').addEventListener('click', () => runPrint('landscape'));

    $('btn-open-backup').addEventListener('click', () => {
      loadBackupsList();
      openModal('backup-modal');
    });
    $('btn-download-backup').addEventListener('click', async () => {
      try {
        const fname = await API.download('/api/backup/create', 'backup.db', 'POST');
        toast(`تم إنشاء النسخة الاحتياطية: ${fname}`, 'success');
        loadBackupsList();
      } catch (err) {
        toast(err.message, 'error');
      }
    });
    $('restore-file-input').addEventListener('change', async (e) => {
      const f = e.target.files[0];
      if (!f) return;
      if (!confirm('سيتم استبدال قاعدة البيانات الحالية بالملف المرفوع (مع حفظ نسخة أمان تلقائية قبل الاستعادة). هل تريد المتابعة؟')) {
        e.target.value = '';
        return;
      }
      const fd = new FormData();
      fd.append('file', f);
      try {
        const res = await API.upload('/api/backup/restore', fd);
        toast(`تمت الاستعادة بنجاح (نسخة الأمان: ${res.safety_backup})`, 'success');
        loadBackupsList();
        await loadDashboard();
      } catch (err) {
        toast(err.message, 'error');
      } finally {
        e.target.value = '';
      }
    });

    // Topbar Reset All Data (Admin only)
    const openResetAllModal = async () => {
      $('ra-confirm-input').value = '';
      $('ra-create-backup').checked = true;
      $('btn-confirm-reset-all').disabled = true;
      $('ra-count').textContent = '...';
      $('ra-total-due').textContent = '...';
      openModal('reset-all-modal');
      try {
        const allRes = await API.get('/api/cases');
        $('ra-count').textContent = allRes.kpis?.total_cases ?? 0;
        $('ra-total-due').textContent = fmt(allRes.kpis?.total_due ?? 0);
      } catch (_) {
        $('ra-count').textContent = state.kpis?.total_cases ?? 0;
        $('ra-total-due').textContent = fmt(state.kpis?.total_due ?? 0);
      }
      setTimeout(() => $('ra-confirm-input').focus(), 80);
    };

    $('btn-open-reset-all').addEventListener('click', openResetAllModal);

    $('ra-confirm-input').addEventListener('input', (e) => {
      const val = e.target.value.trim();
      const ok = val === 'حذف' || val.toUpperCase() === 'DELETE';
      $('btn-confirm-reset-all').disabled = !ok;
    });

    $('btn-confirm-reset-all').addEventListener('click', async () => {
      const confirmText = $('ra-confirm-input').value.trim();
      const makeBackup = $('ra-create-backup').checked;
      const btn = $('btn-confirm-reset-all');
      btn.disabled = true;
      btn.textContent = 'جاري الحذف...';
      try {
        const qs = API.qs({
          confirm_text: confirmText,
          create_backup: makeBackup ? 'true' : 'false',
        });
        const res = await API.del(`/api/cases/reset-all${qs}`);
        closeModal('reset-all-modal');
        state.filters = {
          search: '', year: '', month: '', category: '',
          followup_status: '', duplicates_only: false, include_deleted: false,
        };
        $('f-search').value = '';
        $('f-year').value = '';
        $('f-month').value = '';
        $('f-category').value = '';
        $('f-status').value = '';
        $('f-dups').checked = false;
        $('f-deleted').checked = false;
        $('dup-toggle-label').classList.remove('active');

        const backupMsg = res.safety_backup ? ` (نسخة احتياطية: ${res.safety_backup})` : '';
        toast(`تم حذف جميع البيانات بنجاح${backupMsg}`, 'success');
        await loadDashboard();
        if (state.activeView === 'audit') await loadAuditLogs();
      } catch (err) {
        toast(err.message, 'error');
      } finally {
        btn.textContent = 'تأكيد الحذف النهائي';
      }
    });

    // Also route the backup modal button to the same safe confirmation modal
    $('btn-reset-all-data').addEventListener('click', () => {
      closeModal('backup-modal');
      openResetAllModal();
    });

    // Import Dropzone
    const dz = $('import-dropzone');
    dz.addEventListener('click', () => $('import-file-input').click());
    $('import-file-input').addEventListener('change', (e) => handleImportFile(e.target.files[0]));
    dz.addEventListener('dragover', (e) => { e.preventDefault(); dz.classList.add('dragover'); });
    dz.addEventListener('dragleave', () => dz.classList.remove('dragover'));
    dz.addEventListener('drop', (e) => {
      e.preventDefault();
      dz.classList.remove('dragover');
      handleImportFile(e.dataTransfer.files[0]);
    });

    // Drawer
    $('dr-close').addEventListener('click', closeAllOverlays);
    $('dr-close-2').addEventListener('click', closeAllOverlays);
    $('backdrop').addEventListener('click', closeAllOverlays);
    $('dr-collected').addEventListener('input', () => updateRemainingPreview('collected'));
    $('dr-system-remaining').addEventListener('input', () => updateRemainingPreview('system_remaining'));
    $('dr-bal-input').addEventListener('input', () => updateRemainingPreview('balance'));
    $('dr-btn-full-paid').addEventListener('click', () => {
      if (!state.activeCase) return;
      const prevRem = round2(state.activeCase.prev_remaining ?? Number(state.activeCase.remaining_amount || 0));
      $('dr-system-remaining').value = '0.00';
      $('dr-collected').value = prevRem.toFixed(2);
      $('dr-status').value = 'تم السداد بالكامل';
      updateRemainingPreview();
    });
    $('dr-form').addEventListener('submit', async (e) => {
      e.preventDefault();
      if (!state.activeCase) return;
      try {
        await API.put(`/api/cases/${state.activeCase.id}/followup`, {
          mrn: $('dr-mrn').value.trim(),
          eps: $('dr-eps').value.trim(),
          patient_name: $('dr-edit-name').value.trim(),
          adm_date: $('dr-adm-input').value.trim(),
          disch_date: $('dr-disch-input').value.trim(),
          bal_to_be_paid: Number($('dr-bal-input').value || 0),
          followup_status: $('dr-status').value,
          category: state.user?.permissions?.can_edit_category ? $('dr-category').value : undefined,
          new_paid: Number($('dr-collected').value || 0),
          new_remaining: Number($('dr-system-remaining').value || 0),
          last_contact_date: $('dr-last-contact').value,
          next_followup_date: $('dr-next-followup').value,
          assigned_to: $('dr-assigned').value.trim(),
          phone: $('dr-phone').value.trim(),
          notes: $('dr-notes').value.trim(),
        });
        toast('تم حفظ التعديلات وتسجيلها في السجل', 'success');
        await loadDashboard();
        await openCaseDrawer(state.activeCase.id);
      } catch (err) {
        toast(err.message, 'error');
      }
    });

    // Discount attachment: Scan from WIA fi-7160, Upload, Preview, Delete
    if ($('btn-upload-discount')) {
      $('btn-upload-discount').addEventListener('click', () => {
        if (!state.activeCase) return;
        $('dr-discount-file-input').click();
      });
    }
    if ($('dr-discount-file-input')) {
      $('dr-discount-file-input').addEventListener('change', async (e) => {
        const files = Array.from(e.target.files || []);
        if (!files.length || !state.activeCase) return;
        const fd = new FormData();
        files.forEach(f => fd.append('files', f));
        try {
          const res = await API.upload(`/api/cases/${state.activeCase.id}/attachments`, fd);
          state.activeCase = { ...state.activeCase, ...res.case };
          const canManage = Boolean(state.user?.role === 'admin' || state.user?.permissions?.can_edit_amounts) && !state.activeCase.is_deleted;
          renderDiscountAttachments(res.attachments || [], canManage);
          toast(`تم رفع ${files.length} مرفق بنجاح`, 'success');
          await loadDashboard();
        } catch (err) {
          toast(err.message, 'error');
        } finally {
          e.target.value = '';
        }
      });
    }
    if ($('btn-scan-discount')) {
      $('btn-scan-discount').addEventListener('click', async () => {
        if (!state.activeCase) return;
        const btn = $('btn-scan-discount');
        const prog = $('dr-scan-progress');
        btn.disabled = true;
        if (prog) prog.classList.remove('hidden');
        try {
          const res = await fetch(`/api/cases/${state.activeCase.id}/scan-discount`, {
            method: 'POST',
            headers: { 'Authorization': `Bearer ${API.getToken()}` },
            credentials: 'same-origin',
          });
          const data = await res.json().catch(() => ({}));
          if (!res.ok) throw new Error(data.detail || 'تعذر المسح الضوئي من السكانر');
          state.activeCase = { ...state.activeCase, ...data.case };
          const canManage = Boolean(state.user?.role === 'admin' || state.user?.permissions?.can_edit_amounts) && !state.activeCase.is_deleted;
          renderDiscountAttachments(data.attachments || [], canManage);
          toast(`تمت إضافة ورقة الخصم بنجاح من ${data.device || 'fi-7160'}`, 'success');
          await loadDashboard();
        } catch (err) {
          toast(err.message, 'error');
        } finally {
          btn.disabled = false;
          if (prog) prog.classList.add('hidden');
        }
      });
    }
    if ($('dp-print-btn')) {
      $('dp-print-btn').addEventListener('click', () => {
        const items = state.activeAttachments || [];
        printSingleAttachment(items[state.previewAttIndex || 0]);
      });
    }
    if ($('dp-prev-btn')) {
      $('dp-prev-btn').addEventListener('click', () => {
        openAttachmentPreview((state.previewAttIndex || 0) - 1);
      });
    }
    if ($('dp-next-btn')) {
      $('dp-next-btn').addEventListener('click', () => {
        openAttachmentPreview((state.previewAttIndex || 0) + 1);
      });
    }
    $('btn-open-add-case').addEventListener('click', () => {
      $('ac-mrn').value = '';
      $('ac-eps').value = '';
      $('ac-name').value = '';
      $('ac-adm').value = '';
      $('ac-disch').value = '';
      $('ac-bal').value = '0';
      const acCatSel = $('ac-category');
      acCatSel.innerHTML = getCategoryOptions().map(o => `<option value="${esc(o)}">${esc(o)}</option>`).join('');
      acCatSel.value = 'تعهدات';
      $('ac-status').value = 'قيد المتابعة';
      $('ac-phone').value = '';
      $('ac-notes').value = '';
      openModal('add-case-modal');
    });

    // ─── Categories Management Modal ─────────────────────────
    const CAT_PRESETS = [
      { bg: '#e0f2fe', br: '#0284c7', title: 'أزرق سماوي' },
      { bg: '#dcfce7', br: '#15803d', title: 'أخضر' },
      { bg: '#fce7f3', br: '#be185d', title: 'وردي' },
      { bg: '#e0e7ff', br: '#4338ca', title: 'نيلي' },
      { bg: '#fef3c7', br: '#b45309', title: 'كهرماني' },
      { bg: '#fee2e2', br: '#b91c1c', title: 'أحمر فاتح' },
      { bg: '#f1f5f9', br: '#475569', title: 'رمادي' },
    ];

    function updateCatPreview() {
      const bg = $('cat-bg-color').value || '#ffffff';
      const br = $('cat-border-color').value || '#0f4c81';
      const name = ($('cat-name').value || '').trim() || 'التصنيف الجديد';
      $('cat-bg-hex').value = bg;
      $('cat-border-hex').value = br;
      $('cat-live-preview').style.background = bg;
      $('cat-live-preview').style.borderRight = br ? `4px solid ${br}` : '1px solid #cbd5e1';
      $('cat-preview-badge').textContent = name;
    }

    function resetCatForm() {
      $('cat-id').value = '';
      $('cat-name').value = '';
      $('cat-bg-color').value = '#e0f2fe';
      $('cat-border-color').value = '#0284c7';
      $('cat-submit-btn').textContent = '+ إضافة تصنيف';
      $('cat-cancel-edit').classList.add('hidden');
      updateCatPreview();
    }

    function renderCategoriesModalList() {
      const listEl = $('categories-list');
      const cats = state.categoriesMeta || [];
      if (!cats.length) {
        listEl.innerHTML = '<div class="empty-state">لا توجد تصنيفات</div>';
        return;
      }
      listEl.innerHTML = cats.map(c => {
        const bg = c.bg_color || '#ffffff';
        const br = c.border_color || '#cbd5e1';
        const isDef = Boolean(Number(c.is_default || 0));
        return `
          <div style="display:flex;align-items:center;justify-content:space-between;gap:10px;padding:8px 11px;border-radius:8px;border:1px solid #e2e8f0;border-right:4px solid ${esc(br)};background:${esc(bg)};">
            <div>
              <strong style="font-size:13px;">${esc(c.name)}</strong>
              <small style="color:#475569;margin-right:6px;">(${c.count || 0} حالة)</small>
              ${isDef ? '<span class="badge" style="background:rgba(15,76,129,0.12);color:#0f4c81;margin-right:6px;">أساسي</span>' : ''}
            </div>
            <div style="display:flex;gap:6px;">
              <button type="button" class="btn btn-outline btn-sm btn-edit-cat" data-cid="${c.id}">تعديل</button>
              ${isDef ? '' : `<button type="button" class="btn btn-danger btn-sm btn-del-cat" data-cid="${c.id}" data-cname="${esc(c.name)}">حذف</button>`}
            </div>
          </div>
        `;
      }).join('');

      listEl.querySelectorAll('.btn-edit-cat').forEach(b => {
        b.addEventListener('click', () => {
          const item = (state.categoriesMeta || []).find(x => x.id === Number(b.dataset.cid));
          if (!item) return;
          $('cat-id').value = item.id;
          $('cat-name').value = item.name;
          $('cat-bg-color').value = (item.bg_color && /^#[0-9a-fA-F]{6}$/.test(item.bg_color)) ? item.bg_color : '#ffffff';
          $('cat-border-color').value = (item.border_color && /^#[0-9a-fA-F]{6}$/.test(item.border_color)) ? item.border_color : '#0f4c81';
          $('cat-submit-btn').textContent = 'حفظ التعديل';
          $('cat-cancel-edit').classList.remove('hidden');
          updateCatPreview();
        });
      });

      listEl.querySelectorAll('.btn-del-cat').forEach(b => {
        b.addEventListener('click', async () => {
          if (!confirm(`هل تريد حذف التصنيف "${b.dataset.cname}"؟`)) return;
          try {
            const res = await API.del(`/api/categories/${b.dataset.cid}`);
            state.categoriesMeta = res.categories || [];
            renderCategoriesModalList();
            toast('تم حذف التصنيف بنجاح', 'success');
            await loadDashboard();
          } catch (err) {
            toast(err.message, 'error');
          }
        });
      });
    }

    $('cat-presets').innerHTML = CAT_PRESETS.map(p =>
      `<button type="button" class="cat-preset-chip" data-bg="${p.bg}" data-br="${p.br}" title="${p.title}" style="width:24px;height:24px;border-radius:6px;border:2px solid ${p.br};background:${p.bg};cursor:pointer;"></button>`
    ).join('');
    $('cat-presets').querySelectorAll('.cat-preset-chip').forEach(ch => {
      ch.addEventListener('click', () => {
        $('cat-bg-color').value = ch.dataset.bg;
        $('cat-border-color').value = ch.dataset.br;
        updateCatPreview();
      });
    });

    $('cat-name').addEventListener('input', updateCatPreview);
    $('cat-bg-color').addEventListener('input', updateCatPreview);
    $('cat-border-color').addEventListener('input', updateCatPreview);
    $('cat-bg-hex').addEventListener('change', (e) => {
      if (/^#[0-9a-fA-F]{6}$/.test(e.target.value.trim())) {
        $('cat-bg-color').value = e.target.value.trim();
        updateCatPreview();
      }
    });
    $('cat-border-hex').addEventListener('change', (e) => {
      if (/^#[0-9a-fA-F]{6}$/.test(e.target.value.trim())) {
        $('cat-border-color').value = e.target.value.trim();
        updateCatPreview();
      }
    });
    $('cat-cancel-edit').addEventListener('click', resetCatForm);

    $('btn-open-categories').addEventListener('click', async () => {
      resetCatForm();
      try {
        const res = await API.get('/api/categories');
        state.categoriesMeta = res.categories || [];
      } catch (_) {}
      renderCategoriesModalList();
      openModal('categories-modal');
    });

    $('cat-form').addEventListener('submit', async (e) => {
      e.preventDefault();
      const cid = $('cat-id').value;
      const body = {
        name: $('cat-name').value.trim(),
        bg_color: $('cat-bg-color').value,
        border_color: $('cat-border-color').value,
      };
      try {
        const res = cid
          ? await API.put(`/api/categories/${cid}`, body)
          : await API.post('/api/categories', body);
        state.categoriesMeta = res.categories || [];
        toast(cid ? 'تم تحديث التصنيف بنجاح' : 'تمت إضافة التصنيف الجديد بنجاح', 'success');
        resetCatForm();
        renderCategoriesModalList();
        await loadDashboard();
      } catch (err) {
        toast(err.message, 'error');
      }
    });
    $('add-case-form').addEventListener('submit', async (e) => {
      e.preventDefault();
      try {
        await API.post('/api/cases', {
          mrn: $('ac-mrn').value.trim(),
          eps: $('ac-eps').value.trim(),
          patient_name: $('ac-name').value.trim(),
          adm_date: $('ac-adm').value.trim(),
          disch_date: $('ac-disch').value.trim(),
          bal_to_be_paid: Number($('ac-bal').value || 0),
          category: $('ac-category').value,
          followup_status: $('ac-status').value || 'قيد المتابعة',
          phone: $('ac-phone').value.trim(),
          notes: $('ac-notes').value.trim(),
        });
        closeModal('add-case-modal');
        toast('تمت إضافة الحالة بنجاح', 'success');
        await loadDashboard();
      } catch (err) {
        toast(err.message, 'error');
      }
    });

    // Copy LAN URL button
    $('btn-copy-lan-url').addEventListener('click', async () => {
      const url = ($('lan-url-display').textContent || '').trim();
      if (!url || url.includes('جاري')) return;
      try {
        await navigator.clipboard.writeText(url);
        toast('تم نسخ رابط الشبكة المحلية بنجاح', 'success');
      } catch (_) {
        const ta = document.createElement('textarea');
        ta.value = url;
        document.body.appendChild(ta);
        ta.select();
        document.execCommand('copy');
        ta.remove();
        toast('تم نسخ رابط الشبكة المحلية بنجاح', 'success');
      }
    });
    $('dr-delete-btn').addEventListener('click', async () => {
      if (!state.activeCase || !confirm('هل تريد حذف هذه الحالة (نقلها إلى المحذوفات)؟')) return;
      try {
        await API.del(`/api/cases/${state.activeCase.id}`);
        toast('تم حذف الحالة', 'success');
        closeAllOverlays();
        await loadDashboard();
      } catch (err) {
        toast(err.message, 'error');
      }
    });
    $('dr-restore-btn').addEventListener('click', async () => {
      if (!state.activeCase) return;
      try {
        await API.post(`/api/cases/${state.activeCase.id}/restore`);
        toast('تمت استعادة الحالة', 'success');
        closeAllOverlays();
        await loadDashboard();
      } catch (err) {
        toast(err.message, 'error');
      }
    });

    // Modal close buttons
    document.querySelectorAll('[data-close-modal]').forEach(b => {
      b.addEventListener('click', () => closeModal(b.dataset.closeModal));
    });

    // Change Password
    const openPwdModal = () => {
      $('pwd-current').value = '';
      $('pwd-new').value = '';
      $('pwd-confirm').value = '';
      openModal('pwd-modal');
    };
    $('btn-change-my-pwd').addEventListener('click', openPwdModal);
    $('btn-banner-change-pwd').addEventListener('click', openPwdModal);
    $('pwd-form').addEventListener('submit', async (e) => {
      e.preventDefault();
      if ($('pwd-new').value !== $('pwd-confirm').value) {
        toast('كلمة المرور الجديدة وتأكيدها غير متطابقتين', 'error');
        return;
      }
      try {
        await API.post('/api/auth/change-password', {
          current_password: $('pwd-current').value,
          new_password: $('pwd-new').value,
        });
        state.user.must_change_password = false;
        applyRBAC();
        closeModal('pwd-modal');
        toast('تم تغيير كلمة المرور بنجاح', 'success');
      } catch (err) {
        toast(err.message, 'error');
      }
    });

    // Audit log
    $('audit-filter-cat').addEventListener('change', loadAuditLogs);
    $('btn-refresh-audit').addEventListener('click', loadAuditLogs);

    // Users
    $('btn-add-user').addEventListener('click', () => openUserModal(null));
    $('u-role').addEventListener('change', syncUserPermsDisabled);
    $('btn-logout-all-devices').addEventListener('click', async () => {
      if (!confirm('سيتم إنهاء جلسات جميع المستخدمين الآخرين على كافة الأجهزة. هل تريد المتابعة؟')) return;
      try {
        const res = await API.post('/api/auth/logout-all');
        toast(`تم تسجيل الخروج من ${res.revoked_count} جلسة أخرى`, 'success');
        loadUsers();
      } catch (err) {
        toast(err.message, 'error');
      }
    });
    $('user-form').addEventListener('submit', async (e) => {
      e.preventDefault();
      const uid = $('u-id').value;
      const body = {
        display_name: $('u-display-name').value.trim(),
        role: $('u-role').value,
        is_active: $('u-active').checked,
        can_import: $('u-can-import').checked,
        can_edit_followup: $('u-can-edit').checked,
        can_edit_category: $('u-can-edit-category').checked,
        can_manage_categories: $('u-can-manage-categories').checked,
        can_view_reports: $('u-can-view-reports').checked,
        can_add_manual_case: $('u-can-add-manual-case').checked,
        can_view_dashboard_kpis: $('u-can-view-kpis').checked,
        can_edit_amounts: $('u-can-edit-amounts').checked,
        can_print: $('u-can-print').checked,
        can_export: $('u-can-export').checked,
      };
      try {
        if (uid) {
          await API.put(`/api/users/${uid}`, body);
          toast('تم تحديث بيانات المستخدم وصلاحياته', 'success');
        } else {
          body.username = $('u-username').value.trim();
          body.password = $('u-password').value;
          await API.post('/api/users', body);
          toast('تم إضافة المستخدم بنجاح', 'success');
        }
        closeModal('user-modal');
        loadUsers();
      } catch (err) {
        toast(err.message, 'error');
      }
    });
    $('reset-pwd-form').addEventListener('submit', async (e) => {
      e.preventDefault();
      const uid = $('rp-user-id').value;
      try {
        await API.post(`/api/users/${uid}/reset-password`, { new_password: $('rp-new-password').value });
        toast('تم إعادة تعيين كلمة المرور بنجاح', 'success');
        closeModal('reset-pwd-modal');
        loadUsers();
      } catch (err) {
        toast(err.message, 'error');
      }
    });
  }

  async function init() {
    bindEvents();
    if (API.getToken()) {
      try {
        const res = await API.get('/api/auth/me');
        await enterApp(res.user);
        return;
      } catch (_) {
        API.setToken('');
      }
    }
    showLogin();
  }

  init();
})();
