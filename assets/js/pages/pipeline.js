/* EstateIQ pipeline settings (Phase 1 — admin: stages, SLA, tags, automation rules) */
(function () {
  'use strict';
  var EQ = window.EQ, U = EQ.utils, host = EQ.app.content(), user = EQ.app.user();
  var stages = [], tags = [], policies = [], rules = [], channelStatus = null;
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
      '<button class="btn btn-light btn-sm" type="button" data-edit-stage="' + U.esc(s.id) + '">' + EQ.icon('pencil-square') + '</button>' +
      '<button class="btn btn-light btn-sm text-danger" type="button" data-delete-stage="' + U.esc(s.id) + '">' + EQ.icon('trash3-fill') + '</button>' +
      '</div></td></tr>';
  }

  function render() {
    EQ.app.setHeading('Pipeline settings', 'Configure stages, SLA policy, tags and stored automation rules.', 'CRM');
    EQ.app.setActions('<a class="btn btn-light" href="leads.html">' + EQ.icon('arrow-left') + 'Back to leads</a>');
    var activePolicy = policies.find(function (p) { return p.isActive; }) || policies[0] || null;
    host.innerHTML =
      '<section class="card-panel mb-16"><div class="section-heading"><div><h2 class="section-title">Pipeline stages</h2><p class="section-subtitle">Stages are admin-configurable. Renaming a stage moves every lead in it; leads block deletion.</p></div>' +
      '<button class="btn btn-primary btn-sm" type="button" id="addStageButton">' + EQ.icon('plus-lg') + 'Add stage</button></div>' +
      '<div class="table-responsive"><table class="table data-table align-middle"><thead><tr><th>Order</th><th>Stage</th><th>Meaning</th><th>State</th><th class="text-right">Actions</th></tr></thead><tbody>' +
      stages.map(stageRow).join('') + '</tbody></table></div></section>' +

      '<div class="content-grid grid-2 mb-16">' +
      '<section class="card-panel"><div class="section-heading"><div><h2 class="section-title">SLA policy</h2><p class="section-subtitle">First-response timer and overdue-task escalation (notifications only).</p></div></div>' +
      (activePolicy ? '<form id="slaForm"><input type="hidden" id="slaId" value="' + U.esc(activePolicy.id) + '"><div class="row g-3">' +
        '<div class="col-sm-4"><label class="form-label" for="slaFirst">First response (hours)</label><input class="form-control" id="slaFirst" type="number" min="1" max="720" value="' + U.esc(activePolicy.firstResponseHours) + '"></div>' +
        '<div class="col-sm-4"><label class="form-label" for="slaOverdue">Task overdue (hours)</label><input class="form-control" id="slaOverdue" type="number" min="1" max="720" value="' + U.esc(activePolicy.followupOverdueHours) + '"></div>' +
        '<div class="col-sm-4 d-flex align-items-end"><div class="form-check form-switch mb-2"><input class="form-check-input" type="checkbox" role="switch" id="slaEscalate"' + (activePolicy.escalateToAdmin ? ' checked' : '') + '><label class="form-check-label" for="slaEscalate">Escalate to admin</label></div></div>' +
        '<div class="col-12"><button class="btn btn-primary btn-sm" type="submit">Save SLA policy</button></div></div></form>'
        : '<p class="text-muted">No SLA policy found.</p>') + '</section>' +

      '<section class="card-panel"><div class="section-heading"><div><h2 class="section-title">Tags</h2><p class="section-subtitle">Shared labels for segmenting leads.</p></div>' +
      '<button class="btn btn-primary btn-sm" type="button" id="addTagButton">' + EQ.icon('plus-lg') + 'New tag</button></div>' +
      '<div class="d-flex flex-wrap gap-2">' + (tags.length ? tags.map(function (t) {
        return '<span class="pill pill-blue" style="' + (t.color ? 'background:' + U.esc(t.color) + '22;color:' + U.esc(t.color) : '') + '">' + U.esc(t.name) +
          ' <button type="button" class="btn-close btn-close-white" style="font-size:10px" data-delete-tag="' + U.esc(t.id) + '" aria-label="Delete tag"></button></span>';
      }).join('') : '<span class="text-muted small">No tags yet.</span>') + '</div></section></div>' +

      '<section class="card-panel mb-16"><div class="section-heading"><div><h2 class="section-title">Automation rules</h2><p class="section-subtitle">Rules are stored for Phase 2 — nothing executes automatically yet.</p></div>' +
      '<span class="pill pill-orange">' + EQ.icon('robot') + 'Execution disabled in Phase 1</span></div>' +
      '<div class="table-responsive"><table class="table data-table align-middle"><thead><tr><th>Rule</th><th>Trigger</th><th>Action</th><th>State</th><th class="text-right">Actions</th></tr></thead><tbody>' +
      (rules.length ? rules.map(function (r) {
        var action = r.action && (r.action.action || Object.keys(r.action).join(', ')) || '—';
        return '<tr><td><strong>' + U.esc(r.name) + '</strong></td><td><span class="pill pill-gray">' + U.esc(r.triggerType) + '</span></td><td>' + U.esc(action) + '</td>' +
          '<td>' + (r.isActive ? '<span class="pill pill-orange">Stored · active flag</span>' : '<span class="pill pill-gray">Inactive</span>') + '</td>' +
          '<td class="text-right"><button class="btn btn-light btn-sm" type="button" data-edit-rule="' + U.esc(r.id) + '">' + EQ.icon('pencil-square') + '</button></td></tr>';
      }).join('') : '<tr><td colspan="5" class="text-muted">No rules stored yet.</td></tr>') +
      '</tbody></table></div></section>' +

      '<section class="card-panel mb-16"><div class="section-heading"><div><h2 class="section-title">Sending providers</h2><p class="section-subtitle">Read-only view of the provider credentials found in server environment variables — keys are never stored in the database.</p></div>' +
      ((channelStatus && channelStatus.webhook && channelStatus.webhook.configured)
        ? '<span class="pill pill-green">' + EQ.icon('shield-check') + 'Webhook signature verified</span>'
        : '<span class="pill pill-orange">' + EQ.icon('shield-fill-exclamation') + 'Webhook secret not set</span>') + '</div>' +
      '<div class="info-list">' + ['WhatsApp', 'SMS', 'Email'].map(function (ch) {
        var s = (channelStatus && channelStatus.channels && channelStatus.channels[ch]) || { provider: 'mock', live: false };
        return '<div class="info-row"><span>' + U.esc(ch) + '</span><strong><span class="pill ' + (s.live ? 'pill-green' : 'pill-gray') + '">' +
          (s.live ? 'Live · ' + U.esc(s.provider) : 'Mock fallback · ' + U.esc(s.provider)) + '</span></strong></div>';
      }).join('') + '</div>' +
      '<p class="field-help mt-2">' + EQ.icon('key-fill') + ' Live sending activates when <code>ESTATEIQ_TWILIO_*</code> / <code>ESTATEIQ_SMTP_*</code> credentials and <code>ESTATEIQ_WEBHOOK_SECRET</code> are present on the server. Without keys, sends use the deterministic mock adapter so tests and demos keep working.</p></section>' +

      '<div class="modal fade" id="stageModal" tabindex="-1" aria-hidden="true"><div class="modal-dialog modal-dialog-centered"><div class="modal-content"><form id="stageForm"><div class="modal-header"><div><h5 class="modal-title" id="stageModalTitle">Add stage</h5><div class="field-help">Stage names become the pipeline statuses everywhere in EstateIQ.</div></div><button type="button" class="btn-close" data-bs-dismiss="modal" aria-label="Close"></button></div><div class="modal-body"><div class="row g-3">' +
      '<div class="col-sm-6"><label class="form-label" for="stageName">Name</label><input class="form-control" id="stageName" type="text" maxlength="60" required placeholder="e.g. Site Visit"></div>' +
      '<div class="col-sm-3"><label class="form-label" for="stagePosition">Position</label><input class="form-control" id="stagePosition" type="number" min="1" max="200" value="' + (stages.length + 1) + '"></div>' +
      '<div class="col-sm-3"><label class="form-label" for="stageColor">Color</label><input class="form-control" id="stageColor" type="color" value="#4d8de8"></div>' +
      '<div class="col-sm-6"><div class="form-check"><input class="form-check-input" type="checkbox" id="stageWon"><label class="form-check-label" for="stageWon">Won stage</label></div></div>' +
      '<div class="col-sm-6"><div class="form-check"><input class="form-check-input" type="checkbox" id="stageLost"><label class="form-check-label" for="stageLost">Lost stage</label></div></div>' +
      '<div class="col-12"><div class="form-check form-switch"><input class="form-check-input" type="checkbox" role="switch" id="stageActive" checked><label class="form-check-label" for="stageActive">Active</label></div></div>' +
      '</div></div><div class="modal-footer"><button type="button" class="btn btn-light" data-bs-dismiss="modal">Cancel</button><button class="btn btn-primary" type="submit" id="stageSave">Save stage</button></div></form></div></div></div>' +

      '<div class="modal fade" id="ruleModal" tabindex="-1" aria-hidden="true"><div class="modal-dialog modal-dialog-centered"><div class="modal-content"><form id="ruleForm"><div class="modal-header"><div><h5 class="modal-title" id="ruleModalTitle">Edit rule</h5><div class="field-help">Stored for Phase 2 execution — activation is a flag only right now.</div></div><button type="button" class="btn-close" data-bs-dismiss="modal" aria-label="Close"></button></div><div class="modal-body"><div class="row g-3">' +
      '<div class="col-12"><label class="form-label" for="ruleName">Name</label><input class="form-control" id="ruleName" type="text" maxlength="160" required></div>' +
      '<div class="col-sm-6"><label class="form-label" for="ruleTrigger">Trigger</label><input class="form-control" id="ruleTrigger" type="text" maxlength="60" placeholder="lead_created / no_response / opt_out" required></div>' +
      '<div class="col-sm-6"><label class="form-label" for="ruleAction">Action</label><input class="form-control" id="ruleAction" type="text" maxlength="120" placeholder="create_task / create_draft / set_dnc" required></div>' +
      '<div class="col-12"><div class="form-check form-switch"><input class="form-check-input" type="checkbox" role="switch" id="ruleActive"><label class="form-check-label" for="ruleActive">Mark active (stored, not executed in Phase 1)</label></div></div>' +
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
    var ruleModal = bootstrap.Modal.getOrCreateInstance(document.getElementById('ruleModal'));
    U.qsa('[data-edit-rule]', host).forEach(function (btn) { btn.addEventListener('click', function () {
      var r = rules.find(function (x) { return x.id === btn.dataset.editRule; });
      if (!r) return;
      editingRuleId = r.id;
      document.getElementById('ruleModalTitle').textContent = 'Edit rule';
      document.getElementById('ruleName').value = r.name;
      document.getElementById('ruleTrigger').value = r.triggerType;
      document.getElementById('ruleAction').value = (r.action && r.action.action) || '';
      document.getElementById('ruleActive').checked = !!r.isActive;
      ruleModal.show();
    }); });
    document.getElementById('ruleForm').addEventListener('submit', function (event) {
      event.preventDefault();
      var actionName = document.getElementById('ruleAction').value.trim();
      if (!actionName) return U.toast('An action is required.', 'warning');
      var payload = {
        name: document.getElementById('ruleName').value.trim(),
        triggerType: document.getElementById('ruleTrigger').value.trim(),
        action: { action: actionName },
        isActive: document.getElementById('ruleActive').checked
      };
      var button = document.getElementById('ruleSave');
      U.setLoading(button, true, 'Saving...');
      EQ.api.updateAutomationRule(editingRuleId, payload).then(function () { ruleModal.hide(); U.toast('Rule stored — execution arrives in Phase 2.', 'success'); reload(); })
        .catch(function (err) { U.setLoading(button, false); U.toast(err.message, 'danger'); });
    });
  }

  function reload() {
    Promise.all([
      EQ.api.getPipelineStages(true),
      EQ.api.getTags(),
      EQ.api.getSLAPolicies(),
      EQ.api.getAutomationRules(),
      EQ.api.getChannelStatus().catch(function () { return null; })
    ]).then(function (r) {
      stages = r[0].slice().sort(function (a, b) { return a.position - b.position; });
      tags = r[1]; policies = r[2]; rules = r[3]; channelStatus = r[4];
      render();
    }).catch(function (err) { host.innerHTML = '<div class="card-panel">' + U.emptyState({ title: 'Settings could not load', text: err.message }) + '</div>'; });
  }
  EQ.app.ready.then(reload);
})();
