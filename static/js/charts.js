const Charts = (() => {
  function fmt(n) {
    return Number(n || 0).toLocaleString('en-US', { minimumFractionDigits: 0, maximumFractionDigits: 2 });
  }

  function esc(s) {
    return String(s ?? '')
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');
  }

  const STATUS_COLORS = {
    'قيد المتابعة': '#64748b',
    'تحتاج مراجعة تاريخ': '#dc2626',
    'تم مراجعة الرصيد': '#0891b2',
    'تم التواصل': '#0284c7',
    'وعد بالسداد': '#f59e0b',
    'تم السداد جزئياً': '#7c3aed',
    'تم السداد بالكامل': '#16a34a',
    'تعثر': '#dc2626',
    'تحويل للشؤون القانونية': '#0f172a',
  };

  const CAT_COLORS = {
    'وفاة': { bar: '#991b1b', bg: '#fde8e8', border: '#f8b4b4' },
    'الهلال الأحمر': { bar: '#c2410c', bg: '#ffedd5', border: '#fdba74' },
    'مضاعفات': { bar: '#a16207', bg: '#fef9c3', border: '#fde047' },
    'شكوى': { bar: '#7e22ce', bg: '#f3e8ff', border: '#d8b4fe' },
    'تعهدات': { bar: '#0f4c81', bg: '#f1f5f9', border: '#cbd5e1' },
  };

  function renderTopRemaining(containerId, items, onSelectCase, categoryMetaMap = {}) {
    const el = document.getElementById(containerId);
    if (!el) return;
    if (!items || !items.length) {
      el.innerHTML = '<div class="empty-state">لا توجد مديونيات متبقية حالياً</div>';
      return;
    }

    const maxVal = Math.max(...items.map(x => Number(x.remaining_amount || 0)), 1);
    el.innerHTML = '<div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(230px,1fr));gap:6px;padding:1px;">' +
      items.map((it, idx) => {
        const pct = Math.max((Number(it.remaining_amount || 0) / maxVal) * 100, 3);
        const meta = categoryMetaMap[it.category];
        const barColor = (meta && meta.border_color) || (CAT_COLORS[it.category] ? CAT_COLORS[it.category].bar : '#0f4c81');
        return `
          <div class="top-rem-row" data-case-id="${it.id}" style="cursor:pointer;padding:5px 8px;border-radius:7px;border:1px solid #e2e8f0;background:#f8fafc;transition:background 0.15s;">
            <div style="display:flex;justify-content:space-between;align-items:center;gap:6px;font-size:11.2px;margin-bottom:3px;">
              <span style="font-weight:700;color:#0f172a;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">
                <span style="color:#64748b;margin-left:3px;">${idx + 1}.</span>
                ${esc(it.patient_name || '-')}
                <small style="color:#64748b;font-weight:600;">(${esc(it.mrn || 'بدون')})</small>
              </span>
              <span style="font-variant-numeric:tabular-nums;font-weight:800;color:#b91c1c;white-space:nowrap;font-size:11.2px;">${fmt(it.remaining_amount)}</span>
            </div>
            <div style="width:100%;height:5px;background:#e2e8f0;border-radius:999px;overflow:hidden;">
              <div style="width:${pct.toFixed(1)}%;height:100%;background:${barColor};border-radius:999px;"></div>
            </div>
          </div>
        `;
      }).join('') +
      '</div>';

    el.querySelectorAll('.top-rem-row').forEach(row => {
      row.addEventListener('mouseenter', () => { row.style.background = '#e6f0f8'; });
      row.addEventListener('mouseleave', () => { row.style.background = '#f8fafc'; });
      row.addEventListener('click', () => {
        if (onSelectCase) onSelectCase(row.dataset.caseId);
      });
    });
  }

  function renderCategorySummary(containerId, categories, onSelectCategory) {
    const el = document.getElementById(containerId);
    if (!el) return;
    const list = categories || [];
    if (!list.length) {
      el.innerHTML = '<div class="empty-state">لا توجد بيانات تصنيفات</div>';
      return;
    }

    const maxRem = Math.max(...list.map(x => Number(x.total_remaining || 0)), 1);
    el.innerHTML = '<div style="display:flex;flex-direction:column;gap:8px;padding:2px;">' +
      list.map(c => {
        const preset = CAT_COLORS[c.category] || { bar: '#0f4c81', bg: '#f1f5f9', border: '#cbd5e1' };
        const bg = c.bg_color && c.bg_color.toLowerCase() !== '#ffffff' ? c.bg_color : preset.bg;
        const bar = c.border_color || preset.bar;
        const border = c.border_color || preset.border;
        const pct = c.total_remaining > 0 ? Math.max((c.total_remaining / maxRem) * 100, 3) : 0;
        return `
          <button type="button" class="cat-sum-row" data-cat="${esc(c.category)}" style="width:100%;text-align:right;cursor:pointer;padding:8px 11px;border-radius:9px;border:1px solid ${border};background:${bg};transition:transform 0.12s;">
            <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;margin-bottom:4px;">
              <span style="font-weight:800;font-size:12.5px;color:#0f172a;">
                ${esc(c.category)}
                <small style="color:#475569;font-weight:600;margin-right:4px;">(${c.count} حالة)</small>
              </span>
              <span style="font-variant-numeric:tabular-nums;font-weight:800;font-size:12.5px;color:${bar};">
                المتبقي: ${fmt(c.total_remaining)}
              </span>
            </div>
            <div style="width:100%;height:6px;background:rgba(255,255,255,0.75);border-radius:999px;overflow:hidden;">
              <div style="width:${pct.toFixed(1)}%;height:100%;background:${bar};border-radius:999px;"></div>
            </div>
          </button>
        `;
      }).join('') +
      '</div>';

    el.querySelectorAll('.cat-sum-row').forEach(btn => {
      btn.addEventListener('click', () => {
        if (onSelectCategory) onSelectCategory(btn.dataset.cat);
      });
    });
  }

  function renderStatusBars(containerId, statusData) {
    const el = document.getElementById(containerId);
    if (!el) return;
    const items = (statusData || []).filter(s => s.count > 0);
    if (!items.length) {
      el.innerHTML = '<div class="empty-state">لا توجد بيانات لعرضها</div>';
      return;
    }

    const totalAmt = items.reduce((a, b) => a + b.total_due, 0) || 1;
    let html = '<div style="display:flex;flex-direction:column;gap:10px;padding:6px 2px;">';
    items.sort((a, b) => b.total_due - a.total_due).forEach(s => {
      const pct = ((s.total_due / totalAmt) * 100).toFixed(1);
      const color = STATUS_COLORS[s.status] || '#0f4c81';
      html += `
        <div class="status-bar-row">
          <div style="display:flex;justify-content:space-between;font-size:12px;margin-bottom:4px;">
            <span style="font-weight:700;color:#1e293b;">${esc(s.status)} <small style="color:#64748b;font-weight:600;">(${s.count} حالة)</small></span>
            <span style="font-variant-numeric:tabular-nums;font-weight:700;color:${color};">${fmt(s.total_due)} (${pct}%)</span>
          </div>
          <div style="width:100%;height:10px;background:#e2e8f0;border-radius:999px;overflow:hidden;">
            <div style="width:${Math.max(Number(pct), 1.5)}%;height:100%;background:${color};border-radius:999px;"></div>
          </div>
        </div>
      `;
    });
    html += '</div>';
    el.innerHTML = html;
  }

  return { renderTopRemaining, renderCategorySummary, renderStatusBars };
})();
