/* EstateIQ lead intake and edit form */
(function () {
  'use strict';
  var EQ = window.EQ, U = EQ.utils, host = EQ.app.content(), user = EQ.app.user();
  var id = U.param('id');
  var existing = null;
  var agents = [];
  var campaigns = [];
  var previewRequest = 0;

  function options(items, selected, placeholder) {
    var html = placeholder ? '<option value="">' + U.esc(placeholder) + '</option>' : '';
    return html + items.map(function (item) { return '<option value="' + U.esc(item) + '"' + (selected === item ? ' selected' : '') + '>' + U.esc(item) + '</option>'; }).join('');
  }
  function inputValue(value) { return U.esc(value == null ? '' : value); }
  function defaults() {
    var future = new Date(); future.setDate(future.getDate() + 1); future.setHours(10, 0, 0, 0);
    return U.toDateTimeLocal(future);
  }
  function render() {
    EQ.app.setHeading(id ? 'Edit lead' : 'Add a new lead', id ? 'Update contact and property details, then refresh the lead score.' : 'Capture a prospect and refresh the lead score.', id ? 'Edit lead' : 'New lead');
    EQ.app.setActions('<a class="btn btn-light" href="' + (id ? 'lead-detail.html?id=' + encodeURIComponent(id) : 'leads.html') + '">' + EQ.icon('arrow-left') + 'Cancel</a>');
    var l = existing || {};
    var isAdmin = user.role === 'admin';
    host.innerHTML = '<form id="leadForm" novalidate><div class="content-grid grid-2 lead-form-layout"><div class="stack-16">' +
      '<section class="card-panel"><div class="section-heading"><div><h2 class="section-title">Contact information</h2><p class="section-subtitle">Start with the details your team needs to reach this prospect.</p></div><span class="pill pill-blue">' + EQ.icon('person-fill') + 'Required details</span></div><div class="row g-3">' +
      '<div class="col-md-6"><label class="form-label" for="leadName">Full name <span class="required-star">*</span></label><input class="form-control" id="leadName" name="name" type="text" placeholder="e.g. Ahmed Raza" value="' + inputValue(l.name) + '" required></div>' +
      '<div class="col-md-6"><label class="form-label" for="leadPhone">Phone number <span class="required-star">*</span></label><input class="form-control" id="leadPhone" name="phone" type="tel" placeholder="+92 300 1234567" value="' + inputValue(l.phone) + '"><div class="field-help mt-1">Provide a phone number or an email address.</div></div>' +
      '<div class="col-md-6"><label class="form-label" for="leadEmail">Email address</label><input class="form-control" id="leadEmail" name="email" type="email" placeholder="name@example.com" value="' + inputValue(l.email) + '"></div>' +
      '<div class="col-md-6"><label class="form-label" for="leadSource">Lead source <span class="required-star">*</span></label><select class="form-select" id="leadSource" name="source" required>' + options(EQ.CONFIG.options.sources, l.source, 'Select a source') + '</select></div>' +
      (isAdmin ? '<div class="col-md-6"><label class="form-label" for="leadAgent">Assigned agent</label><select class="form-select" id="leadAgent" name="agentId">' + agents.map(function (a) { return '<option value="' + U.esc(a.id) + '"' + ((l.agentId || agents[0].id) === a.id ? ' selected' : '') + '>' + U.esc(a.name) + '</option>'; }).join('') + '</select></div>' : '<input type="hidden" name="agentId" value="' + U.esc(user.id) + '">') +
      '<div class="col-md-6"><label class="form-label" for="leadCampaign">Campaign</label><select class="form-select" id="leadCampaign" name="campaignId"><option value="">No campaign</option>' + campaigns.map(function (c) { return '<option value="' + U.esc(c.id) + '"' + (l.campaignId === c.id ? ' selected' : '') + '>' + U.esc(c.name) + (c.status && c.status !== 'Active' ? ' (' + U.esc(c.status) + ')' : '') + '</option>'; }).join('') + '</select></div>' +
      '</div></section>' +
      '<section class="card-panel"><div class="section-heading"><div><h2 class="section-title">Property preferences</h2><p class="section-subtitle">Understand what the client is looking for.</p></div><span class="pill pill-purple">' + EQ.icon('house-door-fill') + 'Property interest</span></div><div class="row g-3">' +
      '<div class="col-md-6"><label class="form-label" for="propertyType">Property type <span class="required-star">*</span></label><select class="form-select" id="propertyType" name="propertyType" required>' + options(EQ.CONFIG.options.propertyTypes, l.propertyType, 'Select a property type') + '</select></div>' +
      '<div class="col-md-6"><label class="form-label" for="purpose">Purpose <span class="required-star">*</span></label><select class="form-select" id="purpose" name="purpose" required>' + options(EQ.CONFIG.options.purposes, l.purpose, 'Select a purpose') + '</select></div>' +
      '<div class="col-12"><label class="form-label" for="propertyTitle">Property / project of interest</label><input class="form-control" id="propertyTitle" name="propertyTitle" type="text" placeholder="e.g. 10 Marla House · Bahria Town" value="' + inputValue(l.propertyTitle) + '"></div>' +
      '<div class="col-12"><label class="form-label" for="location">Preferred location <span class="required-star">*</span></label><input class="form-control" id="location" name="location" type="text" placeholder="e.g. DHA Phase 6, Lahore" value="' + inputValue(l.location) + '" required></div>' +
      '<div class="col-md-6"><label class="form-label" for="budgetMin">Budget from</label><div class="input-group"><span class="input-group-text">PKR</span><input class="form-control" id="budgetMin" name="budgetMin" type="number" min="0" step="100000" placeholder="10,000,000" value="' + inputValue(l.budgetMin) + '"></div></div>' +
      '<div class="col-md-6"><label class="form-label" for="budgetMax">Budget up to <span class="required-star">*</span></label><div class="input-group"><span class="input-group-text">PKR</span><input class="form-control" id="budgetMax" name="budgetMax" type="number" min="1" step="100000" placeholder="25,000,000" value="' + inputValue(l.budgetMax) + '" required></div></div>' +
      '<div class="col-md-6"><label class="form-label" for="timeline">Buying timeline <span class="required-star">*</span></label><select class="form-select" id="timeline" name="timeline" required>' + options(EQ.CONFIG.options.timelines, l.timeline, 'Select a timeline') + '</select></div>' +
      '<div class="col-md-6"><label class="form-label" for="requiredSize">Required size</label><input class="form-control" id="requiredSize" name="requiredSize" type="number" min="0" step="any" value="' + inputValue(l.requiredSize) + '"></div>' +
      '<div class="col-md-6"><label class="form-label" for="requiredBedrooms">Required bedrooms</label><input class="form-control" id="requiredBedrooms" name="requiredBedrooms" type="number" min="0" step="1" value="' + inputValue(l.requiredBedrooms) + '"></div>' +
      '<div class="col-md-6"><label class="form-label" for="financingReadiness">Financing readiness</label><select class="form-select" id="financingReadiness" name="financingReadiness">' + options(EQ.CONFIG.options.financingReadiness, l.financingReadiness || 'Unknown') + '</select></div>' +
      '<div class="col-md-6"><label class="form-label" for="preferredContactTime">Preferred contact time</label><input class="form-control" id="preferredContactTime" name="preferredContactTime" type="text" maxlength="100" placeholder="e.g. Evenings or weekends" value="' + inputValue(l.preferredContactTime) + '"></div>' +
      '<div class="col-md-6"><label class="form-label" for="leadOutcome">Lead outcome</label><select class="form-select" id="leadOutcome" name="outcome"><option value=""></option>' + options(EQ.CONFIG.options.leadOutcomes, l.outcome || '') + '</select></div>' +
      '<div class="col-md-6"><label class="form-label" for="leadStatus">Pipeline stage</label><select class="form-select" id="leadStatus" name="status">' + options(EQ.CONFIG.options.statuses, l.status || 'New') + '</select></div>' +
      '<div class="col-md-6" id="lostReasonWrap" hidden><label class="form-label" for="leadLostReason">Lost reason</label><select class="form-select" id="leadLostReason" name="lostReason">' + options(EQ.CONFIG.options.lostReasons, l.lostReason || '', 'Select a reason') + '</select></div>' +
      '</div></section>' +
      '<section class="card-panel"><div class="section-heading"><div><h2 class="section-title">Notes for your team</h2><p class="section-subtitle">Record preferences, context or anything to remember before reaching out.</p></div></div><textarea class="form-control" id="leadNotes" name="notes" rows="4" placeholder="Client preferences, questions, next steps...">' + inputValue(l.notes) + '</textarea></section>' +
      '<section class="card-panel followup-plan-card"><div class="section-heading"><div><h2 class="section-title">Plan the next touchpoint</h2><p class="section-subtitle">A reminder makes sure every new lead gets a timely response.</p></div></div><div class="form-check form-switch mb-3"><input class="form-check-input" type="checkbox" role="switch" id="scheduleFirst"' + (id ? '' : ' checked') + '><label class="form-check-label" for="scheduleFirst">Schedule a follow-up after saving</label></div><div id="firstFollowupFields" class="row g-3"' + (id ? ' hidden' : '') + '><div class="col-md-5"><label class="form-label" for="firstFollowupType">Touchpoint</label><select class="form-select" id="firstFollowupType">' + options(EQ.CONFIG.options.followupTypes, 'Call') + '</select></div><div class="col-md-7"><label class="form-label" for="firstFollowupAt">Date and time</label><input class="form-control" type="datetime-local" id="firstFollowupAt" value="' + defaults() + '"></div><div class="col-12"><label class="form-label" for="firstFollowupNotes">Reminder note</label><input class="form-control" type="text" id="firstFollowupNotes" placeholder="e.g. Introduce yourself and confirm their preferred location"></div></div></section>' +
      '<div class="form-bottom-actions"><a class="btn btn-light" href="' + (id ? 'lead-detail.html?id=' + encodeURIComponent(id) : 'leads.html') + '">Cancel</a><button class="btn btn-primary" id="saveLeadButton" type="submit">' + EQ.icon('check-lg') + (id ? 'Save changes' : 'Save lead') + '</button></div>' +
      '</div><aside class="stack-16 lead-form-aside"><section class="card-panel score-preview-card"><div class="section-heading"><div><h2 class="section-title">Score preview</h2><p class="section-subtitle">Updates as you complete the lead profile.</p></div><span class="preview-live-dot" title="Live preview"></span></div><div id="scorePreview"></div><div class="preview-disclaimer"><span>' + EQ.icon('info-circle-fill') + '</span><p>' + 'The trained model in the backend is the only source of lead scores. If it is unavailable, no score is shown.' + '</p></div></section><section class="card-panel"><div class="section-heading"><div><h2 class="section-title">Helpful reminders</h2><p class="section-subtitle">Better lead data means more useful prioritization.</p></div></div><ul class="form-tips"><li><span>1</span><p>Use a real phone or email so your team can follow up.</p></li><li><span>2</span><p>Set the budget ceiling, not just the starting price.</p></li><li><span>3</span><p>Pick the buyer’s actual timeline, even if it’s still tentative.</p></li></ul></section></aside></div></form>';

    var scheduleSwitch = document.getElementById('scheduleFirst');
    scheduleSwitch.addEventListener('change', function () { document.getElementById('firstFollowupFields').hidden = !this.checked; });
    var statusSelect = document.getElementById('leadStatus');
    var lostReasonWrap = document.getElementById('lostReasonWrap');
    function syncLostReason() { lostReasonWrap.hidden = statusSelect.value !== 'Closed Lost'; }
    statusSelect.addEventListener('change', syncLostReason);
    syncLostReason();
    var form = document.getElementById('leadForm');
    form.addEventListener('input', U.debounce(updatePreview, 80));
    form.addEventListener('change', updatePreview);
    form.addEventListener('submit', save);
    updatePreview();
  }
  function field(name) { var el = host.querySelector('[name="' + name + '"]'); return el ? el.value.trim() : ''; }
  function updatePreview() {
    var lead = { name: field('name'), email: field('email'), phone: field('phone'), source: field('source'), propertyType: field('propertyType'), budgetMax: Number(field('budgetMax')) || 0, budgetMin: Number(field('budgetMin')) || 0, purpose: field('purpose'), timeline: field('timeline'), followupsDone: existing ? existing.followupsDone : 0, lastContactAt: existing ? existing.lastContactAt : null };
    var container = document.getElementById('scorePreview');
    if (!container) return;
    var requestId = ++previewRequest;
    container.innerHTML = '<div class="score-loading"><span class="spinner-border spinner-border-sm"></span> Updating score preview...</div>';
    EQ.api.predictLead(lead).then(function (prediction) {
      if (requestId !== previewRequest || !document.getElementById('scorePreview')) return;
      paintPreview(prediction);
    }).catch(function (error) {
      if (requestId !== previewRequest || !document.getElementById('scorePreview')) return;
      paintUnavailable(error && error.message ? error.message : 'The backend model could not score this lead.');
    });
  }
  function paintPreview(prediction) {
    var container = document.getElementById('scorePreview');
    if (!container) return;
    container.innerHTML = '<div class="lead-score-panel mb-3">' + U.scoreRing(prediction.score, { size: 95, stroke: 8 }) + '<div class="score-panel-copy"><div class="eyebrow">Model conversion probability</div><strong>' + U.formatPercent(prediction.probability * 100, 1) + '</strong><p>Scored by the configured backend model.</p>' + U.tempBadge(prediction.temperature) + '</div></div>';
  }
  function paintUnavailable(message) {
    var container = document.getElementById('scorePreview');
    if (!container) return;
    container.innerHTML = '<div class="alert alert-warning mb-0" role="status">No score was produced. ' + U.esc(message) + '</div>';
  }
  function save(event) {
    event.preventDefault();
    var name = field('name'), phone = field('phone'), email = field('email');
    var budgetMin = Number(field('budgetMin')) || 0, budgetMax = Number(field('budgetMax')) || 0;
    if (!name) return U.toast('Please enter the lead’s name.', 'warning');
    if (!phone && !email) return U.toast('Enter a phone number or email address so the team can contact this lead.', 'warning');
    if (email && !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email)) return U.toast('Please enter a valid email address.', 'warning');
    if (!field('source') || !field('propertyType') || !field('purpose') || !field('timeline') || !field('location') || !budgetMax) return U.toast('Complete all required property and budget fields.', 'warning');
    if (budgetMin && budgetMin > budgetMax) return U.toast('The “Budget from” value must be less than or equal to “Budget up to”.', 'warning');
    if (document.getElementById('scheduleFirst').checked && !document.getElementById('firstFollowupAt').value) return U.toast('Choose a date and time for the follow-up, or switch the reminder off.', 'warning');
    var payload = {
      name: name, phone: phone, email: email, source: field('source'), propertyType: field('propertyType'),
      propertyTitle: field('propertyTitle') || field('propertyType') + ' · ' + field('location'), location: field('location'),
      budgetMin: budgetMin, budgetMax: budgetMax, purpose: field('purpose'), timeline: field('timeline'),
      status: field('status') || 'New', notes: field('notes'), requiredSize: field('requiredSize') || null,
      requiredBedrooms: field('requiredBedrooms') || null, financingReadiness: field('financingReadiness') || 'Unknown',
      preferredContactTime: field('preferredContactTime'), outcome: field('outcome'),
      campaignId: field('campaignId') || null,
      lostReason: field('status') === 'Closed Lost' ? field('lostReason') : ''
    };
    if (user.role === 'admin') payload.agentId = field('agentId');
    var button = document.getElementById('saveLeadButton');
    U.setLoading(button, true, id ? 'Saving changes...' : 'Saving lead...');
    var followupError = '';
    function doSave(allowDuplicate) {
      var attempt = allowDuplicate ? Object.assign({}, payload, { allowDuplicate: true }) : payload;
      return id ? EQ.api.updateLead(id, attempt) : EQ.api.saveLead(attempt);
    }
    var saving = doSave(false).catch(function (err) {
      if (!/already exists/.test(err.message || '')) throw err;
      var proceed = window.confirm(err.message + '\n\nCreate it anyway?');
      if (!proceed) { U.setLoading(button, false); throw err; }
      return doSave(true);
    });
    saving.then(function (lead) {
      var isChecked = document.getElementById('scheduleFirst').checked;
      if (!isChecked) return lead;
      var dueAt = document.getElementById('firstFollowupAt').value;
      return EQ.api.createFollowup({ leadId: lead.id, agentId: user.role === 'admin' ? (payload.agentId || lead.agentId) : user.id, type: document.getElementById('firstFollowupType').value, dueAt: new Date(dueAt).toISOString(), notes: document.getElementById('firstFollowupNotes').value.trim() || 'First follow-up for this lead.' }).then(function () { return lead; }).catch(function (err) { followupError = err.message || 'The follow-up could not be scheduled.'; return lead; });
    }).then(function (lead) {
      U.toast(followupError ? 'Lead saved; reminder not scheduled: ' + followupError : (id ? 'Lead details updated.' : 'Lead added to your pipeline.'), followupError ? 'warning' : 'success');
      window.location.href = 'lead-detail.html?id=' + encodeURIComponent(lead.id);
    }).catch(function (err) {
      U.setLoading(button, false);
      U.toast(err.message || 'Unable to save this lead.', 'danger');
    });
  }

  EQ.app.ready.then(function () {
    return Promise.all([
      id ? EQ.api.getLead(id) : Promise.resolve(null),
      EQ.api.getUsers(),
      EQ.api.getCampaigns({}).catch(function () { return []; })
    ]);
  }).then(function (result) {
    existing = result[0];
    if (id && !existing) throw new Error('This lead could not be found.');
    if (id && user.role !== 'admin' && existing.agentId !== user.id) throw new Error('You can only edit leads assigned to your account.');
    agents = result[1].filter(function (u) { return u.role === 'agent' && u.active !== false; });
    if (!agents.length) agents = [{ id: user.id, name: user.name }];
    campaigns = Array.isArray(result[2]) ? result[2] : (result[2] && result[2].items) || [];
    render();
  }).catch(function (err) {
    host.innerHTML = '<div class="card-panel">' + U.emptyState({ icon: 'exclamation-triangle-fill', title: 'Lead form could not load', text: err.message }) + '<div class="text-center"><a class="btn btn-light btn-sm" href="leads.html">Back to leads</a></div></div>';
  });
})();
