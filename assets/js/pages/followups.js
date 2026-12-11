/* EstateIQ follow-up scheduling, rescheduling and completion */
(function () {
  'use strict';
  var EQ = window.EQ, U = EQ.utils, host = EQ.app.content(), user = EQ.app.user();
  var reminders = [], leads = [], users = [], filter = U.param('view') || 'all', query = '', page = 1;
  var pageSize = 10, editingId = null, completeId = null;
  var validFilters = ['all', 'overdue', 'today', 'upcoming', 'completed'];
  if (validFilters.indexOf(filter) < 0) filter = 'all';

  function leadMap() { var map = {}; leads.forEach(function (l) { map[l.id] = l; }); return map; }
  function findUser(id) { var u = users.find(function (x) { return x.id === id; }); return u ? u.name : 'Unassigned'; }
  function filterRows() {
    var map = leadMap();
    var rows = reminders.filter(function (f) {
      if (!map[f.leadId]) return false;
      if (user.role !== 'admin' && f.agentId !== user.id) return false;
      var state = U.followupStatus(f);
      if (filter === 'overdue' && !(f.status === 'Pending' && state === 'Overdue')) return false;
      if (filter === 'today' && !(f.status === 'Pending' && U.isToday(f.dueAt))) return false;
      if (filter === 'upcoming' && !(f.status === 'Pending' && !U.isToday(f.dueAt) && state !== 'Overdue')) return false;
      if (filter === 'completed' && f.status !== 'Completed') return false;
      if (query) {
        var l = map[f.leadId], search = query.toLowerCase();
        if ([l.name, l.phone, l.email, l.propertyTitle, f.type, f.notes, f.outcome, f.customerResponse].join(' ').toLowerCase().indexOf(search) < 0) return false;
      }
      return true;
    });
    rows.sort(function (a, b) {
      if (a.status === 'Completed' && b.status !== 'Completed') return 1;
      if (a.status !== 'Completed' && b.status === 'Completed') return -1;
      return new Date(a.dueAt) - new Date(b.dueAt);
    });
    return rows;
  }
  function row(f) {
    var l = leadMap()[f.leadId];
    if (!l) return '';
    var done = f.status === 'Completed';
    var iconClass = f.type === 'WhatsApp' ? 'whatsapp' : f.type === 'Site Visit' ? 'site' : f.type === 'Meeting' ? 'meeting' : '';
    var contact = l.phone || l.email || 'No contact details';
    return '<tr><td class="nowrap"><div class="due-cell"><strong>' + U.esc(U.dayLabel(f.dueAt)) + '</strong><small>' + U.esc(U.formatTime(f.dueAt)) + '</small></div></td>' +
      '<td><div class="followup-table-type"><span class="followup-type-icon ' + iconClass + '">' + EQ.icon(U.followupIcon(f.type)) + '</span><span><strong>' + U.esc(f.type) + '</strong><small>' + U.esc(f.notes || 'No reminder note') + '</small></span></div></td>' +
      '<td><a class="lead-name lead-name-compact lead-cell-link" href="lead-detail.html?id=' + encodeURIComponent(l.id) + '">' + U.avatar(l.name, l.id, 'sm') + '<span class="lead-name-copy"><strong>' + U.esc(l.name) + '</strong><small>' + U.esc(contact) + '</small></span></a></td>' +
      '<td><span class="owner-cell">' + U.avatar(findUser(f.agentId), f.agentId, 'sm') + '<span>' + U.esc(findUser(f.agentId).split(' ')[0]) + '</span></span></td>' +
      '<td>' + U.followupBadge(f) + '</td><td class="text-right"><div class="d-flex justify-content-end gap-1">' + (!done ? '<button class="btn btn-light btn-sm" type="button" data-edit="' + U.esc(f.id) + '" title="Reschedule">' + EQ.icon('pencil-square') + '</button><button class="btn btn-primary btn-sm" type="button" data-complete="' + U.esc(f.id) + '">' + EQ.icon('check-lg') + 'Done</button>' : '<div class="completed-outcome"><strong>' + U.esc(f.outcome || 'Completed') + '</strong><small>Customer response: ' + U.esc(f.customerResponse || 'Not recorded') + '</small><small>Lead disposition: ' + U.esc(l.outcome || 'Not recorded') + '</small></div>') + '</div></td></tr>';
  }
  function render() {
    var keepSearchFocus = document.activeElement && document.activeElement.id === 'followupSearch';
    var searchCursor = keepSearchFocus ? document.activeElement.selectionStart : null;
    var rows = filterRows(), map = leadMap();
    var totalPages = Math.max(1, Math.ceil(rows.length / pageSize));
    page = Math.min(Math.max(1, page || 1), totalPages);
    var shown = rows.slice((page - 1) * pageSize, page * pageSize);
    var visible = reminders.filter(function (f) { return map[f.leadId] && (user.role === 'admin' || f.agentId === user.id); });
    var overdue = visible.filter(function (f) { return f.status === 'Pending' && U.followupStatus(f) === 'Overdue'; }).length;
    var today = visible.filter(function (f) { return f.status === 'Pending' && U.isToday(f.dueAt); }).length;
    var upcoming = visible.filter(function (f) { return f.status === 'Pending' && !U.isToday(f.dueAt) && U.followupStatus(f) !== 'Overdue'; }).length;
    var completed = visible.filter(function (f) { return f.status === 'Completed'; }).length;
    EQ.app.setHeading('Follow-up center', 'Due today, overdue and upcoming across your pipeline.', 'Follow-ups');
    EQ.app.setActions('<button class="btn btn-primary" type="button" data-open-create>' + EQ.icon('calendar-event-fill') + 'Schedule follow-up</button>');
    var tabNames = { all: 'All reminders', overdue: 'Overdue', today: 'Due today', upcoming: 'Upcoming', completed: 'Completed' };
    var tabCounts = { all: visible.length, overdue: overdue, today: today, upcoming: upcoming, completed: completed };
    host.innerHTML = '<div class="metric-grid followup-stat-grid">' +
      '<button class="metric-card clickable-metric" data-filter="overdue" type="button"><div class="metric-card-top"><span class="metric-label">Overdue</span><span class="metric-icon pink">' + EQ.icon('exclamation-triangle-fill') + '</span></div><div class="metric-value">' + overdue + '</div><div class="metric-foot"><span>Need a quick catch-up</span></div></button>' +
      '<button class="metric-card clickable-metric" data-filter="today" type="button"><div class="metric-card-top"><span class="metric-label">Due today</span><span class="metric-icon blue">' + EQ.icon('calendar-event-fill') + '</span></div><div class="metric-value">' + today + '</div><div class="metric-foot"><span>Keep today’s conversations moving</span></div></button>' +
      '<button class="metric-card clickable-metric" data-filter="upcoming" type="button"><div class="metric-card-top"><span class="metric-label">Upcoming</span><span class="metric-icon purple">' + EQ.icon('clock-history') + '</span></div><div class="metric-value">' + upcoming + '</div><div class="metric-foot"><span>Scheduled for a later date</span></div></button>' +
      '<button class="metric-card clickable-metric" data-filter="completed" type="button"><div class="metric-card-top"><span class="metric-label">Completed</span><span class="metric-icon teal">' + EQ.icon('check-circle-fill') + '</span></div><div class="metric-value">' + completed + '</div><div class="metric-foot"><span>Logged in this workspace</span></div></button>' +
      '</div><section class="card-panel table-card"><div class="table-head"><div class="section-heading"><div><h2 class="section-title">Your reminders</h2><p class="section-subtitle">A well-timed follow-up can make the difference.</p></div></div><div class="followup-toolbar"><div class="segmented-tabs" role="group" aria-label="Filter reminders">' + validFilters.map(function (key) { return '<button class="seg-tab' + (filter === key ? ' active' : '') + '" type="button" data-filter="' + key + '" aria-pressed="' + (filter === key) + '">' + tabNames[key] + '<span class="tab-count">' + tabCounts[key] + '</span></button>'; }).join('') + '</div><div class="filter-search followup-search"><span>' + EQ.icon('search') + '</span><input class="form-control" type="search" id="followupSearch" placeholder="Search reminders..." value="' + U.esc(query) + '"></div></div></div>' +
      '<div class="table-responsive"><table class="table data-table"><thead><tr><th>Due</th><th>Touchpoint</th><th>Lead</th><th>Owner</th><th>Status</th><th class="text-right">Actions</th></tr></thead><tbody>' + (shown.length ? shown.map(row).join('') : '<tr><td colspan="6"><div class="empty-state"><div class="empty-icon">' + EQ.icon('calendar-check-fill') + '</div><h6>Nothing to show here</h6><p>' + (filter === 'overdue' ? 'You are all caught up — there are no overdue reminders.' : 'Try another filter or schedule a new follow-up.') + '</p><button class="btn btn-primary btn-sm mt-2" type="button" data-open-create>' + EQ.icon('calendar-event-fill') + 'Schedule follow-up</button></div></td></tr>') + '</tbody></table></div><div class="table-footer"><div id="followupPagination" class="pagination-area"></div></div></section>' +
      '<div class="modal fade" id="followupModal" tabindex="-1" aria-hidden="true"><div class="modal-dialog modal-dialog-centered"><div class="modal-content"><form id="followupForm"><div class="modal-header"><div><h5 class="modal-title" id="followupModalTitle">Schedule a follow-up</h5><div class="field-help">Add a clear next step and a date your team can commit to.</div></div><button type="button" class="btn-close" data-bs-dismiss="modal" aria-label="Close"></button></div><div class="modal-body"><input type="hidden" id="followupEditId"><div class="row g-3"><div class="col-12"><label class="form-label" for="followupLead">Lead</label><select class="form-select" id="followupLead" required>' + leads.filter(function (l) { return user.role === 'admin' || l.agentId === user.id; }).map(function (l) { return '<option value="' + U.esc(l.id) + '">' + U.esc(l.name + ' · ' + l.propertyType + ' · ' + l.location) + '</option>'; }).join('') + '</select></div><div class="col-sm-6"><label class="form-label" for="followupType">Touchpoint</label><select class="form-select" id="followupType">' + EQ.CONFIG.options.followupTypes.map(function (x) { return '<option>' + U.esc(x) + '</option>'; }).join('') + '</select></div><div class="col-sm-6"><label class="form-label" for="followupDate">Date and time</label><input class="form-control" type="datetime-local" id="followupDate" required></div><div class="col-12"><label class="form-label" for="followupNote">Reminder note</label><textarea class="form-control" id="followupNote" rows="3" placeholder="e.g. Confirm the site visit time and share the location pin"></textarea></div></div></div><div class="modal-footer"><button type="button" class="btn btn-light" data-bs-dismiss="modal">Cancel</button><button class="btn btn-primary" type="submit" id="followupSave">' + EQ.icon('calendar-event-fill') + 'Save reminder</button></div></form></div></div></div>' +
      '<div class="modal fade" id="completeFollowupModal" tabindex="-1" aria-hidden="true"><div class="modal-dialog modal-dialog-centered"><div class="modal-content"><form id="completeFollowupForm"><div class="modal-header"><div><h5 class="modal-title">Log follow-up outcome</h5><div class="field-help" id="completeFollowupLabel"></div></div><button type="button" class="btn-close" data-bs-dismiss="modal" aria-label="Close"></button></div><div class="modal-body"><label class="form-label" for="followupOutcome">Outcome</label><input class="form-control mb-3" id="followupOutcome" type="text" value="Connected — discussed next steps" required><label class="form-label" for="customerResponse">Customer response</label><select class="form-select mb-3" id="customerResponse"><option value=""></option>' + EQ.CONFIG.options.followupResponses.map(function (x) { return '<option value="' + U.esc(x) + '">' + U.esc(x) + '</option>'; }).join('') + '</select><label class="form-label" for="followupOutcomeNote">Notes</label><textarea class="form-control" id="followupOutcomeNote" rows="3" placeholder="What should the next person know?"></textarea></div><div class="modal-footer"><button class="btn btn-light" type="button" data-bs-dismiss="modal">Cancel</button><button class="btn btn-primary" type="submit" id="completeFollowupSave">Mark complete</button></div></form></div></div></div>';

    U.renderPagination(document.getElementById('followupPagination'), { page: page, pageSize: pageSize, total: rows.length }, function (p) { page = p; render(); });
    U.qsa('[data-filter]', host).forEach(function (btn) { btn.addEventListener('click', function () { filter = btn.dataset.filter; if (filter !== 'all') U.setParams({ view: filter }); else U.setParams({ view: '' }); page = 1; render(); }); });
    document.getElementById('followupSearch').addEventListener('input', U.debounce(function (e) { query = e.target.value.trim(); page = 1; render(); }, 180));
    U.qsa('[data-open-create]').forEach(function (btn) { btn.addEventListener('click', function () { openModal(null); }); });
    U.qsa('[data-edit]', host).forEach(function (btn) { btn.addEventListener('click', function () { var f = reminders.find(function (x) { return x.id === btn.dataset.edit; }); if (f) openModal(f); }); });
    U.qsa('[data-complete]', host).forEach(function (btn) { btn.addEventListener('click', function () { var f = reminders.find(function (x) { return x.id === btn.dataset.complete; }); if (f) openComplete(f); }); });

    var modalEl = document.getElementById('followupModal'), modal = bootstrap.Modal.getOrCreateInstance(modalEl);
    function openModal(f) {
      editingId = f ? f.id : null;
      document.getElementById('followupModalTitle').textContent = f ? 'Reschedule follow-up' : 'Schedule a follow-up';
      document.getElementById('followupEditId').value = f ? f.id : '';
      if (f) {
        document.getElementById('followupLead').value = f.leadId;
        document.getElementById('followupType').value = f.type;
        document.getElementById('followupDate').value = U.toDateTimeLocal(f.dueAt);
        document.getElementById('followupNote').value = f.notes || '';
      } else {
        document.getElementById('followupType').value = 'Call';
        var date = new Date(); date.setDate(date.getDate() + 1); date.setHours(10, 0, 0, 0);
        document.getElementById('followupDate').value = U.toDateTimeLocal(date);
        document.getElementById('followupNote').value = '';
      }
      modal.show();
    }
    document.getElementById('followupForm').addEventListener('submit', function (event) {
      event.preventDefault();
      var leadId = document.getElementById('followupLead').value, type = document.getElementById('followupType').value;
      var dueAt = document.getElementById('followupDate').value, note = document.getElementById('followupNote').value.trim();
      if (!leadId || !dueAt) return U.toast('Choose a lead and a reminder date.', 'warning');
      var button = document.getElementById('followupSave'); U.setLoading(button, true, 'Saving...');
      var op = editingId ? EQ.api.updateFollowup(editingId, { leadId: leadId, type: type, dueAt: new Date(dueAt).toISOString(), notes: note }) : EQ.api.createFollowup({ leadId: leadId, agentId: user.role === 'admin' ? (leadMap()[leadId] || {}).agentId : user.id, type: type, dueAt: new Date(dueAt).toISOString(), notes: note });
      op.then(function () { modal.hide(); U.toast(editingId ? 'Follow-up rescheduled.' : 'Follow-up added to the schedule.', 'success'); reload(); }).catch(function (err) { U.setLoading(button, false); U.toast(err.message, 'danger'); });
    });
    var completeEl = document.getElementById('completeFollowupModal'), completeModal = bootstrap.Modal.getOrCreateInstance(completeEl);
    function openComplete(f) {
      completeId = f.id;
      var l = leadMap()[f.leadId];
      document.getElementById('completeFollowupLabel').textContent = (l ? l.name : 'Lead') + ' · ' + f.type + ' · ' + U.formatDateTime(f.dueAt);
      document.getElementById('followupOutcome').value = f.outcome || 'Connected — discussed next steps';
      document.getElementById('followupOutcomeNote').value = f.notes || '';
      document.getElementById('customerResponse').value = f.customerResponse || '';
      completeModal.show();
    }
    document.getElementById('completeFollowupForm').addEventListener('submit', function (event) {
      event.preventDefault(); var button = document.getElementById('completeFollowupSave'); U.setLoading(button, true, 'Logging...');
      EQ.api.completeFollowup(completeId, { outcome: document.getElementById('followupOutcome').value.trim(), notes: document.getElementById('followupOutcomeNote').value.trim(), customerResponse: document.getElementById('customerResponse').value }).then(function () { completeModal.hide(); U.toast('Follow-up outcome recorded.', 'success'); reload(); }).catch(function (err) { U.setLoading(button, false); U.toast(err.message, 'danger'); });
    });
    if (keepSearchFocus) {
      var nextSearch = document.getElementById('followupSearch');
      if (nextSearch) {
        nextSearch.focus();
        if (typeof searchCursor === 'number') nextSearch.setSelectionRange(searchCursor, searchCursor);
      }
    }
  }
  function reload() {
    Promise.all([EQ.api.getAllFollowups({}), EQ.api.getAllLeads({}, { summary: true }), EQ.api.getUsers()]).then(function (result) { reminders = result[0]; leads = result[1]; users = result[2]; render(); }).catch(function (err) { host.innerHTML = '<div class="card-panel">' + U.emptyState({ title: 'Follow-ups could not load', text: err.message }) + '</div>'; });
  }
  reload();
})();
