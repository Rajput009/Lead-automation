/* EstateIQ pipeline settings (Phase 1 — admin: stages, SLA, tags, automation rules) */
(function () {
  'use strict';
  var EQ = window.EQ, U = EQ.utils, host = EQ.app.content(), user = EQ.app.user();
  var stages = [], tags = [], policies = [], rules = [];
  let timerMessage = '';
  var editingStageId = null, editingRuleId = null;

  if (!user || user.role !== 'admin') {
    host.innerHTML = '<div class="card-panel">' + U.emptyState({ icon: 'shield-lock-fill', title: 'Administrator access required', text: 'Pipeline settings can only be changed by an administrator.' }) + '</div>';
    return;
  }

  function stageRow(s, index) {
    return '<tr>' +
      '<td class="nowrap"><div class="d-flex gap-1 align-items-center"><button class="btn btn-light btn-sm" type="button" data-move-up="' + U.esc(s.id) + '"' + (index === 0 ? ' disabled' : '') + ' title="Move up">' + EQ.icon('arrow-up') + '</button>' +
      '<button class="btn btn-light btn-sm" type="button" data-move-down="' + U.esc(s.id) + '"' + (index === stages.length - 1 ? ' disabled' : '') + ' title="Move down">' + EQ.icon('arrow-down') + '</button>' +
      '<strong>' + s.position + '</strong></div></td>' +
      '<td><span class="d-inline-block rounded-circle me-2" style="width:12px;height:12px;background:' + U.esc(s.color || '#8a94a6') + '"></span><strong>' + U.esc(s.name) + '</strong></td>' +
      '<td>' + (s.isWon ? '<span class="pill pill-green">Won</span>' : '') + (s.isLost ? '<span class="pill pill-red">Lost</span>' : '') + (!s.isWon && !s.isLost ? '<span class="text-muted small">Working stage</span>' : '') + '</td>' +
      '<td>' + (s.isActive ? '<span class="pill pill-green">Active</span>' : '<span class="pill pill-gray">Inactive</span>') + '</td>' +
      '<td class="text-right"><div class="d-flex justify-content-end gap-1">' +
      '<button class="btn btn-light btn-sm" type="button" aria-label="Edit stage" data-edit-stage="' + U.esc(s.id) + '">' + EQ.icon('pencil-square') + '</button>' +
      '<button class="btn btn-light btn-sm text-danger" type="button" aria-label="Delete stage" data-delete-stage="' + U.esc(s.id) + '">' + EQ.icon('trash3-fill') + '</button>' +
      '</div></td></tr>';
  }

  function render() {
    EQ.app.setHeading('Pipeline settings', '');
    EQ.app.setActions('<a class="btn btn-light" href="leads.html">' + EQ.icon('arrow-left') + 'Back to leads</a>');
    var activePolicy = policies.find(function (p) { return p.isActive; }) || policies[0] || null;
    host.innerHTML =
      '<nav class="segmented-tabs mb-3" aria-label="Settings sections"><a class="seg-tab" href="#stages">Stages</a><a class="seg-tab" href="#sla">SLA policy</a><a class="seg-tab" href="#tags">Tags</a><a class="seg-tab" href="#rules">Automation rules</a></nav>' +
      '<section id="stages" class="card-panel mb-16"><div class="section-heading"><div><h2 class="section-title">Pipeline stages</h2><p class="section-subtitle">Renaming a stage updates its leads. Only empty stages can be deleted.</p></div>' +
      '<button class="btn btn-primary btn-sm" type="button" id="addStageButton">' + EQ.icon('plus-lg') + 'Add stage</button></div>' +
      '<div class="table-responsive"><table class="table data-table align-middle"><thead><tr><th>Order</th><th>Stage</th><th>Meaning</th><th>State</th><th>Last run</th><th class="text-right">Actions</th></tr></thead><tbody>' +
      stages.map(stageRow).join('') + '</tbody></table></div></section>' +

      '<div class="content-grid grid-2 mb-16">' +
      '<section id="sla" class="card-panel"><div class="section-heading"><div><h2 class="section-title">SLA policy</h2><p class="section-subtitle">First response, overdue tasks and overdue follow-ups.</p></div></div>' +
      (activePolicy ? '<form id="slaForm"><input type="hidden" id="slaId" value="' + U.esc(activePolicy.id) + '"><div class="row g-3">' +
        '<div class="col-sm-4"><label class="form-label" for="slaFirst">First response (hours)</label><input class="form-control" id="slaFirst" type="number" min="1" max="720" value="' + U.esc(activePolicy.firstResponseHours) + '"></div>' +
        '<div class="col-sm-4"><label class="form-label" for="slaOverdue">Overdue grace (hours)</label><input class="form-control" id="slaOverdue" type="number" min="1" max="720" value="' + U.esc(activePolicy.followupOverdueHours) + '"></div>' +
        '<div class="col-sm-4 d-flex align-items-end"><div class="form-check form-switch mb-2"><input class="form-check-input" type="checkbox" role="switch" id="slaEscalate"' + (activePolicy.escalateToAdmin ? ' checked' : '') + '><label class="form-check-label" for="slaEscalate">Escalate to admin</label></div></div>' +
        '<div class="col-12"><button class="btn btn-primary btn-sm" type="submit">Save SLA policy</button></div></div></form>'
        : '<p class="text-muted">No SLA policy found.</p>') + '</section>' +

      '<section id="tags" class="card-panel"><div class="section-heading"><div><h2 class="section-title">Tags</h2><p class="section-subtitle">Shared labels for segmenting leads.</p></div>' +
      '<button class="btn btn-primary btn-sm" type="button" id="addTagButton">' + EQ.icon('plus-lg') + 'New tag</button></div>' +
      '<div class="d-flex flex-wrap gap-2">' + (tags.length ? tags.map(function (t) {
        return '<span class="pill pill-blue" style="' + (t.color ? 'background:' + U.esc(t.color) + '22;color:' + U.esc(t.color) : '') + '">' + U.esc(t.name) +
          ' <button type="button" class="btn-close" style="font-size:10px" data-delete-tag="' + U.esc(t.id) + '" aria-label="Delete tag"></button></span>';
      }).join('') : '<span class="text-muted small">No tags yet.</span>') + '</div></section></div>' +

      '<section class="card-panel mb-16"><h2 class="section-title">Message providers</h2>' +
      '<p class="section-subtitle mb-3">Configured on the server. Each send requires review and channel consent.</p>' +
      '<dl class="summary-list">' + ['SMS', 'WhatsApp', 'Email'].map(function (channel) {
        var provider = (EQ.crm && EQ.crm.messaging || {})[channel];
        var label = { mock: 'Demo only', smtp: 'SMTP', twilio: 'Twilio' }[provider] || 'Unavailable';
        return '<div><dt>' + channel + '</dt><dd>' + label + '</dd></div>';
      }).join('') + '</dl></section>' +
      '<section id="rules" class="card-panel mb-16"><div class="section-heading"><div><h2 class="section-title">Automation rules</h2><p class="section-subtitle">Active timers check existing leads every minute. Preview before enabling. No messages are sent.</p></div>' +
      '<span class="pill pill-gray">' + (rules.some(r => r.engineEnabled) ? 'Internal actions on' : 'Engine off') + '</span></div>' +
      '<div class="d-flex flex-wrap gap-2 mb-2">' +
      (!rules.some(r => r.triggerType === 'sla_breach') ? '<button class="btn btn-light" id="addSlaRule">Add SLA escalation</button>' : '') +
      (!rules.some(r => r.triggerType === 'no_response') ? '<button class="btn btn-light" id="addWaitRule">Add no-response rule</button>' : '') +
      '<button class="btn btn-outline-primary" id="checkDueRules"' + (rules.some(r => r.engineEnabled) ? '' : ' disabled') + '>Run due checks</button></div>' +
      '<p id="timerResult" role="status" class="field-help"></p><p id="rulePreview" role="status" class="field-help"></p>' +
      '<div class="table-responsive"><table class="table data-table align-middle"><thead><tr><th>Rule</th><th>Trigger</th><th>Action</th><th>State</th><th>Last run</th><th class="text-right">Actions</th></tr></thead><tbody>' +
      (rules.length ? rules.map(function (r) {
        var action = r.action && (r.action.action || Object.keys(r.action).join(', ')) || '—';
        const timing = r.triggerType === 'no_response' ? 'Wait ' + (r.condition.hours ?? 48) + 'h' :
          r.triggerType === 'sla_breach' ? 'Uses active SLA policy' : '';
        const schedule = action === 'create_followup' ? (r.action.type || 'Call') + ' due in ' + (r.action.dueHours ?? 24) + 'h' : '';
        return '<tr><td><strong>' + U.esc(r.name) + '</strong><div class="field-help">' + U.esc([timing,schedule].filter(Boolean).join(' · ')) + '</div></td><td><span class="pill pill-gray">' + U.esc(r.triggerType) + '</span></td><td>' + U.esc(action) + '</td>' +
          '<td>' + (r.executionEnabled ? 'Running' : r.isActive ? 'Paused' : 'Inactive') +
          (r.blockedReason ? '<div class="field-help">' + U.esc(r.blockedReason) + '</div>' : '') + '</td>' +
          '<td>' + (r.lastRun ? U.esc(r.lastRun.status) + '<div class="field-help">' + U.esc(r.lastRun.detail) + ' · ' + U.esc(U.relativeTime(r.lastRun.createdAt)) + '</div>' : '—') + '</td>' +
          '<td class="text-right"><button class="btn btn-light btn-sm" type="button" data-preview-rule="' + U.esc(r.id) + '">Dry run</button> <button class="btn btn-light btn-sm" type="button" aria-label="Edit rule" data-edit-rule="' + U.esc(r.id) + '">' + EQ.icon('pencil-square') + '</button></td></tr>';
      }).join('') : '<tr><td colspan="6" class="text-muted">No rules stored yet.</td></tr>') +
      '</tbody></table></div></section>' +

      '<div class="modal fade" id="stageModal" tabindex="-1" aria-hidden="true"><div class="modal-dialog modal-dialog-centered"><div class="modal-content"><form id="stageForm"><div class="modal-header"><div><h5 class="modal-title" id="stageModalTitle">Add stage</h5><div class="field-help">Stage names become the pipeline statuses everywhere in EstateIQ.</div></div><button type="button" class="btn-close" data-bs-dismiss="modal" aria-label="Close"></button></div><div class="modal-body"><div class="row g-3">' +
      '<div class="col-sm-6"><label class="form-label" for="stageName">Name</label><input class="form-control" id="stageName" type="text" maxlength="60" required placeholder="e.g. Site Visit"></div>' +
      '<div class="col-sm-3"><label class="form-label" for="stagePosition">Position</label><input class="form-control" id="stagePosition" type="number" min="1" max="200" value="' + (stages.length + 1) + '"></div>' +
      '<div class="col-sm-3"><label class="form-label" for="stageColor">Color</label><input class="form-control" id="stageColor" type="color" value="#4d8de8"></div>' +
      '<div class="col-sm-6"><div class="form-check"><input class="form-check-input" type="checkbox" id="stageWon"><label class="form-check-label" for="stageWon">Won stage</label></div></div>' +
      '<div class="col-sm-6"><div class="form-check"><input class="form-check-input" type="checkbox" id="stageLost"><label class="form-check-label" for="stageLost">Lost stage</label></div></div>' +
      '<div class="col-12"><div class="form-check form-switch"><input class="form-check-input" type="checkbox" role="switch" id="stageActive" checked><label class="form-check-label" for="stageActive">Active</label></div></div>' +
      '</div></div><div class="modal-footer"><button type="button" class="btn btn-light" data-bs-dismiss="modal">Cancel</button><button class="btn btn-primary" type="submit" id="stageSave">Save stage</button></div></form></div></div></div>' +

      '<div class="modal fade" id="ruleModal" tabindex="-1" aria-hidden="true"><div class="modal-dialog modal-dialog-centered"><div class="modal-content"><form id="ruleForm"><div class="modal-header"><div><h5 class="modal-title" id="ruleModalTitle">Edit rule</h5><div class="field-help">Timers include eligible existing leads. The server switch controls execution.</div></div><button type="button" class="btn-close" data-bs-dismiss="modal" aria-label="Close"></button></div><div class="modal-body"><div class="row g-3">' +
      '<div class="col-12"><label class="form-label" for="ruleName">Name</label><input class="form-control" id="ruleName" type="text" maxlength="160" required></div>' +
      '<div class="col-sm-6"><label class="form-label" for="ruleTrigger">Trigger</label><input class="form-control" id="ruleTrigger" type="text" maxlength="60" placeholder="lead_created / no_response / opt_out" required></div>' +
      '<div class="col-sm-6"><label class="form-label" for="ruleAction">Action</label><input class="form-control" id="ruleAction" type="text" maxlength="120" placeholder="create_task / create_draft / set_dnc" required></div>' +
      '<label class="col-12" id="waitOptions" hidden>Hours after last unanswered contact<input class="form-control" id="waitHours" type="number" min="1" max="8760" required></label>' +
      '<div class="col-12" id="scheduleOptions" hidden><div class="row g-2"><label class="col-sm-6">Follow-up type<select id="scheduleType" class="form-select"><option>Call</option><option>WhatsApp</option><option>Email</option></select></label>' +
      '<label class="col-sm-6">Due in hours<input class="form-control" id="scheduleHours" type="number" min="1" max="8760" required></label></div></div>' +
      '<div class="col-12"><div class="form-check form-switch"><input class="form-check-input" type="checkbox" role="switch" id="ruleActive"><label class="form-check-label" for="ruleActive">Enable for future events</label></div></div>' +
      '</div></div><div class="modal-footer"><button type="button" class="btn btn-light" data-bs-dismiss="modal">Cancel</button><button class="btn btn-primary" type="submit" id="ruleSave">Save rule</button></div></form></div></div></div>';

    /* ---- stages ---- */
    var stageModal = bootstrap.Modal.getOrCreateInstance(document.getElementById('stageModal'));
    function openStageModal(s) {
      editingStageId = s ? s.id : null;
      document.getElementById('stageModalTitle').textContent = s ? 'Edit stage' : 'Add stage';
      document.getElementById('stageName').value = s ? s.name : '';
      document.getElementById('stagePosition').value = s ? s.position : stages.length + 1;
      document.getElementById('stageColor').value = s && s.color ? s.color : '#4d8de8';
      document.getElementById('stageWon').checked = !!(s && s.isWon);
      document.getElementById('stageLost').checked = !!(s && s.isLost);
      document.getElementById('stageActive').checked = s ? !!s.isActive : true;
      stageModal.show();
    }
    U.labelTableRows(host);
    document.getElementById('addStageButton').addEventListener('click', function () { openStageModal(null); });
    U.qsa('[data-edit-stage]', host).forEach(function (btn) { btn.addEventListener('click', function () { var s = stages.find(function (x) { return x.id === btn.dataset.editStage; }); if (s) openStageModal(s); }); });
    U.qsa('[data-delete-stage]', host).forEach(function (btn) { btn.addEventListener('click', function () {
      U.confirm({ title: 'Delete this stage?', message: 'Stages with leads in them cannot be deleted — deactivate them instead.', variant: 'danger', confirmText: 'Delete' }).then(function (ok) {
        if (!ok) return;
        EQ.api.deletePipelineStage(btn.dataset.deleteStage).then(function () { U.toast('Stage deleted.', 'success'); reload(); }).catch(function (err) { U.toast(err.message, 'danger'); });
      });
    }); });
    function moveStage(id, delta) {
      var order = stages.map(function (s) { return s.id; });
      var idx = order.indexOf(id), swap = idx + delta;
      if (idx < 0 || swap < 0 || swap >= order.length) return;
      var tmp = order[idx]; order[idx] = order[swap]; order[swap] = tmp;
      EQ.api.reorderPipelineStages(order).then(function () { reload(); }).catch(function (err) { U.toast(err.message, 'danger'); });
    }
    U.qsa('[data-move-up]', host).forEach(function (btn) { btn.addEventListener('click', function () { moveStage(btn.dataset.moveUp, -1); }); });
    U.qsa('[data-move-down]', host).forEach(function (btn) { btn.addEventListener('click', function () { moveStage(btn.dataset.moveDown, 1); }); });
    document.getElementById('stageForm').addEventListener('submit', function (event) {
      event.preventDefault();
      var payload = {
        name: document.getElementById('stageName').value.trim(),
        position: Number(document.getElementById('stagePosition').value) || stages.length + 1,
        color: document.getElementById('stageColor').value,
        isWon: document.getElementById('stageWon').checked,
        isLost: document.getElementById('stageLost').checked,
        isActive: document.getElementById('stageActive').checked
      };
      if (!payload.name) return U.toast('Stage name is required.', 'warning');
      var button = document.getElementById('stageSave');
      U.setLoading(button, true, 'Saving...');
      var op = editingStageId ? EQ.api.updatePipelineStage(editingStageId, payload) : EQ.api.createPipelineStage(payload);
      op.then(function () { stageModal.hide(); U.toast('Stage saved.', 'success'); reload(); })
        .catch(function (err) { U.setLoading(button, false); U.toast(err.message, 'danger'); });
    });

    /* ---- SLA ---- */
    var slaForm = document.getElementById('slaForm');
    if (slaForm) slaForm.addEventListener('submit', function (event) {
      event.preventDefault();
      var button = slaForm.querySelector('[type="submit"]');
      U.setLoading(button, true, 'Saving...');
      EQ.api.updateSLAPolicy(document.getElementById('slaId').value, {
        firstResponseHours: Number(document.getElementById('slaFirst').value),
        followupOverdueHours: Number(document.getElementById('slaOverdue').value),
        escalateToAdmin: document.getElementById('slaEscalate').checked,
        isActive: true
      }).then(function () { U.toast('SLA policy saved.', 'success'); reload(); })
        .catch(function (err) { U.setLoading(button, false); U.toast(err.message, 'danger'); });
    });

    /* ---- tags ---- */
    document.getElementById('addTagButton').addEventListener('click', function () {
      var name = window.prompt('Name the new tag:');
      if (!name || !name.trim()) return;
      EQ.api.createTag({ name: name.trim() }).then(function () { U.toast('Tag created.', 'success'); reload(); })
        .catch(function (err) { U.toast(err.message, 'danger'); });
    });
    U.qsa('[data-delete-tag]', host).forEach(function (btn) { btn.addEventListener('click', function () {
      U.confirm({ title: 'Delete this tag?', message: 'It will be removed from every lead it is attached to.', variant: 'danger', confirmText: 'Delete' }).then(function (ok) {
        if (!ok) return;
        EQ.api.deleteTag(btn.dataset.deleteTag).then(function () { U.toast('Tag deleted.', 'success'); reload(); }).catch(function (err) { U.toast(err.message, 'danger'); });
      });
    }); });

    /* ---- automation rules ---- */
    U.qsa('[data-preview-rule]', host).forEach(function (btn) {
      btn.onclick = async function () {
        const rule = rules.find(r => r.id === btn.dataset.previewRule);
        const output = document.getElementById('rulePreview');
        output.textContent = 'Checking ' + rule.name + '…';
        const buttons = host.querySelectorAll('[data-preview-rule]');
        buttons.forEach(b => b.disabled = true);
        try {
          const result = await EQ.api.previewAutomationRule(rule.id);
          const reasons = Object.entries(result.reasons).map(([reason, count]) => reason + ' (' + count + ')');
          output.textContent = [rule.name, result.matched + ' eligible', result.skipped + ' skipped',
            ...reasons, 'No records changed'].join(' · ');
        } catch (error) { output.textContent = error.message; }
        finally { buttons.forEach(b => b.disabled = false); }
      };
    });
    var ruleModal = bootstrap.Modal.getOrCreateInstance(document.getElementById('ruleModal'));
    const field = id => document.getElementById(id);
    field('checkDueRules').onclick = async function () {
      this.disabled = true;
      try {
        const result = await EQ.api.checkDueAutomation();
        timerMessage = result.executed + ' executed · ' + result.failed + ' failed';
        reload();
      } catch (err) { field('timerResult').textContent = err.message; this.disabled = false; }
    };
    field('timerResult').textContent = timerMessage;
    function showOptions() {
      field('waitOptions').hidden = field('ruleTrigger').value.trim() !== 'no_response';
      field('scheduleOptions').hidden = field('ruleAction').value.trim() !== 'create_followup';
      field('waitHours').disabled = field('waitOptions').hidden;
      field('scheduleHours').disabled = field('scheduleOptions').hidden;
    }
    field('ruleAction').oninput = field('ruleTrigger').oninput = showOptions;
    function openRule(r) {
      if (!r) return;
      editingRuleId = r.id;
      field('ruleModalTitle').textContent = r.id ? 'Edit rule' : 'Add rule';
      document.getElementById('ruleName').value = r.name;
      document.getElementById('ruleTrigger').value = r.triggerType;
      document.getElementById('ruleAction').value = (r.action && r.action.action) || '';
      document.getElementById('ruleActive').checked = !!r.isActive;
      field('waitHours').value = r.condition?.hours ?? 48;
      field('scheduleType').value = r.action.type || 'Call';
      field('scheduleHours').value = r.action.dueHours ?? 24;
      showOptions();
      ruleModal.show();
    }
    U.qsa('[data-edit-rule]', host).forEach(btn => {
      btn.onclick = () => openRule(rules.find(x => x.id === btn.dataset.editRule));
    });
    if (field('addSlaRule')) field('addSlaRule').onclick = () => openRule({
      name:'Escalate SLA breaches',triggerType:'sla_breach',action:{action:'notify'}
    });
    if (field('addWaitRule')) field('addWaitRule').onclick = () => openRule({
      name:'Schedule unanswered follow-up',triggerType:'no_response',action:{action:'create_followup'}
    });
    document.getElementById('ruleForm').addEventListener('submit', function (event) {
      event.preventDefault();
      const existing = rules.find(r => r.id === editingRuleId);
      var actionName = document.getElementById('ruleAction').value.trim();
      if (!actionName) return U.toast('An action is required.', 'warning');
      var payload = {
        name: document.getElementById('ruleName').value.trim(),
        triggerType: document.getElementById('ruleTrigger').value.trim(),
        condition: Object.assign({}, existing?.condition),
        action: Object.assign({}, existing?.action, { action: actionName }),
        isActive: document.getElementById('ruleActive').checked
      };
      if (payload.triggerType === 'no_response') payload.condition.hours = Number(field('waitHours').value);
      else delete payload.condition.hours;
      if (actionName === 'create_followup') {
        payload.action.type = field('scheduleType').value;
        payload.action.dueHours = Number(field('scheduleHours').value);
      }
      var button = document.getElementById('ruleSave');
      U.setLoading(button, true, 'Saving...');
      (existing ? EQ.api.updateAutomationRule(editingRuleId, payload) : EQ.api.createAutomationRule(payload)).then(function () { ruleModal.hide(); U.toast('Rule saved.', 'success'); reload(); })
        .catch(function (err) { U.setLoading(button, false); U.toast(err.message, 'danger'); });
    });
  }

  function reload() {
    Promise.all([
      EQ.api.getPipelineStages(true),
      EQ.api.getTags(),
      EQ.api.getSLAPolicies(),
      EQ.api.getAutomationRules()
    ]).then(function (r) {
      stages = r[0].slice().sort(function (a, b) { return a.position - b.position; });
      tags = r[1]; policies = r[2]; rules = r[3];
      render();
    }).catch(function (err) { host.innerHTML = '<div class="card-panel">' + U.emptyState({ title: 'Settings could not load', text: err.message }) + '</div>'; });
  }
  EQ.app.ready.then(reload);
})();
