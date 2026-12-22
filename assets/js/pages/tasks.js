/* EstateIQ general task center (Phase 1 — separate from follow-ups) */
(function () {
  'use strict';
  var EQ = window.EQ, U = EQ.utils, host = EQ.app.content(), user = EQ.app.user();
  var tasks = [], leads = [], users = [], filter = U.param('view') || 'open', query = '', page = 1;
  var pageSize = 10, priorityFilter = '', typeFilter = '';
  var validFilters = ['all', 'open', 'overdue', 'completed'];
  if (validFilters.indexOf(filter) < 0) filter = 'open';
  var TASK_TYPES = (EQ.crm && EQ.crm.options && EQ.crm.options.taskTypes) || ['Call', 'WhatsApp', 'SMS', 'Email', 'Meeting', 'Site Visit', 'Document', 'Escalation', 'General'];

  function leadMap() { var map = {}; leads.forEach(function (l) { map[l.id] = l; }); return map; }
  function findUser(id) { var u = users.find(function (x) { return x.id === id; }); return u ? u.name : 'Unassigned'; }
  function isOpen(t) { return t.status === 'Pending' || t.status === 'InProgress'; }
  function isOverdue(t) { return isOpen(t) && new Date(t.dueAt).getTime() < Date.now(); }

  function filterRows() {
    var map = leadMap();
    var rows = tasks.filter(function (t) {
      if (!map[t.leadId]) return false;
      if (user.role !== 'admin' && t.agentId !== user.id) return false;
      if (filter === 'open' && !isOpen(t)) return false;
      if (filter === 'overdue' && !isOverdue(t)) return false;
      if (filter === 'completed' && t.status !== 'Completed') return false;
      if (priorityFilter && t.priority !== priorityFilter) return false;
      if (typeFilter && t.type !== typeFilter) return false;
      if (query) {
        var l = map[t.leadId];
        var hay = [l.name, l.phone, l.email, t.title, t.type, t.notes].join(' ').toLowerCase();
        if (hay.indexOf(query.toLowerCase()) < 0) return false;
      }
      return true;
    });
    rows.sort(function (a, b) {
      var rank = { Pending: 0, InProgress: 0, Completed: 1, Cancelled: 2 };
      return (rank[a.status] - rank[b.status]) || (new Date(a.dueAt) - new Date(b.dueAt));
    });
    return rows;
  }

  function priorityPill(priority) {
    var cls = priority === 'Urgent' ? 'pill-red' : priority === 'High' ? 'pill-orange' : priority === 'Low' ? 'pill-gray' : 'pill-blue';
    return '<span class="pill ' + cls + '">' + U.esc(priority || 'Normal') + '</span>';
  }

  function row(t) {
    var l = leadMap()[t.leadId];
    if (!l) return '';
    var done = t.status === 'Completed', cancelled = t.status === 'Cancelled';
    var overdue = isOverdue(t);
    return '<tr>' +
      '<td class="nowrap"><div class="due-cell"><strong>' + U.esc(U.dayLabel(t.dueAt)) + '</strong><small>' + U.esc(U.formatTime(t.dueAt)) + '</small></div>' +
      (overdue ? '<span class="pill pill-red mt-1">Overdue</span>' : '') + '</td>' +
      '<td><div class="followup-table-type"><span class="followup-type-icon">' + EQ.icon('list-check') + '</span><span><strong>' + U.esc(t.title) + '</strong>' + priorityPill(t.priority) + '<small>' + U.esc(t.type) + (t.notes ? ' · ' + U.esc(t.notes) : '') + '</small></span></div></td>' +
      '<td><a class="lead-name lead-name-compact lead-cell-link" href="lead-detail.html?id=' + encodeURIComponent(l.id) + '">' + U.avatar(l.name, l.id, 'sm') + '<span class="lead-name-copy"><strong>' + U.esc(l.name) + '</strong><small>' + U.esc(l.phone || l.email || 'No contact details') + '</small></span></a></td>' +
      '<td><span class="owner-cell">' + U.avatar(findUser(t.agentId), t.agentId, 'sm') + '<span>' + U.esc(findUser(t.agentId).split(' ')[0]) + '</span></span></td>' +
      '<td>' + (done ? '<span class="pill pill-green">Completed</span>' : cancelled ? '<span class="pill pill-gray">Cancelled</span>' : '<span class="pill pill-blue">' + U.esc(t.status) + '</span>') + '</td>' +
      '<td class="text-right"><div class="d-flex justify-content-end gap-1">' +
      (!isOpen(t) ? '' :
        '<button class="btn btn-primary btn-sm" type="button" data-complete="' + U.esc(t.id) + '">' + EQ.icon('check-lg') + 'Done</button>' +
        '<button class="btn btn-light btn-sm" type="button" data-delete="' + U.esc(t.id) + '" title="Delete">' + EQ.icon('trash3-fill') + '</button>') +
      '</div></td></tr>';
  }

  function render() {
    var keepSearchFocus = document.activeElement && document.activeElement.id === 'taskSearch';
    var searchCursor = keepSearchFocus ? document.activeElement.selectionStart : null;
    var rows = filterRows(), map = leadMap();
    var totalPages = Math.max(1, Math.ceil(rows.length / pageSize));
    page = Math.min(Math.max(1, page || 1), totalPages);
    var shown = rows.slice((page - 1) * pageSize, page * pageSize);
    var visible = tasks.filter(function (t) { return map[t.leadId] && (user.role === 'admin' || t.agentId === user.id); });
    var open = visible.filter(isOpen).length;
    var overdue = visible.filter(isOverdue).length;
    var dueToday = visible.filter(function (t) { return isOpen(t) && U.isToday(t.dueAt); }).length;
    var completed = visible.filter(function (t) { return t.status === 'Completed'; }).length;
    EQ.app.setHeading('Task center', 'General to-dos for your leads — separate from follow-up reminders.', 'CRM');
    EQ.app.setActions('<button class="btn btn-primary" type="button" data-open-create>' + EQ.icon('plus-lg') + 'Add task</button>');
    var tabNames = { all: 'All', open: 'Open', overdue: 'Overdue', completed: 'Completed' };
    var tabCounts = { all: visible.length, open: open, overdue: overdue, completed: completed };
    host.innerHTML = '<div class="metric-grid followup-stat-grid">' +
      '<button class="metric-card clickable-metric" data-filter="open" type="button"><div class="metric-card-top"><span class="metric-label">Open</span><span class="metric-icon blue">' + EQ.icon('list-check') + '</span></div><div class="metric-value">' + open + '</div><div class="metric-foot"><span>Waiting on your team</span></div></button>' +
      '<button class="metric-card clickable-metric" data-filter="overdue" type="button"><div class="metric-card-top"><span class="metric-label">Overdue</span><span class="metric-icon pink">' + EQ.icon('exclamation-triangle-fill') + '</span></div><div class="metric-value">' + overdue + '</div><div class="metric-foot"><span>Past the due date</span></div></button>' +
      '<button class="metric-card clickable-metric" data-filter="open" type="button"><div class="metric-card-top"><span class="metric-label">Due today</span><span class="metric-icon purple">' + EQ.icon('calendar-event-fill') + '</span></div><div class="metric-value">' + dueToday + '</div><div class="metric-foot"><span>On today’s list</span></div></button>' +
      '<button class="metric-card clickable-metric" data-filter="completed" type="button"><div class="metric-card-top"><span class="metric-label">Completed</span><span class="metric-icon teal">' + EQ.icon('check-circle-fill') + '</span></div><div class="metric-value">' + completed + '</div><div class="metric-foot"><span>Finished tasks</span></div></button>' +
      '</div><section class="card-panel table-card"><div class="table-head"><div class="section-heading"><div><h2 class="section-title">Your tasks</h2><p class="section-subtitle">' + rows.length + ' matching · Every task links back to its lead.</p></div></div><div class="followup-toolbar"><div class="segmented-tabs" role="group" aria-label="Filter tasks">' +
      validFilters.map(function (key) { return '<button class="seg-tab' + (filter === key ? ' active' : '') + '" type="button" data-filter="' + key + '" aria-pressed="' + (filter === key) + '">' + tabNames[key] + '<span class="tab-count">' + tabCounts[key] + '</span></button>'; }).join('') + '</div>' +
      '<div class="filter-search followup-search"><span>' + EQ.icon('search') + '</span><input class="form-control" type="search" id="taskSearch" placeholder="Search tasks..." value="' + U.esc(query) + '"></div></div></div>' +
      '<div class="filter-row"><select class="form-select" id="taskPriorityFilter" aria-label="Filter by priority"><option value="">All priorities</option>' + ['Urgent', 'High', 'Normal', 'Low'].map(function (x) { return '<option value="' + x + '"' + (priorityFilter === x ? ' selected' : '') + '>' + x + '</option>'; }).join('') + '</select>' +
      '<select class="form-select" id="taskTypeFilter" aria-label="Filter by type"><option value="">All types</option>' + TASK_TYPES.map(function (x) { return '<option value="' + U.esc(x) + '"' + (typeFilter === x ? ' selected' : '') + '>' + U.esc(x) + '</option>'; }).join('') + '</select></div>' +
      '<div class="table-responsive"><table class="table data-table"><thead><tr><th>Due</th><th>Task</th><th>Lead</th><th>Owner</th><th>Status</th><th class="text-right">Actions</th></tr></thead><tbody>' +
      (shown.length ? shown.map(row).join('') : '<tr><td colspan="6"><div class="empty-state"><div class="empty-icon">' + EQ.icon('list-check') + '</div><h6>Nothing to show here</h6><p>' + (filter === 'overdue' ? 'No overdue tasks — nice work.' : 'Try another filter or add a new task.') + '</p><button class="btn btn-primary btn-sm mt-2" type="button" data-open-create>' + EQ.icon('plus-lg') + 'Add task</button></div></td></tr>') +
      '</tbody></table></div><div class="table-footer"><div id="taskPagination" class="pagination-area"></div></div></section>' +
      '<div class="modal fade" id="taskModal" tabindex="-1" aria-hidden="true"><div class="modal-dialog modal-dialog-centered"><div class="modal-content"><form id="taskForm"><div class="modal-header"><div><h5 class="modal-title">Add a task</h5><div class="field-help">A clear next step with an owner and a due date.</div></div><button type="button" class="btn-close" data-bs-dismiss="modal" aria-label="Close"></button></div><div class="modal-body"><div class="row g-3">' +
      '<div class="col-12"><label class="form-label" for="taskLead">Lead</label><select class="form-select" id="taskLead" required>' + leads.filter(function (l) { return user.role === 'admin' || l.agentId === user.id; }).map(function (l) { return '<option value="' + U.esc(l.id) + '">' + U.esc(l.name + ' · ' + l.propertyType + ' · ' + l.location) + '</option>'; }).join('') + '</select></div>' +
      '<div class="col-12"><label class="form-label" for="taskTitle">Title</label><input class="form-control" id="taskTitle" type="text" maxlength="200" required placeholder="e.g. Send the updated price list"></div>' +
      '<div class="col-sm-4"><label class="form-label" for="taskType">Type</label><select class="form-select" id="taskType">' + TASK_TYPES.map(function (x) { return '<option>' + U.esc(x) + '</option>'; }).join('') + '</select></div>' +
      '<div class="col-sm-4"><label class="form-label" for="taskPriority">Priority</label><select class="form-select" id="taskPriority">' + ['Low', 'Normal', 'High', 'Urgent'].map(function (x) { return '<option' + (x === 'Normal' ? ' selected' : '') + '>' + x + '</option>'; }).join('') + '</select></div>' +
      '<div class="col-sm-4"><label class="form-label" for="taskDue">Due</label><input class="form-control" id="taskDue" type="datetime-local" required></div>' +
      '<div class="col-12"><label class="form-label" for="taskNotes">Notes (optional)</label><textarea class="form-control" id="taskNotes" rows="2" maxlength="2000"></textarea></div>' +
      '</div></div><div class="modal-footer"><button type="button" class="btn btn-light" data-bs-dismiss="modal">Cancel</button><button class="btn btn-primary" type="submit" id="taskSave">' + EQ.icon('plus-lg') + 'Add task</button></div></form></div></div></div>';

    U.renderPagination(document.getElementById('taskPagination'), { page: page, pageSize: pageSize, total: rows.length }, function (p) { page = p; render(); });
    U.qsa('[data-filter]', host).forEach(function (btn) { btn.addEventListener('click', function () { filter = btn.dataset.filter; U.setParams({ view: filter === 'open' ? '' : filter }); page = 1; render(); }); });
    document.getElementById('taskSearch').addEventListener('input', U.debounce(function (e) { query = e.target.value.trim(); page = 1; render(); }, 180));
    document.getElementById('taskPriorityFilter').addEventListener('change', function () { priorityFilter = this.value; page = 1; render(); });
    document.getElementById('taskTypeFilter').addEventListener('change', function () { typeFilter = this.value; page = 1; render(); });
    U.qsa('[data-open-create]').forEach(function (btn) { btn.addEventListener('click', function () { openCreate(); }); });
    U.qsa('[data-complete]', host).forEach(function (btn) { btn.addEventListener('click', function () {
      EQ.api.completeTask(btn.dataset.complete).then(function () { U.toast('Task completed.', 'success'); reload(); }).catch(function (err) { U.toast(err.message, 'danger'); });
    }); });
    U.qsa('[data-delete]', host).forEach(function (btn) { btn.addEventListener('click', function () {
      U.confirm({ title: 'Delete this task?', message: 'This cannot be undone.', variant: 'danger', confirmText: 'Delete' }).then(function (ok) {
        if (!ok) return;
        EQ.api.deleteTask(btn.dataset.delete).then(function () { U.toast('Task deleted.', 'success'); reload(); }).catch(function (err) { U.toast(err.message, 'danger'); });
      });
    }); });

    var modal = bootstrap.Modal.getOrCreateInstance(document.getElementById('taskModal'));
    function openCreate() {
      var d = new Date(); d.setDate(d.getDate() + 1); d.setHours(10, 0, 0, 0);
      document.getElementById('taskDue').value = U.toDateTimeLocal(d);
      document.getElementById('taskTitle').value = '';
      document.getElementById('taskNotes').value = '';
      modal.show();
    }
    document.getElementById('taskForm').addEventListener('submit', function (event) {
      event.preventDefault();
      var leadId = document.getElementById('taskLead').value;
      var title = document.getElementById('taskTitle').value.trim();
      var dueAt = document.getElementById('taskDue').value;
      if (!leadId || !title || !dueAt) return U.toast('Choose a lead, a title and a due date.', 'warning');
      var button = document.getElementById('taskSave');
      U.setLoading(button, true, 'Saving...');
      EQ.api.createTask({
        leadId: leadId, title: title, type: document.getElementById('taskType').value,
        priority: document.getElementById('taskPriority').value,
        dueAt: new Date(dueAt).toISOString(), notes: document.getElementById('taskNotes').value.trim()
      }).then(function () { modal.hide(); U.toast('Task added.', 'success'); reload(); })
        .catch(function (err) { U.setLoading(button, false); U.toast(err.message, 'danger'); });
    });
    if (keepSearchFocus) {
      var nextSearch = document.getElementById('taskSearch');
      if (nextSearch) {
        nextSearch.focus();
        if (typeof searchCursor === 'number') nextSearch.setSelectionRange(searchCursor, searchCursor);
      }
    }
  }

  function reload() {
    Promise.all([EQ.api.getTasks({}), EQ.api.getLeads({}), EQ.api.getUsers()]).then(function (result) {
      tasks = Array.isArray(result[0]) ? result[0] : (result[0].items || []);
      leads = result[1]; users = result[2]; render();
    }).catch(function (err) { host.innerHTML = '<div class="card-panel">' + U.emptyState({ title: 'Tasks could not load', text: err.message }) + '</div>'; });
  }
  EQ.app.ready.then(reload);
})();
