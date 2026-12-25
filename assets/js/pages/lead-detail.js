/* EstateIQ lead profile, score explanation, activity and follow-up actions */
(function () {
  'use strict';
  var EQ = window.EQ, U = EQ.utils, host = EQ.app.content(), user = EQ.app.user();
  var id = U.param('id'), lead = null, activities = [], followups = [], users = [], plans = [];
  var matching = { status: 'no_match', items: [], alternatives: [], matches: [], message: 'No matching properties checked yet.' }, deals = [];
  // Phase 1 CRM state: unified timeline, consent, tags, per-lead tasks.
  var sections = [
    ['overview', 'Overview'], ['intelligence', 'Intelligence'], ['visits', 'Site visits'], ['messages', 'Communications'], ['calls', 'AI calls'], ['consent', 'Contact & consent'],
    ['matches', 'Matches & deals'], ['tasks', 'Tasks'], ['history', 'History']
  ];
  var section = U.param('section');
  if (!sections.some(item => item[0] === section)) section = 'overview';

  function selectSection(key) {
    section = key;
    if (key === 'calls') { EQ.webVoice(lead); EQ.aiPhone(lead); }
    else EQ.stopWebVoice();
    if (key === 'visits') loadVisits();
    if (key === 'calls') EQ.callPanel(lead, ownerName(lead.agentId), consents, reload);
    U.setParams({ section: key === 'overview' ? '' : key });
    host.querySelectorAll('[data-profile-section]').forEach(function (panel) {
      panel.hidden = panel.dataset.profileSection !== key;
    });
    if (key === 'messages') EQ.voicePanel(lead, reload);
    host.querySelectorAll('[data-profile-link]').forEach(function (button) {
      var active = button.dataset.profileLink === key;
      button.classList.toggle('active', active);
      button.setAttribute('aria-pressed', String(active));
    });
  }

  var communications = [], consents = [], leadTags = [], tasks = [];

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
    return '<section class="card-panel mb-16" id="quickLogPanel"><div class="section-heading"><div><h2 class="section-title">Quick log</h2></div><span class="pill pill-gray">' + EQ.icon('clock-history') + 'Last contact ' + (lead.lastContactAt ? U.esc(U.relativeTime(lead.lastContactAt)) : 'not yet') + '</span></div><div class="row g-3 align-items-end"><div class="col-md-3"><label class="form-label" for="quickLogChannel">Channel</label><select class="form-select" id="quickLogChannel">' + EQ.CONFIG.options.followupTypes.map(function (x) { return '<option' + (x === 'Call' ? ' selected' : '') + '>' + U.esc(x) + '</option>'; }).join('') + '</select></div><div class="col-md-3"><label class="form-label" for="quickLogResult">Outcome</label><select class="form-select" id="quickLogResult">' + results.map(function (x) { return '<option>' + U.esc(x) + '</option>'; }).join('') + '</select></div><div class="col-md-4"><label class="form-label" for="quickLogNote">Note (optional)</label><input class="form-control" id="quickLogNote" type="text" placeholder="e.g. Wants a site visit on Friday"></div><div class="col-md-2"><button class="btn btn-primary w-100" id="quickLogSubmit" type="button">Log contact</button></div></div></section>';
  }
  /* ---------- Phase 1 panels ---------- */

  function priorityPill(priority) {
    var map = { Urgent: 'pill-red', High: 'pill-orange', Normal: 'pill-blue', Low: 'pill-gray' };
    var cls = map[priority] || 'pill-gray';
    return '<span class="pill ' + cls + '">' + U.esc(priority || 'Normal') + '</span>';
  }

  function tagsPanel() {
    var all = (EQ.crm && EQ.crm.tags) || [];
    var chips = leadTags.map(function (t) {
      return '<span class="pill pill-blue" style="' + (t.color ? 'background:' + U.esc(t.color) + '22;color:' + U.esc(t.color) : '') + '">' +
        U.esc(t.name) + (user.role === 'admin' || user.id === lead.agentId ? ' <button type="button" class="btn-close btn-close-white" style="font-size:10px" data-detach-tag="' + U.esc(t.id) + '" aria-label="Remove tag"></button>' : '') + '</span>';
    }).join(' ');
    var available = all.filter(function (t) { return !leadTags.some(function (x) { return x.id === t.id; }); });
    var canAdd = (user.role === 'admin' || user.id === lead.agentId) && available.length;
    return '<section class="card-panel mb-16"><div class="section-heading"><div><h2 class="section-title">Tags</h2><p class="section-subsubtitle"></p><p class="section-subtitle">Segment this lead for lists and campaigns.</p></div></div>' +
      '<div class="d-flex flex-wrap gap-2 align-items-center">' + (chips || '<span class="text-muted small">No tags yet.</span>') +
      (canAdd ? '<select class="form-select form-select-sm" style="width:auto" id="tagAttachSelect"><option value="">Add tag…</option>' +
        available.map(function (t) { return '<option value="' + U.esc(t.id) + '">' + U.esc(t.name) + '</option>'; }).join('') + '</select>' : '') +
      (user.role === 'admin' ? '<button class="btn btn-light btn-sm" type="button" id="newTagButton">' + EQ.icon('plus-lg') + 'New tag</button>' : '') +
      '</div></section>';
  }

  function preferencesPanel() {
    var canEdit = user.role === 'admin' || user.id === lead.agentId;
    var channels = (EQ.crm && EQ.crm.options && EQ.crm.options.preferredChannels) || ['Call', 'WhatsApp', 'SMS', 'Email'];
    var languages = (EQ.crm && EQ.crm.options && EQ.crm.options.preferredLanguages) || ['English', 'Urdu', 'English/Urdu'];
    var priorities = (EQ.crm && EQ.crm.options && EQ.crm.options.priorities) || ['Low', 'Normal', 'High', 'Urgent'];
    var campaigns = (EQ.crm && EQ.crm.campaigns) || [];
    var latestByChannel = {};
    consents.forEach(function (c) { if (!latestByChannel[c.channel]) latestByChannel[c.channel] = c; });
    var consentRows = ['WhatsApp', 'SMS', 'Email', 'Call'].map(function (ch) {
      var c = latestByChannel[ch];
      var cls = !c ? 'pill-gray' : c.status === 'Granted' ? 'pill-green' : c.status === 'OptedOut' || c.status === 'Denied' ? 'pill-red' : 'pill-orange';
      return '<div class="info-row"><span>' + U.esc(ch) + '</span><strong><span class="pill ' + cls + '">' + U.esc(c ? c.status : 'Unknown') + '</span>' +
        (c ? ' <small class="text-muted">' + U.esc(U.relativeTime(c.recordedAt)) + '</small>' : '') + '</strong></div>';
    }).join('');
    return '<section class="card-panel mb-16"><div class="section-heading"><div><h2 class="section-title">Contact preferences & consent</h2><p class="section-subtitle">A denial or opt-out blocks outbound messages and drafts. Granting consent clears the contact block.</p></div>' +
      (lead.doNotContact ? '<span class="pill pill-red">' + EQ.icon('ban-fill') + 'Do not contact</span>' : '<span class="pill pill-gray">Check channel consent</span>') + '</div>' +
      '<div class="row g-3 mb-3"><div class="col-md-3"><label class="form-label" for="prefChannel">Preferred channel</label><select class="form-select" id="prefChannel"' + (!canEdit ? ' disabled' : '') + '><option value="">Not set</option>' +
      channels.map(function (x) { return '<option' + (lead.preferredChannel === x ? ' selected' : '') + '>' + U.esc(x) + '</option>'; }).join('') + '</select></div>' +
      '<div class="col-md-3"><label class="form-label" for="prefLanguage">Language</label><select class="form-select" id="prefLanguage"' + (!canEdit ? ' disabled' : '') + '><option value="">Not set</option>' +
      languages.map(function (x) { return '<option' + (lead.preferredLanguage === x ? ' selected' : '') + '>' + U.esc(x) + '</option>'; }).join('') + '</select></div>' +
      '<div class="col-md-3"><label class="form-label" for="prefPriority">Priority</label><select class="form-select" id="prefPriority"' + (!canEdit ? ' disabled' : '') + '>' +
      priorities.map(function (x) { return '<option' + ((lead.priority || 'Normal') === x ? ' selected' : '') + '>' + U.esc(x) + '</option>'; }).join('') + '</select></div>' +
      '<div class="col-md-3"><label class="form-label" for="prefCampaign">Campaign</label><select class="form-select" id="prefCampaign"' + (!canEdit ? ' disabled' : '') + '><option value="">None</option>' +
      campaigns.map(function (c) { return '<option value="' + U.esc(c.id) + '"' + (lead.campaignId === c.id ? ' selected' : '') + '>' + U.esc(c.name) + '</option>'; }).join('') + '</select></div>' +
      '<div class="col-12"><label class="form-label" for="prefNextAction">Next action</label><input class="form-control" id="prefNextAction" type="text" maxlength="500" value="' + U.esc(lead.nextAction || '') + '" placeholder="e.g. Send brochure and confirm Saturday visit"' + (!canEdit ? ' disabled' : '') + '></div></div>' +
      '<div class="d-flex flex-wrap gap-2 mb-3">' + (canEdit ?
        '<div class="input-group" style="max-width:420px"><select class="form-select" id="consentChannel" aria-label="Consent channel">' + ['WhatsApp', 'SMS', 'Email', 'Call'].map(function (x) { return '<option>' + x + '</option>'; }).join('') + '</select>' +
        '<select class="form-select" id="consentStatus" aria-label="Consent status">' + ['Granted', 'Denied', 'OptedOut', 'Unknown'].map(function (x) { return '<option>' + x + '</option>'; }).join('') + '</select>' +
        '<button class="btn btn-outline-primary" type="button" id="recordConsentButton">Record consent</button></div>' : '') +
      (canEdit ? '<div class="form-check form-switch align-self-center"><input class="form-check-input" type="checkbox" role="switch" id="dncSwitch"' + (lead.doNotContact ? ' checked' : '') + '><label class="form-check-label" for="dncSwitch">Do not contact</label></div>' : '') +
      '</div><div class="info-list">' + consentRows + '</div></section>';
  }

  function taskItem(t) {
    var overdue = (t.status === 'Pending' || t.status === 'InProgress') && new Date(t.dueAt).getTime() < Date.now();
    var cls = t.status === 'Completed' ? 'whatsapp' : overdue ? 'site' : '';
    return '<div class="followup-item"><span class="followup-type-icon ' + cls + '">' + EQ.icon('list-check') + '</span>' +
      '<div class="followup-body"><div class="followup-title">' + U.esc(t.title) + ' ' + priorityPill(t.priority) +
      (overdue ? ' <span class="pill pill-red">Overdue</span>' : '') + '</div>' +
      '<div class="followup-sub">' + U.esc(t.type) + ' · due ' + U.esc(U.formatDateTime(t.dueAt)) + (t.notes ? ' · ' + U.esc(t.notes) : '') + '</div></div>' +
      '<div class="followup-side">' + (t.status === 'Completed' ? '<span class="pill pill-green">Completed</span>' :
        '<button class="btn btn-light btn-sm" type="button" data-task-complete="' + U.esc(t.id) + '">Complete</button>' +
        '<button class="btn btn-light btn-sm" type="button" data-task-delete="' + U.esc(t.id) + '" title="Delete">' + EQ.icon('trash3-fill') + '</button>') +
      '</div></div>';
  }

  function tasksPanel() {
    var open = tasks.filter(function (t) { return t.status === 'Pending' || t.status === 'InProgress'; })
      .sort(function (a, b) { return new Date(a.dueAt) - new Date(b.dueAt); });
    var doneTasks = tasks.filter(function (t) { return t.status === 'Completed'; }).length;
    return '<section class="card-panel mb-16"><div class="section-heading"><div><h2 class="section-title">Tasks</h2><p class="section-subtitle">General to-dos for this lead — separate from scheduled follow-ups.</p></div>' +
      '<div class="d-flex gap-2 align-items-center"><span class="pill pill-gray">' + doneTasks + ' done</span><button class="btn btn-primary btn-sm" type="button" data-open-task>' + EQ.icon('plus-lg') + 'Add task</button></div></div>' +
      (open.length ? open.map(taskItem).join('') : U.emptyState({ icon: 'list-check', title: 'No open tasks', text: 'Add a clear next step so nothing slips through.' })) + '</section>';
  }

  function draftReview(c) {
    var provider = (EQ.crm && EQ.crm.messaging || {})[c.channel];
    var recipient = c.channel === 'Email' ? lead.email : lead.phone;
    var consent = consents.find(item => item.channel === c.channel);
    var reason = '';
    if (lead.doNotContact) reason = 'Do not contact';
    else if (!consent || consent.status !== 'Granted') reason = 'Consent required';
    else if (!provider) reason = 'Provider unavailable';
    else if (!recipient) reason = 'Missing recipient';
    else if (!c.body) reason = 'Empty draft';
    return { provider: provider, recipient: recipient, updatedAt: c.updatedAt, reason: reason };
  }

  function communicationActions(c) {
    if (user.role !== 'admin' && user.id !== lead.agentId) return '';
    var reply = '';
    if (!lead.doNotContact && c.direction === 'Inbound' && (c.body || c.subject) &&
        ['Email', 'SMS', 'WhatsApp'].includes(c.channel)) {
      reply = '<button class="btn btn-outline-primary btn-sm" type="button" data-suggest="' +
        U.esc(c.id) + '">Suggest reply</button>';
    }
    if (c.provider === 'simulation') return '<a class="section-link" href="?id=' + encodeURIComponent(lead.id) +
      '&amp;section=calls">Review calls</a>';
    if (c.provider) return reply ? '<div class="comm-actions">' + reply + '</div>' : '';
    var send = '';
    if (c.status === 'Draft' && ['Email', 'SMS', 'WhatsApp'].includes(c.channel)) {
      var review = draftReview(c);
      send = review.reason ? '<small class="text-muted">' + review.reason + '</small>' :
        '<button class="btn btn-primary btn-sm" type="button" data-send="' + U.esc(c.id) + '">' +
        (review.provider === 'mock' ? 'Simulate send' : 'Send') + '</button>';
    }
    return '<div class="comm-actions">' + reply + send + '<button class="btn btn-light btn-sm" type="button" data-comm-delete="' +
      U.esc(c.id) + '" aria-label="Delete communication">' + EQ.icon('trash3-fill') + '</button></div>';
  }

  function deliveryBadge(c) {
    var colors = { Draft: 'orange', Queued: 'blue', Sent: 'blue', Delivered: 'green', Failed: 'red', Received: 'green' };
    if (c.channel === 'Call' && c.provider === 'twilio' && c.status === 'Draft') return '<span class="pill pill-blue">In progress</span>';
    return '<span class="pill pill-' + (colors[c.status] || 'gray') + '">' + U.esc(c.status) +
      (c.provider === 'mock' ? ' · Demo' : c.provider === 'simulation' ? ' · Simulation' : '') + '</span>';
  }

  function communicationsPanel() {
    return '<div id="voicePanel"></div><section class="card-panel mb-16"><div class="section-heading"><div><h2 class="section-title">Communications</h2><p class="section-subtitle">Review a saved draft before sending.</p></div>' +
      '<div class="section-heading-actions"><button class="btn btn-light btn-sm" type="button" id="simulateCall">Simulate AI call</button><button class="btn btn-primary btn-sm" type="button" data-open-comm data-draft' + (lead.doNotContact ? ' disabled' : '') + '>New draft</button><button class="btn btn-outline-primary btn-sm" type="button" data-open-comm>' + EQ.icon('chat-left-text-fill') + 'Log message</button></div></div>' +
      (communications.length ? '<div class="timeline">' + communications.map(function (c) {
        var icon = c.channel === 'WhatsApp' ? 'whatsapp' : c.channel === 'Email' ? 'envelope-fill' : c.channel === 'Call' ? 'telephone-fill' : c.channel === 'SMS' ? 'chat-dots-fill' : 'chat-left-text-fill';
        var dirCls = c.direction === 'Inbound' ? 'green' : c.direction === 'Internal' ? 'purple' : '';
        return '<div class="timeline-item"><span class="timeline-marker ' + dirCls + '"></span><div class="timeline-content">' +
          '<strong>' + EQ.icon(icon) + ' ' + U.esc(c.subject || c.channel + ' · ' + c.direction) + '</strong>' +
          '<p>' + U.esc(c.body || c.outcome || 'No message body recorded.') + '</p>' +
          '<small>' + U.esc(c.direction + ' · ' + c.channel) + ' ' + deliveryBadge(c) + ' · ' + U.esc(U.formatDateTime(c.occurredAt)) + '</small></div>' +
          communicationActions(c) +
          '</div>';
      }).join('') + '</div>' : U.emptyState({ icon: 'chat-left-text-fill', title: 'No communications yet', text: 'Log calls, WhatsApp messages and emails to build the timeline.' })) + '</section>';
  }

  var reviews = [], facts = [];
  var factFields = ['Budget', 'Location', 'Property', 'Language', 'Contact time', 'Timeline', 'Motivation', 'Objection', 'Commitment'];

  function transferControl() {
    if (user.role !== 'admin') return '';
    return '<form id="transferLead" class="d-flex flex-wrap gap-2 align-items-end mb-3">' +
      '<label class="form-label mb-0">Lead owner<select class="form-select" id="queueOwner">' +
      users.filter(function (person) { return person.role === 'agent'; }).map(function (person) {
        return '<option value="' + U.esc(person.id) + '"' + (person.id === lead.agentId ? ' selected' : '') +
          '>' + U.esc(person.name) + '</option>';
      }).join('') + '</select></label><button class="btn btn-light btn-sm">Reassign lead and open work</button></form>';
  }

  function memoryPanel() {
    var active = facts.filter(function (fact) { return fact.active; });
    var history = facts.filter(function (fact) { return !fact.active; });
    function factRow(fact) {
      return '<div class="py-2 border-top"><strong>' + U.esc(fact.field) + '</strong> · ' + U.esc(fact.value) +
        '<div class="field-help">' + U.esc(fact.agent || 'Former agent') + ' · ' + U.esc(U.formatDateTime(fact.at)) +
        (fact.source ? ' · <a href="#review-' + U.esc(fact.source) + '">' + U.esc(fact.channel) + ' source</a>' : '') +
        '</div></div>';
    }
    return '<section class="card-panel mb-16"><h2 class="section-title">Confirmed details</h2>' +
      '<p class="section-subtitle">Profile budget ' + U.formatBudget(lead.budgetMin, lead.budgetMax) +
      ' · ' + U.esc(lead.propertyType) + ' · ' + U.esc(lead.location) + '</p>' +
      transferControl() + active.map(factRow).join('') +
      (history.length ? '<details><summary>Previous details</summary>' + history.map(factRow).join('') + '</details>' : '') +
      '<form id="factForm" class="row g-2 align-items-end mt-2"><div class="col-md-3"><label for="factField" class="form-label">Detail</label>' +
      '<select id="factField" class="form-select">' + factFields.map(function (field) { return '<option>' + field + '</option>'; }).join('') +
      '</select></div><div class="col-md-5"><label class="form-label" for="factValue">Confirmed value</label>' +
      '<input class="form-control" id="factValue" maxlength="500" required></div>' +
      '<div class="col-md-4 d-flex gap-2"><button class="btn btn-primary btn-sm">Save detail</button>' +
      '<button class="btn btn-light btn-sm" type="button" id="retireFact">Retire</button></div>' +
      '<div id="factSource" class="field-help"></div></form></section>';
  }

  function reviewActions(item) {
    if (item.decision) {
      var labels = { task: 'Task created', escalation: 'Escalation created', draft: 'Draft saved', followup: 'Follow-up scheduled' };
      return item.decision === 'dismissed' ? 'Dismissed' : labels[item.action || 'task'];
    }
    if (item.blocked) return 'Review paused for this lead.';
    return '<div class="d-flex flex-wrap gap-2"><button type="button" class="btn btn-primary btn-sm" data-review="approved">Create task due in 24 hours</button>' +
      '<button type="button" class="btn btn-light btn-sm" data-review="snoozed">Snooze 24 hours</button>' +
      '<button type="button" class="btn btn-light btn-sm" data-review="dismissed">Dismiss</button></div>' +
      '<details class="mt-2"><summary>More actions</summary><div class="d-flex flex-wrap gap-2 my-2">' +
      '<button type="button" class="btn btn-light btn-sm" data-review="approved" data-action="escalation">Escalate</button>' +
      '<button type="button" class="btn btn-light btn-sm" data-properties>Check properties</button></div>' +
      '<div class="property-results"></div><label class="form-label">Follow-up time<input class="form-control" type="datetime-local"></label> ' +
      '<button type="button" class="btn btn-light btn-sm" data-review="approved" data-action="followup">Schedule follow-up</button>' +
      (item.kind === 'message' ? '<label class="form-label d-block mt-2">Reply draft<textarea class="form-control" maxlength="4000" rows="3"></textarea></label>' +
      '<button type="button" class="btn btn-light btn-sm" data-review="approved" data-action="draft">Save draft</button>' : '') + '</details>';
  }

  function intelligencePanel() {
    return memoryPanel() + '<section class="card-panel mb-16"><h2 class="section-title">Recommendations</h2>' +
      (reviews.length ? reviews.map(function (item, index) {
        return '<article class="border-top py-3" id="review-' + U.esc(item.id) + '" data-review-index="' + index + '">' +
          '<div class="field-help">' + U.esc(item.channel) + ' · ' + U.esc(U.formatDateTime(item.at)) + '</div>' +
          '<h3 class="section-title mt-2">' + U.esc(item.title) + '</h3>' +
          '<p class="lead-notes-text my-2" style="overflow-wrap:anywhere">' + U.esc([item.subject, item.body].filter(Boolean).join(' · ')) + '</p>' +
          (item.amount ? '<p>Amount mentioned · ' + U.esc(item.amount) + '</p>' : '') +
          (item.kind === 'message' ? '<button type="button" class="btn btn-light btn-sm mb-2" data-fact>Use as source</button>' : '') +
          (item.existingTask && !item.decision ? '<p class="field-help">Open task · ' + U.esc(item.existingTask) + '</p>' : '') +
          (item.snoozedUntil && new Date(item.snoozedUntil) > new Date() ? '<p>Snoozed until ' + U.esc(U.formatDateTime(item.snoozedUntil)) + '</p>' : '') +
          reviewActions(item) + '</article>';
      }).join('') : '<p class="mt-3">New incoming messages and CRM events appear here.</p>') + '</section>';
  }

  function loadVisits() {
    var panel = document.getElementById('visitCalendar');
    panel.textContent = 'Loading calendar…';
    Promise.all([EQ.api.appointments(id), EQ.api.getProperties({ status: 'Available' }),
      user.role === 'agent' ? EQ.api.blocks() : [], EQ.api.getSchedulingRequests(id)]).then(function (rows) {
      renderVisits(panel, rows[0], rows[1], rows[2], rows[3] || []);
    }).catch(function (err) { panel.textContent = err.message; });
  }

  function renderVisits(panel, visits, listings, blocks, schedReqs) {
    schedReqs = schedReqs || [];
    var editing = null;
    function interval(item) {
      return U.esc(U.formatDateTime(item.startsAt)) + ' – ' + U.esc(U.formatDateTime(item.endsAt));
    }
    panel.innerHTML = '<section class="card-panel mb-16"><h2 class="section-title">Autonomous scheduling</h2>' +
      '<p class="section-subtitle">Parse customer requests (e.g. "Tomorrow at 4"), offer free slots, and confirm before booking.</p>' +
      '<form id="schedForm" class="row g-2 align-items-end mb-2">' +
      '<div class="col-md-5"><label class="form-label d-block">Customer message<input class="form-control" id="schedText" maxlength="500" placeholder="Can we visit tomorrow at 4?" required></label></div>' +
      '<div class="col-md-3"><label class="form-label d-block">Property<select class="form-select" id="schedProp"><option value="">Any / TBD</option>' +
      listings.map(function (p) { return '<option value="' + U.esc(p.id) + '">' + U.esc(p.title) + '</option>'; }).join('') + '</select></label></div>' +
      '<div class="col-md-2"><label class="form-label d-block">Timezone<input class="form-control" id="schedTz" value="Asia/Karachi" maxlength="64"></label></div>' +
      '<div class="col-md-2"><button class="btn btn-primary w-100" type="submit">Offer slots</button></div></form>' +
      '<div id="schedStatus" role="status" class="field-help mb-2"></div>' +
      (schedReqs.length ? schedReqs.map(function (req) {
        var pill = { Confirmed: 'pill-green', SlotsOffered: 'pill-blue', PendingClarification: 'pill-orange', Cancelled: 'pill-gray', NoShow: 'pill-red' }[req.status] || 'pill-gray';
        return '<article class="border-top py-2" data-sreq="' + U.esc(req.id) + '"><div class="d-flex justify-content-between align-items-center flex-wrap gap-2">' +
          '<div><strong>' + U.esc(req.requestedText) + '</strong> <span class="pill ' + pill + '">' + U.esc(req.status) + '</span>' +
          (req.clarificationPrompt ? '<div class="field-help text-warning">' + U.esc(req.clarificationPrompt) + '</div>' : '') + '</div>' +
          ((req.status === 'SlotsOffered' || req.status === 'PendingClarification') ? '<button type="button" class="btn btn-light btn-sm" data-cancel-sreq="' + U.esc(req.id) + '">Cancel</button>' : '') + '</div>' +
          ((req.status === 'SlotsOffered' || req.status === 'PendingClarification') && req.offeredSlots.length ? '<div class="d-flex flex-wrap gap-2 mt-2">' +
            req.offeredSlots.map(function (s) {
              return '<button type="button" class="btn btn-outline-primary btn-sm" data-confirm-slot="' + U.esc(s.id) + '" data-sreq-id="' + U.esc(req.id) + '">Confirm ' + U.esc(s.localLabel) + '</button>';
            }).join('') + '</div>' : '') +
          (req.reminders && req.reminders.length ? '<div class="field-help mt-1">Reminders: ' + req.reminders.map(function (r) { return Math.round(r.offsetMinutes / 60) + 'h (' + r.status + ')'; }).join(', ') + '</div>' : '') +
          '</article>';
      }).join('') : '<p class="field-help mb-0">No scheduling requests yet.</p>') + '</section>' +

      '<section class="card-panel mb-16"><h2 class="section-title">Site visits</h2>' +
      '<p class="section-subtitle">' + U.esc(ownerName(lead.agentId)) + ' · Local time</p>' +
      '<form id="visitForm" class="row g-2 align-items-end"><div class="col-md-4"><label class="form-label d-block">Property' +
      '<select class="form-select" id="visitProperty"><option value="">To be confirmed</option>' +
      listings.map(function (p) { return '<option value="' + U.esc(p.id) + '">' + U.esc(p.title) + '</option>'; }).join('') +
      '</select></label></div><div class="col-md-4"><label class="form-label d-block">Start' +
      '<input class="form-control" type="datetime-local" id="visitStart" required></label></div>' +
      '<div class="col-md-2"><label class="form-label d-block">Minutes<input type="number" class="form-control" id="visitMinutes" min="15" max="480" value="60" required></label></div>' +
      '<div class="col-12 d-flex gap-2 flex-wrap"><button class="btn btn-light btn-sm" type="button" id="checkSlot">Check availability</button>' +
      '<button class="btn btn-primary btn-sm" id="saveVisit">Schedule visit</button>' +
      (user.role === 'agent' ? '<button class="btn btn-light btn-sm" type="button" id="blockSlot">Block my time</button>' : '') +
      '<button class="btn btn-light btn-sm" type="button" id="resetVisit" hidden>Stop editing</button></div>' +
      '<div role="status" id="slotStatus"></div></form></section>' +
      '<section class="card-panel mb-16"><h2 class="section-title">Visit history</h2>' +
      (visits.map(function (visit, index) {
        return '<article class="border-top py-3" data-visit="' + index + '"><strong>' + U.esc(visit.title || 'Site visit') +
          ' · ' + U.esc(visit.status) + '</strong>' +
          (visit.calendarStatus && visit.calendarStatus !== 'Skipped' ? ' <span class="pill ' + (visit.calendarStatus === 'Synced' ? 'pill-green' : 'pill-red') + '">Calendar: ' + U.esc(visit.calendarStatus) + '</span>' : '') +
          '<p>' + interval(visit) + '</p>' +
          (visit.status === 'Scheduled' ? '<div class="d-flex flex-wrap gap-2"><button class="btn btn-light btn-sm" data-edit-visit>Reschedule</button>' +
          '<button class="btn btn-light btn-sm" data-cancel-visit>Cancel visit</button>' +
          '<button class="btn btn-outline-warning btn-sm" data-noshow-visit>Mark no-show</button></div>' +
          '<form class="d-flex flex-wrap gap-2 mt-2"><input class="form-control w-auto" required aria-label="Visit outcome" placeholder="Visit outcome" maxlength="500">' +
          '<button class="btn btn-light btn-sm">Complete visit</button></form>' : U.esc(visit.outcome)) + '</article>';
      }).join('') || '<p>No visits scheduled.</p>') + '</section>' +
      (blocks.length ? '<section class="card-panel"><h2 class="section-title">My blocked time</h2>' +
      blocks.map(function (block) { return '<div class="py-2">' + interval(block) +
        ' <button class="btn btn-light btn-sm" data-unblock="' + U.esc(block.id) + '">Remove</button></div>'; }).join('') + '</section>' : '');
    var schedForm = panel.querySelector('#schedForm');
    if (schedForm) schedForm.onsubmit = function (event) {
      event.preventDefault();
      update(EQ.api.createSchedulingRequest(id, {
        text: panel.querySelector('#schedText').value.trim(),
        propertyId: panel.querySelector('#schedProp').value || undefined,
        timezone: panel.querySelector('#schedTz').value.trim() || 'Asia/Karachi'
      }));
    };
    U.qsa('[data-confirm-slot]', panel).forEach(function (btn) {
      btn.onclick = function () {
        if (!window.confirm('Confirm this appointment slot for the customer?')) return;
        update(EQ.api.confirmSchedulingSlot(id, btn.dataset.sreqId, {
          slotId: btn.dataset.confirmSlot,
          confirmed: true,
          idempotencyKey: btn.dataset.sreqId + ':' + btn.dataset.confirmSlot
        }));
      };
    });
    U.qsa('[data-cancel-sreq]', panel).forEach(function (btn) {
      btn.onclick = function () { update(EQ.api.cancelSchedulingRequest(id, btn.dataset.cancelSreq)); };
    });
    var form = panel.querySelector('#visitForm');
    var start = panel.querySelector('#visitStart');
    var minutes = panel.querySelector('#visitMinutes');
    var property = panel.querySelector('#visitProperty');
    var status = panel.querySelector('#slotStatus');
    function slot() {
      return { startsAt: new Date(start.value).toISOString(), minutes: Number(minutes.value) };
    }
    function fail(err) { status.textContent = err.message; }
    function update(operation) {
      U.qsa('button', panel).forEach(function (button) { button.disabled = true; });
      operation.then(loadVisits).catch(function (err) {
        U.qsa('button', panel).forEach(function (button) { button.disabled = false; });
        fail(err);
      });
    }
    form.oninput = function () { status.textContent = ''; };
    panel.querySelector('#checkSlot').onclick = function () {
      if (!form.reportValidity()) return;
      var data = slot();
      if (property.value) data.propertyId = property.value;
      if (editing) data.exclude = editing.id;
      EQ.api.availability(id, data).then(function (result) {
        status.textContent = result.available ? 'Slot available' : 'Time unavailable';
      }).catch(fail);
    };
    form.onsubmit = function (event) {
      event.preventDefault();
      var data = slot();
      data.propertyId = property.value;
      if (editing) data.revision = editing.revision;
      update(EQ.api.appointments(id, data, editing && editing.id));
    };
    var block = panel.querySelector('#blockSlot');
    if (block) block.onclick = function () { if (form.reportValidity()) update(EQ.api.blocks(slot())); };
    panel.querySelector('#resetVisit').onclick = loadVisits;
    U.qsa('[data-unblock]', panel).forEach(function (button) {
      button.onclick = function () { update(EQ.api.blocks(null, button.dataset.unblock)); };
    });
    U.qsa('[data-visit]', panel).forEach(function (card) {
      var visit = visits[card.dataset.visit];
      if (visit.status !== 'Scheduled') return;
      card.querySelector('[data-edit-visit]').onclick = function () {
        editing = visit;
        property.value = visit.propertyId || '';
        property.disabled = true;
        minutes.value = (Date.parse(visit.endsAt) - Date.parse(visit.startsAt)) / 60000;
        start.value = '';
        panel.querySelector('#saveVisit').textContent = 'Save new time';
        panel.querySelector('#resetVisit').hidden = false;
        if (block) block.hidden = true;
        start.focus();
      };
      card.querySelector('[data-cancel-visit]').onclick = function () {
        if (window.confirm('Cancel this site visit?')) {
          update(EQ.api.appointments(id, { revision: visit.revision, status: 'Cancelled' }, visit.id));
        }
      };
      var noShowBtn = card.querySelector('[data-noshow-visit]');
      if (noShowBtn) noShowBtn.onclick = function () {
        if (window.confirm('Mark this visit as a no-show and create a recovery call task?')) {
          update(EQ.api.markAppointmentNoShow(id, visit.id));
        }
      };
      card.querySelector('form').onsubmit = function (event) {
        event.preventDefault();
        update(EQ.api.appointments(id, { revision: visit.revision, status: 'Completed',
          outcome: card.querySelector('input').value }, visit.id));
      };
    });
  }

  function bindMemory() {
    var transfer = document.getElementById('transferLead');
    if (transfer) transfer.onsubmit = function (event) {
      event.preventDefault();
      var agentId = document.getElementById('queueOwner').value;
      if (agentId === lead.agentId) return;
      EQ.api.updateLead(id, { agentId: agentId }).then(function () {
        U.toast('Lead reassigned.', 'success');
        return reload();
      }).catch(function (err) { U.toast(err.message, 'danger'); });
    };
    var form = document.getElementById('factForm');
    var field = document.getElementById('factField');
    var value = document.getElementById('factValue');
    var retire = document.getElementById('retireFact');
    var source = null;
    function current() {
      return facts.find(function (fact) { return fact.active && fact.field === field.value; });
    }
    field.onchange = function () {
      source = null;
      document.getElementById('factSource').textContent = '';
      value.value = current() ? current().value : '';
      retire.disabled = !current();
    };
    field.onchange();
    U.qsa('[data-fact]', host).forEach(function (button) {
      button.onclick = function () {
        var selected = reviews[button.closest('article').dataset.reviewIndex];
        if (selected.amount) field.value = 'Budget';
        field.onchange();
        source = selected;
        value.value = source.amount || source.body.slice(0, 500);
        document.getElementById('factSource').textContent = source.channel + ' · ' + U.formatDateTime(source.at);
        value.focus();
      };
    });
    function save(text) {
      var previous = current();
      if (previous && text && previous.value !== text && !window.confirm('Replace the confirmed ' + field.toLowerCase() + ' value? The previous value will stay in history.')) return;
      EQ.api.confirmFact(id, { field: field.value, value: text, previous: previous && previous.id,
        source: source && source.id, revision: source && source.revision }).then(function () {
        U.toast('Customer details updated.', 'success');
        return reload();
      }).catch(function (err) { U.toast(err.message, 'danger'); });
    }
    form.onsubmit = function (event) { event.preventDefault(); save(value.value); };
    retire.onclick = function () { save(''); };
    U.qsa('[data-properties]', host).forEach(function (button) {
      button.onclick = function () {
        EQ.api.intelligenceProperties(id).then(function (items) {
          button.closest('article').querySelector('.property-results').innerHTML = items.map(function (item) {
            return '<p>' + U.esc(item.title) + ' · ' + U.formatCurrency(item.price) + ' · ' +
              (item.exact ? 'Match' : 'Alternative') + ' · ' + U.esc(item.location) + '</p>' +
              item.excerpts.map(function (excerpt) {
                return '<blockquote class="border-start ps-3"><div>' + U.esc(excerpt.text) +
                  '</div><small>' + U.esc(excerpt.source) + '</small></blockquote>';
              }).join('');
          }).join('') || 'No available properties.';
        }).catch(function (err) { U.toast(err.message, 'danger'); });
      };
    });
  }

  function render() {
    var done = followups.filter(function (f) { return f.status === 'Completed'; }).length;
    var pending = followups.filter(function (f) { return f.status !== 'Completed'; }).sort(function (a, b) { return new Date(a.dueAt) - new Date(b.dueAt); });
    var canEdit = user.role === 'admin' || user.id === lead.agentId;
    var linkedPlan = plans.find(function (p) { return p.leadId === lead.id; });
    var phoneLink = String(lead.phone || '').replace(/[^\d+]/g, '');
    // Unified timeline: activities + communication records in one chronological view.
    var mergedTimeline = activities.map(function (a) { return { at: a.at, html: timelineRow(a) }; })
      .concat(communications.map(function (c) {
        var icon = c.channel === 'WhatsApp' ? 'whatsapp' : c.channel === 'Email' ? 'envelope-fill' : c.channel === 'Call' ? 'telephone-fill' : c.channel === 'SMS' ? 'chat-dots-fill' : 'chat-left-text-fill';
        var html = '<div class="timeline-item"><span class="timeline-marker ' + (c.direction === 'Inbound' ? 'green' : c.direction === 'Internal' ? 'purple' : '') + '"></span><div class="timeline-content">' +
          '<strong>' + EQ.icon(icon) + ' ' + U.esc(c.subject || (c.direction + ' ' + c.channel)) + '</strong>' +
          '<p>' + U.esc(c.body || c.outcome || c.status) + '</p>' +
          '<small>' + U.esc(ownerName(c.agentId)) + ' · ' + deliveryBadge(c) + ' · ' + U.esc(U.formatDateTime(c.occurredAt)) + '</small></div></div>';
        return { at: c.occurredAt, html: html };
      }))
      .sort(function (a, b) { return new Date(b.at) - new Date(a.at); });
    EQ.app.setHeading(lead.name, lead.propertyTitle || lead.location);
    var whatsapp = consents.find(c => c.channel === 'WhatsApp');
    EQ.app.setActions((lead.phone && !lead.doNotContact && whatsapp && whatsapp.status === 'Granted' ? '<a class="btn btn-outline-success" href="' + U.esc(U.whatsappLink(lead.phone, 'Hello ' + lead.name + ', this is the EstateIQ team about your property search.')) + '" target="_blank" rel="noopener">' + EQ.icon('whatsapp') + 'WhatsApp</a>' : '') + '<button class="btn btn-outline-primary" type="button" data-quick-log>' + EQ.icon('clock-history') + 'Quick log</button><button class="btn btn-outline-primary" type="button" data-open-schedule>' + EQ.icon('calendar-event-fill') + 'Schedule follow-up</button>' + (canEdit ? '<a class="btn btn-primary" href="lead-form.html?id=' + encodeURIComponent(lead.id) + '">' + EQ.icon('pencil-square') + 'Edit lead</a>' : ''));

    host.innerHTML = '<div class="content-grid lead-detail-top grid-2 mb-16"><section class="card-panel"><div class="lead-profile-head">' + U.avatar(lead.name, lead.id, 'lg') + '<div class="lead-profile-meta"><strong>Contact details</strong><small>Added ' + U.esc(U.formatDate(lead.createdAt)) + ' · Owned by ' + U.esc(ownerName(lead.agentId)) + '</small><div class="lead-contact-row">' + (lead.phone && !lead.doNotContact ? '<a class="lead-contact-item" href="tel:' + U.esc(phoneLink) + '">' + EQ.icon('telephone-fill') + U.esc(lead.phone) + '</a>' : '') + (lead.email && !lead.doNotContact ? '<a class="lead-contact-item" href="mailto:' + U.esc(lead.email) + '">' + EQ.icon('envelope-fill') + U.esc(lead.email) + '</a>' : '') + (lead.doNotContact ? '<span>' + U.esc([lead.phone,lead.email].filter(Boolean).join(' · ')) + '</span>' : '') + (!lead.email && !lead.phone ? '<span class="lead-contact-item">No contact details</span>' : '') + '</div></div><div class="ms-auto d-flex flex-column align-items-end gap-2">' + U.statusBadge(lead.status) + (lead.doNotContact ? '<span class="pill pill-red">Do not contact</span>' : U.tempBadge(lead.temperature)) + '</div></div><hr class="soft-divider"><div class="lead-quick-stats"><div><span>Budget range</span><strong>' + U.formatBudget(lead.budgetMin, lead.budgetMax) + '</strong></div><div><span>Timeline</span><strong>' + U.esc(lead.timeline) + '</strong></div><div><span>Follow-ups done</span><strong>' + done + ' completed</strong></div></div></section>' +
      '<section class="card-panel"><h2 class="section-title">Lead score</h2><div class="lead-score-panel">' +
        U.scoreRing(lead.score, { size: 88, stroke: 7 }) + '<div class="score-panel-copy"><strong>' +
        (lead.probability == null ? 'No estimate' : U.formatPercent(Number(lead.probability) * 100, 1) + ' conversion estimate') +
        '</strong><small class="text-muted">' + U.esc(lead.modelVersion || 'Not scored') + '</small></div></div></section></div>' +
      '<div class="segmented-tabs profile-nav mb-3" role="group" aria-label="Lead sections">' + sections.map(function (item) {
        return '<button type="button" class="seg-tab" data-profile-link="' + item[0] + '">' + item[1] + '</button>';
      }).join('') + '</div>' +
      '<div data-profile-section="visits"><div id="visitCalendar"></div></div>' +
      '<div data-profile-section="intelligence">' + intelligencePanel() + '</div>' +
      '<div data-profile-section="calls"><div id="aiPhone"></div><div id="webVoicePanel"></div><div id="callsPanel"></div></div>' +
      '<div data-profile-section="messages">' + quickLogPanel() + communicationsPanel() + '</div>' +
      '<div data-profile-section="consent">' + preferencesPanel() + tagsPanel() + '</div>' +
      '<div data-profile-section="tasks">' + tasksPanel() + '</div>' +
      '<div data-profile-section="matches">' + matchingPanel() + '</div>' +
      '<div data-profile-section="overview">' +
      '<div class="content-grid grid-2 mb-16"><div class="stack-16"><section class="card-panel"><div class="section-heading"><div><h2 class="section-title">Property preferences</h2></div><span class="pill pill-blue">' + EQ.icon('geo-alt-fill') + U.esc(lead.location) + '</span></div><div class="detail-property"><img src="' + U.propertyImage(lead.propertyType) + '" alt="' + U.esc(lead.propertyType) + '" class="detail-property-image"><div class="detail-property-info"><div class="eyebrow">' + U.esc(lead.purpose) + ' · ' + U.esc(lead.propertyType) + '</div><strong>' + U.esc(lead.propertyTitle) + '</strong><p>' + EQ.icon('geo-alt-fill') + ' ' + U.esc(lead.location) + '</p><div class="detail-property-chips"><span>' + EQ.icon('cash-stack') + ' ' + U.formatBudget(lead.budgetMin, lead.budgetMax) + '</span><span>' + EQ.icon('clock') + ' ' + U.esc(lead.timeline) + '</span><span>' + EQ.icon('diagram-3-fill') + ' ' + U.esc(lead.source) + '</span></div></div></div></section>' +
      '<section class="card-panel"><div class="section-heading"><div><h2 class="section-title">Team notes</h2></div><a class="section-link" href="lead-form.html?id=' + encodeURIComponent(lead.id) + '">Edit notes ' + EQ.icon('pencil-square') + '</a></div><p class="lead-notes-text">' + U.esc(lead.notes || 'No notes have been added for this lead yet.') + '</p></section>' +
      (linkedPlan ? '<section class="card-panel"><div class="section-heading"><div><h2 class="section-title">Installment plan</h2><p class="section-subtitle">Linked payment plan for this opportunity</p></div><a class="section-link" href="payments.html">Open payments ' + EQ.icon('arrow-right') + '</a></div><div class="linked-plan-row"><span class="activity-icon payment">' + EQ.icon('wallet2') + '</span><div><strong>' + U.esc(linkedPlan.propertyTitle) + '</strong><small>' + U.esc(linkedPlan.installmentsCount) + ' ' + U.esc(linkedPlan.frequency.toLowerCase()) + ' installments · ' + U.esc(linkedPlan.status) + '</small></div><b>' + U.formatCurrency(linkedPlan.totalAmount, true) + '</b></div></section>' : '') +
      '</div><div class="stack-16"><section class="card-panel"><div class="section-heading"><div><h2 class="section-title">Pipeline stage</h2></div></div><label class="form-label" for="detailStatus">Current stage</label><select class="form-select" id="detailStatus"' + (!canEdit ? ' disabled' : '') + '>' + EQ.CONFIG.options.statuses.map(function (s) { return '<option value="' + U.esc(s) + '"' + (lead.status === s ? ' selected' : '') + '>' + U.esc(s) + '</option>'; }).join('') + '</select><div class="info-list mt-3"><div class="info-row"><span>Lead source</span><strong>' + U.esc(lead.source) + '</strong></div><div class="info-row"><span>Last contact</span><strong>' + (lead.lastContactAt ? U.esc(U.relativeTime(lead.lastContactAt)) : 'Not contacted yet') + '</strong></div><div class="info-row"><span>Last updated</span><strong>' + U.esc(U.formatDate(lead.updatedAt)) + '</strong></div></div></section>' +
      '<section class="card-panel"><div class="section-heading"><div><h2 class="section-title">Upcoming follow-ups</h2></div><button class="icon-button" type="button" data-open-schedule title="Schedule follow-up">' + EQ.icon('plus-lg') + '</button></div>' + (pending.length ? pending.map(scheduledItem).join('') : U.emptyState({ icon: 'calendar-check-fill', title: 'No follow-up planned', text: 'Use Schedule follow-up to set a reminder.' })) + '</section>' +
      '<section class="card-panel"><div class="section-heading"><div><h2 class="section-title">Lead details</h2></div></div><div class="info-list"><div class="info-row"><span>Assigned to</span><strong>' + U.esc(ownerName(lead.agentId)) + '</strong></div><div class="info-row"><span>Purpose</span><strong>' + U.esc(lead.purpose) + '</strong></div><div class="info-row"><span>Property type</span><strong>' + U.esc(lead.propertyType) + '</strong></div><div class="info-row"><span>Required size</span><strong>' + (lead.requiredSize != null && lead.requiredSize !== '' ? U.esc(lead.requiredSize) : 'Not specified') + '</strong></div><div class="info-row"><span>Required bedrooms</span><strong>' + (lead.requiredBedrooms != null && lead.requiredBedrooms !== '' ? U.esc(lead.requiredBedrooms) : 'Not specified') + '</strong></div><div class="info-row"><span>Financing readiness</span><strong>' + U.esc(lead.financingReadiness || 'Unknown') + '</strong></div><div class="info-row"><span>Preferred contact time</span><strong>' + U.esc(lead.preferredContactTime || 'Not specified') + '</strong></div><div class="info-row"><span>Outcome</span><strong>' + U.esc(lead.outcome || 'Not specified') + '</strong></div>' + (lead.lostReason ? '<div class="info-row"><span>Lost reason</span><strong>' + U.esc(lead.lostReason) + '</strong></div>' : '') + '<div class="info-row"><span>Created</span><strong>' + U.esc(U.formatDateTime(lead.createdAt)) + '</strong></div></div></section></div></div>' +
      '</div><div data-profile-section="history"><section class="card-panel"><div class="section-heading"><div><h2 class="section-title">History</h2></div><span class="pill pill-gray">' + mergedTimeline.length + ' events</span></div>' + (mergedTimeline.length ? '<div class="timeline">' + mergedTimeline.map(function (x) { return x.html; }).join('') + '</div>' : U.emptyState({ icon: 'clock-history', title: 'No activity yet', text: 'Lead updates, follow-ups and payments will be recorded here.' })) + '</section>' +
      '</div><div class="detail-danger-zone">' + (canEdit ? '<button class="btn btn-light btn-sm text-danger" type="button" data-delete-lead>' + EQ.icon('trash3-fill') + 'Delete this lead</button>' : '') + '<span>Record created ' + U.esc(U.formatDate(lead.createdAt)) + '</span></div>' +
      '<div class="modal fade" id="bookingModal" tabindex="-1" aria-hidden="true"><div class="modal-dialog modal-dialog-centered"><div class="modal-content"><form id="bookingForm"><div class="modal-header"><div><h5 class="modal-title">Create Booking</h5><div class="field-help">Set selected property and agreed terms.</div></div><button type="button" class="btn-close" data-bs-dismiss="modal" aria-label="Close"></button></div><div class="modal-body"><input type="hidden" id="bookingPropertyId"><div class="row g-3"><div class="col-12"><label class="form-label" for="bookingAgreedPrice">Agreed price (PKR)</label><input class="form-control" id="bookingAgreedPrice" type="number" min="0" step="1" required></div><div class="col-12"><label class="form-label" for="bookingAmount">Booking amount (PKR)</label><input class="form-control" id="bookingAmount" type="number" min="0" step="1" value="0"></div><div class="col-12"><label class="form-label" for="bookingNotes">Notes</label><textarea class="form-control" id="bookingNotes" rows="3"></textarea></div></div></div><div class="modal-footer"><button type="button" class="btn btn-light" data-bs-dismiss="modal">Cancel</button><button type="submit" class="btn btn-primary" id="bookingSubmit">Create Booking</button></div></form></div></div></div>' +
      '<div class="modal fade" id="scheduleModal" tabindex="-1" aria-hidden="true"><div class="modal-dialog modal-dialog-centered"><div class="modal-content"><form id="detailFollowupForm">' + '<div class="modal-header"><div><h5 class="modal-title">Schedule a follow-up</h5><div class="field-help">Add the next touchpoint for ' + U.esc(lead.name) + '.</div></div><button type="button" class="btn-close" data-bs-dismiss="modal" aria-label="Close"></button></div><div class="modal-body"><div class="row g-3"><div class="col-sm-6"><label class="form-label" for="detailFollowupType">Touchpoint</label><select class="form-select" id="detailFollowupType">' + EQ.CONFIG.options.followupTypes.map(function (x) { return '<option>' + U.esc(x) + '</option>'; }).join('') + '</select></div><div class="col-sm-6"><label class="form-label" for="detailFollowupDate">Date and time</label><input class="form-control" id="detailFollowupDate" type="datetime-local" required></div><div class="col-12"><label class="form-label" for="detailFollowupNote">Reminder note</label><textarea class="form-control" id="detailFollowupNote" rows="3" placeholder="What should happen in the next conversation?"></textarea></div></div></div><div class="modal-footer"><button type="button" class="btn btn-light" data-bs-dismiss="modal">Cancel</button><button class="btn btn-primary" id="scheduleSubmit" type="submit">' + EQ.icon('calendar-event-fill') + 'Schedule reminder</button></div></form></div></div></div>' +
      '<div class="modal fade" id="completeModal" tabindex="-1" aria-hidden="true"><div class="modal-dialog modal-dialog-centered"><div class="modal-content"><form id="completeFollowupForm"><div class="modal-header"><div><h5 class="modal-title">Complete follow-up</h5><div class="field-help" id="completeFollowupLabel"></div></div><button type="button" class="btn-close" data-bs-dismiss="modal" aria-label="Close"></button></div><div class="modal-body"><label class="form-label" for="followupOutcome">Outcome</label><input class="form-control mb-3" id="followupOutcome" type="text" value="Connected — discussed next steps" required><label class="form-label" for="customerResponse">Customer response</label><select class="form-select mb-3" id="customerResponse"><option value=""></option>' + EQ.CONFIG.options.followupResponses.map(function (x) { return '<option value="' + U.esc(x) + '">' + U.esc(x) + '</option>'; }).join('') + '</select><label class="form-label" for="followupOutcomeNotes">Notes</label><textarea class="form-control" id="followupOutcomeNotes" rows="3" placeholder="Add any helpful conversation notes..."></textarea></div><div class="modal-footer"><button type="button" class="btn btn-light" data-bs-dismiss="modal">Cancel</button><button class="btn btn-primary" id="completeSubmit" type="submit">Mark complete</button></div></form></div></div></div>' +
      '<div class="modal fade" id="commModal" tabindex="-1" aria-hidden="true"><div class="modal-dialog modal-dialog-centered"><div class="modal-content"><form id="commForm"><div class="modal-header"><div><h5 class="modal-title">Log a communication</h5><div class="field-help">Save the record here. Sending requires a separate review.</div></div><button type="button" class="btn-close" data-bs-dismiss="modal" aria-label="Close"></button></div><div class="modal-body"><div class="row g-3"><div class="col-sm-4"><label class="form-label" for="commChannel">Channel</label><select class="form-select" id="commChannel">' + ['Call', 'WhatsApp', 'SMS', 'Email', 'Meeting', 'Note'].map(function (x) { return '<option>' + x + '</option>'; }).join('') + '</select></div><div class="col-sm-4"><label class="form-label" for="commDirection">Direction</label><select class="form-select" id="commDirection"><option>Outbound</option><option>Inbound</option><option>Internal</option></select></div><div class="col-sm-4"><label class="form-label" for="commStatus">Status</label><select class="form-select" id="commStatus">' + ['Logged', 'Draft', 'Sent', 'Delivered', 'Read', 'Failed', 'Received'].map(function (x) { return '<option>' + x + '</option>'; }).join('') + '</select></div><div class="col-12"><label class="form-label" for="commSubject">Subject (optional)</label><input class="form-control" id="commSubject" type="text" maxlength="200" placeholder="e.g. Payment plan follow-up"></div><div class="col-12"><label class="form-label" for="commBody">Message / notes</label><div id="replyNotice" class="field-help mb-2" role="status" hidden></div><textarea class="form-control" id="commBody" rows="4" maxlength="4000" placeholder="What was said or written?"></textarea></div><div class="col-12"><label class="form-label" for="commOutcome">Outcome (optional)</label><input class="form-control" id="commOutcome" type="text" maxlength="200" placeholder="e.g. Interested — requested brochure"></div></div></div><div class="modal-footer"><button type="button" class="btn btn-light" data-bs-dismiss="modal">Cancel</button><button class="btn btn-primary" id="commSubmit" type="submit">Save record</button></div></form></div></div></div>' +
      '<div class="modal fade" id="taskModal" tabindex="-1" aria-hidden="true"><div class="modal-dialog modal-dialog-centered"><div class="modal-content"><form id="taskForm"><div class="modal-header"><div><h5 class="modal-title">Add a task</h5><div class="field-help">A general to-do for this lead — separate from follow-up reminders.</div></div><button type="button" class="btn-close" data-bs-dismiss="modal" aria-label="Close"></button></div><div class="modal-body"><div class="row g-3"><div class="col-12"><label class="form-label" for="taskTitle">Title</label><input class="form-control" id="taskTitle" type="text" maxlength="200" required placeholder="e.g. Send the updated price list"></div><div class="col-sm-4"><label class="form-label" for="taskType">Type</label><select class="form-select" id="taskType">' + ((EQ.crm && EQ.crm.options && EQ.crm.options.taskTypes) || ['General']).map(function (x) { return '<option>' + U.esc(x) + '</option>'; }).join('') + '</select></div><div class="col-sm-4"><label class="form-label" for="taskPriority">Priority</label><select class="form-select" id="taskPriority">' + ['Low', 'Normal', 'High', 'Urgent'].map(function (x) { return '<option' + (x === 'Normal' ? ' selected' : '') + '>' + x + '</option>'; }).join('') + '</select></div><div class="col-sm-4"><label class="form-label" for="taskDue">Due</label><input class="form-control" id="taskDue" type="datetime-local" required></div><div class="col-12"><label class="form-label" for="taskNotes">Notes (optional)</label><textarea class="form-control" id="taskNotes" rows="2" maxlength="2000"></textarea></div></div></div><div class="modal-footer"><button type="button" class="btn btn-light" data-bs-dismiss="modal">Cancel</button><button class="btn btn-primary" id="taskSubmit" type="submit">Add task</button></div></form></div></div></div>';

    var reviewAnchor = window.location.hash.slice(1);
    selectSection(section);
    bindMemory();
    document.getElementById('simulateCall').onclick = function () { selectSection('calls'); };

    U.qsa('[data-review]', host).forEach(function (button) {
      button.onclick = function () {
        var card = button.closest('[data-review-index]');
        var buttons = U.qsa('button', card);
        buttons.forEach(function (entry) { entry.disabled = true; });
        var options = { action: button.dataset.action };
        if (options.action === 'draft') options.body = card.querySelector('textarea').value;
        if (options.action === 'followup') {
          var date = card.querySelector('input').value;
          options.dueAt = date ? new Date(date).toISOString() : '';
        }
        EQ.api.reviewMessage(reviews[card.dataset.reviewIndex], button.dataset.review, options).then(function (result) {
          U.toast(result.taskId ? 'Task created.' : 'Review updated.', 'success');
          return reload();
        }).catch(function (err) {
          buttons.forEach(function (entry) { entry.disabled = false; });
          U.toast(err.message, 'danger');
        });
      };
    });
    if (section === 'intelligence' && reviewAnchor) {
      var selected = document.getElementById(reviewAnchor);
      if (selected) selected.scrollIntoView({ block: 'center' });
    }
    host.querySelectorAll('[data-profile-link]').forEach(function (button) {
      button.onclick = function () { selectSection(button.dataset.profileLink); };
    });
    document.getElementById('detailStatus').addEventListener('change', function () {
      var select = this, oldStatus = lead.status;
      EQ.api.updateLead(lead.id, { status: select.value }).then(function (updated) { lead = updated; render(); U.toast('Lead moved to ' + updated.status + '.', 'success'); }).catch(function (err) { select.value = oldStatus; U.toast(err.message, 'danger'); });
    });
    U.qsa('[data-open-schedule]').forEach(function (btn) { btn.addEventListener('click', function () { openSchedule(); }); });
    var quickLogJump = document.querySelector('[data-quick-log]');
    if (quickLogJump) quickLogJump.addEventListener('click', function () {
      selectSection('messages');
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

    /* ---------- Phase 1 wiring: preferences, consent, tags, comms, tasks ---------- */
    function savePreferences(patch, label) {
      if (!canEdit) return;
      EQ.api.updateLead(lead.id, patch).then(function (updated) {
        lead = updated;
        if (label) U.toast(label, 'success');
        reload();
      }).catch(function (err) { U.toast(err.message, 'danger'); reload(); });
    }
    var prefChannel = document.getElementById('prefChannel');
    if (prefChannel) prefChannel.addEventListener('change', function () { savePreferences({ preferredChannel: this.value }, 'Preferred channel saved.'); });
    var prefLanguage = document.getElementById('prefLanguage');
    if (prefLanguage) prefLanguage.addEventListener('change', function () { savePreferences({ preferredLanguage: this.value }, 'Language preference saved.'); });
    var prefPriority = document.getElementById('prefPriority');
    if (prefPriority) prefPriority.addEventListener('change', function () { savePreferences({ priority: this.value }, 'Priority updated.'); });
    var prefCampaign = document.getElementById('prefCampaign');
    if (prefCampaign) prefCampaign.addEventListener('change', function () { savePreferences({ campaignId: this.value }, 'Campaign updated.'); });
    var prefNextAction = document.getElementById('prefNextAction');
    if (prefNextAction) prefNextAction.addEventListener('change', function () { savePreferences({ nextAction: this.value.trim() }, 'Next action saved.'); });
    var dncSwitch = document.getElementById('dncSwitch');
    if (dncSwitch) dncSwitch.addEventListener('change', function () {
      var on = this.checked, self = this;
      U.confirm({
        title: on ? 'Set this lead to Do Not Contact?' : 'Allow contact again?',
        message: on ? 'Outbound messages and drafts will be blocked until consent is re-recorded.' : 'This clears the contact block. Check each channel’s consent before contacting the lead.',
        variant: on ? 'danger' : 'primary', confirmText: on ? 'Block contact' : 'Allow contact'
      }).then(function (ok) {
        if (!ok) { self.checked = !on; return; }
        savePreferences({ doNotContact: on }, on ? 'Lead marked Do Not Contact.' : 'Do Not Contact cleared.');
      });
    });
    var consentButton = document.getElementById('recordConsentButton');
    if (consentButton) consentButton.addEventListener('click', function () {
      var channel = document.getElementById('consentChannel').value;
      var status = document.getElementById('consentStatus').value;
      U.setLoading(consentButton, true, 'Recording...');
      EQ.api.recordConsent(lead.id, { channel: channel, status: status, source: 'Manual' }).then(function () {
        U.toast(channel + ' consent recorded: ' + status + '.', 'success');
        return reload();
      }).catch(function (err) { U.setLoading(consentButton, false); U.toast(err.message, 'danger'); });
    });
    var tagSelect = document.getElementById('tagAttachSelect');
    if (tagSelect) tagSelect.addEventListener('change', function () {
      var tagId = this.value; if (!tagId) return;
      EQ.api.attachLeadTag(lead.id, tagId).then(function () { U.toast('Tag added.', 'success'); return reload(); })
        .catch(function (err) { U.toast(err.message, 'danger'); });
    });
    U.qsa('[data-detach-tag]', host).forEach(function (btn) {
      btn.addEventListener('click', function (e) {
        e.stopPropagation();
        EQ.api.detachLeadTag(lead.id, btn.dataset.detachTag).then(function () { return reload(); })
          .catch(function (err) { U.toast(err.message, 'danger'); });
      });
    });
    var newTagButton = document.getElementById('newTagButton');
    if (newTagButton) newTagButton.addEventListener('click', function () {
      var name = window.prompt('Name the new tag:');
      if (!name || !name.trim()) return;
      EQ.api.createTag({ name: name.trim() }).then(function (tag) {
        return EQ.api.attachLeadTag(lead.id, tag.id);
      }).then(function () { U.toast('Tag created and added.', 'success'); return reload(); })
        .catch(function (err) { U.toast(err.message, 'danger'); });
    });
    var commModal = bootstrap.Modal.getOrCreateInstance(document.getElementById('commModal'));
    var composer = document.getElementById('commForm');
    var pendingSuggestion = false;
    function openComposer(draft, reply, original) {
      composer.reset();
      var status = document.getElementById('commStatus');
      var direction = document.getElementById('commDirection');
      var channel = document.getElementById('commChannel');
      var body = document.getElementById('commBody');
      var notice = document.getElementById('replyNotice');
      status.value = draft ? 'Draft' : 'Logged';
      status.disabled = direction.disabled = draft;
      Array.from(channel.options).forEach(function (option) {
        option.hidden = draft && !['SMS', 'WhatsApp', 'Email'].includes(option.value);
      });
      channel.value = draft ? (lead.phone ? 'SMS' : 'Email') : 'Call';
      channel.disabled = !!reply;
      document.getElementById('commModal').querySelector('.modal-title').textContent =
        reply ? 'Review reply' : draft ? 'New draft' : 'Log communication';
      document.getElementById('commSubmit').textContent = draft ? 'Save draft' : 'Save record';
      body.required = draft;
      notice.hidden = !reply;
      if (reply) {
        channel.value = original.channel;
        body.value = reply.text;
        notice.textContent = (reply.source === 'ai' ? 'AI suggestion' : 'Template suggestion') +
          ' · Edit the text before saving. Sending requires a separate review.';
        if (original.channel === 'Email' && original.subject) {
          var subject = original.subject.replace(/[\r\n]+/g, ' ');
          document.getElementById('commSubject').value = (/^Re:/i.test(subject) ? subject : 'Re: ' + subject).slice(0, 200);
        }
        composer.closest('.modal').addEventListener('shown.bs.modal', function () { body.focus(); }, { once: true });
      }
      commModal.show();
    }

    U.qsa('[data-open-comm]', host).forEach(function (btn) {
      btn.onclick = function () {
        if (lead.doNotContact) U.toast('This lead is Do Not Contact. Outbound drafts and messages are blocked.', 'warning');
        openComposer(btn.hasAttribute('data-draft'));
      };
    });
    U.qsa('[data-suggest]', host).forEach(function (button) {
      button.onclick = function () {
        if (pendingSuggestion) return;
        pendingSuggestion = true;
        var original = communications.find(item => item.id === button.dataset.suggest);
        U.setLoading(button, true, 'Preparing…');
        EQ.api.suggestReply(lead.id, original.id).then(function (reply) {
          if (!button.isConnected || document.querySelector('.modal.show') || section !== 'messages') return;
          openComposer(true, reply, original);
        }).catch(function (error) {
          U.toast(error.message, 'danger');
        }).finally(function () {
          pendingSuggestion = false;
          U.setLoading(button, false);
        });
      };
    });
    document.getElementById('commForm').addEventListener('submit', function (event) {
      event.preventDefault();
      var button = document.getElementById('commSubmit');
      U.setLoading(button, true, 'Saving...');
      EQ.api.createCommunication(lead.id, {
        channel: document.getElementById('commChannel').value,
        direction: document.getElementById('commDirection').value,
        status: document.getElementById('commStatus').value,
        subject: document.getElementById('commSubject').value.trim(),
        body: document.getElementById('commBody').value.trim(),
        outcome: document.getElementById('commOutcome').value.trim()
      }).then(function () {
        commModal.hide();
        U.toast(document.getElementById('commStatus').value === 'Draft' ? 'Draft saved.' : 'Communication recorded.', 'success');
        return reload();
      }).catch(function (err) { U.setLoading(button, false); U.toast(err.message, 'danger'); });
    });
    U.qsa('[data-send]', host).forEach(function (button) {
      button.onclick = function () {
        var c = communications.find(item => item.id === button.dataset.send);
        var review = draftReview(c);
        var demo = review.provider === 'mock';
        U.confirm({
          title: demo ? 'Simulate ' + c.channel + ' delivery?' : 'Send via ' + c.channel + '?',
          message: (demo ? 'Demo only. No message will leave EstateIQ.\n\n' : '') +
            lead.name + ' · ' + review.recipient + '\n\n' + (c.subject ? c.subject + '\n' : '') + c.body,
          variant: 'primary', confirmText: demo ? 'Simulate' : 'Send now'
        }).then(function (confirmed) {
          if (!confirmed) return;
          U.setLoading(button, true, 'Sending…');
          EQ.api.sendCommunication(c.id, { provider: review.provider, recipient: review.recipient, updatedAt: review.updatedAt }).then(function (result) {
            U.toast(demo ? 'Demo send recorded.' : c.channel + ' · ' + result.status, 'success');
          }).catch(function (error) {
            U.toast(error.message, 'danger');
          }).then(reload);
        });
      };
    });
    U.qsa('[data-comm-delete]', host).forEach(function (btn) {
      btn.addEventListener('click', function () {
        U.confirm({ title: 'Delete this communication record?', message: 'The timeline entry will be removed.', variant: 'danger', confirmText: 'Delete' }).then(function (ok) {
          if (!ok) return;
          EQ.api.deleteCommunication(btn.dataset.commDelete).then(function () { U.toast('Record deleted.', 'success'); return reload(); })
            .catch(function (err) { U.toast(err.message, 'danger'); });
        });
      });
    });
    var taskModal = bootstrap.Modal.getOrCreateInstance(document.getElementById('taskModal'));
    U.qsa('[data-open-task]', host).forEach(function (btn) {
      btn.addEventListener('click', function () {
        var d = new Date(); d.setDate(d.getDate() + 1); d.setHours(10, 0, 0, 0);
        document.getElementById('taskDue').value = U.toDateTimeLocal(d);
        document.getElementById('taskTitle').value = '';
        document.getElementById('taskNotes').value = '';
        taskModal.show();
      });
    });
    document.getElementById('taskForm').addEventListener('submit', function (event) {
      event.preventDefault();
      var button = document.getElementById('taskSubmit');
      U.setLoading(button, true, 'Saving...');
      EQ.api.createTask({
        leadId: lead.id,
        title: document.getElementById('taskTitle').value.trim(),
        type: document.getElementById('taskType').value,
        priority: document.getElementById('taskPriority').value,
        dueAt: new Date(document.getElementById('taskDue').value).toISOString(),
        notes: document.getElementById('taskNotes').value.trim()
      }).then(function () {
        taskModal.hide(); U.toast('Task added.', 'success'); return reload();
      }).catch(function (err) { U.setLoading(button, false); U.toast(err.message, 'danger'); });
    });
    U.qsa('[data-task-complete]', host).forEach(function (btn) {
      btn.addEventListener('click', function () {
        EQ.api.completeTask(btn.dataset.taskComplete).then(function () { U.toast('Task completed.', 'success'); return reload(); })
          .catch(function (err) { U.toast(err.message, 'danger'); });
      });
    });
    U.qsa('[data-task-delete]', host).forEach(function (btn) {
      btn.addEventListener('click', function () {
        U.confirm({ title: 'Delete this task?', message: 'This cannot be undone.', variant: 'danger', confirmText: 'Delete' }).then(function (ok) {
          if (!ok) return;
          EQ.api.deleteTask(btn.dataset.taskDelete).then(function () { U.toast('Task deleted.', 'success'); return reload(); })
            .catch(function (err) { U.toast(err.message, 'danger'); });
        });
      });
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
      EQ.api.getDeals().catch(function () { return []; }),
      EQ.api.getCommunications(id).catch(function () { return []; }),
      EQ.api.getConsents(id),
      EQ.api.getLeadTags(id).catch(function () { return []; }),
      EQ.api.getTasks({ leadId: id }).catch(function () { return []; }),
      EQ.api.getIntelligence(id), EQ.api.getFacts(id)
    ]).then(function (r) {
      if (user.role !== 'admin' && r[0].agentId !== user.id) throw new Error('You do not have access to this lead.');
      lead = r[0]; activities = r[1]; followups = r[2]; users = r[3]; plans = r[4]; matching = r[5]; deals = r[6];
      communications = r[7]; consents = r[8]; leadTags = r[9];
      tasks = Array.isArray(r[10]) ? r[10] : (r[10].items || []);
      reviews = r[11]; facts = r[12];
      render();
    }).catch(function (err) { host.innerHTML = '<div class="card-panel">' + U.emptyState({ title: 'Could not load lead profile', text: err.message }) + '<div class="text-center"><a class="btn btn-light btn-sm" href="leads.html">Back to leads</a></div></div>'; });
  }
  if (!id) { host.innerHTML = '<div class="card-panel">' + U.emptyState({ title: 'Choose a lead', text: 'Open a lead from the pipeline to view its profile.' }) + '<div class="text-center"><a class="btn btn-primary btn-sm" href="leads.html">Open lead pipeline</a></div></div>'; }
  else EQ.app.ready.then(reload);
})();
