/* EstateIQ campaigns (Phase 1 — grouping leads by campaign) */
(function () {
  'use strict';
  var EQ = window.EQ, U = EQ.utils, host = EQ.app.content(), user = EQ.app.user();
  var campaigns = [], editingId = null;
  var SOURCES = EQ.CONFIG.options.sources;

  function statusPill(status) {
    var cls = status === 'Active' ? 'pill-green' : status === 'Paused' ? 'pill-orange' : 'pill-gray';
    return '<span class="pill ' + cls + '">' + U.esc(status) + '</span>';
  }

  function card(c) {
    var isAdmin = user.role === 'admin';
    return '<article class="card-panel"><div class="section-heading"><div><h2 class="section-title">' + U.esc(c.name) + '</h2>' +
      '<p class="section-subtitle">' + (c.source ? U.esc(c.source) + ' · ' : '') + 'Created ' + U.esc(U.formatDate(c.createdAt)) + '</p></div>' + statusPill(c.status) + '</div>' +
      '<p class="lead-notes-text">' + U.esc(c.notes || 'No notes for this campaign yet.') + '</p>' +
      '<div class="lead-quick-stats mb-3"><div><span>Leads</span><strong>' + Number(c.leadCount || 0) + '</strong></div>' +
      '<div><span>Status</span><strong>' + U.esc(c.status) + '</strong></div></div>' +
      '<div class="d-flex flex-wrap gap-2"><a class="btn btn-outline-primary btn-sm" href="leads.html?campaignId=' + encodeURIComponent(c.id) + '">' + EQ.icon('people') + 'View leads</a>' +
      (isAdmin ? '<button class="btn btn-light btn-sm" type="button" data-edit="' + U.esc(c.id) + '">' + EQ.icon('pencil-square') + 'Edit</button>' : '') +
      '</div></article>';
  }

  function render() {
    EQ.app.setHeading('Campaigns', 'Group leads by campaign and see which sources pay off.', 'CRM');
    EQ.app.setActions(user.role === 'admin' ? '<button class="btn btn-primary" type="button" data-open-create>' + EQ.icon('plus-lg') + 'New campaign</button>' : '');
    host.innerHTML = (campaigns.length
      ? '<div class="content-grid grid-2">' + campaigns.map(card).join('') + '</div>'
      : '<div class="card-panel">' + U.emptyState({ icon: 'send-fill', title: 'No campaigns yet', text: 'Create a campaign to group leads by their source and track performance.' }) + '</div>') +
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
  }

  function reload() {
    EQ.api.getCampaigns({}).then(function (result) {
      campaigns = Array.isArray(result) ? result : (result.items || []);
      render();
    }).catch(function (err) { host.innerHTML = '<div class="card-panel">' + U.emptyState({ title: 'Campaigns could not load', text: err.message }) + '</div>'; });
  }
  EQ.app.ready.then(reload);
})();
