/* EstateIQ pipeline settings (Phase 1 — admin: stages, SLA, tags, automation rules) */
(function () {
  'use strict';
  var EQ = window.EQ, U = EQ.utils, host = EQ.app.content(), user = EQ.app.user();
  var stages = [], tags = [], policies = [], rules = [];
  var autoSettings = null, templates = [], queueItems = [], queueFilter = '';
  var workflows = [];
  var routingPolicy = null, routingProfiles = [], routingReview = [], routingDecisions = [];
  var monSummary = null, monAlerts = [], monRetries = [];
  let timerMessage = '', queueMessage = '', wfMessage = '';
  var editingStageId = null, editingRuleId = null, editingTemplateId = null, reconcilingId = null, editingWorkflowId = null;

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
      '<nav class="segmented-tabs mb-3" aria-label="Settings sections"><a class="seg-tab" href="#stages">Stages</a><a class="seg-tab" href="#sla">SLA policy</a><a class="seg-tab" href="#tags">Tags</a><a class="seg-tab" href="#rules">Automation rules</a><a class="seg-tab" href="#workflows">Workflows</a><a class="seg-tab" href="#routing">Routing</a><a class="seg-tab" href="#monitoring">Monitoring</a><a class="seg-tab" href="#automessaging">Auto messaging</a></nav>' +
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
      '<section id="rules" class="card-panel mb-16"><div class="section-heading"><div><h2 class="section-title">Automation rules</h2><p class="section-subtitle">Active timers check existing leads every minute. Preview before enabling. Outbound messages require approved templates, consent and guardrails.</p></div>' +
      '<span class="pill pill-gray">' + (rules.some(r => r.engineEnabled) ? 'Internal actions on' : 'Engine off') + '</span></div>' +
      '<div class="d-flex flex-wrap gap-2 mb-2">' +
      (!rules.some(r => r.triggerType === 'sla_breach') ? '<button class="btn btn-light" id="addSlaRule">Add SLA escalation</button>' : '') +
      (!rules.some(r => r.triggerType === 'no_response') ? '<button class="btn btn-light" id="addWaitRule">Add no-response rule</button>' : '') +
      '<button class="btn btn-light" id="addAutoMessageRule">Add auto-message rule</button>' +
      '<button class="btn btn-outline-primary" id="checkDueRules"' + (rules.some(r => r.engineEnabled) ? '' : ' disabled') + '>Run due checks</button></div>' +
      '<p id="timerResult" role="status" class="field-help"></p><p id="rulePreview" role="status" class="field-help"></p>' +
      '<div class="table-responsive"><table class="table data-table align-middle"><thead><tr><th>Rule</th><th>Trigger</th><th>Action</th><th>State</th><th>Last run</th><th class="text-right">Actions</th></tr></thead><tbody>' +
      (rules.length ? rules.map(function (r) {
        var action = r.action && (r.action.action || Object.keys(r.action).join(', ')) || '—';
        const timing = r.triggerType === 'no_response' ? 'Wait ' + (r.condition.hours ?? 48) + 'h' :
          r.triggerType === 'sla_breach' ? 'Uses active SLA policy' : '';
        const schedule = action === 'create_followup' ? (r.action.type || 'Call') + ' due in ' + (r.action.dueHours ?? 24) + 'h' :
          action === 'send_message' ? (r.action.channel || '') + ' · ' + (r.action.mode || 'approval') : '';
        return '<tr><td><strong>' + U.esc(r.name) + '</strong><div class="field-help">' + U.esc([timing,schedule].filter(Boolean).join(' · ')) + '</div></td><td><span class="pill pill-gray">' + U.esc(r.triggerType) + '</span></td><td>' + U.esc(action) + '</td>' +
          '<td>' + (r.executionEnabled ? 'Running' : r.isActive ? 'Paused' : 'Inactive') +
          (r.blockedReason ? '<div class="field-help">' + U.esc(r.blockedReason) + '</div>' : '') + '</td>' +
          '<td>' + (r.lastRun ? U.esc(r.lastRun.status) + '<div class="field-help">' + U.esc(r.lastRun.detail) + ' · ' + U.esc(U.relativeTime(r.lastRun.createdAt)) + '</div>' : '—') + '</td>' +
          '<td class="text-right"><button class="btn btn-light btn-sm" type="button" data-preview-rule="' + U.esc(r.id) + '">Dry run</button> <button class="btn btn-light btn-sm" type="button" aria-label="Edit rule" data-edit-rule="' + U.esc(r.id) + '">' + EQ.icon('pencil-square') + '</button></td></tr>';
      }).join('') : '<tr><td colspan="6" class="text-muted">No rules stored yet.</td></tr>') +
      '</tbody></table></div></section>' +

      '<section id="workflows" class="card-panel mb-16">' +
      '<div class="section-heading"><div><h2 class="section-title">Visual workflow builder</h2><p class="section-subtitle">WHEN trigger · IF AND/OR conditions · THEN multiple actions with delays, branching, version history, loop limits and AI-assisted drafting.</p></div>' +
      '<div class="d-flex gap-2"><button class="btn btn-light btn-sm" type="button" id="aiDraftWorkflowBtn">Draft from text</button><button class="btn btn-primary btn-sm" type="button" id="addWorkflowBtn">' + EQ.icon('plus-lg') + 'New workflow</button></div></div>' +
      '<div class="input-group mb-2"><input class="form-control" id="aiWorkflowPrompt" type="text" maxlength="500" placeholder="e.g. When lead score exceeds 80 and customer is interested and budget exceeds 20 million and WhatsApp consent is granted, create high-priority task, recommend matching properties, prepare WhatsApp message and notify agent">' +
      '<button class="btn btn-outline-primary" type="button" id="aiWorkflowGenerate">Generate draft</button></div>' +
      '<p id="wfResult" role="status" class="field-help">' + U.esc(wfMessage) + '</p>' +
      '<div class="table-responsive"><table class="table data-table align-middle"><thead><tr><th>Workflow</th><th>Trigger</th><th>Version</th><th>State</th><th>Runs</th><th class="text-right">Actions</th></tr></thead><tbody>' +
      (workflows.length ? workflows.map(function (w) {
        var issues = (w.errors || []).concat(w.contradictions || []);
        var pill = w.isActive ? '<span class="pill pill-green">Active</span>' : (issues.length ? '<span class="pill pill-red">Invalid</span>' : (w.aiGenerated && !w.aiConfirmed ? '<span class="pill pill-orange">Needs confirm</span>' : '<span class="pill pill-gray">Draft</span>'));
        return '<tr><td><strong>' + U.esc(w.name) + '</strong><div class="field-help">' +
          U.esc((w.actions || []).length + ' action(s)' + (w.branches && w.branches.length ? ' · ' + w.branches.length + ' branch(es)' : '') + (w.delayHours ? ' · Delay ' + w.delayHours + 'h' : '') + ' · Max ' + w.maxExecutions + 'x') +
          (issues.length ? ' · <span class="text-danger">' + U.esc(issues[0]) + '</span>' : '') + '</div></td>' +
          '<td><span class="pill pill-gray">' + U.esc(w.triggerType) + '</span></td>' +
          '<td><button class="btn btn-link btn-sm p-0" type="button" data-wf-versions="' + U.esc(w.id) + '">v' + Number(w.version || 1) + '</button></td>' +
          '<td>' + pill + '</td>' +
          '<td class="small"><button class="btn btn-link btn-sm p-0 text-decoration-none" type="button" data-wf-runs="' + U.esc(w.id) + '">' + Number((w.runCounts && w.runCounts.executed) || 0) + ' ok / ' + Number((w.runCounts && w.runCounts.blocked) || 0) + ' blocked</button></td>' +
          '<td class="text-right nowrap">' +
          '<button class="btn btn-light btn-sm" type="button" data-wf-edit="' + U.esc(w.id) + '">Edit</button> ' +
          '<button class="btn btn-light btn-sm" type="button" data-wf-preview="' + U.esc(w.id) + '">Preview</button> ' +
          (w.aiGenerated && !w.aiConfirmed ? '<button class="btn btn-warning btn-sm" type="button" data-wf-confirm="' + U.esc(w.id) + '">Confirm</button> ' : '') +
          '<button class="btn btn-light btn-sm" type="button" data-wf-toggle="' + U.esc(w.id) + '">' + (w.isActive ? 'Disable' : 'Activate') + '</button> ' +
          '<button class="btn btn-light btn-sm" type="button" data-wf-dup="' + U.esc(w.id) + '">Copy</button> ' +
          '<button class="btn btn-light btn-sm text-danger" type="button" aria-label="Delete workflow" data-wf-delete="' + U.esc(w.id) + '">' + EQ.icon('trash3-fill') + '</button></td></tr>';
      }).join('') : '<tr><td colspan="6" class="text-muted">No workflows yet. Click New workflow or draft one from natural language above.</td></tr>') +
      '</tbody></table></div></section>' +

      '<section id="routing" class="card-panel mb-16">' +
      '<div class="section-heading"><div><h2 class="section-title">Qualification &amp; routing</h2><p class="section-subtitle">Auto-qualify leads, balance workload, match language/location/budget, route high-value leads to senior agents, and escalate unassignable leads to review.</p></div>' +
      '<span class="pill ' + (routingReview.length ? 'pill-orange' : 'pill-green') + '">' + routingReview.length + ' in review queue</span></div>' +
      (routingPolicy ? '<form id="routingPolicyForm" class="row g-3 mb-4">' +
        '<div class="col-md-3"><div class="form-check form-switch mt-md-4"><input class="form-check-input" type="checkbox" role="switch" id="rtAutoAssign"' + (routingPolicy.autoAssignEnabled ? ' checked' : '') + '><label class="form-check-label" for="rtAutoAssign">Auto-assign enabled</label></div></div>' +
        '<div class="col-md-3"><label class="form-label" for="rtThreshold">High-value PKR</label><input class="form-control" id="rtThreshold" type="number" min="0" value="' + Number(routingPolicy.highValueThreshold || 0) + '"></div>' +
        '<div class="col-md-2"><label class="form-label" for="rtConvWindow">Conv. guard (h)</label><input class="form-control" id="rtConvWindow" type="number" min="1" max="720" value="' + Number(routingPolicy.activeConversationWindowHours || 24) + '"></div>' +
        '<div class="col-md-2"><div class="form-check mt-md-4"><input class="form-check-input" type="checkbox" id="rtReqLang"' + (routingPolicy.requireLanguageMatch ? ' checked' : '') + '><label class="form-check-label" for="rtReqLang">Strict language</label></div></div>' +
        '<div class="col-md-2 d-flex align-items-end"><button class="btn btn-primary btn-sm w-100" type="submit" id="rtSavePolicy">Save policy</button></div>' +
      '</form>' : '') +
      '<h3 class="h6">Agent routing profiles</h3>' +
      '<div class="table-responsive mb-3"><table class="table data-table align-middle"><thead><tr><th>Agent</th><th>Load</th><th>Senior</th><th>Languages</th><th>State</th><th class="text-right">Action</th></tr></thead><tbody>' +
      (routingProfiles.length ? routingProfiles.map(function (p) {
        return '<tr><td><strong>' + U.esc(p.name) + '</strong><div class="field-help">' + U.esc(p.email) + '</div></td>' +
          '<td>' + Number(p.activeLeads) + ' / ' + Number(p.maxActiveLeads) + '</td>' +
          '<td>' + (p.isSenior ? '<span class="pill pill-blue">Senior</span>' : '—') + '</td>' +
          '<td class="small">' + U.esc((p.languages || []).join(', ') || 'Any') + '</td>' +
          '<td>' + (!p.active ? '<span class="pill pill-red">Inactive</span>' : p.isAvailable ? '<span class="pill pill-green">Available</span>' : '<span class="pill pill-orange">Unavailable</span>') + '</td>' +
          '<td class="text-right nowrap">' + (p.active ? '<button class="btn btn-light btn-sm" type="button" data-rt-toggle="' + U.esc(p.agentId) + '">' + (p.isAvailable ? 'Mark unavailable' : 'Mark available') + '</button> ' +
          '<button class="btn btn-light btn-sm" type="button" data-rt-senior="' + U.esc(p.agentId) + '">' + (p.isSenior ? 'Remove senior' : 'Make senior') + '</button>' : '—') + '</td></tr>';
      }).join('') : '<tr><td colspan="6" class="text-muted">No agent profiles found.</td></tr>') + '</tbody></table></div>' +
      (routingReview.length ? '<h3 class="h6">Administrative review queue</h3><div class="table-responsive mb-3"><table class="table table-sm align-middle"><thead><tr><th>Lead</th><th>Tier</th><th>Reason</th><th class="text-right">Assign</th></tr></thead><tbody>' +
        routingReview.map(function (q) {
          var opts = routingProfiles.filter(p => p.active && p.isAvailable).map(p => '<option value="' + U.esc(p.agentId) + '">' + U.esc(p.name) + '</option>').join('');
          return '<tr><td><strong>' + U.esc(q.leadName) + '</strong></td><td><span class="pill pill-orange">' + U.esc(q.qualificationTier) + '</span></td><td class="small">' + U.esc(q.reason) + '</td>' +
            '<td class="text-right nowrap"><div class="d-inline-flex gap-1"><select class="form-select form-select-sm" data-rev-agent="' + U.esc(q.id) + '" style="width:auto">' + (opts || '<option value="">No available agent</option>') + '</select>' +
            '<button class="btn btn-primary btn-sm" type="button" data-rev-assign="' + U.esc(q.id) + '"' + (opts ? '' : ' disabled') + '>Assign</button></div></td></tr>';
        }).join('') + '</tbody></table></div>' : '') +
      '<h3 class="h6">Recent routing decisions</h3>' +
      '<div class="table-responsive"><table class="table table-sm align-middle"><thead><tr><th>Decision</th><th>Tier</th><th>Explanation</th><th>When</th></tr></thead><tbody>' +
      (routingDecisions.length ? routingDecisions.slice(0, 10).map(function (d) {
        var cls = { Assigned: 'pill-green', Reassigned: 'pill-blue', ReviewQueue: 'pill-orange', DuplicateBlocked: 'pill-gray', ConversationProtected: 'pill-gray' }[d.decision] || 'pill-gray';
        return '<tr><td><span class="pill ' + cls + '">' + U.esc(d.decision) + '</span></td><td class="small">' + U.esc(d.qualificationTier) + '</td><td class="small">' + U.esc(d.explanation) + '</td><td class="small nowrap">' + U.esc(U.relativeTime(d.createdAt)) + '</td></tr>';
      }).join('') : '<tr><td colspan="4" class="text-muted">No routing decisions logged yet.</td></tr>') + '</tbody></table></div></section>' +

      '<section id="monitoring" class="card-panel mb-16">' +
      '<div class="section-heading"><div><h2 class="section-title">Automation monitoring &amp; recovery</h2><p class="section-subtitle">Central status, provider health, daily AI spend, stuck-job recovery, retry queue, alerts and emergency pause controls.</p></div>' +
      '<div class="d-flex gap-2 align-items-center">' +
      '<button class="btn btn-light btn-sm" type="button" id="monDetectStuck">Detect stuck jobs</button>' +
      (monSummary ? '<button class="btn ' + (monSummary.controls.globalPause ? 'btn-success' : 'btn-danger') + ' btn-sm" type="button" id="monTogglePause">' + (monSummary.controls.globalPause ? 'Resume all' : 'Emergency pause') + '</button>' : '') +
      '</div></div>' +
      (monSummary ? '<div class="row g-2 mb-3 text-center">' +
        '<div class="col-6 col-md-2"><div class="border rounded p-2"><div class="field-help">Pending</div><strong>' + Number(monSummary.counts.pending || 0) + '</strong></div></div>' +
        '<div class="col-6 col-md-2"><div class="border rounded p-2"><div class="field-help">Running</div><strong>' + Number(monSummary.counts.running || 0) + '</strong></div></div>' +
        '<div class="col-6 col-md-2"><div class="border rounded p-2"><div class="field-help">Completed</div><strong class="text-success">' + Number(monSummary.counts.completed || 0) + '</strong></div></div>' +
        '<div class="col-6 col-md-2"><div class="border rounded p-2"><div class="field-help">Failed</div><strong class="text-danger">' + Number(monSummary.counts.failed || 0) + '</strong></div></div>' +
        '<div class="col-6 col-md-2"><div class="border rounded p-2"><div class="field-help">Needs review</div><strong class="text-warning">' + Number(monSummary.counts.needsReconciliation || 0) + '</strong></div></div>' +
        '<div class="col-6 col-md-2"><div class="border rounded p-2"><div class="field-help">AI spend today</div><strong>$' + Number((monSummary.aiSpendToday && monSummary.aiSpendToday.spendUsd) || 0).toFixed(4) + '</strong></div></div>' +
      '</div>' : '') +
      (monAlerts.length ? '<h3 class="h6">Open alerts</h3><div class="table-responsive mb-3"><table class="table table-sm align-middle"><thead><tr><th>Severity</th><th>Kind</th><th>Message</th><th class="text-right">Action</th></tr></thead><tbody>' +
        monAlerts.slice(0, 10).map(function (a) {
          var cls = { Critical: 'pill-red', Warning: 'pill-orange', Info: 'pill-blue' }[a.severity] || 'pill-gray';
          return '<tr><td><span class="pill ' + cls + '">' + U.esc(a.severity) + '</span></td><td class="small">' + U.esc(a.kind) + '</td><td class="small">' + U.esc(a.message) + '</td>' +
            '<td class="text-right"><button class="btn btn-light btn-sm" type="button" data-mon-ack="' + U.esc(a.id) + '">Ack</button></td></tr>';
        }).join('') + '</tbody></table></div>' : '') +
      '<h3 class="h6">Retry &amp; recovery queue</h3>' +
      '<div class="table-responsive"><table class="table table-sm align-middle"><thead><tr><th>Subsystem</th><th>Status</th><th>Error</th><th>Ambiguous</th><th class="text-right">Actions</th></tr></thead><tbody>' +
      (monRetries.length ? monRetries.slice(0, 15).map(function (r) {
        var cls = { Completed: 'pill-green', Pending: 'pill-blue', NeedsReview: 'pill-orange', Halted: 'pill-red', Cancelled: 'pill-gray' }[r.status] || 'pill-gray';
        return '<tr><td class="small"><strong>' + U.esc(r.subsystem) + '</strong> / ' + U.esc(r.entityId) + '</td>' +
          '<td><span class="pill ' + cls + '">' + U.esc(r.status) + '</span></td>' +
          '<td class="small">' + U.esc((r.errorCode ? r.errorCode + ': ' : '') + (r.lastError || '')) + '</td>' +
          '<td class="small">' + (r.ambiguous ? 'Yes — verify first' : 'No') + '</td>' +
          '<td class="text-right nowrap">' +
          (['Pending', 'NeedsReview', 'Halted'].indexOf(r.status) >= 0 ? '<button class="btn btn-light btn-sm" type="button" data-mon-retry="' + U.esc(r.id) + '" data-mon-ambig="' + (r.ambiguous ? '1' : '0') + '">Retry</button> ' +
          '<button class="btn btn-light btn-sm" type="button" data-mon-resolve="' + U.esc(r.id) + '">Cancel</button>' : '—') + '</td></tr>';
      }).join('') : '<tr><td colspan="5" class="text-muted">No items in the retry queue.</td></tr>') + '</tbody></table></div></section>' +

      '<section id="automessaging" class="card-panel mb-16">' +
      '<div class="section-heading"><div><h2 class="section-title">Controlled automatic messaging</h2><p class="section-subtitle">Global guardrails, approved templates and outbound queue. Kill switch stops all automated submissions immediately.</p></div>' +
      (autoSettings ? '<span class="pill ' + (autoSettings.killSwitch ? 'pill-red' : autoSettings.effectiveAutomaticEnabled ? 'pill-green' : 'pill-gray') + '">' +
        (autoSettings.killSwitch ? 'Kill switch ON' : autoSettings.effectiveAutomaticEnabled ? 'Automatic ON' : autoSettings.mode === 'approval' ? 'Approval mode' : 'Server disabled') + '</span>' : '') + '</div>' +
      (autoSettings ? '<form id="autoSettingsForm" class="mb-4"><div class="row g-3">' +
        '<div class="col-md-3"><div class="form-check form-switch mt-md-4"><input class="form-check-input" type="checkbox" role="switch" id="amKillSwitch"' + (autoSettings.killSwitch ? ' checked' : '') + '><label class="form-check-label" for="amKillSwitch"><strong>Emergency kill switch</strong></label></div></div>' +
        '<div class="col-md-3"><label class="form-label" for="amMode">Default mode</label><select class="form-select" id="amMode"><option value="approval"' + (autoSettings.mode === 'approval' ? ' selected' : '') + '>Human approval</option><option value="automatic"' + (autoSettings.mode === 'automatic' ? ' selected' : '') + '>Automatic</option></select></div>' +
        '<div class="col-md-2"><label class="form-label" for="amQuietStart">Quiet start (h)</label><input class="form-control" id="amQuietStart" type="number" min="0" max="23" value="' + U.esc(autoSettings.quietStartHour) + '"></div>' +
        '<div class="col-md-2"><label class="form-label" for="amQuietEnd">Quiet end (h)</label><input class="form-control" id="amQuietEnd" type="number" min="0" max="23" value="' + U.esc(autoSettings.quietEndHour) + '"></div>' +
        '<div class="col-md-2"><label class="form-label" for="amTimezone">Timezone</label><input class="form-control" id="amTimezone" type="text" maxlength="64" value="' + U.esc(autoSettings.timezone) + '"></div>' +
        '<div class="col-md-3"><label class="form-label" for="amDailyLimit">Daily limit</label><input class="form-control" id="amDailyLimit" type="number" min="0" max="10000" value="' + U.esc(autoSettings.dailyLimit) + '"></div>' +
        '<div class="col-md-3"><label class="form-label" for="amPerLeadLimit">Per-lead daily limit</label><input class="form-control" id="amPerLeadLimit" type="number" min="0" max="100" value="' + U.esc(autoSettings.perLeadDailyLimit) + '"></div>' +
        '<div class="col-md-6 d-flex align-items-end justify-content-between gap-2 flex-wrap"><span class="field-help">Today: ' + U.esc(autoSettings.usage.todayGlobal) + ' / ' + U.esc(autoSettings.usage.dailyLimit) + ' sent · Env flag: ' + (autoSettings.autoMessagingEnabled ? 'ON' : 'OFF') + (autoSettings.quietHoursActive ? ' · Quiet hours active' : '') + '</span><button class="btn btn-primary btn-sm" type="submit" id="amSaveSettings">Save guardrails</button></div>' +
      '</div></form>' : '') +

      '<div class="section-heading"><div><h3 class="h6 mb-0">Message templates</h3><p class="field-help mb-0">Allowed variables: ' + U.esc(((autoSettings && autoSettings.allowedVariables) || ['name','location','property_type','property_title','budget','agent_name','agent_phone','status']).map(v => '{{' + v + '}}').join(', ')) + '</p></div>' +
      '<button class="btn btn-light btn-sm" type="button" id="addTemplateButton">' + EQ.icon('plus-lg') + 'New template</button></div>' +
      '<div class="table-responsive mb-4"><table class="table data-table align-middle"><thead><tr><th>Name</th><th>Channel</th><th>Variables</th><th>Status</th><th class="text-right">Actions</th></tr></thead><tbody>' +
      (templates.length ? templates.map(function (t) {
        return '<tr><td><strong>' + U.esc(t.name) + '</strong><div class="field-help">' + U.esc((t.body || '').slice(0, 90)) + '</div></td>' +
          '<td><span class="pill pill-gray">' + U.esc(t.channel) + '</span></td>' +
          '<td class="small">' + U.esc((t.variables || []).map(v => '{{' + v + '}}').join(', ') || 'None') + (t.validationError ? '<div class="text-danger">' + U.esc(t.validationError) + '</div>' : '') + '</td>' +
          '<td>' + (t.isApproved ? '<span class="pill pill-green">Approved</span>' : '<span class="pill pill-gray">Draft</span>') + '</td>' +
          '<td class="text-right nowrap"><button class="btn btn-light btn-sm" type="button" data-toggle-template="' + U.esc(t.id) + '">' + (t.isApproved ? 'Unapprove' : 'Approve') + '</button> ' +
          '<button class="btn btn-light btn-sm" type="button" aria-label="Edit template" data-edit-template="' + U.esc(t.id) + '">' + EQ.icon('pencil-square') + '</button> ' +
          '<button class="btn btn-light btn-sm text-danger" type="button" aria-label="Delete template" data-delete-template="' + U.esc(t.id) + '">' + EQ.icon('trash3-fill') + '</button></td></tr>';
      }).join('') : '<tr><td colspan="5" class="text-muted">No templates yet.</td></tr>') +
      '</tbody></table></div>' +

      '<div class="section-heading"><div><h3 class="h6 mb-0">Outbound automation queue</h3><p id="queueResult" role="status" class="field-help mb-0">' + U.esc(queueMessage) + '</p></div>' +
      '<div class="d-flex gap-2 align-items-center"><select class="form-select form-select-sm" id="queueStatusFilter" style="width:auto">' +
      ['', 'PendingApproval', 'Queued', 'Deferred', 'Sent', 'NeedsReconciliation', 'Failed', 'Cancelled'].map(function (st) {
        return '<option value="' + st + '"' + (queueFilter === st ? ' selected' : '') + '>' + (st || 'All statuses') + '</option>';
      }).join('') + '</select>' +
      '<button class="btn btn-outline-primary btn-sm" type="button" id="processQueueButton"' + (autoSettings && !autoSettings.killSwitch && autoSettings.autoMessagingEnabled && autoSettings.automationEnabled ? '' : ' disabled') + '>Process due</button></div></div>' +
      '<div class="table-responsive"><table class="table data-table align-middle"><thead><tr><th>Lead</th><th>Channel</th><th>Message</th><th>Status</th><th>Scheduled</th><th class="text-right">Actions</th></tr></thead><tbody>' +
      (queueItems.length ? queueItems.map(function (item) {
        var pillClass = { Sent: 'pill-green', PendingApproval: 'pill-blue', NeedsReconciliation: 'pill-red', Failed: 'pill-red', Deferred: 'pill-gray', Queued: 'pill-blue', Cancelled: 'pill-gray', Processing: 'pill-blue' }[item.status] || 'pill-gray';
        var acts = [];
        if (item.status === 'PendingApproval') acts.push('<button class="btn btn-primary btn-sm" type="button" data-approve-queue="' + U.esc(item.id) + '">Approve &amp; send</button>');
        if (['PendingApproval', 'Queued', 'Deferred'].indexOf(item.status) >= 0) acts.push('<button class="btn btn-light btn-sm" type="button" data-cancel-queue="' + U.esc(item.id) + '">Cancel</button>');
        if (item.status === 'NeedsReconciliation') acts.push('<button class="btn btn-warning btn-sm" type="button" data-reconcile-queue="' + U.esc(item.id) + '">Reconcile</button>');
        return '<tr><td><strong>' + U.esc(item.leadName || item.leadId) + '</strong><div class="field-help">' + U.esc(item.templateName || item.mode) + '</div></td>' +
          '<td>' + U.esc(item.channel) + '</td>' +
          '<td class="small">' + U.esc((item.body || '').slice(0, 80)) + (item.reason ? '<div class="field-help">' + U.esc(item.reason) + '</div>' : '') + '</td>' +
          '<td><span class="pill ' + pillClass + '">' + U.esc(item.status) + '</span>' + (item.communicationStatus ? '<div class="field-help">Comm: ' + U.esc(item.communicationStatus) + '</div>' : '') + '</td>' +
          '<td class="small nowrap">' + U.esc(U.relativeTime(item.scheduledAt)) + '</td>' +
          '<td class="text-right nowrap">' + (acts.join(' ') || '—') + '</td></tr>';
      }).join('') : '<tr><td colspan="6" class="text-muted">No queued messages.</td></tr>') +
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
      '<div class="col-12" id="sendMessageOptions" hidden><div class="row g-2">' +
      '<label class="col-sm-4">Channel<select id="sendChannel" class="form-select"><option>WhatsApp</option><option>SMS</option><option>Email</option></select></label>' +
      '<label class="col-sm-4">Mode<select id="sendMode" class="form-select"><option value="approval">Human approval</option><option value="automatic">Automatic</option></select></label>' +
      '<label class="col-sm-4">Template<select id="sendTemplateId" class="form-select">' + templates.map(t => '<option value="' + U.esc(t.id) + '">' + U.esc(t.name) + (t.isApproved ? '' : ' (draft)') + '</option>').join('') + '</select></label>' +
      '</div></div>' +
      '<div class="col-12"><div class="form-check form-switch"><input class="form-check-input" type="checkbox" role="switch" id="ruleActive"><label class="form-check-label" for="ruleActive">Enable for future events</label></div></div>' +
      '</div></div><div class="modal-footer"><button type="button" class="btn btn-light" data-bs-dismiss="modal">Cancel</button><button class="btn btn-primary" type="submit" id="ruleSave">Save rule</button></div></form></div></div></div>' +

      '<div class="modal fade" id="templateModal" tabindex="-1" aria-hidden="true"><div class="modal-dialog modal-dialog-centered"><div class="modal-content"><form id="templateForm"><div class="modal-header"><div><h5 class="modal-title" id="templateModalTitle">New template</h5><div class="field-help">Only approved templates with valid variables can be used by automated rules.</div></div><button type="button" class="btn-close" data-bs-dismiss="modal" aria-label="Close"></button></div><div class="modal-body"><div class="row g-3">' +
      '<div class="col-sm-8"><label class="form-label" for="tplName">Name</label><input class="form-control" id="tplName" type="text" maxlength="120" required></div>' +
      '<div class="col-sm-4"><label class="form-label" for="tplChannel">Channel</label><select class="form-select" id="tplChannel"><option>WhatsApp</option><option>SMS</option><option>Email</option></select></div>' +
      '<div class="col-12"><label class="form-label" for="tplSubject">Subject (Email)</label><input class="form-control" id="tplSubject" type="text" maxlength="200"></div>' +
      '<div class="col-12"><label class="form-label" for="tplBody">Body</label><textarea class="form-control" id="tplBody" rows="4" maxlength="4000" required placeholder="Assalam-o-Alaikum {{name}}, ..."></textarea></div>' +
      '<div class="col-12"><div class="form-check form-switch"><input class="form-check-input" type="checkbox" role="switch" id="tplApproved"><label class="form-check-label" for="tplApproved">Approved for automated sending</label></div></div>' +
      '</div></div><div class="modal-footer"><button type="button" class="btn btn-light" data-bs-dismiss="modal">Cancel</button><button class="btn btn-primary" type="submit" id="tplSave">Save template</button></div></form></div></div></div>' +

      '<div class="modal fade" id="reconcileModal" tabindex="-1" aria-hidden="true"><div class="modal-dialog modal-dialog-centered"><div class="modal-content"><form id="reconcileForm"><div class="modal-header"><div><h5 class="modal-title">Reconcile delivery</h5><div class="field-help">Check provider logs before retrying an ambiguous timeout.</div></div><button type="button" class="btn-close" data-bs-dismiss="modal" aria-label="Close"></button></div><div class="modal-body"><div class="row g-3">' +
      '<div class="col-12"><label class="form-label" for="recResolution">Resolution</label><select class="form-select" id="recResolution"><option value="auto">Auto (from webhook status)</option><option value="sent">Confirm sent</option><option value="failed">Mark failed (no retry)</option><option value="requeue">Requeue for retry</option></select></div>' +
      '<div class="col-12"><label class="form-label" for="recProviderId">Provider message ID (optional)</label><input class="form-control" id="recProviderId" type="text" maxlength="200"></div>' +
      '<div class="col-12"><div class="form-check"><input class="form-check-input" type="checkbox" id="recConfirmed"><label class="form-check-label" for="recConfirmed">I confirmed in provider logs that this message was NOT delivered</label></div></div>' +
      '</div></div><div class="modal-footer"><button type="button" class="btn btn-light" data-bs-dismiss="modal">Cancel</button><button class="btn btn-primary" type="submit" id="recSave">Apply resolution</button></div></form></div></div></div>' +

      '<div class="modal fade" id="workflowModal" tabindex="-1" aria-hidden="true"><div class="modal-dialog modal-lg modal-dialog-centered modal-dialog-scrollable"><div class="modal-content"><form id="workflowForm"><div class="modal-header"><div><h5 class="modal-title" id="wfModalTitle">New workflow</h5><div class="field-help">WHEN trigger · IF AND/OR conditions · THEN multiple actions &amp; branches.</div></div><button type="button" class="btn-close" data-bs-dismiss="modal" aria-label="Close"></button></div><div class="modal-body"><div class="row g-3">' +
      '<div class="col-sm-6"><label class="form-label" for="wfName">Name</label><input class="form-control" id="wfName" type="text" maxlength="160" required></div>' +
      '<div class="col-sm-6"><label class="form-label" for="wfTrigger">Trigger (WHEN)</label><select class="form-select" id="wfTrigger">' +
      ['manual', 'lead_created', 'stage_changed', 'opt_out', 'no_response', 'sla_breach'].map(t => '<option value="' + t + '">' + t + '</option>').join('') + '</select></div>' +
      '<div class="col-sm-6"><label class="form-label" for="wfDesc">Description</label><input class="form-control" id="wfDesc" type="text" maxlength="300"></div>' +
      '<div class="col-sm-3"><label class="form-label" for="wfDelay">Delay (hours)</label><input class="form-control" id="wfDelay" type="number" min="0" max="8760" value="0"></div>' +
      '<div class="col-sm-3"><label class="form-label" for="wfMaxExec">Max runs / lead</label><input class="form-control" id="wfMaxExec" type="number" min="1" max="100" value="5"></div>' +
      '<div class="col-12"><div class="d-flex justify-content-between align-items-center mb-2"><label class="form-label mb-0"><strong>IF conditions</strong></label>' +
      '<div class="d-flex gap-2 align-items-center"><select class="form-select form-select-sm" id="wfLogic" style="width:auto"><option value="AND">ALL match (AND)</option><option value="OR">ANY match (OR)</option></select>' +
      '<button class="btn btn-light btn-sm" type="button" id="wfAddCond">+ Condition</button></div></div><div id="wfCondRows" class="d-flex flex-column gap-2"></div></div>' +
      '<div class="col-12"><div class="d-flex justify-content-between align-items-center mb-2"><label class="form-label mb-0"><strong>THEN actions</strong></label>' +
      '<button class="btn btn-light btn-sm" type="button" id="wfAddAction">+ Action</button></div><div id="wfActionRows" class="d-flex flex-column gap-2"></div></div>' +
      '<div class="col-12"><div class="d-flex justify-content-between align-items-center mb-2"><label class="form-label mb-0"><strong>Branches (optional)</strong></label>' +
      '<button class="btn btn-light btn-sm" type="button" id="wfAddBranch">+ Branch</button></div><div id="wfBranchRows" class="d-flex flex-column gap-2"></div></div>' +
      '<div class="col-12"><div class="form-check form-switch"><input class="form-check-input" type="checkbox" role="switch" id="wfActive"><label class="form-check-label" for="wfActive">Activate workflow (blocked if invalid, contradictory, cyclic, or unconfirmed AI draft)</label></div></div>' +
      '<div class="col-12"><div id="wfFormError" class="text-danger small" role="alert"></div></div>' +
      '</div></div><div class="modal-footer"><button type="button" class="btn btn-light" data-bs-dismiss="modal">Cancel</button><button class="btn btn-primary" type="submit" id="wfSave">Save workflow</button></div></form></div></div></div>' +

      '<div class="modal fade" id="wfVersionsModal" tabindex="-1" aria-hidden="true"><div class="modal-dialog modal-lg modal-dialog-centered modal-dialog-scrollable"><div class="modal-content"><div class="modal-header"><h5 class="modal-title" id="wfVersionsTitle">Version history</h5><button type="button" class="btn-close" data-bs-dismiss="modal" aria-label="Close"></button></div><div class="modal-body" id="wfVersionsBody"></div></div></div></div>' +

      '<div class="modal fade" id="wfRunsModal" tabindex="-1" aria-hidden="true"><div class="modal-dialog modal-lg modal-dialog-centered modal-dialog-scrollable"><div class="modal-content"><div class="modal-header"><h5 class="modal-title" id="wfRunsTitle">Execution history</h5><button type="button" class="btn-close" data-bs-dismiss="modal" aria-label="Close"></button></div><div class="modal-body" id="wfRunsBody"></div></div></div></div>';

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
      const triggerVal = field('ruleTrigger').value.trim();
      const actionVal = field('ruleAction').value.trim();
      field('waitOptions').hidden = triggerVal !== 'no_response';
      field('scheduleOptions').hidden = actionVal !== 'create_followup';
      field('sendMessageOptions').hidden = actionVal !== 'send_message';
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
      field('sendChannel').value = r.action.channel || 'WhatsApp';
      field('sendMode').value = r.action.mode || 'approval';
      if (r.action.templateId) field('sendTemplateId').value = r.action.templateId;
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
    if (field('addAutoMessageRule')) field('addAutoMessageRule').onclick = () => openRule({
      name:'Send welcome message',triggerType:'lead_created',action:{action:'send_message',channel:'WhatsApp',mode:'approval',templateId:(templates.find(t=>t.isApproved)||templates[0]||{}).id||''}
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
      } else if (actionName === 'send_message') {
        payload.action.channel = field('sendChannel').value;
        payload.action.mode = field('sendMode').value;
        payload.action.templateId = field('sendTemplateId').value;
      }
      var button = document.getElementById('ruleSave');
      U.setLoading(button, true, 'Saving...');
      (existing ? EQ.api.updateAutomationRule(editingRuleId, payload) : EQ.api.createAutomationRule(payload)).then(function () { ruleModal.hide(); U.toast('Rule saved.', 'success'); reload(); })
        .catch(function (err) { U.setLoading(button, false); U.toast(err.message, 'danger'); });
    });

    /* ---- Phase 5.5: visual workflow builder ---- */
    var wfModal = bootstrap.Modal.getOrCreateInstance(field('workflowModal'));
    var wfVersionsModal = bootstrap.Modal.getOrCreateInstance(field('wfVersionsModal'));
    var wfRunsModal = bootstrap.Modal.getOrCreateInstance(field('wfRunsModal'));
    var WF_FIELDS = ['score', 'budgetMin', 'budgetMax', 'status', 'outcome', 'location', 'propertyType', 'purpose', 'priority', 'preferredChannel', 'preferredLanguage', 'doNotContact', 'consent.WhatsApp', 'consent.SMS', 'consent.Email', 'consent.Call'];
    var WF_OPS = ['==', '!=', '>', '>=', '<', '<=', 'contains', 'in'];
    var WF_ACTIONS = ['create_task', 'recommend_properties', 'create_draft', 'create_followup', 'notify', 'send_message', 'trigger_workflow'];

    function addCondRow(c) {
      c = c || { field: 'score', op: '>', value: 80 };
      var row = document.createElement('div');
      row.className = 'row g-2 align-items-center wf-cond-row';
      row.innerHTML =
        '<div class="col-4"><select class="form-select form-select-sm wf-c-field">' + WF_FIELDS.map(f => '<option value="' + f + '"' + (c.field === f ? ' selected' : '') + '>' + f + '</option>').join('') + '</select></div>' +
        '<div class="col-3"><select class="form-select form-select-sm wf-c-op">' + WF_OPS.map(o => '<option value="' + o + '"' + (c.op === o ? ' selected' : '') + '>' + U.esc(o) + '</option>').join('') + '</select></div>' +
        '<div class="col-4"><input class="form-control form-control-sm wf-c-val" type="text" value="' + U.esc(Array.isArray(c.value) ? c.value.join(',') : (c.value === undefined || c.value === null ? '' : String(c.value))) + '" placeholder="Value"></div>' +
        '<div class="col-1 text-right"><button class="btn btn-light btn-sm text-danger" type="button" aria-label="Remove condition">×</button></div>';
      row.querySelector('button').onclick = () => row.remove();
      field('wfCondRows').appendChild(row);
    }

    function addActionRow(a) {
      a = a || { action: 'notify', title: '', body: '' };
      var row = document.createElement('div');
      row.className = 'row g-2 align-items-center wf-action-row';
      var wfOpts = workflows.filter(w => w.id !== editingWorkflowId).map(w => '<option value="' + U.esc(w.id) + '"' + (a.workflowId === w.id ? ' selected' : '') + '>' + U.esc(w.name) + '</option>').join('');
      var tplOpts = templates.map(t => '<option value="' + U.esc(t.id) + '"' + (a.templateId === t.id ? ' selected' : '') + '>' + U.esc(t.name) + '</option>').join('');
      row.innerHTML =
        '<div class="col-4"><select class="form-select form-select-sm wf-a-kind">' + WF_ACTIONS.map(k => '<option value="' + k + '"' + (a.action === k ? ' selected' : '') + '>' + k + '</option>').join('') + '</select></div>' +
        '<div class="col-7 wf-a-extra"></div>' +
        '<div class="col-1 text-right"><button class="btn btn-light btn-sm text-danger" type="button" aria-label="Remove action">×</button></div>';
      var extra = row.querySelector('.wf-a-extra');
      function renderExtra(kind) {
        if (kind === 'trigger_workflow') {
          extra.innerHTML = '<select class="form-select form-select-sm wf-a-wf">' + (wfOpts || '<option value="">No other workflows</option>') + '</select>';
        } else if (kind === 'send_message') {
          extra.innerHTML = '<div class="row g-1"><div class="col-4"><select class="form-select form-select-sm wf-a-ch"><option>WhatsApp</option><option>SMS</option><option>Email</option></select></div><div class="col-8"><select class="form-select form-select-sm wf-a-tpl">' + (tplOpts || '<option value="">No templates</option>') + '</select></div></div>';
          if (a.channel) extra.querySelector('.wf-a-ch').value = a.channel;
        } else if (kind === 'create_task') {
          extra.innerHTML = '<div class="row g-1"><div class="col-6"><input class="form-control form-control-sm wf-a-title" placeholder="Task title" value="' + U.esc(a.title || '') + '"></div><div class="col-3"><select class="form-select form-select-sm wf-a-prio"><option>High</option><option>Normal</option><option>Low</option></select></div><div class="col-3"><input class="form-control form-control-sm wf-a-due" type="number" min="1" max="8760" value="' + Number(a.dueHours || 24) + '" title="Due hours"></div></div>';
          if (a.priority) extra.querySelector('.wf-a-prio').value = a.priority;
        } else if (kind === 'create_followup') {
          extra.innerHTML = '<div class="row g-1"><div class="col-6"><select class="form-select form-select-sm wf-a-ft"><option>Call</option><option>WhatsApp</option><option>Email</option></select></div><div class="col-6"><input class="form-control form-control-sm wf-a-due" type="number" min="1" max="8760" value="' + Number(a.dueHours || 24) + '" placeholder="Due hours"></div></div>';
          if (a.type) extra.querySelector('.wf-a-ft').value = a.type;
        } else if (kind === 'create_draft') {
          extra.innerHTML = '<div class="row g-1"><div class="col-4"><select class="form-select form-select-sm wf-a-ch"><option>WhatsApp</option><option>SMS</option><option>Email</option></select></div><div class="col-8"><input class="form-control form-control-sm wf-a-body" placeholder="Draft message" value="' + U.esc(a.body || '') + '"></div></div>';
          if (a.channel) extra.querySelector('.wf-a-ch').value = a.channel;
        } else if (kind === 'recommend_properties') {
          extra.innerHTML = '<span class="field-help">Matches available inventory automatically.</span>';
        } else {
          extra.innerHTML = '<input class="form-control form-control-sm wf-a-title" placeholder="Notification title" value="' + U.esc(a.title || '') + '">';
        }
      }
      renderExtra(a.action);
      row.querySelector('.wf-a-kind').onchange = function () { renderExtra(this.value); };
      row.querySelector('button').onclick = () => row.remove();
      field('wfActionRows').appendChild(row);
    }

    function addBranchRow(b) {
      b = b || { condition: { field: 'score', op: '>', value: 70 }, workflowId: '' };
      var cond = (b.condition && b.condition.field) ? b.condition : { field: 'score', op: '>', value: 70 };
      var wfOpts = workflows.filter(w => w.id !== editingWorkflowId).map(w => '<option value="' + U.esc(w.id) + '"' + (b.workflowId === w.id ? ' selected' : '') + '>' + U.esc(w.name) + '</option>').join('');
      var row = document.createElement('div');
      row.className = 'row g-2 align-items-center wf-branch-row';
      row.innerHTML =
        '<div class="col-3"><select class="form-select form-select-sm wf-b-field">' + WF_FIELDS.map(f => '<option value="' + f + '"' + (cond.field === f ? ' selected' : '') + '>' + f + '</option>').join('') + '</select></div>' +
        '<div class="col-2"><select class="form-select form-select-sm wf-b-op">' + WF_OPS.map(o => '<option value="' + o + '"' + (cond.op === o ? ' selected' : '') + '>' + U.esc(o) + '</option>').join('') + '</select></div>' +
        '<div class="col-2"><input class="form-control form-control-sm wf-b-val" value="' + U.esc(cond.value === undefined ? '' : String(cond.value)) + '"></div>' +
        '<div class="col-4"><select class="form-select form-select-sm wf-b-wf">' + (wfOpts || '<option value="">No target</option>') + '</select></div>' +
        '<div class="col-1 text-right"><button class="btn btn-light btn-sm text-danger" type="button" aria-label="Remove branch">×</button></div>';
      row.querySelector('button').onclick = () => row.remove();
      field('wfBranchRows').appendChild(row);
    }

    function parseCondVal(raw, fld, op) {
      if (op === 'in') return raw.split(',').map(s => s.trim()).filter(Boolean);
      if (fld === 'doNotContact') return raw.toLowerCase() === 'true' || raw === '1';
      if (['score', 'budgetMin', 'budgetMax'].indexOf(fld) >= 0 && raw !== '' && !isNaN(Number(raw))) return Number(raw);
      return raw;
    }

    function openWorkflowModal(w) {
      editingWorkflowId = w ? w.id : null;
      field('wfModalTitle').textContent = w ? ('Edit workflow · v' + w.version) : 'New workflow';
      field('wfName').value = w ? w.name : '';
      field('wfTrigger').value = w ? w.triggerType : 'manual';
      field('wfDesc').value = w ? (w.description || '') : '';
      field('wfDelay').value = w ? Number(w.delayHours || 0) : 0;
      field('wfMaxExec').value = w ? Number(w.maxExecutions || 5) : 5;
      field('wfActive').checked = !!(w && w.isActive);
      field('wfFormError').textContent = '';
      field('wfCondRows').innerHTML = '';
      field('wfActionRows').innerHTML = '';
      field('wfBranchRows').innerHTML = '';
      var cond = (w && w.condition) || {};
      var hasNested = !!(cond.logic && Array.isArray(cond.conditions) && cond.conditions.some(x => x && x.logic));
      field('wfCondRows').dataset.nested = hasNested ? JSON.stringify(cond) : '';
      if (hasNested) {
        field('wfLogic').value = cond.logic;
        field('wfCondRows').innerHTML = '<div class="field-help">Nested AND/OR condition group loaded — preserved automatically when saving unless edited via API.</div>';
      } else if (cond.logic && Array.isArray(cond.conditions)) {
        field('wfLogic').value = cond.logic;
        cond.conditions.forEach(addCondRow);
      } else if (cond.field) {
        field('wfLogic').value = 'AND';
        addCondRow(cond);
      } else {
        field('wfLogic').value = 'AND';
      }
      var acts = (w && w.actions && w.actions.length) ? w.actions : [{ action: 'notify', title: 'Workflow alert' }];
      acts.forEach(addActionRow);
      ((w && w.branches) || []).forEach(addBranchRow);
      wfModal.show();
    }

    if (field('addWorkflowBtn')) field('addWorkflowBtn').onclick = () => openWorkflowModal(null);
    if (field('wfAddCond')) field('wfAddCond').onclick = () => addCondRow();
    if (field('wfAddAction')) field('wfAddAction').onclick = () => addActionRow();
    if (field('wfAddBranch')) field('wfAddBranch').onclick = () => addBranchRow();
    U.qsa('[data-wf-edit]', host).forEach(btn => {
      btn.onclick = () => { var w = workflows.find(x => x.id === btn.dataset.wfEdit); if (w) openWorkflowModal(w); };
    });
    if (field('workflowForm')) field('workflowForm').addEventListener('submit', function (event) {
      event.preventDefault();
      field('wfFormError').textContent = '';
      var conds = Array.from(field('wfCondRows').querySelectorAll('.wf-cond-row')).map(row => {
        var f = row.querySelector('.wf-c-field').value, o = row.querySelector('.wf-c-op').value, v = row.querySelector('.wf-c-val').value.trim();
        return { field: f, op: o, value: parseCondVal(v, f, o) };
      });
      var nestedRaw = field('wfCondRows').dataset.nested || '';
      var conditionPayload = (!conds.length && nestedRaw) ? JSON.parse(nestedRaw) : (conds.length ? { logic: field('wfLogic').value, conditions: conds } : {});
      var actions = Array.from(field('wfActionRows').querySelectorAll('.wf-action-row')).map(row => {
        var kind = row.querySelector('.wf-a-kind').value;
        var out = { action: kind };
        if (kind === 'trigger_workflow') out.workflowId = row.querySelector('.wf-a-wf')?.value || '';
        else if (kind === 'send_message') { out.channel = row.querySelector('.wf-a-ch')?.value || 'WhatsApp'; out.templateId = row.querySelector('.wf-a-tpl')?.value || ''; out.mode = 'approval'; }
        else if (kind === 'create_task') { out.title = row.querySelector('.wf-a-title')?.value.trim() || 'Follow up'; out.priority = row.querySelector('.wf-a-prio')?.value || 'Normal'; out.dueHours = Number(row.querySelector('.wf-a-due')?.value || 24); }
        else if (kind === 'create_followup') { out.type = row.querySelector('.wf-a-ft')?.value || 'Call'; out.dueHours = Number(row.querySelector('.wf-a-due')?.value || 24); }
        else if (kind === 'create_draft') { out.channel = row.querySelector('.wf-a-ch')?.value || 'WhatsApp'; out.body = row.querySelector('.wf-a-body')?.value.trim() || 'Draft follow-up'; }
        else if (kind === 'notify') { out.title = row.querySelector('.wf-a-title')?.value.trim() || 'Workflow alert'; }
        return out;
      });
      var branches = Array.from(field('wfBranchRows').querySelectorAll('.wf-branch-row')).map(row => {
        var f = row.querySelector('.wf-b-field').value, o = row.querySelector('.wf-b-op').value, v = row.querySelector('.wf-b-val').value.trim();
        return { condition: { field: f, op: o, value: parseCondVal(v, f, o) }, workflowId: row.querySelector('.wf-b-wf')?.value || '' };
      }).filter(b => b.workflowId);
      var payload = {
        name: field('wfName').value.trim(),
        description: field('wfDesc').value.trim(),
        triggerType: field('wfTrigger').value,
        condition: conditionPayload,
        actions: actions,
        branches: branches,
        delayHours: Number(field('wfDelay').value || 0),
        maxExecutions: Number(field('wfMaxExec').value || 5),
        isActive: field('wfActive').checked
      };
      var button = field('wfSave');
      U.setLoading(button, true, 'Saving...');
      var op = editingWorkflowId ? EQ.api.updateWorkflow(editingWorkflowId, payload) : EQ.api.createWorkflow(payload);
      op.then(() => { wfModal.hide(); U.toast('Workflow saved.', 'success'); reload(); })
        .catch(err => { U.setLoading(button, false); field('wfFormError').textContent = err.message; });
    });

    U.qsa('[data-wf-versions]', host).forEach(btn => {
      btn.onclick = async () => {
        var wf = workflows.find(x => x.id === btn.dataset.wfVersions);
        field('wfVersionsTitle').textContent = 'Version history · ' + (wf ? wf.name : '');
        field('wfVersionsBody').innerHTML = '<p class="text-muted">Loading…</p>';
        wfVersionsModal.show();
        try {
          var versions = await EQ.api.getWorkflowVersions(btn.dataset.wfVersions);
          field('wfVersionsBody').innerHTML = versions.length ? '<div class="table-responsive"><table class="table table-sm align-middle"><thead><tr><th>Version</th><th>Note</th><th>Saved</th><th class="text-right">Action</th></tr></thead><tbody>' +
            versions.map(v => '<tr><td><strong>v' + Number(v.version) + '</strong></td><td>' + U.esc(v.note || '—') + '</td><td class="small">' + U.esc(U.relativeTime(v.createdAt)) + '</td><td class="text-right"><button class="btn btn-light btn-sm" type="button" data-restore-v="' + Number(v.version) + '">Restore</button></td></tr>').join('') +
            '</tbody></table></div>' : '<p class="text-muted">No versions saved yet.</p>';
          U.qsa('[data-restore-v]', field('wfVersionsBody')).forEach(rb => {
            rb.onclick = () => EQ.api.restoreWorkflowVersion(btn.dataset.wfVersions, Number(rb.dataset.restoreV))
              .then(() => { wfVersionsModal.hide(); U.toast('Version restored as new latest version.', 'success'); reload(); })
              .catch(err => U.toast(err.message, 'danger'));
          });
        } catch (err) { field('wfVersionsBody').innerHTML = '<p class="text-danger">' + U.esc(err.message) + '</p>'; }
      };
    });

    U.qsa('[data-wf-runs]', host).forEach(btn => {
      btn.onclick = async () => {
        var wf = workflows.find(x => x.id === btn.dataset.wfRuns);
        field('wfRunsTitle').textContent = 'Execution history · ' + (wf ? wf.name : '');
        field('wfRunsBody').innerHTML = '<p class="text-muted">Loading…</p>';
        wfRunsModal.show();
        try {
          var runs = await EQ.api.getWorkflowRuns(btn.dataset.wfRuns);
          field('wfRunsBody').innerHTML = runs.length ? '<div class="table-responsive"><table class="table table-sm align-middle"><thead><tr><th>Status</th><th>Lead</th><th>Event</th><th>Depth</th><th>Detail</th><th>When</th></tr></thead><tbody>' +
            runs.map(r => {
              var cls = { Executed: 'pill-green', Skipped: 'pill-gray', Blocked: 'pill-orange', Failed: 'pill-red' }[r.status] || 'pill-gray';
              return '<tr><td><span class="pill ' + cls + '">' + U.esc(r.status) + '</span></td><td class="small">' + U.esc(r.leadId) + '</td><td class="small">' + U.esc(r.triggerEvent) + '</td><td>' + Number(r.depth || 0) + '</td><td class="small">' + U.esc(r.detail || '') + '</td><td class="small nowrap">' + U.esc(U.relativeTime(r.createdAt)) + '</td></tr>';
            }).join('') + '</tbody></table></div>' : '<p class="text-muted">No executions recorded yet.</p>';
        } catch (err) { field('wfRunsBody').innerHTML = '<p class="text-danger">' + U.esc(err.message) + '</p>'; }
      };
    });

    if (field('aiWorkflowGenerate')) field('aiWorkflowGenerate').onclick = async function () {
      const prompt = (field('aiWorkflowPrompt').value || '').trim();
      if (!prompt) return U.toast('Describe the workflow first.', 'warning');
      this.disabled = true;
      try {
        const draft = await EQ.api.aiDraftWorkflow(prompt);
        await EQ.api.createWorkflow(draft);
        wfMessage = 'AI draft created (inactive). Review and click Confirm before activating.';
        reload();
      } catch (err) { U.toast(err.message, 'danger'); this.disabled = false; }
    };
    if (field('aiDraftWorkflowBtn')) field('aiDraftWorkflowBtn').onclick = () => field('aiWorkflowPrompt').focus();
    U.qsa('[data-wf-preview]', host).forEach(btn => {
      btn.onclick = async () => {
        try {
          const r = await EQ.api.dryRunWorkflow(btn.dataset.wfPreview);
          const reasons = Object.entries(r.reasons || {}).map(([k, v]) => k + ' (' + v + ')');
          wfMessage = ['Preview: ' + r.matched + ' lead(s) matched', r.skipped + ' skipped', ...reasons, 'No records changed'].join(' · ');
          field('wfResult').textContent = wfMessage;
        } catch (err) { U.toast(err.message, 'danger'); }
      };
    });
    U.qsa('[data-wf-confirm]', host).forEach(btn => {
      btn.onclick = () => EQ.api.confirmAiWorkflow(btn.dataset.wfConfirm).then(() => { U.toast('AI workflow confirmed.', 'success'); reload(); }).catch(err => U.toast(err.message, 'danger'));
    });
    U.qsa('[data-wf-toggle]', host).forEach(btn => {
      btn.onclick = () => {
        const w = workflows.find(x => x.id === btn.dataset.wfToggle);
        if (!w) return;
        EQ.api.updateWorkflow(w.id, { isActive: !w.isActive }).then(() => { U.toast(w.isActive ? 'Workflow disabled.' : 'Workflow activated.', 'success'); reload(); }).catch(err => U.toast(err.message, 'danger'));
      };
    });
    U.qsa('[data-wf-dup]', host).forEach(btn => {
      btn.onclick = () => EQ.api.duplicateWorkflow(btn.dataset.wfDup).then(() => { U.toast('Workflow duplicated.', 'success'); reload(); }).catch(err => U.toast(err.message, 'danger'));
    });
    U.qsa('[data-wf-delete]', host).forEach(btn => {
      btn.onclick = () => U.confirm({ title: 'Delete this workflow?', message: 'Its version history and run logs will be removed.', variant: 'danger', confirmText: 'Delete' }).then(ok => {
        if (!ok) return;
        EQ.api.deleteWorkflow(btn.dataset.wfDelete).then(() => { U.toast('Workflow deleted.', 'success'); reload(); }).catch(err => U.toast(err.message, 'danger'));
      });
    });

    /* ---- Phase 5.7: qualification & routing ---- */
    if (field('routingPolicyForm')) field('routingPolicyForm').addEventListener('submit', function (event) {
      event.preventDefault();
      var button = field('rtSavePolicy');
      U.setLoading(button, true, 'Saving...');
      EQ.api.updateRoutingPolicy({
        autoAssignEnabled: field('rtAutoAssign').checked,
        highValueThreshold: Number(field('rtThreshold').value || 0),
        activeConversationWindowHours: Number(field('rtConvWindow').value || 24),
        requireLanguageMatch: field('rtReqLang').checked
      }).then(() => { U.toast('Routing policy saved.', 'success'); reload(); })
        .catch(err => { U.setLoading(button, false); U.toast(err.message, 'danger'); });
    });
    U.qsa('[data-rt-toggle]', host).forEach(btn => {
      btn.onclick = () => {
        const p = routingProfiles.find(x => x.agentId === btn.dataset.rtToggle);
        if (!p) return;
        const op = p.isAvailable ? EQ.api.markAgentUnavailable(p.agentId, 'Marked unavailable in settings') : EQ.api.updateRoutingProfile(p.agentId, { isAvailable: true });
        op.then(() => { U.toast(p.isAvailable ? 'Agent marked unavailable; eligible leads reassigned.' : 'Agent marked available.', 'success'); reload(); })
          .catch(err => U.toast(err.message, 'danger'));
      };
    });
    U.qsa('[data-rt-senior]', host).forEach(btn => {
      btn.onclick = () => {
        const p = routingProfiles.find(x => x.agentId === btn.dataset.rtSenior);
        if (!p) return;
        EQ.api.updateRoutingProfile(p.agentId, { isSenior: !p.isSenior })
          .then(() => { U.toast('Agent seniority updated.', 'success'); reload(); })
          .catch(err => U.toast(err.message, 'danger'));
      };
    });
    U.qsa('[data-rev-assign]', host).forEach(btn => {
      btn.onclick = () => {
        const sel = host.querySelector('[data-rev-agent="' + btn.dataset.revAssign + '"]');
        if (!sel || !sel.value) return;
        EQ.api.resolveRoutingReview(btn.dataset.revAssign, sel.value)
          .then(() => { U.toast('Lead assigned from review queue.', 'success'); reload(); })
          .catch(err => U.toast(err.message, 'danger'));
      };
    });

    /* ---- Phase 5.8: automation monitoring & recovery ---- */
    if (field('monDetectStuck')) field('monDetectStuck').onclick = () => {
      EQ.api.detectStuckAutomation()
        .then(r => { U.toast('Checked stuck jobs: ' + r.recoveredMessages + ' message(s), ' + r.recoveredRetries + ' retry job(s) recovered.', 'info'); reload(); })
        .catch(err => U.toast(err.message, 'danger'));
    };
    if (field('monTogglePause')) field('monTogglePause').onclick = () => {
      const pausing = !(monSummary && monSummary.controls.globalPause);
      EQ.api.updateMonitoringControls({ globalPause: pausing })
        .then(() => { U.toast(pausing ? 'Emergency pause enabled — outbound sends halted.' : 'Global pause lifted.', pausing ? 'warning' : 'success'); reload(); })
        .catch(err => U.toast(err.message, 'danger'));
    };
    U.qsa('[data-mon-ack]', host).forEach(btn => {
      btn.onclick = () => EQ.api.ackMonitoringAlert(btn.dataset.monAck)
        .then(() => { U.toast('Alert acknowledged.', 'success'); reload(); })
        .catch(err => U.toast(err.message, 'danger'));
    });
    U.qsa('[data-mon-retry]', host).forEach(btn => {
      btn.onclick = () => {
        const ambig = btn.dataset.monAmbig === '1';
        if (ambig && !window.confirm('This submission was ambiguous. Confirm provider logs show it was NOT delivered before retrying?')) return;
        EQ.api.retryMonitoringItem(btn.dataset.monRetry, ambig)
          .then(() => { U.toast('Item requeued for retry.', 'success'); reload(); })
          .catch(err => U.toast(err.message, 'danger'));
      };
    });
    U.qsa('[data-mon-resolve]', host).forEach(btn => {
      btn.onclick = () => EQ.api.resolveMonitoringRetry(btn.dataset.monResolve, 'cancelled')
        .then(() => { U.toast('Retry item cancelled.', 'success'); reload(); })
        .catch(err => U.toast(err.message, 'danger'));
    });

    /* ---- Phase 5.3: auto messaging settings, templates & queue ---- */
    var autoSettingsForm = field('autoSettingsForm');
    if (autoSettingsForm) autoSettingsForm.addEventListener('submit', function (event) {
      event.preventDefault();
      var button = field('amSaveSettings');
      U.setLoading(button, true, 'Saving...');
      EQ.api.updateAutoMessagingSettings({
        killSwitch: field('amKillSwitch').checked,
        mode: field('amMode').value,
        quietStartHour: Number(field('amQuietStart').value),
        quietEndHour: Number(field('amQuietEnd').value),
        timezone: field('amTimezone').value.trim(),
        dailyLimit: Number(field('amDailyLimit').value),
        perLeadDailyLimit: Number(field('amPerLeadLimit').value)
      }).then(function () { U.toast('Messaging guardrails saved.', 'success'); reload(); })
        .catch(function (err) { U.setLoading(button, false); U.toast(err.message, 'danger'); });
    });

    var templateModal = bootstrap.Modal.getOrCreateInstance(field('templateModal'));
    function openTemplateModal(t) {
      editingTemplateId = t ? t.id : null;
      field('templateModalTitle').textContent = t ? 'Edit template' : 'New template';
      field('tplName').value = t ? t.name : '';
      field('tplChannel').value = t ? t.channel : 'WhatsApp';
      field('tplSubject').value = t ? (t.subject || '') : '';
      field('tplBody').value = t ? t.body : '';
      field('tplApproved').checked = !!(t && t.isApproved);
      templateModal.show();
    }
    if (field('addTemplateButton')) field('addTemplateButton').onclick = () => openTemplateModal(null);
    U.qsa('[data-edit-template]', host).forEach(btn => {
      btn.onclick = () => { const t = templates.find(x => x.id === btn.dataset.editTemplate); if (t) openTemplateModal(t); };
    });
    U.qsa('[data-toggle-template]', host).forEach(btn => {
      btn.onclick = () => {
        const t = templates.find(x => x.id === btn.dataset.toggleTemplate);
        if (!t) return;
        EQ.api.updateMessageTemplate(t.id, { isApproved: !t.isApproved })
          .then(() => { U.toast(t.isApproved ? 'Template moved to draft.' : 'Template approved.', 'success'); reload(); })
          .catch(err => U.toast(err.message, 'danger'));
      };
    });
    U.qsa('[data-delete-template]', host).forEach(btn => {
      btn.onclick = () => U.confirm({ title: 'Delete this template?', message: 'Templates used by active rules cannot be deleted.', variant: 'danger', confirmText: 'Delete' }).then(ok => {
        if (!ok) return;
        EQ.api.deleteMessageTemplate(btn.dataset.deleteTemplate)
          .then(() => { U.toast('Template deleted.', 'success'); reload(); })
          .catch(err => U.toast(err.message, 'danger'));
      });
    });
    field('templateForm').addEventListener('submit', function (event) {
      event.preventDefault();
      var payload = {
        name: field('tplName').value.trim(),
        channel: field('tplChannel').value,
        subject: field('tplSubject').value.trim(),
        body: field('tplBody').value.trim(),
        isApproved: field('tplApproved').checked
      };
      var button = field('tplSave');
      U.setLoading(button, true, 'Saving...');
      var op = editingTemplateId ? EQ.api.updateMessageTemplate(editingTemplateId, payload) : EQ.api.createMessageTemplate(payload);
      op.then(() => { templateModal.hide(); U.toast('Template saved.', 'success'); reload(); })
        .catch(err => { U.setLoading(button, false); U.toast(err.message, 'danger'); });
    });

    if (field('queueStatusFilter')) field('queueStatusFilter').onchange = function () {
      queueFilter = this.value;
      reload();
    };
    if (field('processQueueButton')) field('processQueueButton').onclick = async function () {
      this.disabled = true;
      try {
        const res = await EQ.api.processAutoMessageQueue();
        queueMessage = res.sent + ' sent · ' + res.deferred + ' deferred · ' + res.cancelled + ' cancelled · ' + res.failed + ' failed · ' + res.needsReconciliation + ' need reconciliation';
        reload();
      } catch (err) { field('queueResult').textContent = err.message; this.disabled = false; }
    };
    U.qsa('[data-approve-queue]', host).forEach(btn => {
      btn.onclick = () => {
        btn.disabled = true;
        EQ.api.approveAutoMessage(btn.dataset.approveQueue, { sendNow: true })
          .then(res => { U.toast('Message status: ' + res.status, 'success'); reload(); })
          .catch(err => { U.toast(err.message, 'danger'); reload(); });
      };
    });
    U.qsa('[data-cancel-queue]', host).forEach(btn => {
      btn.onclick = () => {
        btn.disabled = true;
        EQ.api.cancelAutoMessage(btn.dataset.cancelQueue)
          .then(() => { U.toast('Message cancelled.', 'success'); reload(); })
          .catch(err => { U.toast(err.message, 'danger'); reload(); });
      };
    });
    var reconcileModal = bootstrap.Modal.getOrCreateInstance(field('reconcileModal'));
    U.qsa('[data-reconcile-queue]', host).forEach(btn => {
      btn.onclick = () => {
        reconcilingId = btn.dataset.reconcileQueue;
        field('recResolution').value = 'auto';
        field('recProviderId').value = '';
        field('recConfirmed').checked = false;
        reconcileModal.show();
      };
    });
    field('reconcileForm').addEventListener('submit', function (event) {
      event.preventDefault();
      if (!reconcilingId) return;
      var button = field('recSave');
      U.setLoading(button, true, 'Applying...');
      EQ.api.reconcileAutoMessage(reconcilingId, {
        resolution: field('recResolution').value,
        providerMessageId: field('recProviderId').value.trim(),
        confirmedNotDelivered: field('recConfirmed').checked
      }).then(() => { reconcileModal.hide(); U.toast('Reconciliation saved.', 'success'); reload(); })
        .catch(err => { U.setLoading(button, false); U.toast(err.message, 'danger'); });
    });
  }

  function reload() {
    Promise.all([
      EQ.api.getPipelineStages(true),
      EQ.api.getTags(),
      EQ.api.getSLAPolicies(),
      EQ.api.getAutomationRules(),
      EQ.api.getAutoMessagingSettings(),
      EQ.api.getMessageTemplates(),
      EQ.api.getAutoMessageQueue(queueFilter ? { status: queueFilter } : {}),
      EQ.api.getWorkflows(),
      EQ.api.getRoutingPolicy(),
      EQ.api.getRoutingProfiles(),
      EQ.api.getRoutingReviewQueue('Open'),
      EQ.api.getRoutingDecisions({}),
      EQ.api.getMonitoringSummary(),
      EQ.api.getMonitoringAlerts(true),
      EQ.api.getMonitoringRetries()
    ]).then(function (r) {
      stages = r[0].slice().sort(function (a, b) { return a.position - b.position; });
      tags = r[1]; policies = r[2]; rules = r[3];
      autoSettings = r[4]; templates = r[5]; queueItems = r[6];
      workflows = r[7] || [];
      routingPolicy = r[8] || null;
      routingProfiles = r[9] || [];
      routingReview = r[10] || [];
      routingDecisions = r[11] || [];
      monSummary = r[12] || null;
      monAlerts = r[13] || [];
      monRetries = r[14] || [];
      render();
    }).catch(function (err) { host.innerHTML = '<div class="card-panel">' + U.emptyState({ title: 'Settings could not load', text: err.message }) + '</div>'; });
  }
  EQ.app.ready.then(reload);
})();
