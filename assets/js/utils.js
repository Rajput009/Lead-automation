/* ==========================================================================
   EstateIQ - shared helper functions (formatting, DOM, badges, pagination)
   ========================================================================== */
(function () {
  'use strict';
  var EQ = (window.EQ = window.EQ || {});
  var C = EQ.CONFIG;
  var U = (EQ.utils = {});

  var DAY_MS = 86400000;
  var ESC_MAP = { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' };

  /* ---------- text ---------- */

  /** Escape text before inserting it into HTML (prevents XSS) */
  U.esc = function (v) {
    return String(v == null ? '' : v).replace(/[&<>"']/g, function (c) { return ESC_MAP[c]; });
  };

  U.uid = function (prefix) {
    return (prefix || 'id') + '_' + Date.now().toString(36) + Math.random().toString(36).slice(2, 7);
  };

  U.initials = function (name) {
    var parts = String(name || '').trim().split(/\s+/).filter(Boolean);
    if (!parts.length) return '?';
    if (parts.length === 1) return parts[0].slice(0, 2).toUpperCase();
    return (parts[0][0] + parts[parts.length - 1][0]).toUpperCase();
  };

  var AVATAR_COLORS = ['#dfece5', '#ede7dc', '#e4e6ee', '#f2e1d7', '#dcebef'];
  U.avatarColor = function (seed) {
    var s = String(seed || ''), n = 0;
    for (var i = 0; i < s.length; i++) n = (n * 31 + s.charCodeAt(i)) % 9973;
    return AVATAR_COLORS[n % AVATAR_COLORS.length];
  };

  U.avatar = function (name, seed, size) {
    var cls = size ? ' avatar-' + size : '';
    var color = U.avatarColor(seed || name);
    return '<span class="avatar' + cls + '" style="background:' + color + '">' + U.esc(U.initials(name)) + '</span>';
  };

  /* ---------- dates ---------- */

  U.parseDate = function (v) {
    if (!v) return null;
    if (v instanceof Date) return isNaN(v.getTime()) ? null : v;
    if (typeof v === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(v)) {
      var p = v.split('-');
      return new Date(+p[0], +p[1] - 1, +p[2]); // local midnight
    }
    var d = new Date(v);
    return isNaN(d.getTime()) ? null : d;
  };

  function pad(n) { return (n < 10 ? '0' : '') + n; }

  U.toISODate = function (v) {
    var d = U.parseDate(v);
    return d ? d.getFullYear() + '-' + pad(d.getMonth() + 1) + '-' + pad(d.getDate()) : '';
  };

  U.localMonthKey = function (v) {
    var isoDate = U.toISODate(v);
    return isoDate ? isoDate.slice(0, 7) : '';
  };

  U.toDateTimeLocal = function (v) {
    var d = U.parseDate(v);
    return d ? U.toISODate(d) + 'T' + pad(d.getHours()) + ':' + pad(d.getMinutes()) : '';
  };

  U.startOfDay = function (v) {
    var d = U.parseDate(v) || new Date();
    return new Date(d.getFullYear(), d.getMonth(), d.getDate());
  };

  U.addDays = function (v, n) {
    var d = new Date(U.parseDate(v) || new Date());
    d.setDate(d.getDate() + n);
    return d;
  };

  U.addMonths = function (v, n) {
    var d = new Date(U.parseDate(v) || new Date());
    var day = d.getDate();
    d.setDate(1);
    d.setMonth(d.getMonth() + n);
    var max = new Date(d.getFullYear(), d.getMonth() + 1, 0).getDate();
    d.setDate(Math.min(day, max));
    return d;
  };

  /** whole days from a to b (b - a); negative when b is before a */
  U.daysBetween = function (a, b) {
    return Math.round((U.startOfDay(b) - U.startOfDay(a)) / DAY_MS);
  };

  U.isToday = function (v) {
    var d = U.parseDate(v);
    return !!d && U.daysBetween(d, new Date()) === 0;
  };

  U.formatDate = function (v) {
    var d = U.parseDate(v);
    return d ? d.toLocaleDateString(C.dateLocale, { day: '2-digit', month: 'short', year: 'numeric' }) : '—';
  };

  U.formatShortDate = function (v) {
    var d = U.parseDate(v);
    return d ? d.toLocaleDateString(C.dateLocale, { day: '2-digit', month: 'short' }) : '—';
  };

  U.formatTime = function (v) {
    var d = U.parseDate(v);
    return d ? d.toLocaleTimeString('en-US', { hour: '2-digit', minute: '2-digit', hour12: true }) : '';
  };

  U.formatDateTime = function (v) {
    var d = U.parseDate(v);
    return d ? U.formatDate(d) + ', ' + U.formatTime(d) : '—';
  };

  U.relativeTime = function (v) {
    var d = U.parseDate(v);
    if (!d) return '—';
    var diff = d.getTime() - Date.now();
    var mins = Math.round(Math.abs(diff) / 60000);
    var hours = Math.round(Math.abs(diff) / 3600000);
    var days = U.daysBetween(d, new Date());
    if (mins < 2) return 'just now';
    if (mins < 60) return diff < 0 ? mins + ' min ago' : 'in ' + mins + ' min';
    if (hours < 24) return diff < 0 ? hours + ' hr ago' : 'in ' + hours + ' hr';
    if (days === 0) return 'today';
    if (days === 1) return 'tomorrow';
    if (days === -1) return 'yesterday';
    if (days > 1 && days < 30) return 'in ' + days + ' days';
    if (days < -1 && days > -30) return Math.abs(days) + ' days ago';
    return U.formatDate(d);
  };

  /** "Today", "Tomorrow", "Yesterday" or a date - used for grouping lists */
  U.dayLabel = function (v) {
    var days = U.daysBetween(new Date(), v);
    if (days === 0) return 'Today';
    if (days === 1) return 'Tomorrow';
    if (days === -1) return 'Yesterday';
    return U.formatDate(v);
  };

  /* ---------- numbers ---------- */

  U.formatNumber = function (n) {
    return new Intl.NumberFormat('en-US').format(Math.round(Number(n) || 0));
  };

  /** e.g. formatCurrency(12500000) -> "PKR 12,500,000"; compact -> "PKR 12.5M" */
  U.formatCurrency = function (value, compact) {
    var n = Number(value) || 0;
    if (!compact) return C.currency + ' ' + U.formatNumber(n);
    var abs = Math.abs(n), out;
    if (abs >= 1e9) out = trimZeros(n / 1e9) + 'B';
    else if (abs >= 1e6) out = trimZeros(n / 1e6) + 'M';
    else if (abs >= 1e3) out = trimZeros(n / 1e3) + 'K';
    else out = String(Math.round(n));
    return C.currency + ' ' + out;
  };

  function trimZeros(n) {
    var s = Math.abs(n) >= 100 ? n.toFixed(0) : Math.abs(n) >= 10 ? n.toFixed(1) : n.toFixed(2);
    return s.replace(/\.0+$/, '').replace(/(\.\d)0$/, '$1');
  }

  U.formatBudget = function (min, max) {
    if (!min && !max) return '—';
    if (min && max && min !== max) return U.formatCurrency(min, true) + ' – ' + U.formatCurrency(max, true);
    return U.formatCurrency(max || min, true);
  };

  /** value is already a percentage, e.g. 12.4 -> "12.4%" */
  U.formatPercent = function (value, digits) {
    return (Number(value) || 0).toFixed(digits == null ? 0 : digits) + '%';
  };

  /* ---------- DOM helpers ---------- */

  U.qs = function (sel, root) { return (root || document).querySelector(sel); };
  U.qsa = function (sel, root) { return Array.prototype.slice.call((root || document).querySelectorAll(sel)); };

  U.html = function (markup) {
    var t = document.createElement('template');
    t.innerHTML = String(markup).trim();
    return t.content.firstElementChild;
  };

  /** Event delegation: U.on(document, 'click', '.btn-delete', fn) */
  U.on = function (root, type, selector, handler) {
    root.addEventListener(type, function (e) {
      var target = e.target.closest(selector);
      if (target && root.contains(target)) handler(e, target);
    });
  };

  U.debounce = function (fn, wait) {
    var timer;
    return function () {
      var args = arguments, ctx = this;
      clearTimeout(timer);
      timer = setTimeout(function () { fn.apply(ctx, args); }, wait || 250);
    };
  };

  /** Disable a button and show a spinner while an async action runs */
  U.setLoading = function (btn, loading, label) {
    if (!btn) return;
    if (loading) {
      btn.dataset.originalHtml = btn.innerHTML;
      btn.disabled = true;
      btn.innerHTML = '<span class="spinner-border spinner-border-sm me-2" role="status" aria-hidden="true"></span>' + U.esc(label || 'Working...');
    } else {
      btn.disabled = false;
      if (btn.dataset.originalHtml) btn.innerHTML = btn.dataset.originalHtml;
    }
  };

  U.param = function (name) {
    return new URLSearchParams(window.location.search).get(name);
  };

  U.setParams = function (updates) {
    var params = new URLSearchParams(window.location.search);
    Object.keys(updates).forEach(function (k) {
      if (updates[k] == null || updates[k] === '') params.delete(k);
      else params.set(k, updates[k]);
    });
    var qs = params.toString();
    window.history.replaceState({}, '', window.location.pathname + (qs ? '?' + qs : ''));
  };

  /* ---------- badges and visual helpers ---------- */

  // Both reports use stage flags, including when an admin renames a closing stage.
  U.pipelineFor = function (leads) {
    var stages = EQ.crm && EQ.crm.stages;
    var names = Array.from(new Set(C.options.statuses.concat(leads.map(lead => lead.status))));
    var won = new Set(stages ? stages.filter(s => s.isWon).map(s => s.name) : ['Closed Won']);
    var lost = new Set(stages ? stages.filter(s => s.isLost).map(s => s.name) : ['Closed Lost']);
    return {
      names: names,
      won: lead => won.has(lead.status),
      lost: lead => lost.has(lead.status),
      closed: lead => won.has(lead.status) || lost.has(lead.status),
      open: lead => !won.has(lead.status) && !lost.has(lead.status)
    };
  };

  // Retain each column's heading beside its value when rows stack on narrow screens.
  U.labelTableRows = function (container) {
    container.querySelectorAll('.table-responsive .data-table').forEach(function (table) {
      if (!table.tHead || !table.tHead.rows.length || !table.tBodies.length) return;
      var headers = Array.from(table.tHead.rows[0].cells, cell => cell.textContent.trim());
      table.classList.add('stack-table');
      Array.from(table.tBodies[0].rows).forEach(function (row) {
        Array.from(row.cells).forEach(function (cell, index) {
          if (cell.colSpan === 1 && headers[index] !== 'Actions') cell.dataset.column = headers[index];
        });
      });
    });
  };

  U.icon = function (name, cls) { return EQ.icon ? EQ.icon(name, cls) : ''; };

  U.tempFromScore = function (score) {
    return score >= C.thresholds.hot ? 'Hot' : score >= C.thresholds.warm ? 'Warm' : 'Cold';
  };

  var TEMP_META = {
    Hot: { cls: 'hot', icon: 'fire' },
    Warm: { cls: 'warm', icon: 'thermometer-half' },
    Cold: { cls: 'cold', icon: 'snow' }
  };

  U.tempBadge = function (temp) {
    if (!TEMP_META[temp]) return '<span class="pill pill-gray">Not scored</span>';
    var m = TEMP_META[temp];
    return '<span class="pill pill-' + m.cls + '">' + U.icon(m.icon) + U.esc(temp) + '</span>';
  };

  var STATUS_META = {
    'New': ['blue', 'circle-fill'],
    'Contacted': ['sky', 'telephone-fill'],
    'Qualified': ['purple', 'patch-check-fill'],
    'Site Visit': ['pink', 'geo-alt-fill'],
    'Negotiation': ['orange', 'hand-thumbs-up-fill'],
    'Closed Won': ['green', 'check-circle-fill'],
    'Closed Lost': ['gray', 'x-circle-fill']
  };

  U.statusBadge = function (status) {
    var m = STATUS_META[status] || ['gray', 'circle-fill'];
    return '<span class="pill pill-' + m[0] + '">' + U.icon(m[1]) + U.esc(status || '—') + '</span>';
  };

  var FOLLOWUP_ICONS = {
    'Call': 'telephone-fill',
    'WhatsApp': 'whatsapp',
    'Email': 'envelope-fill',
    'Meeting': 'people-fill',
    'Site Visit': 'geo-alt-fill'
  };
  U.followupIcon = function (type) { return FOLLOWUP_ICONS[type] || 'chat-dots-fill'; };

  /** Pending follow-ups whose due date has passed are shown as "Overdue" */
  U.followupStatus = function (f) {
    if (f.status === 'Completed') return 'Completed';
    return U.daysBetween(f.dueAt, new Date()) > 0 ? 'Overdue' : 'Pending';
  };

  U.followupBadge = function (f) {
    var s = U.followupStatus(f);
    if (s === 'Completed') return '<span class="pill pill-green">' + U.icon('check-circle-fill') + 'Completed</span>';
    if (s === 'Overdue') return '<span class="pill pill-red">' + U.icon('exclamation-triangle-fill') + 'Overdue</span>';
    if (U.isToday(f.dueAt)) return '<span class="pill pill-orange">' + U.icon('clock') + 'Due today</span>';
    return '<span class="pill pill-blue">' + U.icon('calendar3') + 'Scheduled</span>';
  };

  U.paymentBadge = function (status) {
    var map = {
      Paid: ['green', 'check-circle-fill'],
      Pending: ['blue', 'clock'],
      Overdue: ['red', 'exclamation-triangle-fill'],
      Partial: ['orange', 'pie-chart-fill']
    };
    var m = map[status] || ['gray', 'circle-fill'];
    return '<span class="pill pill-' + m[0] + '">' + U.icon(m[1]) + U.esc(status) + '</span>';
  };

  U.scoreBar = function (score) {
    if (score == null || score === '') return '<div class="score-cell text-muted" title="No model score available">—</div>';
    var s = Math.max(0, Math.min(100, Math.round(Number(score) || 0)));
    var cls = U.tempFromScore(s).toLowerCase();
    return '<div class="score-cell" title="Lead score ' + s + '/100">' +
      '<div class="score-bar"><span class="fill fill-' + cls + '" style="width:' + s + '%"></span></div>' +
      '<span class="score-num">' + s + '</span></div>';
  };

  /** Circular gauge for a 0-100 score */
  U.scoreRing = function (score, opts) {
    opts = opts || {};
    var size = opts.size || 120, stroke = opts.stroke || 10;
    var unscored = score == null || score === '';
    var s = unscored ? 0 : Math.max(0, Math.min(100, Math.round(Number(score) || 0)));
    var r = (size - stroke) / 2, circ = 2 * Math.PI * r;
    var offset = circ * (1 - s / 100);
    var cls = U.tempFromScore(s).toLowerCase();
    var fontSize = Math.round(size * 0.27);
    return '<svg class="score-ring" width="' + size + '" height="' + size + '" viewBox="0 0 ' + size + ' ' + size + '" role="img" aria-label="' + (unscored ? 'Lead score unavailable' : 'Lead score ' + s + ' out of 100') + '">' +
      '<circle class="ring-track" cx="' + size / 2 + '" cy="' + size / 2 + '" r="' + r + '" fill="none" stroke-width="' + stroke + '"/>' +
      '<circle class="ring-value ring-' + cls + '" cx="' + size / 2 + '" cy="' + size / 2 + '" r="' + r + '" fill="none" stroke-width="' + stroke + '" stroke-linecap="round" ' +
      'stroke-dasharray="' + circ.toFixed(2) + '" stroke-dashoffset="' + offset.toFixed(2) + '" transform="rotate(-90 ' + size / 2 + ' ' + size / 2 + ')"/>' +
      '<text class="ring-text" x="50%" y="50%" text-anchor="middle" dominant-baseline="central" style="font-size:' + fontSize + 'px">' + (unscored ? '—' : s) + '</text>' +
      '</svg>';
  };

  U.propertyImage = function (type) {
    var map = {
      'Apartment': 'prop-apartment.jpg',
      'Flat': 'prop-apartment.jpg',
      'House': 'prop-house.jpg',
      'Villa': 'prop-villa.jpg',
      'Plot': 'prop-plot.jpg',
      'Commercial': 'prop-commercial.jpg'
    };
    var prefix = window.location.pathname.indexOf('/pages/') !== -1 ? '../assets/img/' : 'assets/img/';
    return prefix + (map[type] || 'prop-apartment.jpg');
  };

  /* ---------- feedback: toasts and confirm dialogs ---------- */

  U.toast = function (message, type, title) {
    var icons = {
      success: 'check-circle-fill',
      danger: 'x-circle-fill',
      warning: 'exclamation-triangle-fill',
      info: 'info-circle-fill'
    };
    var titles = { success: 'Success', danger: 'Error', warning: 'Heads up', info: 'Info' };
    type = type || 'info';
    var container = document.getElementById('toastContainer');
    if (!container) {
      container = U.html('<div class="toast-container position-fixed top-0 end-0 p-3" id="toastContainer"></div>');
      document.body.appendChild(container);
    }
    // Errors interrupt (assertive); routine confirmations wait their turn (polite).
    var urgent = type === 'danger';
    var el = U.html(
      '<div class="toast toast-' + type + '" role="' + (urgent ? 'alert' : 'status') + '" aria-live="' + (urgent ? 'assertive' : 'polite') + '" aria-atomic="true">' +
        '<div class="toast-body d-flex align-items-start gap-2">' +
          '<span class="toast-icon">' + U.icon(icons[type]) + '</span>' +
          '<div class="flex-grow-1">' +
            '<div class="toast-title">' + U.esc(title || titles[type]) + '</div>' +
            '<div class="toast-text">' + U.esc(message) + '</div>' +
          '</div>' +
          '<button type="button" class="btn-close ms-2" data-bs-dismiss="toast" aria-label="Close"></button>' +
        '</div>' +
      '</div>'
    );
    container.appendChild(el);
    if (window.bootstrap && bootstrap.Toast) {
      var t = new bootstrap.Toast(el, { delay: 3500 });
      t.show();
      el.addEventListener('hidden.bs.toast', function () { el.remove(); });
    } else {
      setTimeout(function () { el.remove(); }, 3500);
    }
  };

  /** Promise-based confirm dialog. Resolves true when the user confirms. */
  U.confirm = function (opts) {
    opts = opts || {};
    return new Promise(function (resolve) {
      var modalEl = document.getElementById('confirmModal');
      if (!modalEl) {
        modalEl = U.html(
          '<div class="modal fade" id="confirmModal" tabindex="-1" aria-hidden="true">' +
            '<div class="modal-dialog modal-dialog-centered modal-sm">' +
              '<div class="modal-content">' +
                '<div class="modal-body text-center p-4">' +
                  '<div class="confirm-icon mb-3"></div>' +
                  '<h6 class="confirm-title mb-2"></h6>' +
                  '<p class="confirm-text text-muted mb-4"></p>' +
                  '<div class="d-flex gap-2 justify-content-center">' +
                    '<button type="button" class="btn btn-light" data-bs-dismiss="modal">Cancel</button>' +
                    '<button type="button" class="btn confirm-ok"></button>' +
                  '</div>' +
                '</div>' +
              '</div>' +
            '</div>' +
          '</div>'
        );
        document.body.appendChild(modalEl);
      }
      var variant = opts.variant || 'danger';
      var icons = { danger: 'exclamation-triangle-fill', warning: 'exclamation-circle-fill', primary: 'question-circle-fill', success: 'check-circle-fill' };
      modalEl.querySelector('.confirm-icon').innerHTML = '<span class="confirm-badge confirm-' + variant + '">' + U.icon(icons[variant]) + '</span>';
      modalEl.querySelector('.confirm-title').textContent = opts.title || 'Are you sure?';
      modalEl.querySelector('.confirm-text').textContent = opts.message || '';
      var okBtn = modalEl.querySelector('.confirm-ok');
      okBtn.className = 'btn confirm-ok btn-' + variant;
      okBtn.textContent = opts.confirmText || 'Confirm';

      var modal = bootstrap.Modal.getOrCreateInstance(modalEl);
      function finish(value) {
        okBtn.removeEventListener('click', onOk);
        modalEl.removeEventListener('hidden.bs.modal', onHide);
        resolve(value);
      }
      function onOk() { finish(true); modal.hide(); }
      function onHide() { finish(false); }
      okBtn.addEventListener('click', onOk);
      modalEl.addEventListener('hidden.bs.modal', onHide);
      modal.show();
    });
  };

  /* ---------- tables: empty state, pagination, CSV ---------- */

  U.emptyState = function (opts) {
    opts = opts || {};
    return '<div class="empty-state">' +
      '<div class="empty-icon">' + U.icon(opts.icon || 'inbox-fill') + '</div>' +
      '<h6>' + U.esc(opts.title || 'Nothing here yet') + '</h6>' +
      '<p>' + U.esc(opts.text || '') + '</p>' +
      (opts.action || '') +
      '</div>';
  };

  /**
   * Render pagination controls.
   * meta: { page, pageSize, total }  ->  calls onPage(newPage)
   */
  U.renderPagination = function (container, meta, onPage) {
    if (!container) return;
    var total = meta.total || 0, pageSize = meta.pageSize || C.pageSize;
    var totalPages = Math.max(1, Math.ceil(total / pageSize));
    var page = Math.min(Math.max(1, meta.page || 1), totalPages);
    var from = total ? (page - 1) * pageSize + 1 : 0;
    var to = Math.min(page * pageSize, total);

    var pages = [];
    if (totalPages <= 7) {
      for (var p = 1; p <= totalPages; p++) pages.push(p);
    } else if (page <= 4) {
      pages = [1, 2, 3, 4, 5, '...', totalPages];
    } else if (page >= totalPages - 3) {
      pages = [1, '...', totalPages - 4, totalPages - 3, totalPages - 2, totalPages - 1, totalPages];
    } else {
      pages = [1, '...', page - 1, page, page + 1, '...', totalPages];
    }
    var buttons = pages.map(function (p) {
      if (p === '...') return '<li class="page-item disabled"><span class="page-link">…</span></li>';
      return '<li class="page-item' + (p === page ? ' active' : '') + '">' +
        '<button class="page-link" type="button" data-page="' + p + '">' + p + '</button></li>';
    }).join('');

    container.innerHTML =
      '<div class="table-footer-info">Showing <b>' + from + '–' + to + '</b> of <b>' + total + '</b></div>' +
      '<nav aria-label="Pagination"><ul class="pagination pagination-sm mb-0">' +
        '<li class="page-item' + (page <= 1 ? ' disabled' : '') + '">' +
          '<button class="page-link" type="button" data-page="' + (page - 1) + '" aria-label="Previous">' + U.icon('chevron-left') + '</button></li>' +
        buttons +
        '<li class="page-item' + (page >= totalPages ? ' disabled' : '') + '">' +
          '<button class="page-link" type="button" data-page="' + (page + 1) + '" aria-label="Next">' + U.icon('chevron-right') + '</button></li>' +
      '</ul></nav>';

    U.qsa('[data-page]', container).forEach(function (btn) {
      btn.addEventListener('click', function () {
        var next = +btn.dataset.page;
        if (next >= 1 && next <= totalPages && next !== page) onPage(next);
      });
    });
  };

  /**
   * Download a CSV file.
   * columns: [{ label, value(row) }]
   */
  U.MAX_EXPORT_ROWS = 5000;
  /** Minimal RFC-4180 CSV parser: quoted fields, escaped quotes, CRLF. */
  U.parseCSV = function (text) {
    var rows = [], row = [], field = '', inQuotes = false;
    text = String(text == null ? '' : text).replace(/^\uFEFF/, '');
    for (var i = 0; i < text.length; i++) {
      var ch = text.charAt(i);
      if (inQuotes) {
        if (ch === '"') {
          if (text.charAt(i + 1) === '"') { field += '"'; i++; }
          else inQuotes = false;
        } else field += ch;
      } else if (ch === '"') {
        inQuotes = true;
      } else if (ch === ',') {
        row.push(field); field = '';
      } else if (ch === '\n') {
        row.push(field); rows.push(row); row = []; field = '';
      } else if (ch !== '\r') {
        field += ch;
      }
    }
    if (field.length || row.length) { row.push(field); rows.push(row); }
    return rows;
  };

  /** wa.me deep link; Pakistani local numbers are converted to +92 form. */
  U.whatsappLink = function (phone, text) {
    var digits = String(phone == null ? '' : phone).replace(/\D/g, '');
    if (digits.length === 10) digits = '92' + digits;
    else if (digits.length > 10 && digits.charAt(0) === '0') digits = '92' + digits.slice(1);
    var url = 'https://wa.me/' + digits;
    if (text) url += '?text=' + encodeURIComponent(text);
    return url;
  };

  U.exportCSV = function (filename, columns, rows) {
    rows = Array.isArray(rows) ? rows : [];
    var totalRows = rows.length;
    var exportRows = rows.slice(0, U.MAX_EXPORT_ROWS);
    var lines = [columns.map(function (c) { return csvCell(c.label); }).join(',')];
    exportRows.forEach(function (row) {
      lines.push(columns.map(function (c) { return csvCell(c.value(row)); }).join(','));
    });
    var blob = new Blob(['\uFEFF' + lines.join('\r\n')], { type: 'text/csv;charset=utf-8;' });
    var url = URL.createObjectURL(blob);
    var a = document.createElement('a');
    a.href = url;
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(function () { URL.revokeObjectURL(url); }, 1000);
    return { exportedRows: exportRows.length, totalRows: totalRows, truncated: totalRows > exportRows.length };
  };

  function csvCell(v) {
    var value = String(v == null ? '' : v);
    // Quoting protects CSV structure, but spreadsheet apps still evaluate formula cells.
    if (typeof v === 'string' && /^[\s\u0000-\u001F\u007F\uFEFF]*[-=+@]/.test(value)) value = "'" + value;
    return '"' + value.replace(/"/g, '""') + '"';
  }

  /* ---------- Chart.js look & feel (used by dashboard pages) ---------- */

  U.chartTheme = function () {
    if (!window.Chart) return;
    var d = Chart.defaults;
    d.font.family = "'Plus Jakarta Sans', system-ui, -apple-system, 'Segoe UI', sans-serif";
    d.font.size = 12;
    d.color = '#667770';
    d.maintainAspectRatio = false;
    d.plugins.legend.labels.usePointStyle = true;
    d.plugins.legend.labels.boxWidth = 8;
    d.plugins.legend.labels.padding = 16;
    d.plugins.tooltip.backgroundColor = '#122c2b';
    d.plugins.tooltip.padding = 10;
    d.plugins.tooltip.cornerRadius = 10;
    d.plugins.tooltip.titleFont = { weight: '700', size: 12 };
    d.plugins.tooltip.bodyFont = { size: 12 };
  };

  U.CHART_COLORS = {
    blue: '#2f80ed',
    teal: '#12a594',
    purple: '#7c5cff',
    pink: '#e2558f',
    orange: '#f2994a',
    green: '#22c55e',
    red: '#ff5a5f',
    hot: '#ff5a5f',
    warm: '#ffa62b',
    cold: '#4dabf7',
    grid: '#eef2f7'
  };
})();
