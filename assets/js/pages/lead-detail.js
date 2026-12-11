/* EstateIQ lead profile, score explanation, activity and follow-up actions */
(function () {
  'use strict';
  var EQ = window.EQ, U = EQ.utils, host = EQ.app.content(), user = EQ.app.user();
  var id = U.param('id'), lead = null, activities = [], followups = [], users = [], plans = [];
  var matching = { status: 'no_match', items: [], alternatives: [], matches: [], message: 'No matching properties checked yet.' }, deals = [];

  function ownerName(id) { var u = users.find(function (x) { return x.id === id; }); return u ? u.name : 'Unassigned'; }
  function activityIcon(type) {
    if (type === 'payment_received') return ['cash-coin', 'green'];
    if (type.indexOf('followup') === 0 || type === 'followup_scheduled') return ['calendar-check-fill', 'orange'];
    if (type === 'deal_won') return ['trophy-fill', 'purple'];
    if (type === 'lead_created') return ['person-plus-fill', ''];
    return ['pencil-square', ''];
  }
  function timelineRow(item) {
    var data = activityIcon(item.type);
    return '<div class="timeline-item"><span class="timeline-marker ' + data[1] + '"></span><div class="timeline-content"><strong>' + U.esc(item.text) + '</strong><p>' + U.esc(ownerName(item.agentId)) + '</p><small>' + U.esc(U.formatDateTime(item.at)) + ' · ' + U.esc(U.relativeTime(item.at)) + '</small></div></div>';
  }
  function scheduledItem(f) {
    var cls = f.type === 'WhatsApp' ? 'whatsapp' : f.type === 'Site Visit' ? 'site' : f.type === 'Meeting' ? 'meeting' : '';
    return '<div class="followup-item"><span class="followup-type-icon ' + cls + '">' + EQ.icon(U.followupIcon(f.type)) + '</span><div class="followup-body"><div class="followup-title">' + U.esc(f.type) + ' · ' + U.esc(U.formatDateTime(f.dueAt)) + '</div><div class="followup-sub">' + U.esc(f.notes || 'No reminder note added.') + '</div></div><div class="followup-side">' + U.followupBadge(f) + '<button class="btn btn-light btn-sm" type="button" data-complete="' + U.esc(f.id) + '">Complete</button></div></div>';
  }
  function matchingPanel() {
    var rows = (matching.matches || []).slice();
    var linkedDeal = deals.find(function (x) { return x.leadId === id; });
    var statusLabel = matching.status === 'exact_match' ? 'Exact match' : matching.status === 'alternatives' ? 'Alternatives' : matching.status === 'no_match' ? 'No match' : matching.status === 'error' ? 'Matching unavailable' : 'Checking';
    var body = rows.length ? rows.map(function (m) {
      var prop = m.property || {}; var propertyTitle = m.propertyTitle || prop.propertyTitle || prop.title || 'Property';
      var image = prop.imageUrl || U.propertyImage(prop.propertyType);
      var reasons = (m.matchingReasons || []).map(function (x) { return '<li>' + U.esc(x) + '</li>'; }).join('');
      var unmet = (m.unmetRequirements || []).map(function (x) { return '<li>' + U.esc(x) + '</li>'; }).join('');
      return '<article class="card-panel mb-16"><div class="content-grid grid-2"><div><div class="property-cell"><img class="property-thumb" src="' + U.esc(image) + '" alt="" loading="lazy"><span class="property-copy"><strong>' + U.esc(propertyTitle) + '</strong><small>' + U.esc(prop.location || '') + ' · ' + U.esc(prop.propertyType || '') + '</small></span></div><p class="mt-3 mb-1"><strong>' + U.formatCurrency(prop.price || 0, true) + '</strong></p><p class="field-help">' + (prop.size != null ? U.esc(prop.size + ' ' + (prop.sizeUnit || 'sqft')) : 'Size not recorded') + (prop.bedrooms != null ? ' · ' + U.esc(prop.bedrooms) + ' bedrooms' : '') + '</p></div>' +
        '<div><div class="d-flex justify-content-between align-items-start"><div><span class="pill pill-blue">' + (m.matchType === 'alternative' ? 'Alternative' : 'Exact') + '</span><h3 class="section-title mt-2">Match ' + Number(m.matchScore || 0) + '%</h3></div></div><p class="section-subtitle">Matching percentage is separate from the lead score.</p>' + (reasons ? '<strong class="small">Matching reasons</strong><ul class="small">' + reasons + '</ul>' : '') + (unmet ? '<strong class="small">Unmet requirements</strong><ul class="small text-muted">' + unmet + '</ul>' : '') + '<div class="d-flex flex-wrap gap-2"><button class="btn btn-outline-primary btn-sm" type="button" data-schedule-visit="' + U.esc(m.propertyId || prop.id || '') + '" data-property-title="' + U.esc(propertyTitle) + '">Schedule Site Visit</button><button class="btn btn-primary btn-sm" type="button" data-create-booking="' + U.esc(m.propertyId || prop.id || '') + '" data-agreed-price="' + U.esc(prop.price || 0) + '">Create Booking</button></div></div></div></article>';
    }).join('') : U.emptyState({ icon: 'house-door-fill', title: matching.status === 'no_match' ? 'No matching property' : matching.status === 'error' ? 'Matching unavailable' : 'No recommendations', text: matching.message || 'No available property currently satisfies these requirements.' });
    var booking = linkedDeal ? '<article class="card-panel mb-16"><div class="section-heading"><div><h3 class="section-title">Booking / Deal</h3><p class="section-subtitle">Selected property and agreed terms</p></div><span class="pill pill-green">' + U.esc(linkedDeal.stage || 'Booking') + '</span></div><div class="info-list mb-3"><div class="info-row"><span>Property ID</span><strong>' + U.esc(linkedDeal.propertyId) + '</strong></div><div class="info-row"><span>Created</span><strong>' + U.esc(U.formatDateTime(linkedDeal.createdAt)) + '</strong></div></div><form id="dealEditForm"><input type="hidden" id="dealEditId" value="' + U.esc(linkedDeal.id) + '"><div class="row g-3"><div class="col-md-4"><label class="form-label" for="dealStage">Deal stage</label><select class="form-select" id="dealStage">' + ['Negotiation', 'Booking', 'Closed Won', 'Closed Lost'].map(function (s) { return '<option value="' + s + '"' + (s === (linkedDeal.stage || 'Booking') ? ' selected' : '') + '>' + s + '</option>'; }).join('') + '</select></div><div class="col-md-4"><label class="form-label" for="dealAgreedPrice">Agreed price (PKR)</label><input class="form-control" id="dealAgreedPrice" type="number" min="0" step="1" required value="' + U.esc(linkedDeal.agreedPrice || 0) + '"></div><div class="col-md-4"><label class="form-label" for="dealBookingAmount">Booking amount (PKR)</label><input class="form-control" id="dealBookingAmount" type="number" min="0" step="1" value="' + U.esc(linkedDeal.bookingAmount || 0) + '"></div><div class="col-12"><label class="form-label" for="dealNotes">Deal notes</label><textarea class="form-control" id="dealNotes" rows="2">' + U.esc(linkedDeal.notes || '') + '</textarea></div></div><button class="btn btn-primary btn-sm mt-3" type="submit">Save Deal</button></form></article>' : '';
    return '<section class="card-panel mb-16"><div class="section-heading"><div><h2 class="section-title">Property recommendations</h2><p class="section-subtitle">Available inventory ranked by budget, location, type, size and bedrooms.</p></div><span class="pill ' + (matching.status === 'exact_match' ? 'pill-green' : matching.status === 'alternatives' ? 'pill-orange' : 'pill-gray') + '">' + statusLabel + '</span></div><p class="field-help mb-3">' + U.esc(matching.message || '') + '</p>' + booking + body + '</section>';
  }
  function quickLogPanel() {
    var results = ['Interested', 'Not Interested', 'No Answer', 'Left Message', 'Callback Scheduled', 'Message Sent'];
    return '<section class="card-panel mb-16" id="quickLogPanel"><div class="section-heading"><div><h2 class="section-title">Quick log</h2><p class="section-subtitle">Record the outcome of a call or message in one tap — no forms, no modal.</p></div><span class="pill pill-gray">' + EQ.icon('clock-history') + 'Last contact ' + (lead.lastContactAt ? U.esc(U.relativeTime(lead.lastContactAt)) : 'not yet') + '</span></div><div class="row g-3 align-items-end"><div class="col-md-3"><label class="form-label" for="quickLogChannel">Channel</label><select class="form-select" id="quickLogChannel">' + EQ.CONFIG.options.followupTypes.map(function (x) { return '<option' + (x === 'Call' ? ' selected' : '') + '>' + U.esc(x) + '</option>'; }).join('') + '</select></div><div class="col-md-3"><label class="form-label" for="quickLogResult">Outcome</label><select class="form-select" id="quickLogResult">' + results.map(function (x) { return '<option>' + U.esc(x) + '</option>'; }).join('') + '</select></div><div class="col-md-4"><label class="form-label" for="quickLogNote">Note (optional)</label><input class="form-control" id="quickLogNote" type="text" placeholder="e.g. Wants a site visit on Friday"></div><div class="col-md-2"><button class="btn btn-primary w-100" id="quickLogSubmit" type="button">Log contact</button></div></div></section>';
  }
  function render() {
    var done = followups.filter(function (f) { return f.status === 'Completed'; }).length;
    var pending = followups.filter(function (f) { return f.status !== 'Completed'; }).sort(function (a, b) { return new Date(a.dueAt) - new Date(b.dueAt); });
    var topFactors = (lead.factors || []).slice().sort(function (a, b) { return Math.abs(b.impact) - Math.abs(a.impact); });
    var canEdit = user.role === 'admin' || user.id === lead.agentId;
    var linkedPlan = plans.find(function (p) { return p.leadId === lead.id; });
    var phoneLink = String(lead.phone || '').replace(/[^\d+]/g, '');
    EQ.app.setHeading(lead.name, lead.propertyTitle + ' · ' + lead.location, 'Lead');
    EQ.app.setActions((lead.phone ? '<a class="btn btn-outline-success" href="' + U.esc(U.whatsappLink(lead.phone, 'Hello ' + lead.name + ', this is the EstateIQ team about your property search.')) + '" target="_blank" rel="noopener">' + EQ.icon('whatsapp') + 'WhatsApp</a>' : '') + '<button class="btn btn-outline-primary" type="button" data-quick-log>' + EQ.icon('clock-history') + 'Quick log</button><button class="btn btn-outline-primary" type="button" data-open-schedule>' + EQ.icon('calendar-event-fill') + 'Schedule follow-up</button>' + (canEdit ? '<a class="btn btn-primary" href="lead-form.html?id=' + encodeURIComponent(lead.id) + '">' + EQ.icon('pencil-square') + 'Edit lead</a>' : ''));

    host.innerHTML = '<div class="content-grid lead-detail-top grid-2 mb-16"><section class="card-panel"><div class="lead-profile-head">' + U.avatar(lead.name, lead.id, 'lg') + '<div class="lead-profile-meta"><strong>' + U.esc(lead.name) + '</strong><small>Added ' + U.esc(U.formatDate(lead.createdAt)) + ' · Owned by ' + U.esc(ownerName(lead.agentId)) + '</small><div class="lead-contact-row">' + (lead.phone ? '<a class="lead-contact-item" href="tel:' + U.esc(phoneLink) + '">' + EQ.icon('telephone-fill') + U.esc(lead.phone) + '</a>' : '') + (lead.email ? '<a class="lead-contact-item" href="mailto:' + U.esc(lead.email) + '">' + EQ.icon('envelope-fill') + U.esc(lead.email) + '</a>' : '') + (!lead.email && !lead.phone ? '<span class="lead-contact-item">No contact details</span>' : '') + '</div></div><div class="ms-auto d-flex flex-column align-items-end gap-2">' + U.statusBadge(lead.status) + U.tempBadge(lead.temperature) + '</div></div><hr class="soft-divider"><div class="lead-quick-stats"><div><span>Budget range</span><strong>' + U.formatBudget(lead.budgetMin, lead.budgetMax) + '</strong></div><div><span>Timeline</span><strong>' + U.esc(lead.timeline) + '</strong></div><div><span>Follow-ups done</span><strong>' + done + ' completed</strong></div></div></section>' +
      '<section class="card-panel"><div class="section-heading"><div><h2 class="section-title">Conversion signal</h2><p class="section-subtitle">Score preview from the current lead profile</p></div><span class="pill pill-blue">' + EQ.icon('stars') + 'Model ' + U.esc(lead.modelVersion || 'mock') + '</span></div><div class="lead-score-panel mb-3">' + U.scoreRing(lead.score, { size: 104, stroke: 9 }) + '<div class="score-panel-copy"><div class="eyebrow">Estimated conversion chance</div><strong>' + U.formatPercent((Number(lead.probability) || 0) * 100, 1) + '</strong><p>Score ' + lead.score + ' / 100 · ' + U.esc(lead.temperature) + ' priority</p>' + U.tempBadge(lead.temperature) + '</div></div><div class="factor-heading-row"><span>Top signals</span><span>Impact</span></div><div class="score-factor-list">' + (topFactors.length ? topFactors.slice(0, 5).map(function (f) { return '<div class="score-factor"><span>' + U.esc(f.label) + '<small class="factor-value"> · ' + U.esc(f.value) + '</small></span><strong class="factor-impact ' + (f.impact >= 0 ? 'positive' : 'negative') + '">' + (f.impact > 0 ? '+' : '') + Number(f.impact).toFixed(2) + '</strong></div>'; }).join('') : '<span class="field-help">No model factors are available yet.</span>') + '</div></section></div>' +
      quickLogPanel() +
      matchingPanel() +
      '<div class="content-grid grid-2 mb-16"><div class="stack-16"><section class="card-panel"><div class="section-heading"><div><h2 class="section-title">Property preferences</h2><p class="section-subtitle">What this prospect is looking for</p></div><span class="pill pill-blue">' + EQ.icon('geo-alt-fill') + U.esc(lead.location) + '</span></div><div class="detail-property"><img src="' + U.propertyImage(lead.propertyType) + '" alt="' + U.esc(lead.propertyType) + '" class="detail-property-image"><div class="detail-property-info"><div class="eyebrow">' + U.esc(lead.purpose) + ' · ' + U.esc(lead.propertyType) + '</div><strong>' + U.esc(lead.propertyTitle) + '</strong><p>' + EQ.icon('geo-alt-fill') + ' ' + U.esc(lead.location) + '</p><div class="detail-property-chips"><span>' + EQ.icon('cash-stack') + ' ' + U.formatBudget(lead.budgetMin, lead.budgetMax) + '</span><span>' + EQ.icon('clock') + ' ' + U.esc(lead.timeline) + '</span><span>' + EQ.icon('diagram-3-fill') + ' ' + U.esc(lead.source) + '</span></div></div></div></section>' +
      '<section class="card-panel"><div class="section-heading"><div><h2 class="section-title">Team notes</h2><p class="section-subtitle">Context recorded about this lead</p></div><a class="section-link" href="lead-form.html?id=' + encodeURIComponent(lead.id) + '">Edit notes ' + EQ.icon('pencil-square') + '</a></div><p class="lead-notes-text">' + U.esc(lead.notes || 'No notes have been added for this lead yet.') + '</p></section>' +
      (linkedPlan ? '<section class="card-panel"><div class="section-heading"><div><h2 class="section-title">Installment plan</h2><p class="section-subtitle">Linked payment plan for this opportunity</p></div><a class="section-link" href="payments.html">Open payments ' + EQ.icon('arrow-right') + '</a></div><div class="linked-plan-row"><span class="activity-icon payment">' + EQ.icon('wallet2') + '</span><div><strong>' + U.esc(linkedPlan.propertyTitle) + '</strong><small>' + U.esc(linkedPlan.installmentsCount) + ' ' + U.esc(linkedPlan.frequency.toLowerCase()) + ' installments · ' + U.esc(linkedPlan.status) + '</small></div><b>' + U.formatCurrency(linkedPlan.totalAmount, true) + '</b></div></section>' : '') +
      '</div><div class="stack-16"><section class="card-panel"><div class="section-heading"><div><h2 class="section-title">Pipeline stage</h2><p class="section-subtitle">Move the lead forward as the conversation progresses.</p></div></div><label class="form-label" for="detailStatus">Current stage</label><select class="form-select" id="detailStatus"' + (!canEdit ? ' disabled' : '') + '>' + EQ.CONFIG.options.statuses.map(function (s) { return '<option value="' + U.esc(s) + '"' + (lead.status === s ? ' selected' : '') + '>' + U.esc(s) + '</option>'; }).join('') + '</select><div class="info-list mt-3"><div class="info-row"><span>Lead source</span><strong>' + U.esc(lead.source) + '</strong></div><div class="info-row"><span>Last contact</span><strong>' + (lead.lastContactAt ? U.esc(U.relativeTime(lead.lastContactAt)) : 'Not contacted yet') + '</strong></div><div class="info-row"><span>Last updated</span><strong>' + U.esc(U.formatDate(lead.updatedAt)) + '</strong></div></div></section>' +
      '<section class="card-panel"><div class="section-heading"><div><h2 class="section-title">Upcoming follow-ups</h2><p class="section-subtitle">Keep this opportunity moving</p></div><button class="icon-button" type="button" data-open-schedule title="Schedule follow-up">' + EQ.icon('plus-lg') + '</button></div>' + (pending.length ? pending.map(scheduledItem).join('') : U.emptyState({ icon: 'calendar-check-fill', title: 'No follow-up planned', text: 'Schedule a next touchpoint to keep this lead warm.' })) + '</section>' +
      '<section class="card-panel"><div class="section-heading"><div><h2 class="section-title">Lead details</h2><p class="section-subtitle">CRM record information</p></div></div><div class="info-list"><div class="info-row"><span>Assigned to</span><strong>' + U.esc(ownerName(lead.agentId)) + '</strong></div><div class="info-row"><span>Purpose</span><strong>' + U.esc(lead.purpose) + '</strong></div><div class="info-row"><span>Property type</span><strong>' + U.esc(lead.propertyType) + '</strong></div><div class="info-row"><span>Required size</span><strong>' + (lead.requiredSize != null && lead.requiredSize !== '' ? U.esc(lead.requiredSize) : 'Not specified') + '</strong></div><div class="info-row"><span>Required bedrooms</span><strong>' + (lead.requiredBedrooms != null && lead.requiredBedrooms !== '' ? U.esc(lead.requiredBedrooms) : 'Not specified') + '</strong></div><div class="info-row"><span>Financing readiness</span><strong>' + U.esc(lead.financingReadiness || 'Unknown') + '</strong></div><div class="info-row"><span>Preferred contact time</span><strong>' + U.esc(lead.preferredContactTime || 'Not specified') + '</strong></div><div class="info-row"><span>Outcome</span><strong>' + U.esc(lead.outcome || 'Not specified') + '</strong></div>' + (lead.lostReason ? '<div class="info-row"><span>Lost reason</span><strong>' + U.esc(lead.lostReason) + '</strong></div>' : '') + '<div class="info-row"><span>Created</span><strong>' + U.esc(U.formatDateTime(lead.createdAt)) + '</strong></div></div></section></div></div>' +
      '<section class="card-panel"><div class="section-heading"><div><h2 class="section-title">Activity timeline</h2><p class="section-subtitle">A complete history of conversations and changes.</p></div><span class="pill pill-gray">' + activities.length + ' events</span></div>' + (activities.length ? '<div class="timeline">' + activities.map(timelineRow).join('') + '</div>' : U.emptyState({ icon: 'clock-history', title: 'No activity yet', text: 'Lead updates, follow-ups and payments will be recorded here.' })) + '</section>' +
      '<div class="detail-danger-zone">' + (canEdit ? '<button class="btn btn-light btn-sm text-danger" type="button" data-delete-lead>' + EQ.icon('trash3-fill') + 'Delete this lead</button>' : '') + '<span>Record created ' + U.esc(U.formatDate(lead.createdAt)) + '</span></div>' +
      '<div class="modal fade" id="bookingModal" tabindex="-1" aria-hidden="true"><div class="modal-dialog modal-dialog-centered"><div class="modal-content"><form id="bookingForm"><div class="modal-header"><div><h5 class="modal-title">Create Booking</h5><div class="field-help">Set selected property and agreed terms.</div></div><button type="button" class="btn-close" data-bs-dismiss="modal" aria-label="Close"></button></div><div class="modal-body"><input type="hidden" id="bookingPropertyId"><div class="row g-3"><div class="col-12"><label class="form-label" for="bookingAgreedPrice">Agreed price (PKR)</label><input class="form-control" id="bookingAgreedPrice" type="number" min="0" step="1" required></div><div class="col-12"><label class="form-label" for="bookingAmount">Booking amount (PKR)</label><input class="form-control" id="bookingAmount" type="number" min="0" step="1" value="0"></div><div class="col-12"><label class="form-label" for="bookingNotes">Notes</label><textarea class="form-control" id="bookingNotes" rows="3"></textarea></div></div></div><div class="modal-footer"><button type="button" class="btn btn-light" data-bs-dismiss="modal">Cancel</button><button type="submit" class="btn btn-primary" id="bookingSubmit">Create Booking</button></div></form></div></div></div>' +
      '<div class="modal fade" id="scheduleModal" tabindex="-1" aria-hidden="true"><div class="modal-dialog modal-dialog-centered"><div class="modal-content"><form id="detailFollowupForm">' + '<div class="modal-header"><div><h5 class="modal-title">Schedule a follow-up</h5><div class="field-help">Add the next touchpoint for ' + U.esc(lead.name) + '.</div></div><button type="button" class="btn-close" data-bs-dismiss="modal" aria-label="Close"></button></div><div class="modal-body"><div class="row g-3"><div class="col-sm-6"><label class="form-label" for="detailFollowupType">Touchpoint</label><select class="form-select" id="detailFollowupType">' + EQ.CONFIG.options.followupTypes.map(function (x) { return '<option>' + U.esc(x) + '</option>'; }).join('') + '</select></div><div class="col-sm-6"><label class="form-label" for="detailFollowupDate">Date and time</label><input class="form-control" id="detailFollowupDate" type="datetime-local" required></div><div class="col-12"><label class="form-label" for="detailFollowupNote">Reminder note</label><textarea class="form-control" id="detailFollowupNote" rows="3" placeholder="What should happen in the next conversation?"></textarea></div></div></div><div class="modal-footer"><button type="button" class="btn btn-light" data-bs-dismiss="modal">Cancel</button><button class="btn btn-primary" id="scheduleSubmit" type="submit">' + EQ.icon('calendar-event-fill') + 'Schedule reminder</button></div></form></div></div></div>' +
      '<div class="modal fade" id="completeModal" tabindex="-1" aria-hidden="true"><div class="modal-dialog modal-dialog-centered"><div class="modal-content"><form id="completeFollowupForm"><div class="modal-header"><div><h5 class="modal-title">Complete follow-up</h5><div class="field-help" id="completeFollowupLabel"></div></div><button type="button" class="btn-close" data-bs-dismiss="modal" aria-label="Close"></button></div><div class="modal-body"><label class="form-label" for="followupOutcome">Outcome</label><input class="form-control mb-3" id="followupOutcome" type="text" value="Connected — discussed next steps" required><label class="form-label" for="customerResponse">Customer response</label><select class="form-select mb-3" id="customerResponse"><option value=""></option>' + EQ.CONFIG.options.followupResponses.map(function (x) { return '<option value="' + U.esc(x) + '">' + U.esc(x) + '</option>'; }).join('') + '</select><label class="form-label" for="followupOutcomeNotes">Notes</label><textarea class="form-control" id="followupOutcomeNotes" rows="3" placeholder="Add any helpful conversation notes..."></textarea></div><div class="modal-footer"><button type="button" class="btn btn-light" data-bs-dismiss="modal">Cancel</button><button class="btn btn-primary" id="completeSubmit" type="submit">Mark complete</button></div></form></div></div></div>';

    document.getElementById('detailStatus').addEventListener('change', function () {
      var select = this, oldStatus = lead.status;
      EQ.api.updateLead(lead.id, { status: select.value }).then(function (updated) { lead = updated; render(); U.toast('Lead moved to ' + updated.status + '.', 'success'); }).catch(function (err) { select.value = oldStatus; U.toast(err.message, 'danger'); });
    });
    U.qsa('[data-open-schedule]').forEach(function (btn) { btn.addEventListener('click', function () { openSchedule(); }); });
    var quickLogJump = document.querySelector('[data-quick-log]');
    if (quickLogJump) quickLogJump.addEventListener('click', function () {
      var panel = document.getElementById('quickLogPanel');
      if (panel) {
        panel.scrollIntoView({ behavior: 'smooth', block: 'center' });
        var first = document.getElementById('quickLogChannel');
        if (first) first.focus({ preventScroll: true });
      }
    });
    var quickLogButton = document.getElementById('quickLogSubmit');
    if (quickLogButton) quickLogButton.addEventListener('click', function () {
      var payload = {
        channel: document.getElementById('quickLogChannel').value,
        result: document.getElementById('quickLogResult').value,
        notes: document.getElementById('quickLogNote').value.trim()
      };
      U.setLoading(quickLogButton, true, 'Logging...');
      EQ.api.quickLogLead(lead.id, payload).then(function () {
        return reload();
      }).then(function () {
        U.toast(payload.channel + ' logged — ' + payload.result + '.', 'success');
      }).catch(function (err) {
        U.setLoading(quickLogButton, false);
        U.toast(err.message || 'The contact could not be logged.', 'danger');
      });
    });
    var scheduleModal = bootstrap.Modal.getOrCreateInstance(document.getElementById('scheduleModal'));
    function openSchedule() {
      var d = new Date(); d.setDate(d.getDate() + 1); d.setHours(10, 0, 0, 0);
      document.getElementById('detailFollowupDate').value = U.toDateTimeLocal(d);
      scheduleModal.show();
    }
    U.qsa('[data-schedule-visit]', host).forEach(function (button) { button.addEventListener('click', function () {
      document.getElementById('detailFollowupType').value = 'Site Visit';
      document.getElementById('detailFollowupNote').value = 'Site visit for recommended property' + (button.dataset.propertyTitle ? ': ' + button.dataset.propertyTitle : '');
      openSchedule();
    }); });
    var bookingModal = bootstrap.Modal.getOrCreateInstance(document.getElementById('bookingModal'));
    U.qsa('[data-create-booking]', host).forEach(function (button) { button.addEventListener('click', function () {
      var propertyId = button.dataset.createBooking; if (!propertyId) return;
      document.getElementById('bookingPropertyId').value = propertyId;
      document.getElementById('bookingAgreedPrice').value = Number(button.dataset.agreedPrice || 0);
      document.getElementById('bookingAmount').value = 0;
      document.getElementById('bookingNotes').value = '';
      bookingModal.show();
    }); });
    document.getElementById('bookingForm').addEventListener('submit', function (event) {
      event.preventDefault(); var button = document.getElementById('bookingSubmit');
      var agreedPrice = Number(document.getElementById('bookingAgreedPrice').value || 0);
      var bookingAmount = Number(document.getElementById('bookingAmount').value || 0);
      if (bookingAmount > agreedPrice) return U.toast('Booking amount cannot exceed agreed price.', 'warning');
      var propertyId = document.getElementById('bookingPropertyId').value; if (!propertyId) return;
      U.setLoading(button, true, 'Creating…');
      EQ.api.createDeal({ leadId: id, propertyId: propertyId, agreedPrice: agreedPrice, bookingAmount: bookingAmount, notes: document.getElementById('bookingNotes').value.trim() }).then(function () {
        bookingModal.hide(); U.toast('Booking created.', 'success'); return reload();
      }).catch(function (err) { U.setLoading(button, false); U.toast(err.message || 'Unable to create booking.', 'danger'); });
    });
    var dealEditForm = document.getElementById('dealEditForm');
    if (dealEditForm) dealEditForm.addEventListener('submit', function (event) {
      event.preventDefault(); var button = dealEditForm.querySelector('[type="submit"]');
      var agreedPrice = Number(document.getElementById('dealAgreedPrice').value || 0);
      var bookingAmount = Number(document.getElementById('dealBookingAmount').value || 0);
      if (bookingAmount > agreedPrice) return U.toast('Booking amount cannot exceed agreed price.', 'warning');
      U.setLoading(button, true, 'Saving…');
      EQ.api.updateDeal(document.getElementById('dealEditId').value, {
        stage: document.getElementById('dealStage').value, agreedPrice: agreedPrice, bookingAmount: bookingAmount,
        notes: document.getElementById('dealNotes').value.trim()
      }).then(function () { U.toast('Deal saved.', 'success'); return reload(); }).catch(function (err) { U.setLoading(button, false); U.toast(err.message || 'Unable to save Deal.', 'danger'); });
    });
    document.getElementById('detailFollowupForm').addEventListener('submit', function (event) {
      event.preventDefault();
      var button = document.getElementById('scheduleSubmit');
      U.setLoading(button, true, 'Scheduling...');
      EQ.api.createFollowup({ leadId: lead.id, agentId: user.role === 'admin' ? lead.agentId : user.id, type: document.getElementById('detailFollowupType').value, dueAt: new Date(document.getElementById('detailFollowupDate').value).toISOString(), notes: document.getElementById('detailFollowupNote').value.trim() }).then(function () {
        scheduleModal.hide(); U.toast('Follow-up scheduled.', 'success'); reload();
      }).catch(function (err) { U.setLoading(button, false); U.toast(err.message, 'danger'); });
    });
    var completeId = null, completeModal = bootstrap.Modal.getOrCreateInstance(document.getElementById('completeModal'));
    U.qsa('[data-complete]', host).forEach(function (button) { button.addEventListener('click', function () {
      var f = followups.find(function (x) { return x.id === button.dataset.complete; });
      if (!f) return;
      completeId = f.id;
      document.getElementById('completeFollowupLabel').textContent = f.type + ' · ' + U.formatDateTime(f.dueAt);
      document.getElementById('followupOutcome').value = 'Connected — discussed next steps';
      completeModal.show();
    }); });
    document.getElementById('completeFollowupForm').addEventListener('submit', function (event) {
      event.preventDefault();
      var button = document.getElementById('completeSubmit');
      U.setLoading(button, true, 'Saving outcome...');
      EQ.api.completeFollowup(completeId, { outcome: document.getElementById('followupOutcome').value.trim(), notes: document.getElementById('followupOutcomeNotes').value.trim(), customerResponse: document.getElementById('customerResponse').value }).then(function () { completeModal.hide(); U.toast('Follow-up marked complete.', 'success'); reload(); }).catch(function (err) { U.setLoading(button, false); U.toast(err.message, 'danger'); });
    });
    var deleteButton = U.qs('[data-delete-lead]', host);
    if (deleteButton) deleteButton.addEventListener('click', function () {
      U.confirm({ title: 'Delete this lead?', message: 'Leads with an installment plan or payment history cannot be deleted so financial records stay intact. Otherwise, this removes the lead and its follow-ups.', variant: 'danger', confirmText: 'Delete lead' }).then(function (ok) { if (!ok) return; EQ.api.deleteLead(lead.id).then(function () { U.toast('Lead deleted.', 'success'); window.location.href = 'leads.html'; }).catch(function (err) { U.toast(err.message, 'danger'); }); });
    });
  }
  function reload() {
    return Promise.all([
      EQ.api.getLead(id),
      EQ.api.getActivities({ leadId: id }),
      EQ.api.getFollowups({ leadId: id }),
      EQ.api.getUsers(),
      EQ.api.getPlans(),
      EQ.api.getMatches(id).catch(function (err) { return { status: 'error', items: [], alternatives: [], matches: [], message: err.message || 'Matching could not be checked.' }; }),
      EQ.api.getDeals().catch(function () { return []; })
    ]).then(function (r) {
      if (user.role !== 'admin' && r[0].agentId !== user.id) throw new Error('You do not have access to this lead.');
      lead = r[0]; activities = r[1]; followups = r[2]; users = r[3]; plans = r[4]; matching = r[5]; deals = r[6]; render();
    }).catch(function (err) { host.innerHTML = '<div class="card-panel">' + U.emptyState({ title: 'Could not load lead profile', text: err.message }) + '<div class="text-center"><a class="btn btn-light btn-sm" href="leads.html">Back to leads</a></div></div>'; });
  }
  if (!id) { host.innerHTML = '<div class="card-panel">' + U.emptyState({ title: 'Choose a lead', text: 'Open a lead from the pipeline to view its profile.' }) + '<div class="text-center"><a class="btn btn-primary btn-sm" href="leads.html">Open lead pipeline</a></div></div>'; }
  else reload();
})();
