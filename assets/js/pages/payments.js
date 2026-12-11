/* EstateIQ installment plans, collections and payment receipts */
(function () {
  'use strict';
  var EQ = window.EQ, U = EQ.utils, host = EQ.app.content(), user = EQ.app.user();
  var plans = [], installments = [], payments = [], leads = [], selectedInstallment = null, view = 'plans';
  var paymentIdempotencyKey = null, paymentIdempotencyFingerprint = '';
  var paymentPage = 1, paymentPageSize = 20;

  function newIdempotencyKey() {
    if (window.crypto && window.crypto.randomUUID) return window.crypto.randomUUID();
    if (window.crypto && window.crypto.getRandomValues) {
      var bytes = new Uint8Array(16);
      window.crypto.getRandomValues(bytes);
      return Array.prototype.map.call(bytes, function (byte) { return ('0' + byte.toString(16)).slice(-2); }).join('');
    }
    return 'payment-' + Date.now() + '-' + Math.random().toString(36).slice(2);
  }

  function dueAmount(inst) { return Math.max(0, Number(inst.amount || 0) - Number(inst.paidAmount || 0)); }
  function isOverdue(inst) { return inst.status !== 'Paid' && U.daysBetween(inst.dueDate, new Date()) > 0; }
  function sumPaid(planId) { return installments.filter(function (i) { return i.planId === planId; }).reduce(function (s, i) { return s + Number(i.paidAmount || 0); }, 0); }
  function sumOutstanding(planId) { return installments.filter(function (i) { return i.planId === planId; }).reduce(function (s, i) { return s + dueAmount(i); }, 0); }
  function getLead(id) { return leads.find(function (l) { return l.id === id; }); }
  function planStatus(plan) {
    var inst = installments.filter(function (x) { return x.planId === plan.id; });
    if (plan.status === 'Completed' || (inst.length && inst.every(function (x) { return x.status === 'Paid'; }))) return 'Completed';
    return inst.some(isOverdue) ? 'Overdue' : 'Active';
  }
  function sortedPayments() { return payments.slice().sort(function (a, b) { return new Date(b.date) - new Date(a.date); }); }
  function paymentRow(p) {
    var plan = plans.find(function (x) { return x.id === p.planId; }), lead = getLead(p.leadId), inst = installments.find(function (x) { return x.id === p.installmentId; });
    return '<tr><td class="nowrap">' + U.formatDate(p.date) + '</td><td><span class="payment-lead-cell">' + U.avatar(lead ? lead.name : 'Client', p.leadId, 'sm') + '<span><strong>' + U.esc(lead ? lead.name : 'Unknown client') + '</strong><small>' + U.esc(plan ? plan.propertyTitle : 'Payment') + '</small></span></span></td><td>' + (inst && inst.number === 0 ? '<span class="pill pill-purple">Down payment</span>' : '<span class="pill pill-blue">Installment #' + U.esc(inst ? inst.number : '—') + '</span>') + '</td><td><strong class="payment-amount">' + U.formatCurrency(p.amount) + '</strong></td><td>' + U.esc(p.method) + '</td><td><span class="receipt-mark">' + U.esc(p.receiptNo || p.reference || '—') + '</span></td><td><button class="table-action" type="button" data-copy-receipt="' + U.esc(p.receiptNo || p.reference || '') + '" title="Copy receipt number">' + EQ.icon('copy') + '</button></td></tr>';
  }
  function planRow(plan) {
    var l = getLead(plan.leadId), paid = sumPaid(plan.id), outstanding = sumOutstanding(plan.id), pct = plan.totalAmount ? Math.min(100, Math.round(paid / plan.totalAmount * 100)) : 0;
    var next = installments.filter(function (i) { return i.planId === plan.id && i.status !== 'Paid'; }).sort(function (a, b) { return new Date(a.dueDate) - new Date(b.dueDate); })[0];
    var status = planStatus(plan);
    var statusPill = status === 'Overdue' ? '<span class="pill pill-red">' + EQ.icon('exclamation-triangle-fill') + 'Overdue</span>' : status === 'Completed' ? '<span class="pill pill-green">' + EQ.icon('check-circle-fill') + 'Completed</span>' : '<span class="pill pill-blue">' + EQ.icon('clock') + 'Active</span>';
    return '<tr><td><button class="plan-row-button" type="button" data-plan="' + U.esc(plan.id) + '"><span class="property-cell"><img class="property-thumb" src="' + U.propertyImage(l ? l.propertyType : '') + '" alt="" loading="lazy"><span class="property-copy"><strong>' + U.esc(plan.propertyTitle) + '</strong><small>' + U.esc(l ? l.name : 'Unknown client') + ' · ' + U.esc(l ? l.location : '') + '</small></span></span></button></td><td><strong>' + U.formatCurrency(plan.totalAmount, true) + '</strong><small class="d-block text-muted">' + U.esc(plan.installmentsCount) + ' · ' + U.esc(plan.frequency) + '</small></td><td><div class="plan-progress"><div class="plan-progress-line"><span>' + U.formatCurrency(paid, true) + ' paid</span><span>' + pct + '%</span></div><div class="progress"><div class="progress-bar" style="width:' + pct + '%;background:#27a57a"></div></div></div></td><td><strong>' + U.formatCurrency(outstanding, true) + '</strong></td><td>' + (next ? U.formatDate(next.dueDate) : '—') + '</td><td>' + statusPill + '</td><td><button class="btn btn-light btn-sm" type="button" data-plan="' + U.esc(plan.id) + '">View schedule</button></td></tr>';
  }
  function render() {
    var total = plans.reduce(function (s, p) { return s + Number(p.totalAmount || 0); }, 0);
    var collected = payments.reduce(function (s, p) { return s + Number(p.amount || 0); }, 0);
    var outstanding = plans.reduce(function (s, p) { return s + sumOutstanding(p.id); }, 0);
    var overdueRows = installments.filter(isOverdue);
    var overdueBalance = overdueRows.reduce(function (s, i) { return s + dueAmount(i); }, 0);
    var ordered = plans.slice().sort(function (a, b) { var order = { Overdue: 0, Active: 1, Completed: 2 }; return order[planStatus(a)] - order[planStatus(b)]; });
    var paymentSorted = sortedPayments();
    var paymentTotal = paymentSorted.length;
    var paymentTotalPages = Math.max(1, Math.ceil(paymentTotal / paymentPageSize));
    paymentPage = Math.min(paymentTotalPages, Math.max(1, paymentPage));
    var paymentStart = (paymentPage - 1) * paymentPageSize;
    var paymentShown = paymentSorted.slice(paymentStart, paymentStart + paymentPageSize);
    var eligibleLeads = leads.filter(function (l) { return (user.role === 'admin' || l.agentId === user.id) && ['Qualified', 'Site Visit', 'Negotiation', 'Booking', 'Closed Won'].indexOf(l.status) >= 0 && !plans.some(function (p) { return p.leadId === l.id; }); });
    var planLeadOptions = eligibleLeads.map(function (l) { return '<option value="' + U.esc(l.id) + '">' + U.esc(l.name + ' · ' + l.propertyTitle) + '</option>'; }).join('');
    var initialPlanTotal = eligibleLeads.length ? eligibleLeads[0].budgetMax : '';
    EQ.app.setHeading('Payments & installments', 'Collection plans, upcoming dues and receipts.', 'Payments');
    EQ.app.setActions('<button class="btn btn-outline-primary" type="button" data-open-plan>' + EQ.icon('plus-lg') + 'Create plan</button><button class="btn btn-primary" type="button" id="exportPayments">' + EQ.icon('download') + 'Export payments</button>');
    var overdueNow = installments.filter(isOverdue);
    var overduePanelHtml = overdueNow.length ? '<section class="card-panel mb-16"><div class="section-heading"><div><h2 class="section-title">Overdue installments</h2><p class="section-subtitle">Every missed due date with the client it belongs to — collect these first.</p></div><span class="pill pill-red">' + overdueNow.length + ' overdue</span></div><div class="table-responsive"><table class="table"><thead><tr><th>Client / property</th><th>Due date</th><th>Days late</th><th>Amount</th><th><span class="visually-hidden">Actions</span></th></tr></thead><tbody>' +
      overdueNow.slice(0, 10).map(function (i) {
        var p = plans.find(function (x) { return x.id === i.planId; });
        var l = p && getLead(p.leadId);
        var late = Math.max(0, U.daysBetween(i.dueDate, new Date()));
        return '<tr><td><strong>' + U.esc(l ? l.name : 'Client') + '</strong><small class="d-block text-muted">' + U.esc(p ? p.propertyTitle : '') + '</small></td><td class="nowrap">' + U.esc(U.formatShortDate(i.dueDate)) + '</td><td><span class="pill pill-red">' + late + 'd</span></td><td><strong>' + U.formatCurrency(dueAmount(i)) + '</strong></td><td class="text-end">' + (l ? '<a class="btn btn-light btn-sm" href="lead-detail.html?id=' + encodeURIComponent(l.id) + '">Open lead</a>' : '') + '</td></tr>';
      }).join('') +
      '</tbody></table></div>' + (overdueNow.length > 10 ? '<p class="field-help mb-0">Showing the 10 soonest-due of ' + overdueNow.length + ' overdue installments.</p>' : '') + '</section>' : '';
    host.innerHTML = '<div class="metric-grid payment-stats">' +
      '<article class="metric-card"><div class="metric-card-top"><span class="metric-label">Total plan value</span><span class="metric-icon blue">' + EQ.icon('wallet2') + '</span></div><div class="metric-value">' + U.formatCurrency(total, true) + '</div><div class="metric-foot"><span>' + plans.length + ' active and completed plans</span></div></article>' +
      '<article class="metric-card"><div class="metric-card-top"><span class="metric-label">Collected to date</span><span class="metric-icon teal">' + EQ.icon('cash-coin') + '</span></div><div class="metric-value">' + U.formatCurrency(collected, true) + '</div><div class="metric-foot"><span>Recorded across ' + payments.length + ' transactions</span></div></article>' +
      '<article class="metric-card"><div class="metric-card-top"><span class="metric-label">Outstanding balance</span><span class="metric-icon purple">' + EQ.icon('hourglass-split') + '</span></div><div class="metric-value">' + U.formatCurrency(outstanding, true) + '</div><div class="metric-foot"><span>Remaining across all plans</span></div></article>' +
      '<article class="metric-card"><div class="metric-card-top"><span class="metric-label">Overdue installments</span><span class="metric-icon pink">' + EQ.icon('exclamation-triangle-fill') + '</span></div><div class="metric-value">' + overdueRows.length + '</div><div class="metric-foot"><span>' + U.formatCurrency(overdueBalance, true) + ' currently overdue</span></div></article>' +
      '</div>' + overduePanelHtml + '<section class="card-panel table-card mb-16"><div class="table-head"><div class="section-heading"><div><h2 class="section-title">Collection overview</h2><p class="section-subtitle">Installment plans for closed deals and active negotiations.</p></div><div class="section-heading-actions"><div class="segmented-tabs"><button type="button" class="seg-tab' + (view === 'plans' ? ' active' : '') + '" data-view="plans">Plans <span class="tab-count">' + plans.length + '</span></button><button type="button" class="seg-tab' + (view === 'payments' ? ' active' : '') + '" data-view="payments">Payments <span class="tab-count">' + payments.length + '</span></button></div></div></div></div>' +
      (view === 'plans' ? '<div class="table-responsive"><table class="table data-table"><thead><tr><th>Property / client</th><th>Plan value</th><th>Collected</th><th>Outstanding</th><th>Next due</th><th>Status</th><th><span class="visually-hidden">Actions</span></th></tr></thead><tbody>' + (ordered.length ? ordered.map(planRow).join('') : '<tr><td colspan="7"><div class="empty-state"><div class="empty-icon">' + EQ.icon('wallet2') + '</div><h6>No payment plans yet</h6><p>Plans are created for closed deals and some opportunities in negotiation.</p></div></td></tr>') + '</tbody></table></div>' : '<div class="table-responsive"><table class="table data-table"><thead><tr><th>Date</th><th>Client / property</th><th>Payment type</th><th>Amount</th><th>Method</th><th>Receipt</th><th><span class="visually-hidden">Actions</span></th></tr></thead><tbody>' + (paymentShown.map(paymentRow).join('') || '<tr><td colspan="7">' + U.emptyState({ title: 'No payments recorded', text: 'Recorded payments will appear here.' }) + '</td></tr>') + '</tbody></table></div>') +
      '<div class="payment-table-footer"><span>' + (view === 'plans' ? 'Select a plan to view its installment schedule and record a collection.' : paymentTotal ? 'Showing ' + (paymentStart + 1) + '–' + Math.min(paymentTotal, paymentStart + paymentPageSize) + ' of ' + paymentTotal + ' transactions.' : 'No transactions to show.') + '</span><span class="payment-legend"><i class="legend-dot" style="background:#27a57a"></i>Paid <i class="legend-dot" style="background:#e9a23b"></i>Due soon <i class="legend-dot" style="background:#e35e65"></i>Overdue</span></div><div id="paymentPagination" class="pagination-area"></div></section>' +
      '<section class="card-panel"><div class="section-heading"><div><h2 class="section-title">Upcoming collections</h2><p class="section-subtitle">The next unpaid installments across your plans.</p></div><a class="section-link" href="#" data-show-plans>View all plans ' + EQ.icon('arrow-right') + '</a></div><div class="collection-queue">' + (installments.filter(function (i) { return i.status !== 'Paid'; }).sort(function (a, b) { return new Date(a.dueDate) - new Date(b.dueDate); }).slice(0, 5).map(function (i) { var p = plans.find(function (x) { return x.id === i.planId; }), l = p && getLead(p.leadId), due = dueAmount(i), status = isOverdue(i) ? 'Overdue' : U.isToday(i.dueDate) ? 'Due today' : 'Upcoming'; return '<div class="collection-queue-row"><span class="collection-date"><strong>' + U.esc(U.formatShortDate(i.dueDate)) + '</strong><small>' + (i.number === 0 ? 'Down payment' : 'Installment #' + i.number) + '</small></span><span class="collection-person">' + U.avatar(l ? l.name : 'Client', l ? l.id : p.id, 'sm') + '<span><strong>' + U.esc(l ? l.name : 'Client') + '</strong><small>' + U.esc(p ? p.propertyTitle : '') + '</small></span></span><strong class="payment-amount">' + U.formatCurrency(due) + '</strong><span>' + (status === 'Overdue' ? '<span class="pill pill-red">Overdue</span>' : status === 'Due today' ? '<span class="pill pill-orange">Due today</span>' : '<span class="pill pill-blue">Upcoming</span>') + '</span><button class="btn btn-outline-primary btn-sm" type="button" data-plan="' + U.esc(p ? p.id : '') + '">Open</button></div>'; }).join('') || U.emptyState({ icon: 'check-circle-fill', title: 'No outstanding installments', text: 'All scheduled collections are up to date.' })) + '</div></section>' +
      '<div class="modal fade" id="createPlanModal" tabindex="-1" aria-hidden="true"><div class="modal-dialog modal-dialog-centered"><div class="modal-content"><form id="createPlanForm"><div class="modal-header"><div><h5 class="modal-title">Create installment plan</h5><div class="field-help">Set the contract value, down payment and payment schedule.</div></div><button type="button" class="btn-close" data-bs-dismiss="modal" aria-label="Close"></button></div><div class="modal-body"><div class="row g-3"><div class="col-12"><label class="form-label" for="createPlanLead">Lead / property</label><select class="form-select" id="createPlanLead" required>' + (planLeadOptions || '<option value="">No eligible leads without an existing plan</option>') + '</select></div><div class="col-12"><label class="form-label" for="createPlanTotal">Contract value</label><div class="input-group"><span class="input-group-text">PKR</span><input class="form-control" id="createPlanTotal" type="number" min="1" step="1" value="' + initialPlanTotal + '" required></div></div><div class="col-sm-6"><label class="form-label" for="createPlanDown">Down payment</label><div class="input-group"><span class="input-group-text">PKR</span><input class="form-control" id="createPlanDown" type="number" min="0" step="1" value="' + Math.round((Number(initialPlanTotal) || 0) * 0.25) + '" required></div></div><div class="col-sm-6"><label class="form-label" for="createPlanCount">Installments</label><select class="form-select" id="createPlanCount">' + [3, 6, 8, 10, 12, 18, 24].map(function (x) { return '<option value="' + x + '"' + (x === 12 ? ' selected' : '') + '>' + x + ' payments</option>'; }).join('') + '</select></div><div class="col-sm-6"><label class="form-label" for="createPlanFrequency">Frequency</label><select class="form-select" id="createPlanFrequency">' + EQ.CONFIG.options.frequencies.map(function (x) { return '<option>' + U.esc(x) + '</option>'; }).join('') + '</select></div><div class="col-sm-6"><label class="form-label" for="createPlanStart">First due date</label><input class="form-control" id="createPlanStart" type="date" value="' + U.toISODate(U.addDays(new Date(), 30)) + '" required></div><div class="col-12"><div class="plan-preview" id="newPlanPreview"></div></div></div></div><div class="modal-footer"><button type="button" class="btn btn-light" data-bs-dismiss="modal">Cancel</button><button class="btn btn-primary" id="savePlanButton" type="submit"' + (eligibleLeads.length ? '' : ' disabled') + '>' + EQ.icon('check-lg') + 'Create plan</button></div></form></div></div></div>' +
      '<div class="modal fade" id="installmentModal" tabindex="-1" aria-hidden="true"><div class="modal-dialog modal-dialog-centered modal-lg"><div class="modal-content"><div class="modal-header"><div><h5 class="modal-title" id="installmentModalTitle">Installment schedule</h5><div class="field-help" id="installmentModalSub"></div></div><button type="button" class="btn-close" data-bs-dismiss="modal" aria-label="Close"></button></div><div class="modal-body p-0"><div class="installment-summary" id="installmentSummary"></div><div class="table-responsive"><table class="installment-table"><thead><tr><th>#</th><th>Due date</th><th>Amount</th><th>Paid</th><th>Balance</th><th>Status</th><th><span class="visually-hidden">Actions</span></th></tr></thead><tbody id="installmentRows"></tbody></table></div></div><div class="modal-footer"><button type="button" class="btn btn-light" data-bs-dismiss="modal">Close</button></div></div></div></div>' +
      '<div class="modal fade" id="paymentModal" tabindex="-1" aria-hidden="true"><div class="modal-dialog modal-dialog-centered"><div class="modal-content"><form id="paymentForm"><div class="modal-header"><div><h5 class="modal-title">Record a payment</h5><div class="field-help" id="paymentModalHint"></div></div><button type="button" class="btn-close" data-bs-dismiss="modal" aria-label="Close"></button></div><div class="modal-body"><div class="mb-3"><label class="form-label" for="paymentAmount">Amount received</label><div class="input-group"><span class="input-group-text">PKR</span><input class="form-control" id="paymentAmount" type="number" min="1" step="1" required></div><div class="field-help mt-1" id="paymentBalanceHelp"></div></div><div class="mb-3"><label class="form-label" for="paymentMethod">Payment method</label><select class="form-select" id="paymentMethod">' + EQ.CONFIG.options.paymentMethods.map(function (x) { return '<option>' + U.esc(x) + '</option>'; }).join('') + '</select></div><div><label class="form-label" for="paymentReference">Transaction reference <span class="text-muted fw-normal">· optional</span></label><input class="form-control" id="paymentReference" type="text" placeholder="e.g. bank transaction ID"></div></div><div class="modal-footer"><button type="button" class="btn btn-light" data-bs-dismiss="modal">Cancel</button><button class="btn btn-primary" type="submit" id="savePaymentButton">' + EQ.icon('cash-coin') + 'Save payment</button></div></form></div></div></div>';

    if (view === 'payments') {
      U.renderPagination(document.getElementById('paymentPagination'), { page: paymentPage, pageSize: paymentPageSize, total: paymentTotal }, function (p) { paymentPage = p; render(); });
    }
    U.qsa('[data-view]', host).forEach(function (btn) { btn.addEventListener('click', function () { view = btn.dataset.view; paymentPage = 1; render(); }); });
    U.qsa('[data-plan]', host).forEach(function (btn) { btn.addEventListener('click', function () { openPlan(btn.dataset.plan); }); });
    var showPlans = U.qs('[data-show-plans]', host); if (showPlans) showPlans.addEventListener('click', function (e) { e.preventDefault(); view = 'plans'; render(); });
    var exportBtn = document.getElementById('exportPayments'); if (exportBtn) exportBtn.addEventListener('click', exportCSV);
    U.qsa('[data-copy-receipt]', host).forEach(function (btn) { btn.addEventListener('click', function () { var text = btn.dataset.copyReceipt; if (!text) return; if (navigator.clipboard && navigator.clipboard.writeText) navigator.clipboard.writeText(text).then(function () { U.toast('Receipt reference copied.', 'success'); }).catch(function () { U.toast('Receipt: ' + text, 'info'); }); else U.toast('Receipt: ' + text, 'info'); }); });

    var createPlanEl = document.getElementById('createPlanModal');
    var createPlanModal = bootstrap.Modal.getOrCreateInstance(createPlanEl);
    function updatePlanPreview() {
      var total = Number(document.getElementById('createPlanTotal').value) || 0;
      var down = Number(document.getElementById('createPlanDown').value) || 0;
      var count = Number(document.getElementById('createPlanCount').value) || 1;
      var per = count ? Math.max(0, (total - down) / count) : 0;
      document.getElementById('newPlanPreview').innerHTML = '<span>' + EQ.icon('info-circle-fill') + '</span><p><strong>' + U.formatCurrency(down) + '</strong> down payment + <strong>' + count + ' × ' + U.formatCurrency(per) + '</strong> approx. ' + document.getElementById('createPlanFrequency').value.toLowerCase() + ' payments. The final installment is adjusted for rounding.</p>';
    }
    U.qsa('[data-open-plan]').forEach(function (btn) { btn.addEventListener('click', function () { updatePlanPreview(); createPlanModal.show(); }); });
    ['createPlanTotal', 'createPlanDown', 'createPlanCount', 'createPlanFrequency', 'createPlanStart'].forEach(function (id) { document.getElementById(id).addEventListener('input', updatePlanPreview); document.getElementById(id).addEventListener('change', updatePlanPreview); });
    document.getElementById('createPlanLead').addEventListener('change', function () {
      var selectedLead = getLead(this.value);
      if (selectedLead) {
        document.getElementById('createPlanTotal').value = selectedLead.budgetMax;
        document.getElementById('createPlanDown').value = Math.round(selectedLead.budgetMax * 0.25);
      }
      updatePlanPreview();
    });
    document.getElementById('createPlanForm').addEventListener('submit', function (event) {
      event.preventDefault();
      var payload = { leadId: document.getElementById('createPlanLead').value, totalAmount: Number(document.getElementById('createPlanTotal').value), downPayment: Number(document.getElementById('createPlanDown').value), installmentsCount: Number(document.getElementById('createPlanCount').value), frequency: document.getElementById('createPlanFrequency').value, startDate: document.getElementById('createPlanStart').value };
      if (!payload.leadId || !payload.startDate) return U.toast('Choose an eligible lead and the first due date.', 'warning');
      if (payload.downPayment < 0 || payload.downPayment >= payload.totalAmount) return U.toast('Down payment must be less than the contract value.', 'warning');
      var button = document.getElementById('savePlanButton'); U.setLoading(button, true, 'Creating plan...');
      EQ.api.createPlan(payload).then(function (plan) { createPlanModal.hide(); U.toast('Installment plan created for ' + plan.propertyTitle + '.', 'success'); reload(); }).catch(function (err) { U.setLoading(button, false); U.toast(err.message, 'danger'); });
    });
    updatePlanPreview();

    var planModal = bootstrap.Modal.getOrCreateInstance(document.getElementById('installmentModal'));
    function openPlan(planId) {
      var p = plans.find(function (x) { return x.id === planId; }), l = p && getLead(p.leadId);
      if (!p) return;
      document.getElementById('installmentModalTitle').textContent = p.propertyTitle;
      document.getElementById('installmentModalSub').textContent = (l ? l.name + ' · ' : '') + p.frequency + ' plan · ' + U.formatCurrency(p.totalAmount);
      var paid = sumPaid(p.id), balance = sumOutstanding(p.id);
      document.getElementById('installmentSummary').innerHTML = '<div><span>Plan value</span><strong>' + U.formatCurrency(p.totalAmount) + '</strong></div><div><span>Paid to date</span><strong class="text-success">' + U.formatCurrency(paid) + '</strong></div><div><span>Remaining balance</span><strong>' + U.formatCurrency(balance) + '</strong></div>';
      var rows = installments.filter(function (x) { return x.planId === p.id; }).sort(function (a, b) { return Number(a.number) - Number(b.number); });
      document.getElementById('installmentRows').innerHTML = rows.map(function (i) {
        var state = i.status === 'Paid' ? 'Paid' : isOverdue(i) ? 'Overdue' : i.status === 'Partial' ? 'Partial' : 'Pending';
        var pill = state === 'Paid' ? '<span class="pill pill-green">Paid</span>' : state === 'Overdue' ? '<span class="pill pill-red">Overdue</span>' : state === 'Partial' ? '<span class="pill pill-orange">Partial</span>' : '<span class="pill pill-blue">Pending</span>';
        return '<tr><td>' + (i.number === 0 ? '<span class="pill pill-purple">DP</span>' : '#' + i.number) + '</td><td>' + U.formatDate(i.dueDate) + '</td><td>' + U.formatCurrency(i.amount) + '</td><td>' + U.formatCurrency(i.paidAmount || 0) + '</td><td><strong>' + U.formatCurrency(dueAmount(i)) + '</strong></td><td>' + pill + '</td><td>' + (i.status !== 'Paid' ? '<button type="button" class="btn btn-outline-primary btn-sm" data-record-payment="' + U.esc(i.id) + '">Record</button>' : '') + '</td></tr>';
      }).join('');
      planModal.show();
    }
    U.on(document.getElementById('installmentModal'), 'click', '[data-record-payment]', function (event, btn) { var inst = installments.find(function (x) { return x.id === btn.dataset.recordPayment; }); if (inst) openPayment(inst); });

    var paymentModal = bootstrap.Modal.getOrCreateInstance(document.getElementById('paymentModal'));
    function openPayment(inst) {
      selectedInstallment = inst;
      paymentIdempotencyKey = null;
      paymentIdempotencyFingerprint = '';
      var p = plans.find(function (x) { return x.id === inst.planId; }), l = p && getLead(p.leadId), balance = dueAmount(inst);
      document.getElementById('paymentModalHint').textContent = (l ? l.name + ' · ' : '') + (inst.number === 0 ? 'Down payment' : 'Installment #' + inst.number) + ' · Due ' + U.formatDate(inst.dueDate);
      document.getElementById('paymentAmount').value = balance;
      document.getElementById('paymentAmount').max = balance;
      document.getElementById('paymentBalanceHelp').textContent = 'Remaining balance: ' + U.formatCurrency(balance) + '. Partial payments are accepted.';
      document.getElementById('paymentMethod').value = 'Bank Transfer';
      document.getElementById('paymentReference').value = '';
      planModal.hide();
      paymentModal.show();
    }
    document.getElementById('paymentForm').addEventListener('submit', function (event) {
      event.preventDefault();
      var amount = Number(document.getElementById('paymentAmount').value), balance = selectedInstallment ? dueAmount(selectedInstallment) : 0;
      if (!selectedInstallment || !amount || amount <= 0 || amount > balance + 0.01) return U.toast('Enter a payment amount up to the remaining balance.', 'warning');
      var payload = { installmentId: selectedInstallment.id, amount: amount, method: document.getElementById('paymentMethod').value, reference: document.getElementById('paymentReference').value.trim() };
      var fingerprint = JSON.stringify(payload);
      if (!paymentIdempotencyKey || fingerprint !== paymentIdempotencyFingerprint) {
        paymentIdempotencyKey = newIdempotencyKey();
        paymentIdempotencyFingerprint = fingerprint;
      }
      var button = document.getElementById('savePaymentButton'); U.setLoading(button, true, 'Recording...');
      EQ.api.recordPayment(payload, paymentIdempotencyKey).then(function (result) {
        paymentIdempotencyKey = null;
        paymentIdempotencyFingerprint = '';
        paymentModal.hide(); U.toast('Payment recorded · ' + result.payment.receiptNo, 'success'); reload();
      }).catch(function (err) { U.setLoading(button, false); U.toast(err.message, 'danger'); });
    });
  }
  function exportCSV() {
    var exported = U.exportCSV('estateiq-payment-history.csv', [
      { label: 'Receipt', value: function (p) { return p.receiptNo; } }, { label: 'Date', value: function (p) { return p.date; } },
      { label: 'Lead', value: function (p) { var l = getLead(p.leadId); return l ? l.name : ''; } },
      { label: 'Property', value: function (p) { var plan = plans.find(function (x) { return x.id === p.planId; }); return plan ? plan.propertyTitle : ''; } },
      { label: 'Amount (PKR)', value: function (p) { return p.amount; } }, { label: 'Method', value: function (p) { return p.method; } },
      { label: 'Reference', value: function (p) { return p.reference; } }
    ], sortedPayments());
    if (exported.truncated) U.toast('Payment export limited to the first ' + U.formatNumber(exported.exportedRows) + ' of ' + U.formatNumber(exported.totalRows) + ' transactions.', 'warning');
    else U.toast('Payment history exported as CSV (' + U.formatNumber(exported.exportedRows) + ' rows).', 'success');
  }
  function reload() {
    Promise.all([EQ.api.getPlans(), EQ.api.getInstallments(), EQ.api.getPayments(), EQ.api.getAllLeads({}, { summary: true })]).then(function (result) {
      leads = result[3];
      if (user.role === 'admin') {
        plans = result[0]; installments = result[1]; payments = result[2];
      } else {
        var owned = leads.filter(function (l) { return l.agentId === user.id; }).map(function (l) { return l.id; });
        plans = result[0].filter(function (p) { return owned.indexOf(p.leadId) >= 0; });
        var planIds = plans.map(function (p) { return p.id; });
        installments = result[1].filter(function (i) { return planIds.indexOf(i.planId) >= 0; });
        payments = result[2].filter(function (p) { return owned.indexOf(p.leadId) >= 0; });
      }
      render();
    }).catch(function (err) { host.innerHTML = '<div class="card-panel">' + U.emptyState({ title: 'Payments could not load', text: err.message }) + '</div>'; });
  }
  reload();
})();
