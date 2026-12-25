/* EstateIQ campaigns and Phase 5.4 multi-step lead nurturing sequences */
(function () {
  'use strict';
  var EQ = window.EQ, U = EQ.utils, host = EQ.app.content(), user = EQ.app.user();
  var campaigns = [], sequences = [], enrollments = [], editingId = null;
  var SOURCES = EQ.CONFIG.options.sources;
  var processMessage = '';

  function statusPill(status) {
    var cls = status === 'Active' ? 'pill-green' : (status === 'Paused' ? 'pill-orange' : (status === 'Completed' ? 'pill-blue' : 'pill-gray'));
    return '<span class="pill ' + cls + '">' + U.esc(status) + '</span>';
  }

  function card(c) {
    var isAdmin = user.role === 'admin';
    return '<article class="card-panel"><div class="section-heading"><div><h2 class="section-title">' + U.esc(c.name) + '</h2>' +
      '<p class="section-subtitle">' + (c.source ? U.esc(c.source) + ' · ' : '') + 'Created ' + U.esc(U.formatDate(c.createdAt)) + '</p></div>' + statusPill(c.status) + '</div>' +
      (c.notes ? '<p class="campaign-notes">' + U.esc(c.notes) + '</p>' : '') +
      '<div class="d-flex flex-wrap gap-2"><a class="btn btn-outline-primary btn-sm" href="leads.html?campaignId=' + encodeURIComponent(c.id) + '">' + EQ.icon('people') + 'View leads (' + Number(c.leadCount || 0) + ')</a>' +
      (isAdmin ? '<button class="btn btn-light btn-sm" type="button" data-edit="' + U.esc(c.id) + '">' + EQ.icon('pencil-square') + 'Edit</button>' : '') +
      '</div></article>';
  }

  function sequenceCard(s) {
    var isAdmin = user.role === 'admin';
    var stepsHtml = (s.steps || []).map(function (st) {
      var label = st.delayHours === 0 ? 'Immediately' : (st.delayHours % 24 === 0 ? 'Day ' + (st.delayHours / 24) : '+' + st.delayHours + 'h');
      return '<tr><td class="nowrap"><strong>' + st.stepOrder + '</strong> · ' + U.esc(label) + '</td>' +
        '<td>' + U.esc(st.title) + (st.branchCondition ? ' <span class="pill pill-gray">' + U.esc(st.branchCondition) + '</span>' : '') + '</td>' +
        '<td class="small text-muted">' + U.esc(st.actionType) + (st.channel ? ' · ' + U.esc(st.channel) : '') + '</td></tr>';
    }).join('');
    return '<article class="card-panel mb-16"><div class="section-heading"><div><h3 class="section-title">' + U.esc(s.name) + '</h3>' +
      '<p class="section-subtitle">' + U.esc(s.description || '') + (s.campaignStatus ? ' · Campaign: ' + U.esc(s.campaignStatus) : '') + '</p></div>' + statusPill(s.status) + '</div>' +
      '<div class="field-help mb-2">Active: ' + Number((s.counts && s.counts.active) || 0) + ' · Paused: ' + Number((s.counts && s.counts.paused) || 0) + ' · Completed: ' + Number((s.counts && s.counts.completed) || 0) +
      ' · Stop on reply: ' + (s.stopOnReply ? 'Yes' : 'No') + ' · Retries: ' + Number(s.maxRetries || 0) + '</div>' +
      '<div class="table-responsive mb-2"><table class="table data-table align-middle mb-0"><thead><tr><th>Timing</th><th>Step</th><th>Action</th></tr></thead><tbody>' + stepsHtml + '</tbody></table></div>' +
      (isAdmin ? '<div class="d-flex flex-wrap gap-2"><button class="btn btn-light btn-sm" type="button" data-toggle-seq="' + U.esc(s.id) + '">' + (s.status === 'Active' ? 'Pause sequence' : 'Activate sequence') + '</button></div>' : '') +
      '</article>';
  }

  function render() {
    var isAdmin = user.role === 'admin';
    EQ.app.setHeading('Campaigns', '');
    EQ.app.setActions(isAdmin ? '<button class="btn btn-primary" type="button" data-open-create>' + EQ.icon('plus-lg') + 'New campaign</button>' : '');
    host.innerHTML = (campaigns.length
      ? '<div class="content-grid grid-2-equal mb-16">' + campaigns.map(card).join('') + '</div>'
      : '<div class="card-panel mb-16">' + U.emptyState({ icon: 'send-fill', title: 'No campaigns yet', text: 'Create a campaign to group leads by their source and track performance.' }) + '</div>') +

      '<section id="nurturing" class="mt-4">' +
      '<div class="section-heading"><div><h2 class="section-title">Lead nurturing sequences</h2><p class="section-subtitle">Multi-step workflows that pause on customer replies, stop on opt-out or conversion, and respect contact preferences.</p></div>' +
      (isAdmin ? '<button class="btn btn-outline-primary btn-sm" type="button" id="runNurtureBtn">Process due steps</button>' : '') + '</div>' +
      '<p id="nurtureResult" role="status" class="field-help">' + U.esc(processMessage) + '</p>' +
      (sequences.length ? sequences.map(sequenceCard).join('') : '<div class="card-panel mb-16"><p class="text-muted mb-0">No nurturing sequences configured.</p></div>') +
      '<div class="card-panel"><div class="section-heading"><div><h3 class="h6 mb-0">Enrollments</h3><p class="field-help mb-0">Leads can only be in one active or paused sequence at a time.</p></div></div>' +
      '<div class="table-responsive"><table class="table data-table align-middle"><thead><tr><th>Lead</th><th>Sequence</th><th>Status</th><th>Progress</th><th>Next due</th><th class="text-right">Actions</th></tr></thead><tbody>' +
      (enrollments.length ? enrollments.map(function (e) {
        var actions = [];
        if (e.status === 'Active') actions.push('<button class="btn btn-light btn-sm" type="button" data-pause-enr="' + U.esc(e.id) + '">Pause</button>');
        if (e.status === 'Paused') actions.push('<button class="btn btn-primary btn-sm" type="button" data-resume-enr="' + U.esc(e.id) + '">Resume</button>');
        if (e.status === 'Active' || e.status === 'Paused') actions.push('<button class="btn btn-light btn-sm" type="button" data-exit-enr="' + U.esc(e.id) + '">Exit</button>');
        return '<tr><td><a href="lead-detail.html?id=' + encodeURIComponent(e.leadId) + '"><strong>' + U.esc(e.leadName || e.leadId) + '</strong></a></td>' +
          '<td>' + U.esc(e.sequenceName || e.sequenceId) + '</td>' +
          '<td>' + statusPill(e.status) + (e.exitReason ? '<div class="field-help">' + U.esc(e.exitReason) + '</div>' : '') + '</td>' +
          '<td class="small">Step ' + Number(e.currentStepOrder || 0) + (e.nextStepOrder ? ' → ' + Number(e.nextStepOrder) : '') + (e.retryCount ? ' · Retry ' + Number(e.retryCount) : '') + '</td>' +
          '<td class="small nowrap">' + (e.nextDueAt ? U.esc(U.relativeTime(e.nextDueAt)) : '—') + '</td>' +
          '<td class="text-right nowrap">' + (actions.join(' ') || '—') + '</td></tr>';
      }).join('') : '<tr><td colspan="6" class="text-muted">No leads enrolled yet.</td></tr>') +
      '</tbody></table></div></div></section>' +

      '<div class="modal fade" id="campaignModal" tabindex="-1" aria-hidden="true"><div class="modal-dialog modal-dialog-centered"><div class="modal-content"><form id="campaignForm"><div class="modal-header"><div><h5 class="modal-title" id="campaignModalTitle">New campaign</h5><div class="field-help">Campaigns group leads so you can compare sources.</div></div><button type="button" class="btn-close" data-bs-dismiss="modal" aria-label="Close"></button></div><div class="modal-body"><div class="row g-3">' +
      '<div class="col-12"><label class="form-label" for="campaignName">Name</label><input class="form-control" id="campaignName" type="text" maxlength="120" required placeholder="e.g. Winter Plot Push"></div>' +
      '<div class="col-sm-6"><label class="form-label" for="campaignSource">Source</label><select class="form-select" id="campaignSource"><option value="">Not tied to one source</option>' + SOURCES.map(function (x) { return '<option>' + U.esc(x) + '</option>'; }).join('') + '</select></div>' +
      '<div class="col-sm-6"><label class="form-label" for="campaignStatus">Status</label><select class="form-select" id="campaignStatus"><option>Active</option><option>Paused</option><option>Completed</option></select></div>' +
      '<div class="col-12"><label class="form-label" for="campaignNotes">Notes (optional)</label><textarea class="form-control" id="campaignNotes" rows="3" maxlength="2000"></textarea></div>' +
      '</div></div><div class="modal-footer"><button type="button" class="btn btn-light" data-bs-dismiss="modal">Cancel</button><button class="btn btn-primary" type="submit" id="campaignSave">Save campaign</button></div></form></div></div></div>';

    U.qsa('[data-open-create]').forEach(function (btn) { btn.addEventListener('click', function () { openModal(null); }); });
    U.qsa('[data-edit]', host).forEach(function (btn) { btn.addEventListener('click', function () { var c = campaigns.find(function (x) { return x.id === btn.dataset.edit; }); if (c) openModal(c); }); });

    var modal = bootstrap.Modal.getOrCreateInstance(document.getElementById('campaignModal'));
    function openModal(c) {
      editingId = c ? c.id : null;
      document.getElementById('campaignModalTitle').textContent = c ? 'Edit campaign' : 'New campaign';
      document.getElementById('campaignName').value = c ? c.name : '';
      document.getElementById('campaignSource').value = c ? (c.source || '') : '';
      document.getElementById('campaignStatus').value = c ? c.status : 'Active';
      document.getElementById('campaignNotes').value = c ? (c.notes || '') : '';
      modal.show();
    }
    document.getElementById('campaignForm').addEventListener('submit', function (event) {
      event.preventDefault();
      var name = document.getElementById('campaignName').value.trim();
      if (!name) return U.toast('Campaign name is required.', 'warning');
      var payload = {
        name: name, source: document.getElementById('campaignSource').value,
        status: document.getElementById('campaignStatus').value,
        notes: document.getElementById('campaignNotes').value.trim()
      };
      var button = document.getElementById('campaignSave');
      U.setLoading(button, true, 'Saving...');
      var op = editingId ? EQ.api.updateCampaign(editingId, payload) : EQ.api.createCampaign(payload);
      op.then(function () { modal.hide(); U.toast(editingId ? 'Campaign updated.' : 'Campaign created.', 'success'); reload(); })
        .catch(function (err) { U.setLoading(button, false); U.toast(err.message, 'danger'); });
    });

    U.qsa('[data-toggle-seq]', host).forEach(function (btn) {
      btn.onclick = function () {
        var s = sequences.find(function (x) { return x.id === btn.dataset.toggleSeq; });
        if (!s) return;
        var nextStatus = s.status === 'Active' ? 'Paused' : 'Active';
        EQ.api.updateNurtureSequence(s.id, { status: nextStatus })
          .then(function () { U.toast('Sequence ' + nextStatus.toLowerCase() + '.', 'success'); reload(); })
          .catch(function (err) { U.toast(err.message, 'danger'); });
      };
    });
    var runBtn = document.getElementById('runNurtureBtn');
    if (runBtn) runBtn.onclick = function () {
      runBtn.disabled = true;
      EQ.api.processNurture().then(function (r) {
        processMessage = r.executed + ' executed · ' + r.skipped + ' skipped · ' + r.paused + ' paused · ' + r.completed + ' completed · ' + r.retrying + ' retrying · ' + r.failed + ' failed';
        reload();
      }).catch(function (err) { runBtn.disabled = false; U.toast(err.message, 'danger'); });
    };
    U.qsa('[data-pause-enr]', host).forEach(function (btn) {
      btn.onclick = function () { EQ.api.pauseNurtureEnrollment(btn.dataset.pauseEnr).then(reload).catch(function (err) { U.toast(err.message, 'danger'); }); };
    });
    U.qsa('[data-resume-enr]', host).forEach(function (btn) {
      btn.onclick = function () { EQ.api.resumeNurtureEnrollment(btn.dataset.resumeEnr).then(reload).catch(function (err) { U.toast(err.message, 'danger'); }); };
    });
    U.qsa('[data-exit-enr]', host).forEach(function (btn) {
      btn.onclick = function () { EQ.api.exitNurtureEnrollment(btn.dataset.exitEnr).then(reload).catch(function (err) { U.toast(err.message, 'danger'); }); };
    });
  }

  function reload() {
    Promise.all([
      EQ.api.getCampaigns({}),
      EQ.api.getNurtureSequences(),
      EQ.api.getNurtureEnrollments({})
    ]).then(function (res) {
      campaigns = Array.isArray(res[0]) ? res[0] : (res[0].items || []);
      sequences = res[1] || [];
      enrollments = res[2] || [];
      render();
    }).catch(function (err) { host.innerHTML = '<div class="card-panel">' + U.emptyState({ title: 'Campaigns could not load', text: err.message }) + '</div>'; });
  }
  EQ.app.ready.then(reload);
})();
