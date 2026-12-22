/* ==========================================================================
   EstateIQ API adapter
   --------------------------------------------------------------------------
   The UI calls this module in both modes. With CONFIG.apiBaseUrl unset, it
   uses the local mock database; when set, requests go to the Flask API.
   ========================================================================== */
(function () {
  'use strict';
  var EQ = (window.EQ = window.EQ || {});
  var C = EQ.CONFIG;
  var U = EQ.utils;

  // Lead stages in which installment plans can be created; keep in sync with backend PLAN_ELIGIBLE_STATUSES.
  var PLAN_ELIGIBLE_STATUSES = ['Qualified', 'Site Visit', 'Negotiation', 'Booking', 'Closed Won'];
  var FOLLOWUP_RESPONSE_TO_LEAD_OUTCOME = {
    'Interested': 'Interested', 'Not Interested': 'Not Interested', 'Pending Response': 'Pending Response',
    'Requested Alternatives': 'Pending Response', 'Requested Callback': 'Pending Response', 'Site Visit Scheduled': 'Interested',
    'No Match': 'No Match', 'Property Unavailable': 'Property Unavailable', 'Information Only': 'Information Only'
  };
  var DEAL_STAGES = ['Negotiation', 'Booking', 'Closed Won', 'Closed Lost'];
  var CONFLICTING_PROPERTY_DEAL_STAGES = ['Negotiation', 'Booking', 'Closed Won'];
  var FOLLOWUP_RESPONSES = ['', 'Interested', 'Not Interested', 'Pending Response', 'Requested Alternatives', 'Requested Callback', 'Site Visit Scheduled', 'No Match', 'Property Unavailable', 'Information Only'];
  var MOCK_EMAIL_PATTERN = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;
  // Browser mock credentials are synthetic and separate from persisted team/user records; mock is not a security test.
  var MOCK_PASSWORDS = {
    u_admin: 'Admin@123', u_ayesha: 'Agent@123', u_hamza: 'Agent@123', u_sara: 'Agent@123', u_usman: 'Agent@123'
  };
  var MOCK_PASSWORD_RESETS = {};

  function publicUser(user) {
    if (!user) return user;
    var safe = clone(user); delete safe.password; delete safe.newPassword; delete safe.passwordHash; return safe;
  }
  function validMockEmail(email) { return MOCK_EMAIL_PATTERN.test(email); }
  function validMockPassword(password, required) {
    if (password == null || password === '') { if (required) throw new Error('Password is required.'); return; }
    if (typeof password !== 'string' || password.length < 8 || password.length > 1024) throw new Error('Password must be at least 8 characters and no more than 1024 characters.');
  }

  var MOCK_PASSWORD_STORE_KEY = 'estateiq.mock.password-hashes';

  function readMockPasswordRecords() {
    try {
      var raw = window.localStorage.getItem(MOCK_PASSWORD_STORE_KEY);
      var parsed = raw ? JSON.parse(raw) : {};
      return parsed && typeof parsed === 'object' ? parsed : {};
    } catch (err) { return {}; }
  }
  function writeMockPasswordRecords(records) {
    try { window.localStorage.setItem(MOCK_PASSWORD_STORE_KEY, JSON.stringify(records)); } catch (err) { /* memory still works */ }
  }
  function randomMockSalt() {
    var bytes = new Uint8Array(16);
    if (window.crypto && window.crypto.getRandomValues) window.crypto.getRandomValues(bytes);
    else for (var i = 0; i < bytes.length; i++) bytes[i] = Math.floor(Math.random() * 256);
    return Array.prototype.map.call(bytes, function (b) { return ('0' + b.toString(16)).slice(-2); }).join('');
  }
  async function digestMockPassword(salt, password) {
    var Encoder = window.TextEncoder || (typeof TextEncoder !== 'undefined' ? TextEncoder : null);
    var text = salt + '\n' + password;
    if (!window.crypto || !window.crypto.subtle || !Encoder) {
      // Mock-only fallback. This is persistence, not a production security check.
      var fnv = 2166136261;
      for (var i = 0; i < text.length; i++) { fnv ^= text.charCodeAt(i); fnv = Math.imul(fnv, 16777619); }
      return 'fnv1a-32:' + ('00000000' + (fnv >>> 0).toString(16)).slice(-8);
    }
    var bytes = new Encoder().encode(text);
    var digest = await window.crypto.subtle.digest('SHA-256', bytes);
    return Array.prototype.map.call(new Uint8Array(digest), function (b) { return ('0' + b.toString(16)).slice(-2); }).join('');
  }
  async function setMockPassword(userId, password) {
    MOCK_PASSWORDS[userId] = password;
    var salt = randomMockSalt();
    var hash = await digestMockPassword(salt, password);
    if (!hash) return;
    var records = readMockPasswordRecords();
    records[userId] = { salt: salt, hash: hash };
    writeMockPasswordRecords(records);
  }
  async function verifyMockPassword(userId, password) {
    if (MOCK_PASSWORDS[userId] === password) return true;
    var record = readMockPasswordRecords()[userId];
    if (!record || !record.salt || !record.hash) return false;
    var hash = await digestMockPassword(record.salt, String(password || ''));
    return !!hash && hash === record.hash;
  }
  function revokeMockUserSessions(userId) {
    var session = EQ.storage.getSession(C.storageKeys.session, null);
    if (session && session.user && session.user.id === userId) EQ.storage.removeSession(C.storageKeys.session);
  }
  function parseWholeAmount(value, field) {
    if (value == null || value === '' || typeof value === 'boolean') throw new Error(field + ' must be a whole number.');
    if (typeof value !== 'number' && typeof value !== 'string') throw new Error(field + ' must be a whole number.');
    if (typeof value === 'string' && value.trim() === '') throw new Error(field + ' must be a whole number.');
    var numeric = Number(value);
    if (!isFinite(numeric) || numeric < 0 || numeric % 1 !== 0) throw new Error(field + ' must be a non-negative whole number.');
    return numeric;
  }
  function restoreDb(snapshot) {
    var current = db();
    Object.keys(current).forEach(function (key) { delete current[key]; });
    Object.keys(snapshot).forEach(function (key) { current[key] = snapshot[key]; });
    EQ.db.data = current;
  }

  function clone(value) {
    return value == null ? value : JSON.parse(JSON.stringify(value));
  }
  function db() { return EQ.db.get(); }
  function persist() { EQ.db.save(); }
  function leadById(id) { return db().leads.find(function (x) { return x.id === id; }); }
  function activeStageNames() {
    var stages = (db().pipelineStages || []).filter(function (s) { return s.isActive; });
    if (stages.length) return stages.map(function (s) { return s.name; });
    return C.options.statuses.slice();
  }
  function firstActiveStageName() {
    var stages = (db().pipelineStages || []).filter(function (s) { return s.isActive; })
      .slice().sort(function (a, b) { return a.position - b.position; });
    return stages[0] ? stages[0].name : 'New';
  }
  function resolveMockLeadStage(dealStage) {
    var stages = db().pipelineStages || [];
    var hit = stages.find(function (s) { return s.isActive && s.name === dealStage; });
    if (hit) return hit.name;
    if (dealStage === 'Closed Won') {
      var won = stages.find(function (s) { return s.isActive && s.isWon; });
      if (won) return won.name;
    }
    if (dealStage === 'Closed Lost') {
      var lost = stages.find(function (s) { return s.isActive && s.isLost; });
      if (lost) return lost.name;
    }
    return null;
  }
  function syncMockContactClocks(leadId) {
    var lead = leadById(leadId);
    if (!lead) return;
    var comms = (db().communications || []).filter(function (c) { return c.leadId === leadId; });
    var latestComms = function (match) {
      var best = null;
      comms.forEach(function (c) {
        if (!match(c)) return;
        if (!best || String(c.occurredAt) > String(best)) best = c.occurredAt;
      });
      return best;
    };
    var outMax = latestComms(function (c) {
      return c.direction === 'Outbound' && ['Logged', 'Sent', 'Delivered', 'Read'].indexOf(c.status) !== -1;
    });
    var inMax = latestComms(function (c) { return c.direction === 'Inbound'; });
    var fuMax = null;
    (db().followups || []).forEach(function (f) {
      if (f.leadId !== leadId || f.status !== 'Completed' || !f.completedAt) return;
      if (!fuMax || String(f.completedAt) > String(fuMax)) fuMax = f.completedAt;
    });
    var lastOut = null;
    if (outMax && fuMax) lastOut = outMax > fuMax ? outMax : fuMax;
    else lastOut = outMax || fuMax || null;
    lead.lastOutboundAt = lastOut;
    lead.lastInboundAt = inMax;
    lead.lastContactAt = (lastOut && inMax) ? (lastOut > inMax ? lastOut : inMax) : (lastOut || inMax || null);
  }
  function agentName(id) {
    var user = db().users.find(function (x) { return x.id === id; });
    return user ? user.name : 'Unassigned';
  }
  function activity(leadId, agentId, type, text) {
    db().activities.unshift({ id: U.uid('act'), leadId: leadId || null, agentId: agentId || null, type: type, text: text, at: new Date().toISOString() });
  }
  function notify(userId, leadId, type, title, body, id) {
    if (!userId) return null;
    var notifications = db().notifications || (db().notifications = []);
    var item = { id: id || U.uid('notification'), userId: userId, leadId: leadId || null, type: type, title: title, body: body || '', createdAt: new Date().toISOString(), readAt: null, unread: true };
    if (!notifications.some(function (x) { return x.id === item.id; })) notifications.push(item);
    return item;
  }
  function wait(value) {
    return new Promise(function (resolve) {
      window.setTimeout(function () { resolve(clone(value)); }, Number(C.mockDelayMs) || 0);
    });
  }
  function request(method, path, payload, mock, requestOptions) {
    requestOptions = requestOptions || {};
    if (C.apiBaseUrl) {
      var session = EQ.storage.getSession(C.storageKeys.session, null);
      var token = session && session.token;
      var publicPath = path.indexOf('/auth/login') === 0 || path.indexOf('/auth/register') === 0 ||
        path.indexOf('/auth/forgot') === 0 || path.indexOf('/auth/reset') === 0 || path.indexOf('/inquiries') === 0;
      if (!token && !publicPath) {
        // No token means the server would reject this anyway. End the session
        // once with an explanation instead of firing a headerless 401 storm
        // that silently dumps the user back at the sign-in page.
        EQ.storage.removeSession(C.storageKeys.session);
        var here = window.location && window.location.pathname || '';
        if (!here.endsWith('/login.html') && !here.endsWith('/register.html')) {
          window.location.replace((here.indexOf('/pages/') >= 0 ? '../login.html' : 'login.html') + '?reason=session');
        }
        return Promise.reject(new Error('Your session is invalid or has expired. Please sign in again.'));
      }
      var headers = { Accept: 'application/json' };
      if (payload != null) headers['Content-Type'] = 'application/json';
      if (token) {
        headers.Authorization = 'Bearer ' + token;
        // Second channel: preview/tunnel proxies (Arena LM) may drop the
        // standard Authorization header while forwarding custom ones.
        headers['X-EstateIQ-Token'] = token;
      }
      // Tell the server which store held the session when this request was
      // built — the server log uses it to diagnose preview-proxy issues.
      headers['X-EQ-Session'] = (EQ.storage.sessionChannel(C.storageKeys.session) || 'none') + (token ? ':tok' : ':notok');
      Object.keys(requestOptions.headers || {}).forEach(function (name) { headers[name] = requestOptions.headers[name]; });
      var url = String(C.apiBaseUrl).replace(/\/$/, '') + path;
      // Keep credentials out of URLs and server/proxy request logs. Session
      // authentication uses Authorization, X-EstateIQ-Token, and HttpOnly cookie.
      return fetch(url, {
        method: method,
        headers: headers,
        credentials: 'include',
        body: payload == null ? undefined : JSON.stringify(payload)
      }).then(function (res) {
        return res.text().then(function (text) {
          var data = null;
          try { data = text ? JSON.parse(text) : null; } catch (err) { data = { message: text }; }
          if (!res.ok) {
            if (res.status === 401 && path.indexOf('/auth/login') !== 0 && path.indexOf('/auth/register') !== 0) {
              EQ.storage.removeSession(C.storageKeys.session);
              var pathname = window.location && window.location.pathname || '';
              if (!pathname.endsWith("/login.html") && !pathname.endsWith("/register.html")) {
                // Carry the reason so the sign-in page can explain the bounce
                // instead of silently dumping the user back at the form.
                window.location.replace((pathname.indexOf('/pages/') >= 0 ? '../login.html' : 'login.html') + '?reason=session');
              }
            }
            throw new Error((data && (data.message || data.error)) || ('Request failed (' + res.status + ')'));
          }
          return data && Object.prototype.hasOwnProperty.call(data, 'data') ? data.data : data;
        });
      });
    }
    return new Promise(function (resolve, reject) {
      window.setTimeout(function () {
        Promise.resolve().then(mock).then(function (value) { resolve(clone(value)); }, reject);
      }, Number(C.mockDelayMs) || 0);
    });
  }
  function queryString(filters) {
    var params = new URLSearchParams();
    Object.keys(filters || {}).forEach(function (key) {
      var val = filters[key];
      if (val != null && val !== '') params.set(key, val);
    });
    var text = params.toString();
    return text ? '?' + text : '';
  }
  function applyLeadFilters(rows, filters) {
    filters = filters || {};
    var search = String(filters.q || filters.search || '').trim().toLowerCase();
    return rows.filter(function (lead) {
      if (filters.temperature && lead.temperature !== filters.temperature) return false;
      if (filters.status && lead.status !== filters.status) return false;
      if (filters.source && lead.source !== filters.source) return false;
      if (filters.propertyType && lead.propertyType !== filters.propertyType) return false;
      if (filters.agentId && lead.agentId !== filters.agentId) return false;
      if (filters.purpose && lead.purpose !== filters.purpose) return false;
      if (filters.campaignId && lead.campaignId !== filters.campaignId) return false;
      if (filters.priority && lead.priority !== filters.priority) return false;
      if (filters.doNotContact === 'true' || filters.doNotContact === true) { if (!lead.doNotContact) return false; }
      else if (filters.doNotContact === 'false' || filters.doNotContact === false) { if (lead.doNotContact) return false; }
      if (filters.tagId) {
        var tagged = (db().leadTags || []).some(function (t) { return t.leadId === lead.id && t.tagId === filters.tagId; });
        if (!tagged) return false;
      }
      if (!search) return true;
      var haystack = [lead.name, lead.email, lead.phone, lead.location, lead.propertyTitle, lead.source].join(' ').toLowerCase();
      return haystack.indexOf(search) !== -1;
    });
  }
  function sortNewest(rows, field) {
    return rows.sort(function (a, b) { return new Date(b[field || 'createdAt'] || 0) - new Date(a[field || 'createdAt'] || 0); });
  }
  function sortLeadRows(rows, sort) {
    if (sort === 'score') return rows.sort(function (a, b) { return Number(b.score || 0) - Number(a.score || 0) || new Date(b.createdAt) - new Date(a.createdAt) || String(a.id).localeCompare(String(b.id)); });
    if (sort === 'score-asc') return rows.sort(function (a, b) { return Number(a.score || 0) - Number(b.score || 0) || new Date(b.createdAt) - new Date(a.createdAt) || String(a.id).localeCompare(String(b.id)); });
    if (sort === 'budget') return rows.sort(function (a, b) { return Number(b.budgetMax || 0) - Number(a.budgetMax || 0) || new Date(b.createdAt) - new Date(a.createdAt) || String(a.id).localeCompare(String(b.id)); });
    return sortNewest(rows, 'createdAt');
  }
  function pageResult(rows, page, pageSize, extra) {
    var size = Math.floor(Math.min(5000, Math.max(1, Number(pageSize) || C.pageSize || 25)));
    var totalPages = Math.max(1, Math.ceil(rows.length / size));
    var currentPage = Math.min(totalPages, Math.max(1, Math.floor(Number(page) || 1)));
    var result = {
      items: rows.slice((currentPage - 1) * size, currentPage * size),
      pagination: {
        page: currentPage, pageSize: size, totalItems: rows.length, totalPages: totalPages,
        hasNext: currentPage < totalPages, hasPrevious: currentPage > 1
      }
    };
    if (extra) Object.keys(extra).forEach(function (key) { result[key] = extra[key]; });
    return result;
  }
  function syncMockDeal(lead, stage) {
    if (DEAL_STAGES.indexOf(stage) === -1) throw new Error('Deal stage must be one of: ' + DEAL_STAGES.join(', ') + '.');
    var deals = db().deals || [];
    var deal = deals.find(function (x) { return x.leadId === lead.id; });
    if (!deal) throw new Error('Lead not found.');
    var prop = db().properties.find(function (x) { return x.id === deal.propertyId; });
    var active = CONFLICTING_PROPERTY_DEAL_STAGES;
    if (active.indexOf(stage) !== -1) {
      var conflict = deals.some(function (x) { return x.id !== deal.id && x.propertyId === deal.propertyId && active.indexOf(x.stage || 'Booking') !== -1; });
      if (conflict) throw new Error('This property already has another active deal.');
    }
    deal.stage = stage; deal.updatedAt = new Date().toISOString();
    var resolvedLeadStage = resolveMockLeadStage(stage);
    if (resolvedLeadStage) lead.status = resolvedLeadStage;
    lead.updatedAt = deal.updatedAt;
    if (prop) {
      if (stage === 'Closed Won') prop.status = 'Sold';
      else if (stage === 'Closed Lost') {
        var otherActive = deals.some(function (x) { return x.id !== deal.id && x.propertyId === deal.propertyId && active.indexOf(x.stage || 'Booking') !== -1; });
        if (!otherActive) prop.status = 'Available';
      } else if (stage === 'Booking' || stage === 'Negotiation') prop.status = 'Reserved';
      prop.updatedAt = deal.updatedAt;
    }
  }

  function predictionFeaturesFromLead(lead) {
    lead = lead || {};
    var lastContact = lead.lastContactAt || null;
    return {
      source: lead.source || '',
      propertyType: String(lead.propertyType || '').toLowerCase() === 'flat' ? 'Apartment' : (lead.propertyType || ''),
      budget: Number(lead.budgetMax || lead.budgetMin || 0),
      purpose: lead.purpose || '',
      timeline: lead.timeline || '',
      hasEmail: lead.email ? 1 : 0,
      hasPhone: lead.phone ? 1 : 0,
      followupsDone: Number(lead.followupsDone || 0),
      daysSinceLastContact: lastContact
        ? Math.max(0, Math.round((Date.now() - new Date(lastContact).getTime()) / 86400000))
        : null
    };
  }

  function recalculate(lead) {
    // Mock mode has no model; never fabricate a local lead score.
    lead.followupsDone = db().followups.filter(function (followup) { return followup.leadId === lead.id && followup.status === 'Completed'; }).length;
    lead.score = null;
    lead.probability = null;
    lead.temperature = null;
    lead.factors = [];
    lead.modelVersion = null;
    return lead;
  }

  EQ.api = {
    mode: function () { return C.apiBaseUrl ? 'api' : 'mock'; },
    request: request,

    logout: function () {
      return request('POST', '/auth/logout', {}, function () { return { success: true }; });
    },

    getCurrentUser: function () {
      return request('GET', '/auth/me', null, function () {
        var session = EQ.storage.getSession(C.storageKeys.session, null);
        var userId = session && session.user && session.user.id;
        var user = db().users.find(function (x) { return x.id === userId; });
        if (!user || user.active === false) throw new Error('Your session is invalid or has expired. Please sign in again.');
        return publicUser(user);
      });
    },

    login: function (credentials) {
      return request('POST', '/auth/login', credentials, async function () {
        var email = String(credentials.email || '').trim().toLowerCase();
        var user = db().users.find(function (x) { return String(x.email || '').toLowerCase() === email && x.active !== false; });
        if (!user || !(await verifyMockPassword(user.id, credentials.password))) throw new Error('Email or password is incorrect. Try one of the demo accounts below.');
        return { user: publicUser(user), token: null };
      });
    },

    register: function (payload) {
      return request('POST', '/auth/register', payload, async function () {
        var email = String(payload.email || '').trim().toLowerCase();
        var exists = db().users.some(function (x) { return String(x.email || '').toLowerCase() === email; });
        if (exists) throw new Error('An account with this email already exists.');
        validMockPassword(payload.password, true);
        var id = U.uid('user');
        var user = {
          id: id, name: String(payload.name || '').trim(), email: email, role: 'agent', phone: String(payload.phone || '').trim(), title: 'Sales Agent',
          active: true, createdAt: new Date().toISOString()
        };
        await setMockPassword(id, payload.password); db().users.push(user); persist(); return { user: publicUser(user), token: null };
      });
    },

    getUsers: function () {
      return request('GET', '/users', null, function () { return db().users.filter(function (x) { return x.active !== false; }).map(publicUser); });
    },

    getLeads: function (filters) {
      return request('GET', '/leads' + queryString(filters), null, function () {
        filters = filters || {};
        var user = EQ.auth && EQ.auth.current();
        var scoped = db().leads.slice();
        if (user && user.role !== 'admin') scoped = scoped.filter(function (lead) { return lead.agentId === user.id; });
        return sortLeadRows(applyLeadFilters(scoped, filters), filters.sort || 'newest');
      });
    },

    getLeadsPage: function (filters) {
      var params = Object.assign({}, filters || {});
      params.page = Math.max(1, Math.floor(Number(params.page) || 1));
      params.pageSize = Math.floor(Math.min(5000, Math.max(1, Number(params.pageSize) || C.pageSize)));
      params.sort = params.sort || 'newest';
      return request('GET', '/leads' + queryString(params), null, function () {
        var user = EQ.auth && EQ.auth.current();
        var scoped = db().leads.slice();
        if (user && user.role !== 'admin') scoped = scoped.filter(function (lead) { return lead.agentId === user.id; });
        var counts = { All: scoped.length, Hot: 0, Warm: 0, Cold: 0 };
        scoped.forEach(function (lead) { counts[lead.temperature] = (counts[lead.temperature] || 0) + 1; });
        var rows = sortLeadRows(applyLeadFilters(scoped, params), params.sort);
        return pageResult(rows, params.page, params.pageSize, { temperatureCounts: counts });
      });
    },

    getLead: function (id) {
      return request('GET', '/leads/' + encodeURIComponent(id), null, function () {
        var lead = leadById(id); if (!lead) throw new Error('Lead not found.');
        var session = EQ.auth && EQ.auth.current();
        if (session && session.role !== 'admin' && lead.agentId !== session.id) throw new Error('Lead not found.');
        return lead;
      });
    },

    predictLead: function (lead) {
      if (!C.apiBaseUrl) return Promise.reject(new Error('Connect the backend to score leads with the trained model.'));
      var features = predictionFeaturesFromLead(lead);
      return request('POST', '/ml/predict', features, null);
    },

    saveLead: function (payload) {
      return request('POST', '/leads', payload, function () {
        var session = EQ.auth && EQ.auth.current();
        var lead = {
          id: U.uid('lead'), name: String(payload.name || '').trim(), email: String(payload.email || '').trim(),
          phone: String(payload.phone || '').trim(), source: payload.source, propertyType: payload.propertyType,
          propertyTitle: String(payload.propertyTitle || '').trim(), location: String(payload.location || '').trim(),
          budgetMin: Number(payload.budgetMin) || 0, budgetMax: Number(payload.budgetMax) || 0,
          purpose: payload.purpose, timeline: payload.timeline, status: payload.status || firstActiveStageName(),
          temperature: null, score: null, probability: null, factors: [], modelVersion: null,
          agentId: payload.agentId || (session && session.role === 'agent' ? session.id : (db().users.find(function (x) { return x.role === 'agent'; }) || {}).id),
          notes: String(payload.notes || '').trim(), createdAt: new Date().toISOString(), updatedAt: new Date().toISOString(),
          lastContactAt: null, followupsDone: 0,
          requiredSize: payload.requiredSize === '' || payload.requiredSize == null ? null : Number(payload.requiredSize),
          requiredBedrooms: payload.requiredBedrooms === '' || payload.requiredBedrooms == null ? null : Number(payload.requiredBedrooms),
          financingReadiness: payload.financingReadiness || 'Unknown',
          preferredContactTime: String(payload.preferredContactTime || '').trim(),
          outcome: payload.outcome || '', lostReason: payload.status === 'Closed Lost' ? (payload.lostReason || '') : '',
          preferredChannel: payload.preferredChannel || '',
          preferredLanguage: payload.preferredLanguage || '',
          doNotContact: !!payload.doNotContact,
          nextAction: String(payload.nextAction || '').trim(),
          campaignId: payload.campaignId || '',
          priority: payload.priority || 'Normal',
          stageEnteredAt: new Date().toISOString(),
          lastOutboundAt: null, lastInboundAt: null
        };
        if (activeStageNames().indexOf(lead.status) === -1) throw new Error('Pipeline stage is invalid.');
        recalculate(lead);
        db().leads.unshift(lead);
        activity(lead.id, lead.agentId, 'lead_created', agentName(lead.agentId) + ' added lead ' + lead.name);
        persist();
        return lead;
      });
    },

    updateLead: function (id, payload) {
      return request('PATCH', '/leads/' + encodeURIComponent(id), payload, function () {
        var lead = leadById(id); if (!lead) throw new Error('Lead not found.');
        var snapshot = clone(db());
        try {
        var previousOwner = lead.agentId;
        var previousStatus = lead.status;
        var session = EQ.auth && EQ.auth.current();
        if (session && session.role !== 'admin' && payload.agentId != null && payload.agentId !== '' && payload.agentId !== session.id) {
          throw new Error('Agents cannot reassign lead ownership.');
        }
        Object.keys(payload).forEach(function (key) {
          if (payload[key] !== undefined && ['id', 'createdAt', 'score', 'temperature', 'probability', 'factors', 'modelVersion'].indexOf(key) === -1) lead[key] = payload[key];
        });
        if (session && session.role !== 'admin') lead.agentId = session.id;
        if (activeStageNames().indexOf(lead.status) === -1) throw new Error('Pipeline stage is invalid.');
        if (lead.status !== 'Closed Lost') lead.lostReason = '';
        lead.budgetMin = Number(lead.budgetMin) || 0;
        lead.budgetMax = Number(lead.budgetMax) || 0;
        if (lead.status !== 'Closed Lost') lead.lostReason = '';
        lead.updatedAt = new Date().toISOString();
        var statusChanged = payload.status != null && payload.status !== previousStatus;
        var leadDeal = null;
        if (statusChanged) {
          lead.stageEnteredAt = new Date().toISOString();
          leadDeal = (db().deals || []).find(function (x) { return x.leadId === id; }) || null;
          if (leadDeal) {
            if (DEAL_STAGES.indexOf(lead.status) === -1) throw new Error('Leads with a Deal can only move to Negotiation, Booking, Closed Won, or Closed Lost.');
            syncMockDeal(lead, lead.status);
          }
        }
        recalculate(lead);
        var ownerChanged = lead.agentId !== previousOwner;
        if (ownerChanged) {
          db().followups.filter(function (item) { return item.leadId === lead.id; }).forEach(function (item) { item.agentId = lead.agentId; });
          (db().tasks || []).filter(function (item) { return item.leadId === lead.id; }).forEach(function (item) { item.agentId = lead.agentId; });
          db().plans.filter(function (item) { return item.leadId === lead.id; }).forEach(function (item) { item.agentId = lead.agentId; });
          (db().deals || []).filter(function (item) { return item.leadId === lead.id; }).forEach(function (item) { item.agentId = lead.agentId; });
          activity(lead.id, session ? session.id : lead.agentId, 'lead_reassigned', 'Lead ownership transferred from ' + previousOwner + ' to ' + lead.agentId);
        }
        if (statusChanged) {
          if (leadDeal) {
            activity(lead.id, session ? session.id : lead.agentId, 'deal_updated', 'Deal stage updated to ' + lead.status);
            notify(lead.agentId, lead.id, 'deal', 'Deal updated', 'Stage changed to ' + lead.status, 'deal_updated_' + leadDeal.id + '_' + lead.status);
          } else activity(lead.id, session ? session.id : lead.agentId, 'stage_changed', lead.name + ' moved from ' + previousStatus + ' to ' + lead.status);
        } else if (!ownerChanged) {
          activity(lead.id, session ? session.id : lead.agentId, 'lead_updated', 'Lead details updated for ' + lead.name);
        }
        persist(); return lead;
        } catch (err) { restoreDb(snapshot); throw err; }
      });
    },

    deleteLead: function (id) {
      return request('DELETE', '/leads/' + encodeURIComponent(id), null, function () {
        var lead = leadById(id);
        if (!lead) throw new Error('Lead not found.');
        if (db().plans.some(function (plan) { return plan.leadId === id; })) {
          throw new Error('A lead with an installment plan or payment history cannot be deleted; its financial records must be preserved.');
        }
        var deal = (db().deals || []).find(function (x) { return x.leadId === id; }) || null;
        if (deal) {
          var linkedProperty = db().properties.find(function (x) { return x.id === deal.propertyId; });
          if (deal.stage === 'Closed Won' || (linkedProperty && linkedProperty.status === 'Sold')) {
            throw new Error('A lead with a completed sale cannot be deleted; its sales history must be preserved.');
          }
          db().deals = db().deals.filter(function (x) { return x.id !== deal.id; });
          if (deal.stage !== 'Closed Won') {
            var otherActive = db().deals.some(function (x) { return x.propertyId === deal.propertyId && CONFLICTING_PROPERTY_DEAL_STAGES.indexOf(x.stage || 'Booking') !== -1; });
            var prop = db().properties.find(function (x) { return x.id === deal.propertyId; });
            if (prop && prop.status === 'Reserved' && !otherActive) { prop.status = 'Available'; prop.updatedAt = new Date().toISOString(); }
          }
        }
        db().leads = db().leads.filter(function (x) { return x.id !== id; });
        db().followups = db().followups.filter(function (x) { return x.leadId !== id; });
        db().activities = db().activities.filter(function (x) { return x.leadId !== id; });
        persist();
        return { success: true };
      });
    },

    getProperties: function (filters) {
      filters = filters || {};
      return request('GET', '/properties' + queryString(filters), null, function () {
        var rows = db().properties.slice();
        if (filters.status) rows = rows.filter(function (p) { return p.status === filters.status; });
        if (filters.propertyType) rows = rows.filter(function (p) { return p.propertyType === filters.propertyType; });
        if (filters.purpose) rows = rows.filter(function (p) { return p.purpose === filters.purpose; });
        var q = String(filters.q || filters.search || '').trim().toLowerCase();
        if (q) rows = rows.filter(function (p) { return [p.propertyTitle, p.title, p.location, p.propertyType, (p.features || []).join(' ')].join(' ').toLowerCase().indexOf(q) !== -1; });
        return rows.sort(function (a, b) { return String(a.propertyTitle || a.title).localeCompare(String(b.propertyTitle || b.title)); });
      });
    },

    saveProperty: function (payload) {
      return request('POST', '/properties', payload, function () {
        var session = EQ.auth && EQ.auth.current();
        if (!session || session.role !== 'admin') throw new Error('Administrator access is required.');
        var title = String(payload.propertyTitle || payload.title || '').trim();
        var location = String(payload.location || '').trim();
        if (!title || !location) throw new Error('Property title and location are required.');
        var now = new Date().toISOString();
        var prop = {
          id: U.uid('property'), propertyTitle: title, title: title, location: location,
          propertyType: payload.propertyType || 'Apartment', purpose: payload.purpose || 'Buy',
          price: Math.max(0, Number(payload.price) || 0), size: payload.size === '' || payload.size == null ? null : Number(payload.size),
          sizeUnit: payload.sizeUnit || 'sqft', bedrooms: payload.bedrooms === '' || payload.bedrooms == null ? null : Number(payload.bedrooms),
          features: Array.isArray(payload.features) ? payload.features : String(payload.features || '').split(',').map(function (x) { return x.trim(); }).filter(Boolean),
          status: payload.status || 'Available', imageUrl: String(payload.imageUrl || '').trim(), createdAt: now, updatedAt: now
        };
        db().properties.push(prop); persist(); return prop;
      });
    },

    updateProperty: function (id, payload) {
      return request('PATCH', '/properties/' + encodeURIComponent(id), payload, function () {
        var session = EQ.auth && EQ.auth.current();
        if (!session || session.role !== 'admin') throw new Error('Administrator access is required.');
        var prop = db().properties.find(function (x) { return x.id === id; });
        if (!prop) throw new Error('Property not found.');
        Object.keys(payload).forEach(function (key) { if (payload[key] !== undefined) prop[key] = payload[key]; });
        if (payload.title != null && payload.propertyTitle == null) prop.propertyTitle = payload.title;
        if (payload.propertyTitle != null) prop.title = payload.propertyTitle;
        prop.updatedAt = new Date().toISOString(); persist(); return prop;
      });
    },

    deleteProperty: function (id) {
      return request('DELETE', '/properties/' + encodeURIComponent(id), null, function () {
        var session = EQ.auth && EQ.auth.current();
        if (!session || session.role !== 'admin') throw new Error('Administrator access is required.');
        if (db().deals.some(function (x) { return x.propertyId === id; })) throw new Error('A property linked to a deal cannot be deleted.');
        if (db().plans.some(function (x) { return x.propertyId === id; })) throw new Error('A property with payment history cannot be deleted.');
        db().properties = db().properties.filter(function (x) { return x.id !== id; }); persist(); return { success: true };
      });
    },

    getMatchingSummary: function () {
      return request('GET', '/matching-summary', null, function () {
        var session = EQ.auth && EQ.auth.current();
        var scoped = db().leads.slice();
        if (session && session.role !== 'admin') scoped = scoped.filter(function (lead) { return lead.agentId === session.id; });
        var counts = { exact_match: 0, alternatives: 0, no_match: 0, error: 0 };
        sortLeadRows(scoped, 'newest').slice(0, 50).forEach(function (lead) {
          var result;
          try { result = EQ.matching.matchProperties(lead, db().properties, 1); } catch (err) { result = { status: 'error' }; }
          var key = result.status || 'error'; counts[key] = (counts[key] || 0) + 1;
        });
        return counts;
      });
    },

    getMatches: function (leadId, limit) {
      var query = limit ? '?limit=' + encodeURIComponent(limit) : '';
      return request('GET', '/leads/' + encodeURIComponent(leadId) + '/matches' + query, null, function () {
        var lead = leadById(leadId); if (!lead) throw new Error('Lead not found.');
        var session = EQ.auth && EQ.auth.current();
        if (session && session.role !== 'admin' && lead.agentId !== session.id) throw new Error('Lead not found.');
        return EQ.matching.matchProperties(lead, db().properties, limit || 5);
      });
    },

    refreshMatches: function (leadId, limit) {
      var query = limit ? '?limit=' + encodeURIComponent(limit) : '';
      return request('POST', '/leads/' + encodeURIComponent(leadId) + '/matches/refresh' + query, {}, function () {
        var lead = leadById(leadId); if (!lead) throw new Error('Lead not found.');
        var session = EQ.auth && EQ.auth.current();
        if (session && session.role !== 'admin' && lead.agentId !== session.id) throw new Error('Lead not found.');
        return EQ.matching.matchProperties(lead, db().properties, limit || 5);
      });
    },

    getFollowups: function (filters) {
      return request('GET', '/followups' + queryString(filters), null, function () {
        filters = filters || {};
        var all = db().followups.slice();
        var session = EQ.auth && EQ.auth.current();
        if (session && session.role !== 'admin') {
          all = all.filter(function (f) { return f.agentId === session.id; });
        }
        if (filters.status) all = all.filter(function (f) { return U.followupStatus(f) === filters.status || f.status === filters.status; });
        if (filters.leadId) all = all.filter(function (f) { return f.leadId === filters.leadId; });
        if (filters.agentId) all = all.filter(function (f) { return f.agentId === filters.agentId; });
        if (filters.bucket === 'overdue') all = all.filter(function (f) { return f.status === 'Pending' && U.followupStatus(f) === 'Overdue'; });
        if (filters.bucket === 'today') all = all.filter(function (f) { return f.status === 'Pending' && U.isToday(f.dueAt); });
        if (filters.bucket === 'upcoming') all = all.filter(function (f) { return f.status === 'Pending' && !U.isToday(f.dueAt) && U.followupStatus(f) !== 'Overdue'; });
        if (filters.bucket === 'completed') all = all.filter(function (f) { return f.status === 'Completed'; });
        all.sort(function (a, b) { return new Date(a.dueAt) - new Date(b.dueAt); });
        if (filters.page != null || filters.pageSize != null) return pageResult(all, filters.page, filters.pageSize != null ? filters.pageSize : 50);
        return all;
      });
    },

    createFollowup: function (payload) {
      return request('POST', '/followups', payload, function () {
        var lead = leadById(payload.leadId);
        if (!lead) throw new Error('Select a valid lead.');
        var session = EQ.auth && EQ.auth.current();
        if (session && session.role !== 'admin' && lead.agentId !== session.id) throw new Error('Lead not found.');
        var f = {
          id: U.uid('fu'), leadId: lead.id, agentId: payload.agentId || (session && session.id) || lead.agentId,
          type: payload.type || 'Call', dueAt: payload.dueAt || new Date().toISOString(), status: 'Pending',
          completedAt: null, outcome: '', notes: String(payload.notes || '').trim(), createdAt: new Date().toISOString()
        };
        db().followups.push(f);
        activity(lead.id, f.agentId, 'followup_scheduled', 'Scheduled a ' + f.type + ' follow-up with ' + lead.name);
        persist();
        return f;
      });
    },

    updateFollowup: function (id, payload) {
      return request('PATCH', '/followups/' + encodeURIComponent(id), payload, function () {
        var f = db().followups.find(function (x) { return x.id === id; });
        if (!f) throw new Error('Follow-up not found.');
        var session = EQ.auth && EQ.auth.current();
        if (session && session.role !== 'admin' && f.agentId !== session.id) throw new Error('Follow-up not found.');
        if (f.status === 'Completed') throw new Error('A completed follow-up cannot be rescheduled.');
        var requestedLeadId = payload.leadId || f.leadId;
        var destinationLead = db().leads.find(function (x) { return x.id === requestedLeadId; });
        if (!destinationLead) throw new Error('Select a valid lead.');
        if (session && session.role !== 'admin' && destinationLead.agentId !== session.id) throw new Error('Lead not found.');
        f.leadId = destinationLead.id;
        f.agentId = destinationLead.agentId;
        if (payload.type) f.type = payload.type;
        if (payload.dueAt) f.dueAt = payload.dueAt;
        if (payload.notes !== undefined) f.notes = String(payload.notes || '').trim();
        activity(f.leadId, session ? session.id : f.agentId, 'followup_scheduled', 'Updated the ' + f.type + ' follow-up reminder');
        persist();
        return f;
      });
    },

    completeFollowup: function (id, payload) {
      return request('PATCH', '/followups/' + encodeURIComponent(id) + '/complete', payload || {}, function () {
        var f = db().followups.find(function (x) { return x.id === id; });
        if (!f) throw new Error('Follow-up not found.');
        var session = EQ.auth && EQ.auth.current();
        if (session && session.role !== 'admin' && f.agentId !== session.id) throw new Error('Follow-up not found.');
        if (f.status === 'Completed') return f;
        var rawCustomerResponse = payload && payload.customerResponse != null ? payload.customerResponse : '';
        if (rawCustomerResponse !== '' && typeof rawCustomerResponse !== 'string') throw new Error('Customer response is not supported.');
        var customerResponse = String(rawCustomerResponse).trim();
        if (customerResponse && FOLLOWUP_RESPONSES.indexOf(customerResponse) === -1) throw new Error('Customer response is not supported.');
        f.status = 'Completed';
        f.completedAt = new Date().toISOString();
        f.outcome = String((payload && payload.outcome) || 'Completed');
        f.notes = String((payload && payload.notes) || f.notes || '').trim();
        f.customerResponse = customerResponse;
        var lead = leadById(f.leadId);
        if (lead) {
          lead.lastContactAt = f.completedAt;
          lead.updatedAt = f.completedAt;
          if (f.customerResponse && Object.prototype.hasOwnProperty.call(FOLLOWUP_RESPONSE_TO_LEAD_OUTCOME, f.customerResponse)) {
            lead.outcome = FOLLOWUP_RESPONSE_TO_LEAD_OUTCOME[f.customerResponse];
          }
          recalculate(lead);
          activity(lead.id, session ? session.id : f.agentId, 'followup_completed', 'Completed a ' + f.type + ' follow-up with ' + lead.name + ': ' + f.outcome);
        }
        persist();
        return f;
      });
    },

    getPlans: function () {
      return request('GET', '/installments/plans', null, function () {
        var session = EQ.auth && EQ.auth.current(); var rows = db().plans.slice();
        if (session && session.role !== 'admin') {
          rows = rows.filter(function (p) { return p.agentId === session.id; });
          var ownLeadIds = db().leads.filter(function (l) { return l.agentId === session.id; }).map(function (l) { return l.id; });
          rows = rows.filter(function (p) { return ownLeadIds.indexOf(p.leadId) !== -1; });
        }
        return rows.sort(function (a, b) { return new Date(b.createdAt) - new Date(a.createdAt); });
      });
    },

    createPlan: function (payload) {
      return request('POST', '/installments/plans', payload, function () {
        var lead = leadById(payload.leadId);
        if (!lead) throw new Error('Select a valid lead.');
        var session = EQ.auth && EQ.auth.current();
        if (session && session.role !== 'admin' && lead.agentId !== session.id) throw new Error('You can only create a plan for a lead assigned to your account.');
        if (PLAN_ELIGIBLE_STATUSES.indexOf(lead.status) < 0) throw new Error('Installment plans are only available for leads in these stages: ' + PLAN_ELIGIBLE_STATUSES.slice().sort().join(', ') + '.');
        if (db().plans.some(function (p) { return p.leadId === lead.id; })) throw new Error('This lead already has an installment plan.');
        var total = Math.round(Number(payload.totalAmount) || 0);
        var down = Math.round(Number(payload.downPayment) || 0);
        var count = Math.floor(Number(payload.installmentsCount) || 0);
        var frequency = payload.frequency || 'Monthly';
        if (!total || total <= 0 || down < 0 || down >= total) throw new Error('Enter a valid total value and a down payment below the total.');
        if (!count || count > 60) throw new Error('Choose between 1 and 60 installments.');
        if (C.options.frequencies.indexOf(frequency) < 0) throw new Error('Choose a supported payment frequency.');
        var start = U.parseDate(payload.startDate) || U.addDays(new Date(), 30);
        var planId = U.uid('plan');
        var deal = db().deals.find(function (x) { return x.leadId === lead.id; }) || null;
        var linkedProperty = deal ? db().properties.find(function (x) { return x.id === deal.propertyId; }) : null;
        var plan = {
          id: planId, leadId: lead.id, agentId: lead.agentId,
          propertyTitle: linkedProperty ? (linkedProperty.propertyTitle || linkedProperty.title) : lead.propertyTitle,
          propertyId: deal ? deal.propertyId : null, dealId: deal ? deal.id : null,
          totalAmount: total, downPayment: down,
          installmentsCount: count, frequency: frequency, startDate: U.toISODate(start),
          status: 'Active', createdAt: new Date().toISOString()
        };
        db().plans.push(plan);
        if (down > 0) db().installments.push({ id: planId + '_i0', planId: planId, number: 0, dueDate: U.toISODate(start), amount: down, paidAmount: 0, status: 'Pending', paidDate: null });
        var financed = total - down;
        var per = Math.floor(financed / count);
        var interval = frequency === 'Quarterly' ? 3 : 1;
        for (var i = 1; i <= count; i++) {
          var amount = i === count ? financed - per * (count - 1) : per;
          var dueDate = U.addMonths(start, i * interval);
          db().installments.push({ id: planId + '_i' + i, planId: planId, number: i, dueDate: U.toISODate(dueDate), amount: amount, paidAmount: 0, status: 'Pending', paidDate: null });
        }
        activity(lead.id, lead.agentId, 'plan_created', 'Created a ' + count + ' ' + frequency.toLowerCase() + ' installment plan for ' + lead.name);
        persist();
        return plan;
      });
    },

    getInstallments: function (planId) {
      var path = '/installments' + (planId ? '?planId=' + encodeURIComponent(planId) : '');
      return request('GET', path, null, function () {
        var session = EQ.auth && EQ.auth.current(); var planMap = {}; db().plans.forEach(function (p) { planMap[p.id] = p; });
        var leadMap = {}; db().leads.forEach(function (l) { leadMap[l.id] = l; });
        var rows = db().installments.filter(function (x) { return !planId || x.planId === planId; });
        if (session && session.role !== 'admin') rows = rows.filter(function (x) {
          var plan = planMap[x.planId]; return plan && plan.agentId === session.id && leadMap[plan.leadId] && leadMap[plan.leadId].agentId === session.id;
        });
        return rows.sort(function (a, b) { return new Date(a.dueDate) - new Date(b.dueDate); });
      });
    },

    getPayments: function () {
      return request('GET', '/payments' + (C.apiBaseUrl ? '?page=1&pageSize=5000' : ''), null, function () {
        var session = EQ.auth && EQ.auth.current(); var planMap = {}; db().plans.forEach(function (p) { planMap[p.id] = p; });
        var leadMap = {}; db().leads.forEach(function (l) { leadMap[l.id] = l; }); var rows = db().payments.slice();
        if (session && session.role !== 'admin') rows = rows.filter(function (payment) {
          var plan = planMap[payment.planId]; return plan && plan.agentId === session.id && leadMap[plan.leadId] && leadMap[plan.leadId].agentId === session.id;
        });
        return rows.sort(function (a, b) { return new Date(b.date) - new Date(a.date); });
      }).then(function (result) { return result && result.items ? result.items : (result || []); });
    },

    recordPayment: function (payload, idempotencyKey) {
      idempotencyKey = idempotencyKey || U.uid('payment');
      var requestFingerprint = JSON.stringify({
        installmentId: String(payload.installmentId), amount: Number(payload.amount),
        method: payload.method || 'Bank Transfer', reference: String(payload.reference || '').trim()
      });
      return request('POST', '/payments', payload, function () {
        var requestStore = db().paymentRequests || (db().paymentRequests = []);
        var priorRequest = requestStore.find(function (item) { return item.key === idempotencyKey; });
        if (priorRequest) {
          if (priorRequest.fingerprint !== requestFingerprint) throw new Error('This payment request key was already used for different details.');
          return priorRequest.response;
        }
        var ins = db().installments.find(function (x) { return x.id === payload.installmentId; });
        if (!ins) throw new Error('Installment not found.');
        var session = EQ.auth && EQ.auth.current();
        var due = Math.max(0, Number(ins.amount) - Number(ins.paidAmount || 0));
        var amount = Number(payload.amount);
        if (!amount || amount <= 0 || amount > due + 0.01) throw new Error('Enter an amount up to the remaining balance of ' + U.formatCurrency(due) + '.');
        var plan = db().plans.find(function (x) { return x.id === ins.planId; });
        if (!plan) throw new Error('Installment plan not found.');
        if (session && session.role !== 'admin') {
          if (plan.agentId !== session.id) throw new Error('Installment not found.');
          var ownedLead = leadById(plan.leadId);
          if (ownedLead && ownedLead.agentId !== session.id) throw new Error('Installment not found.');
        }
        var lead = leadById(plan.leadId);
        ins.paidAmount = Number(ins.paidAmount || 0) + amount;
        var remaining = Math.max(0, ins.amount - ins.paidAmount);
        ins.status = remaining <= 0.01 ? 'Paid' : 'Partial';
        ins.paidDate = new Date().toISOString().slice(0, 10);
        var payment = {
          id: U.uid('pay'), installmentId: ins.id, planId: plan.id, leadId: plan.leadId,
          propertyId: plan.propertyId || null, dealId: plan.dealId || null,
          amount: amount, date: ins.paidDate, method: payload.method || 'Bank Transfer',
          reference: String(payload.reference || ('TXN-' + Math.floor(100000 + Math.random() * 900000))),
          receiptNo: 'RCP-' + new Date().getFullYear() + '-' + String(Date.now()).slice(-6)
        };
        db().payments.unshift(payment);
        var siblings = db().installments.filter(function (x) { return x.planId === plan.id; });
        if (siblings.every(function (x) { return x.status === 'Paid'; })) plan.status = 'Completed';
        if (lead) activity(lead.id, plan.agentId, 'payment_received', 'Payment of ' + U.formatCurrency(amount) + ' received from ' + lead.name + ' · ' + payment.receiptNo);
        notify(plan.agentId, plan.leadId, 'payment', 'Payment received', 'Payment of ' + U.formatCurrency(amount) + ' · ' + payment.receiptNo, 'payment_received_' + payment.id);
        var result = { payment: payment, installment: ins, plan: plan };
        requestStore.push({ key: idempotencyKey, fingerprint: requestFingerprint, response: clone(result) });
        persist();
        return result;
      }, { headers: { 'Idempotency-Key': idempotencyKey } });
    },

    getModelMetrics: function () {
      return request('GET', '/ml/metrics', null, function () { return db().model; });
    },

    getActivities: function (filters) {
      return request('GET', '/activities' + queryString(filters), null, function () {
        filters = filters || {};
        var session = EQ.auth && EQ.auth.current(); var rows = db().activities.slice();
        if (session && session.role !== 'admin') {
          var ownLeadIds = db().leads.filter(function (l) { return l.agentId === session.id; }).map(function (l) { return l.id; });
          rows = rows.filter(function (x) { return x.leadId ? ownLeadIds.indexOf(x.leadId) !== -1 : x.agentId === session.id; });
        }
        if (filters.leadId) rows = rows.filter(function (x) { return x.leadId === filters.leadId; });
        if (filters.agentId) rows = rows.filter(function (x) { return x.agentId === filters.agentId; });
        rows.sort(function (a, b) { return new Date(b.at) - new Date(a.at); });
        if (filters.limit) rows = rows.slice(0, Number(filters.limit));
        return rows;
      });
    },

    selectMatch: function (leadId, propertyId, payload) {
      payload = payload || {};
      return request('POST', '/leads/' + encodeURIComponent(leadId) + '/matches/' + encodeURIComponent(propertyId) + '/select', payload, function () {
        var lead = leadById(leadId); if (!lead) throw new Error('Lead not found.');
        var prop = db().properties.find(function (x) { return x.id === propertyId; });
        if (!prop || prop.status !== 'Available') throw new Error('Choose an available property.');
        if (db().deals.some(function (x) { return x.leadId === leadId; })) throw new Error('This lead already has a deal.');
        if (db().deals.some(function (x) { return x.propertyId === propertyId && CONFLICTING_PROPERTY_DEAL_STAGES.indexOf(x.stage || 'Booking') !== -1; })) throw new Error('This property is already reserved.');
        var session = EQ.auth && EQ.auth.current();
        var agreedPrice = parseWholeAmount(payload.agreedPrice == null ? prop.price : payload.agreedPrice, 'Agreed price');
        var bookingAmount = parseWholeAmount(payload.bookingAmount == null ? 0 : payload.bookingAmount, 'Booking amount');
        if (bookingAmount > agreedPrice) throw new Error('Booking amount cannot exceed agreed price.');
        var deal = {
          id: U.uid('deal'), leadId: leadId, propertyId: propertyId, agentId: lead.agentId,
          stage: 'Booking', agreedPrice: agreedPrice, bookingAmount: bookingAmount, notes: String(payload.notes || '').trim(),
          createdAt: new Date().toISOString(), updatedAt: new Date().toISOString()
        };
        db().deals.push(deal); prop.status = 'Reserved'; prop.updatedAt = deal.updatedAt;
        var bookingLeadStage = resolveMockLeadStage('Booking');
        if (bookingLeadStage) lead.status = bookingLeadStage;
        lead.updatedAt = deal.updatedAt;
        activity(leadId, session ? session.id : lead.agentId, 'deal_created', 'Created Booking for ' + (prop.propertyTitle || prop.title));
        notify(lead.agentId, leadId, 'deal', 'Property booking created', prop.propertyTitle || prop.title, 'deal_created_' + deal.id);
        recalculate(lead); persist(); return deal;
      });
    },

    createDeal: function (payload) {
      if (C.apiBaseUrl) return request('POST', '/deals', payload, null);
      return EQ.api.selectMatch(payload.leadId, payload.propertyId, payload);
    },

    getDeals: function () {
      return request('GET', '/deals', null, function () {
        var session = EQ.auth && EQ.auth.current();
        var rows = db().deals.slice();
        if (session && session.role !== 'admin') rows = rows.filter(function (x) { return x.agentId === session.id; });
        return rows.sort(function (a, b) { return new Date(b.createdAt) - new Date(a.createdAt); });
      });
    },

    updateDeal: function (id, payload) {
      return request('PATCH', '/deals/' + encodeURIComponent(id), payload, function () {
        var session = EQ.auth && EQ.auth.current();
        var deal = db().deals.find(function (x) { return x.id === id; });
        if (!deal || (session && session.role !== 'admin' && deal.agentId !== session.id)) throw new Error('Deal not found.');
        var snapshot = clone(db());
        try {
        var agreedPrice = payload.agreedPrice != null ? parseWholeAmount(payload.agreedPrice, 'Agreed price') : parseWholeAmount(deal.agreedPrice, 'Agreed price');
        var bookingAmount = payload.bookingAmount != null ? parseWholeAmount(payload.bookingAmount, 'Booking amount') : parseWholeAmount(deal.bookingAmount || 0, 'Booking amount');
        if (bookingAmount > agreedPrice) throw new Error('Booking amount cannot exceed agreed price.');
        var lead = leadById(deal.leadId); if (!lead) throw new Error('Lead not found.');
        // Validate stage before mutating any Deal, Lead, or property field.
        if (payload.stage !== undefined && payload.stage !== null) {
          if (DEAL_STAGES.indexOf(payload.stage) === -1) throw new Error('Deal stage must be one of: ' + DEAL_STAGES.join(', ') + '.');
        }
        deal.agreedPrice = agreedPrice; deal.bookingAmount = bookingAmount;
        if (payload.notes !== undefined) deal.notes = String(payload.notes || '').trim();
        if (payload.stage !== undefined && payload.stage !== null) {
          syncMockDeal(lead, payload.stage);
        } else {
          deal.updatedAt = new Date().toISOString();
        }
        var sessionUser = session || {};
        activity(deal.leadId, sessionUser.id || deal.agentId, 'deal_updated', 'Deal stage updated to ' + deal.stage);
        notify(deal.agentId, deal.leadId, 'deal', 'Deal updated', 'Stage changed to ' + deal.stage, 'deal_updated_' + id + '_' + deal.stage);
        recalculate(lead); persist(); return deal;
        } catch (err) { restoreDb(snapshot); throw err; }
      });
    },

    submitInquiry: function (payload) {
      return request('POST', '/inquiries', payload, function () {
        var session = db().users.find(function (x) { return x.role === 'agent' && x.active !== false; }) || db().users.find(function (x) { return x.role === 'admin'; });
        var id = U.uid('lead'); var now = new Date().toISOString();
        var propertyType = payload.propertyType || 'Apartment'; var location = String(payload.location || '').trim();
        var lead = {
          id: id, name: String(payload.name || '').trim(), email: String(payload.email || '').trim(), phone: String(payload.phone || '').trim(),
          source: 'Website', propertyType: propertyType, propertyTitle: String(payload.propertyTitle || (propertyType + ' · ' + location)).trim(),
          location: location, budgetMin: Number(payload.budgetMin) || 0, budgetMax: Number(payload.budgetMax) || 0,
          purpose: payload.purpose || 'Buy', timeline: payload.timeline || '1-3 Months', status: 'New', temperature: null,
          score: null, probability: null, factors: [], modelVersion: null, agentId: session ? session.id : null,
          notes: String(payload.notes || '').trim(), createdAt: now, updatedAt: now, lastContactAt: null, followupsDone: 0,
          requiredSize: payload.requiredSize === '' || payload.requiredSize == null ? null : Number(payload.requiredSize),
          requiredBedrooms: payload.requiredBedrooms === '' || payload.requiredBedrooms == null ? null : Number(payload.requiredBedrooms),
          financingReadiness: payload.financingReadiness || 'Unknown', preferredContactTime: String(payload.preferredContactTime || '').trim(),
          outcome: 'Pending Response'
        };
        recalculate(lead); db().leads.unshift(lead);
        notify(lead.agentId, id, 'inquiry', 'New customer inquiry', lead.name, 'inquiry_' + id);
        persist(); return { success: true, id: id, message: 'Your inquiry has been received.' };
      });
    },

    getTeam: function () {
      return request('GET', '/team', null, function () {
        var session = EQ.auth && EQ.auth.current(); if (!session || session.role !== 'admin') throw new Error('Administrator access is required.');
        return db().users.slice().map(publicUser);
      });
    },

    saveTeamMember: function (payload) {
      return request('POST', '/team', payload, async function () {
        var session = EQ.auth && EQ.auth.current(); if (!session || session.role !== 'admin') throw new Error('Administrator access is required.');
        var name = String(payload.name || '').trim(); if (name.length < 2) throw new Error('Name must contain at least 2 characters.');
        var email = String(payload.email || '').trim().toLowerCase(); if (!validMockEmail(email)) throw new Error('Enter a valid email address.');
        if (db().users.some(function (x) { return String(x.email || '').toLowerCase() === email; })) throw new Error('An account with this email already exists.');
        validMockPassword(payload.password, true);
        var role = String(payload.role || 'agent').trim(); if (role !== 'admin' && role !== 'agent') throw new Error('Role must be admin or agent.');
        var active = payload.active == null ? true : payload.active; if (typeof active !== 'boolean') throw new Error('active must be true or false.');
        var id = U.uid('user');
        var user = {
          id: id, name: name, email: email, role: role, phone: String(payload.phone || '').trim(),
          title: String(payload.title || '').trim() || (role === 'admin' ? 'Managing Director' : 'Sales Agent'), active: active, createdAt: new Date().toISOString()
        };
        await setMockPassword(id, payload.password);
        db().users.push(user); persist(); return publicUser(user);
      });
    },

    updateTeamMember: function (id, payload) {
      return request('PATCH', '/team/' + encodeURIComponent(id), payload, async function () {
        var session = EQ.auth && EQ.auth.current(); if (!session || session.role !== 'admin') throw new Error('Administrator access is required.');
        var user = db().users.find(function (x) { return x.id === id; }); if (!user) throw new Error('User not found.');
        var name = String(payload.name == null ? user.name : payload.name).trim(); if (name.length < 2) throw new Error('Name must contain at least 2 characters.');
        var email = String(payload.email == null ? user.email : payload.email).trim().toLowerCase(); if (!validMockEmail(email)) throw new Error('Enter a valid email address.');
        if (db().users.some(function (x) { return x.id !== id && String(x.email || '').toLowerCase() === email; })) throw new Error('An account with this email already exists.');
        var role = String(payload.role == null ? user.role : payload.role).trim(); if (role !== 'admin' && role !== 'agent') throw new Error('Role must be admin or agent.');
        var active = payload.active == null ? user.active !== false : payload.active; if (typeof active !== 'boolean') throw new Error('active must be true or false.');
        var removingAdmin = user.role === 'admin' && user.active !== false && (role !== 'admin' || !active);
        if (removingAdmin) {
          var otherAdmins = db().users.filter(function (x) { return x.id !== id && x.role === 'admin' && x.active !== false; }).length;
          if (otherAdmins < 1) throw new Error('At least one active administrator must remain.');
        }
        if (payload.newPassword !== undefined && payload.newPassword !== null && payload.newPassword !== '') validMockPassword(payload.newPassword, true);

        user.name = name; user.email = email; user.role = role; user.active = active;
        user.phone = String(payload.phone == null ? (user.phone || '') : payload.phone).trim();
        user.title = String(payload.title == null ? (user.title || '') : payload.title).trim();
        if (payload.newPassword) await setMockPassword(id, payload.newPassword);
        if (!active) revokeMockUserSessions(id);
        persist(); return publicUser(user);
      });
    },

    getBootstrap: function () {
      return request('GET', '/bootstrap', null, function () {
        var session = EQ.auth && EQ.auth.current();
        if (!session) throw new Error('Your session is invalid or has expired.');
        return EQ.api.getNotifications().then(function (result) {
          var isAdmin = session.role === 'admin';
          var rows = db().followups.filter(function (f) { return isAdmin || f.agentId === session.id; });
          var followupCounts = {
            today: rows.filter(function (f) { return f.status === 'Pending' && U.isToday(f.dueAt); }).length,
            overdue: rows.filter(function (f) { return f.status === 'Pending' && U.followupStatus(f) === 'Overdue'; }).length
          };
          var myTasks = (db().tasks || []).filter(function (t) {
            if (isAdmin) return true;
            var lead = leadById(t.leadId);
            return t.agentId === session.id && (!lead || lead.agentId === session.id);
          });
          var openTasks = myTasks.filter(function (t) { return t.status === 'Pending' || t.status === 'InProgress'; });
          var taskCounts = {
            today: openTasks.filter(function (t) { return U.isToday(t.dueAt); }).length,
            overdue: openTasks.filter(function (t) { return new Date(t.dueAt).getTime() < Date.now(); }).length,
            open: openTasks.length
          };
          var stages = (db().pipelineStages || []).filter(function (s) { return s.isActive; })
            .sort(function (a, b) { return a.position - b.position; });
          if (!stages.length) stages = EQ.CONFIG.options.statuses.map(function (name, idx) {
            return { id: 'stage_' + (idx + 1), name: name, position: idx + 1, color: '', isWon: false, isLost: false, isActive: true };
          });
          var crm = {
            stages: stages,
            stageNames: stages.map(function (s) { return s.name; }),
            tags: clone(db().tags || []),
            campaigns: clone((db().campaigns || []).filter(function (c) { return c.status === 'Active'; })),
            sla: clone((db().slaPolicies || []).find(function (p) { return p.isActive; }) || null),
            options: {
              preferredChannels: ['Call', 'Email', 'SMS', 'WhatsApp'],
              preferredLanguages: ['English', 'English/Urdu', 'Urdu'],
              priorities: ['High', 'Low', 'Normal', 'Urgent'],
              taskTypes: ['Call', 'Document', 'Email', 'Escalation', 'General', 'Meeting', 'Site Visit', 'SMS', 'WhatsApp'],
              taskStatuses: ['Cancelled', 'Completed', 'InProgress', 'Pending'],
              communicationChannels: ['Call', 'Email', 'Meeting', 'Note', 'SMS', 'WhatsApp'],
              communicationDirections: ['Inbound', 'Internal', 'Outbound'],
              communicationStatuses: ['Draft', 'Delivered', 'Failed', 'Logged', 'Read', 'Received', 'Sent'],
              consentChannels: ['Call', 'Email', 'SMS', 'WhatsApp'],
              consentStatuses: ['Denied', 'Granted', 'OptedOut', 'Unknown']
            }
          };
          return {
            user: publicUser(session),
            unreadCount: Number(result.unreadCount || 0),
            followupCounts: followupCounts,
            taskCounts: taskCounts,
            crm: crm
          };
        });
      });
    },

    getNotifications: function () {
      return request('GET', '/notifications', null, function () {
        var session = EQ.auth && EQ.auth.current(); var userId = session ? session.id : '';
        var isAdmin = !!session && session.role === 'admin';
        var notifications = db().notifications || (db().notifications = []);
        var rows = notifications.filter(function (x) { return x.userId === userId; });
        var now = new Date().toISOString(), nowMs = Date.now();
        var today = U.toISODate(new Date());
        var leadMap = {}; db().leads.forEach(function (l) { leadMap[l.id] = l; });
        var dueFollowups = db().followups.filter(function (f) {
          return f.status === 'Pending' && new Date(f.dueAt) <= new Date(nowMs) && (isAdmin || f.agentId === userId);
        }).slice(0, 100);
        dueFollowups.forEach(function (f) {
          var id = 'followup_due_' + f.id; if (notifications.some(function (x) { return x.id === id; })) return;
          var recipient = f.agentId || userId;
          var n = { id: id, userId: recipient, leadId: f.leadId, type: 'followup', title: f.type + ' due', body: (leadMap[f.leadId] ? leadMap[f.leadId].name : 'Lead') + ' · ' + (f.notes || 'Follow-up scheduled'), createdAt: now, readAt: null, unread: true };
          notifications.push(n);
        });
        var activeFollowupIds = dueFollowups.map(function (f) { return 'followup_due_' + f.id; });

        var planMap = {}; db().plans.forEach(function (p) { planMap[p.id] = p; });
        var duePayments = db().installments.filter(function (i) {
          if (i.status === 'Paid' || !i.dueDate || i.dueDate > today) return false;
          var plan = planMap[i.planId]; if (!plan) return false;
          return isAdmin || plan.agentId === userId;
        }).slice(0, 100);
        duePayments.forEach(function (i) {
          var id = 'payment_due_' + i.id; if (notifications.some(function (x) { return x.id === id; })) return;
          var plan = planMap[i.planId] || {}; var lead = leadMap[plan.leadId] || {};
          var recipient = plan.agentId || userId;
          var outstanding = Math.max(0, Number(i.amount || 0) - Number(i.paidAmount || 0));
          var n = { id: id, userId: recipient, leadId: plan.leadId || null, type: 'payment', title: i.dueDate < today ? 'Overdue payment' : 'Payment due today', body: (lead.name || 'Lead') + ' · ' + (plan.propertyTitle || '') + ' · PKR ' + Math.round(outstanding).toLocaleString('en-PK'), createdAt: now, readAt: null, unread: true };
          notifications.push(n);
        });
        var activePaymentIds = duePayments.map(function (i) { return 'payment_due_' + i.id; });

        // Phase 1 parity: overdue tasks surface as notifications too.
        var dueTasks = (db().tasks || []).filter(function (t) {
          if (t.status !== 'Pending' && t.status !== 'InProgress') return false;
          if (new Date(t.dueAt) > new Date(nowMs)) return false;
          return isAdmin || t.agentId === userId;
        }).slice(0, 100);
        dueTasks.forEach(function (t) {
          var id = 'task_due_' + t.id; if (notifications.some(function (x) { return x.id === id; })) return;
          var recipient = t.agentId || userId;
          var n = { id: id, userId: recipient, leadId: t.leadId, type: 'task', title: 'Task overdue: ' + t.title, body: (leadMap[t.leadId] ? leadMap[t.leadId].name : 'Lead') + ' · ' + t.type + ' · ' + t.priority, createdAt: now, readAt: null, unread: true };
          notifications.push(n);
        });
        var activeTaskIds = dueTasks.map(function (t) { return 'task_due_' + t.id; });
        var activeIds = activeFollowupIds.concat(activePaymentIds).concat(activeTaskIds);

        // Phase 1 parity — SLA breach + admin escalation, mirroring
        // sync_due_notifications (backend app.py): first-response breach per
        // the active SLA policy, overdue-task escalations for admins, and
        // stale generated-id retirement below.
        var slaPolicy = (db().slaPolicies || []).find(function (p) { return p.isActive; });
        if (slaPolicy) {
          var frCutoff = new Date(nowMs - (Number(slaPolicy.firstResponseHours) || 24) * 3600e3).toISOString();
          var fuCutoff = new Date(nowMs - (Number(slaPolicy.followupOverdueHours) || 24) * 3600e3).toISOString();
          var escalationAdmins = isAdmin && slaPolicy.escalateToAdmin
            ? db().users.filter(function (u) { return u.role === 'admin' && u.active !== false; }).map(function (u) { return u.id; })
            : [];
          var wonLostNames = (db().pipelineStages || []).filter(function (s) { return s.isWon || s.isLost; }).map(function (s) { return s.name; });
          var slaActive = [];
          db().leads.forEach(function (l) {
            if (!isAdmin && l.agentId !== userId) return;
            if (l.doNotContact) return;
            var stageBase = String(l.stageEnteredAt || l.createdAt || '');
            if (!stageBase || stageBase >= frCutoff) return;
            if (l.lastOutboundAt && String(l.lastOutboundAt) >= stageBase) return;
            if (wonLostNames.indexOf(l.status) !== -1) return;
            var ownerId = l.agentId;
            slaActive.push({ id: 'sla_first_' + l.id, userId: ownerId, leadId: l.id });
            escalationAdmins.forEach(function (adminId) {
              if (adminId === ownerId) return;
              slaActive.push({ id: 'sla_first_' + l.id + '_a' + adminId, userId: adminId, leadId: l.id });
            });
          });
          if (escalationAdmins.length) {
            (db().tasks || []).forEach(function (t) {
              if (t.status !== 'Pending' && t.status !== 'InProgress') return;
              if (!t.dueAt || String(t.dueAt) >= fuCutoff) return;
              escalationAdmins.forEach(function (adminId) {
                if (adminId === t.agentId) return;
                slaActive.push({ id: 'task_escal_' + t.id + '_a' + adminId, userId: adminId, leadId: t.leadId });
              });
            });
          }
          slaActive.forEach(function (entry) {
            activeIds.push(entry.id);
            if (notifications.some(function (x) { return x.id === entry.id; })) return;
            var isEscalation = entry.id.indexOf('task_escal_') === 0;
            notifications.push({
              id: entry.id, userId: entry.userId, leadId: entry.leadId, type: 'sla',
              title: isEscalation ? 'Overdue task — admin escalation' : 'No first response yet',
              body: isEscalation ? 'Follow-up task is past its due time.' : 'Lead has no outbound contact after entering the current stage.',
              createdAt: now, readAt: null, unread: true
            });
          });
        }

        notifications.forEach(function (n) {
          if (n.userId !== userId || n.readAt) return;
          var generated = n.id.indexOf('followup_due_') === 0 || n.id.indexOf('payment_due_') === 0 || n.id.indexOf('task_due_') === 0
            || n.id.indexOf('sla_first_') === 0 || n.id.indexOf('task_escal_') === 0;
          if (generated && activeIds.indexOf(n.id) === -1) { n.readAt = now; n.unread = false; }
        });
        persist();
        rows = notifications.filter(function (x) { return x.userId === userId; });
        rows.sort(function (a, b) { return new Date(b.createdAt) - new Date(a.createdAt); });
        return { items: rows.slice(0, 100), notifications: rows.slice(0, 100), unreadCount: notifications.filter(function (x) { return x.userId === userId && !x.readAt; }).length };
      });
    },

    markNotificationRead: function (id) {
      return request('PATCH', '/notifications/' + encodeURIComponent(id) + '/read', {}, function () {
        var session = EQ.auth && EQ.auth.current(); var n = (db().notifications || []).find(function (x) { return x.id === id && x.userId === (session ? session.id : ''); });
        if (!n) throw new Error('Notification not found.'); if (!n.readAt) { n.readAt = new Date().toISOString(); n.unread = false; persist(); } return n;
      });
    },

    markAllNotificationsRead: function () {
      return request('POST', '/notifications/read-all', {}, function () {
        var session = EQ.auth && EQ.auth.current(); var userId = session ? session.id : '';
        (db().notifications || []).forEach(function (n) { if (n.userId === userId && !n.readAt) { n.readAt = new Date().toISOString(); n.unread = false; } }); persist(); return { success: true };
      });
    },

    forgotPassword: function (payload) {
      return request('POST', '/auth/forgot', payload, async function () {
        var email = String(payload.email || '').trim().toLowerCase();
        var user = db().users.find(function (x) { return String(x.email || '').toLowerCase() === email && x.active !== false; });
        var code = randomMockSalt();
        if (user) {
          MOCK_PASSWORD_RESETS[user.id] = { code: code, expiresAt: Date.now() + 30 * 60 * 1000 };
        }
        return {
          ok: true,
          message: 'If that email exists in this workspace, a reset code has been issued.',
          devCode: user ? code : null
        };
      });
    },

    resetPassword: function (payload) {
      return request('POST', '/auth/reset', payload, async function () {
        var email = String(payload.email || '').trim().toLowerCase();
        var code = String(payload.code || '').trim();
        var user = db().users.find(function (x) { return String(x.email || '').toLowerCase() === email; });
        var reset = user ? MOCK_PASSWORD_RESETS[user.id] : null;
        if (!code) throw new Error('Enter the reset code.');
        validMockPassword(payload.newPassword, true);
        if (!user || !reset || reset.code !== code || Date.now() >= reset.expiresAt) throw new Error('That reset code is invalid or has expired.');
        await setMockPassword(user.id, payload.newPassword);
        delete MOCK_PASSWORD_RESETS[user.id];
        revokeMockUserSessions(user.id);
        return { ok: true, message: 'Password updated. Sign in with your new password.' };
      });
    },

    quickLogLead: function (leadId, payload) {
      return request('POST', '/leads/' + encodeURIComponent(leadId) + '/quick-log', payload, function () {
        var lead = leadById(leadId);
        if (!lead) throw new Error('Lead not found.');
        var session = EQ.auth && EQ.auth.current();
        if (session && session.role !== 'admin' && lead.agentId !== session.id) throw new Error('Lead not found.');
        var channel = payload.channel || 'Call';
        var result = payload.result || 'No Answer';
        var now = new Date().toISOString();
        var followup = {
          id: U.uid('fu'), leadId: lead.id, agentId: lead.agentId, type: channel, dueAt: now,
          status: 'Completed', completedAt: now, outcome: result,
          notes: String(payload.notes || '').trim() || channel + ' · ' + result, createdAt: now
        };
        db().followups.push(followup);
        lead.lastContactAt = now;
        lead.followupsDone = Number(lead.followupsDone || 0) + 1;
        lead.updatedAt = now;
        if (result === 'Interested') lead.outcome = 'Interested';
        if (result === 'Not Interested') lead.outcome = 'Not Interested';
        recalculate(lead);
        activity(lead.id, session ? session.id : lead.agentId, 'followup_completed', channel + ' logged · ' + result + ' — ' + lead.name);
        persist();
        return f;
      });
    },

    importLeads: function (payload) {
      var rows = (payload && payload.rows) || [];
      if (C.apiBaseUrl) return request('POST', '/leads/import', { rows: rows }, function () { return { created: [], skipped: [] }; });
      var created = [], skipped = [], seen = [];
      var chain = Promise.resolve();
      rows.forEach(function (row, index) {
        chain = chain.then(function () {
          var digits = String(row.phone || '').replace(/\D/g, '');
          var suffix = digits.length >= 7 ? digits.slice(-10) : '';
          var key = String(row.email || '').trim().toLowerCase() + '|' + suffix;
          var exists = db().leads.some(function (l) {
            var lDigits = String(l.phone || '').replace(/\D/g, '');
            var lSuffix = lDigits.length >= 7 ? lDigits.slice(-10) : '';
            return (row.email && String(l.email || '').trim().toLowerCase() === String(row.email).trim().toLowerCase()) ||
              (suffix && lSuffix === suffix);
          });
          if (exists || seen.indexOf(key) !== -1) {
            skipped.push({ index: index, name: row.name || '', reason: 'Duplicate phone or email.' });
            return;
          }
          seen.push(key);
          return EQ.api.saveLead(row).then(
            function (lead) { created.push(lead.id); },
            function (err) { skipped.push({ index: index, reason: err.message || 'Could not save row.' }); }
          );
        });
      });
      return chain.then(function () {
        return { created: created, skipped: skipped, imported: created.length, skippedCount: skipped.length };
      });
    },

    /* ------------------------------------------------------------------
       Phase 1 — pipeline settings (admin-configurable stages)
       ------------------------------------------------------------------ */
    getPipelineStages: function (includeInactive) {
      return request('GET', '/pipeline/stages' + (includeInactive ? '?includeInactive=1' : ''), null, function () {
        var stages = (db().pipelineStages || []).slice().sort(function (a, b) { return a.position - b.position; });
        return includeInactive ? stages : stages.filter(function (s) { return s.isActive; });
      });
    },

    createPipelineStage: function (payload) {
      return request('POST', '/pipeline/stages', payload, function () {
        var session = EQ.auth && EQ.auth.current();
        if (!session || session.role !== 'admin') throw new Error('Administrator access is required for this action.');
        var stages = db().pipelineStages || (db().pipelineStages = []);
        var name = String(payload.name || '').trim();
        if (!name) throw new Error('Stage name is required.');
        if (stages.some(function (s) { return s.name.toLowerCase() === name.toLowerCase(); })) throw new Error('A stage with that name already exists.');
        var position = Math.min(Number(payload.position) || stages.length + 1, stages.length + 1);
        stages.forEach(function (s) { if (s.position >= position) s.position += 1; });
        var stage = {
          id: U.uid('stage'), name: name, position: position,
          color: payload.color || '', isWon: !!payload.isWon, isLost: !!payload.isLost,
          isActive: payload.isActive !== false, createdAt: new Date().toISOString(), updatedAt: new Date().toISOString()
        };
        stages.push(stage); persist(); return stage;
      });
    },

    updatePipelineStage: function (id, payload) {
      return request('PATCH', '/pipeline/stages/' + encodeURIComponent(id), payload, function () {
        var session = EQ.auth && EQ.auth.current();
        if (!session || session.role !== 'admin') throw new Error('Administrator access is required for this action.');
        var stage = (db().pipelineStages || []).find(function (s) { return s.id === id; });
        if (!stage) throw new Error('Stage not found.');
        if (payload.isActive === false) {
          var inUse = db().leads.filter(function (l) { return l.status === stage.name; }).length;
          if (inUse) throw new Error("Cannot deactivate '" + stage.name + "': " + inUse + ' lead(s) are in this stage.');
        }
        var oldName = stage.name;
        if (payload.name != null) {
          var name = String(payload.name).trim();
          if ((db().pipelineStages || []).some(function (s) { return s.id !== id && s.name.toLowerCase() === name.toLowerCase(); })) {
            throw new Error('A stage with that name already exists.');
          }
          stage.name = name;
        }
        if (payload.position != null) {
          var stages = db().pipelineStages || [];
          var oldPos = stage.position;
          var newPos = Math.min(Number(payload.position) || oldPos, stages.length);
          if (newPos !== oldPos) {
            stages.forEach(function (s) {
              if (s.id === stage.id) return;
              if (newPos < oldPos && s.position >= newPos && s.position < oldPos) s.position += 1;
              else if (newPos > oldPos && s.position > oldPos && s.position <= newPos) s.position -= 1;
            });
            stage.position = newPos;
          }
        }
        if (payload.color != null) stage.color = payload.color;
        if (payload.isWon != null) stage.isWon = !!payload.isWon;
        if (payload.isLost != null) stage.isLost = !!payload.isLost;
        if (payload.isActive != null) stage.isActive = !!payload.isActive;
        if (stage.isWon && stage.isLost) throw new Error('A stage cannot be both Won and Lost.');
        stage.updatedAt = new Date().toISOString();
        if (stage.name !== oldName) db().leads.forEach(function (l) { if (l.status === oldName) l.status = stage.name; });
        persist(); return stage;
      });
    },

    deletePipelineStage: function (id) {
      return request('DELETE', '/pipeline/stages/' + encodeURIComponent(id), null, function () {
        var session = EQ.auth && EQ.auth.current();
        if (!session || session.role !== 'admin') throw new Error('Administrator access is required for this action.');
        var stages = db().pipelineStages || [];
        var stage = stages.find(function (s) { return s.id === id; });
        if (!stage) throw new Error('Stage not found.');
        if (stages.length <= 1) throw new Error('The pipeline must keep at least one stage.');
        var inUse = db().leads.filter(function (l) { return l.status === stage.name; }).length;
        if (inUse) throw new Error("Cannot delete '" + stage.name + "': " + inUse + " lead(s) are in this stage. Deactivate it instead.");
        db().pipelineStages = stages.filter(function (s) { return s.id !== id; });
        persist(); return { deleted: true };
      });
    },

    reorderPipelineStages: function (order) {
      return request('POST', '/pipeline/stages/reorder', { order: order }, function () {
        var session = EQ.auth && EQ.auth.current();
        if (!session || session.role !== 'admin') throw new Error('Administrator access is required for this action.');
        var stages = db().pipelineStages || [];
        if (!order || order.length !== stages.length) throw new Error('order must contain every stage id exactly once.');
        order.forEach(function (stageId, idx) {
          var stage = stages.find(function (s) { return s.id === stageId; });
          if (!stage) throw new Error('order must contain every stage id exactly once.');
          stage.position = idx + 1;
          stage.updatedAt = new Date().toISOString();
        });
        persist();
        return stages.slice().sort(function (a, b) { return a.position - b.position; });
      });
    },

    /* ------------------------------------------------------------------
       Phase 1 — general tasks (separate from legacy follow-ups)
       ------------------------------------------------------------------ */
    getTasks: function (filters) {
      filters = filters || {};
      return request('GET', '/tasks' + queryString(filters), null, function () {
        var session = EQ.auth && EQ.auth.current();
        var isAdmin = !!session && session.role === 'admin';
        var rows = (db().tasks || []).filter(function (t) {
          if (!isAdmin && session && t.agentId !== session.id) return false;
          var lead = leadById(t.leadId);
          if (!isAdmin && session && lead && lead.agentId !== session.id) return false;
          if (filters.leadId && t.leadId !== filters.leadId) return false;
          if (filters.agentId && t.agentId !== filters.agentId) return false;
          if (filters.priority && t.priority !== filters.priority) return false;
          if (filters.type && t.type !== filters.type) return false;
          if (filters.status === 'Overdue') {
            if ((t.status !== 'Pending' && t.status !== 'InProgress') || new Date(t.dueAt).getTime() >= Date.now()) return false;
          } else if (filters.status && t.status !== filters.status) return false;
          if (filters.q) {
            var hay = (t.title + ' ' + (t.notes || '')).toLowerCase();
            if (hay.indexOf(String(filters.q).toLowerCase()) === -1) return false;
          }
          return true;
        });
        rows.sort(function (a, b) {
          var rank = { Pending: 0, InProgress: 0, Completed: 1, Cancelled: 2 };
          return (rank[a.status] - rank[b.status]) || (new Date(a.dueAt) - new Date(b.dueAt)) || String(a.id).localeCompare(String(b.id));
        });
        if (filters.page || filters.pageSize) return pageResult(rows, filters.page, filters.pageSize);
        return rows;
      });
    },

    createTask: function (payload) {
      return request('POST', '/tasks', payload, function () {
        var lead = leadById(payload.leadId);
        if (!lead) throw new Error('Lead not found.');
        var session = EQ.auth && EQ.auth.current();
        if (session && session.role !== 'admin' && lead.agentId !== session.id) throw new Error('Lead not found.');
        var title = String(payload.title || '').trim();
        if (!title) throw new Error('Title is required.');
        if (!payload.dueAt || !Number.isFinite(new Date(payload.dueAt).getTime())) throw new Error('Due date must be a valid ISO 8601 date/time.');
        var now = new Date().toISOString();
        var task = {
          id: U.uid('task'), leadId: lead.id, agentId: lead.agentId, title: title,
          type: payload.type || 'General', priority: payload.priority || 'Normal',
          status: payload.status || 'Pending', dueAt: new Date(payload.dueAt).toISOString(),
          completedAt: null, notes: String(payload.notes || '').trim(), createdAt: now, updatedAt: now
        };
        db().tasks = db().tasks || [];
        db().tasks.push(task);
        activity(lead.id, session ? session.id : lead.agentId, 'task_created', 'Task created: ' + title);
        persist(); return task;
      });
    },

    updateTask: function (id, payload) {
      return request('PATCH', '/tasks/' + encodeURIComponent(id), payload, function () {
        var tasks = db().tasks || [];
        var task = tasks.find(function (t) { return t.id === id; });
        if (!task) throw new Error('Task not found.');
        var lead = leadById(task.leadId);
        var session = EQ.auth && EQ.auth.current();
        if (session && session.role !== 'admin' && (task.agentId !== session.id || (lead && lead.agentId !== session.id))) throw new Error('Task not found.');
        var now = new Date().toISOString();
        if (payload.title != null) task.title = String(payload.title).trim();
        if (!task.title) throw new Error('Title is required.');
        if (payload.type != null) task.type = payload.type;
        if (payload.priority != null) task.priority = payload.priority;
        if ('dueAt' in payload) {
          // Parity with live: tasks.due_at is NOT NULL, so null/invalid is rejected.
          if (!payload.dueAt || !Number.isFinite(new Date(payload.dueAt).getTime())) throw new Error('Due date must be a valid ISO 8601 date/time.');
          task.dueAt = new Date(payload.dueAt).toISOString();
        }
        if (payload.notes != null) task.notes = String(payload.notes || '').trim();
        if (payload.status != null) {
          var wasCompleted = task.status === 'Completed';
          task.status = payload.status;
          if (task.status === 'Completed' && !wasCompleted) {
            task.completedAt = now;
            activity(task.leadId, session ? session.id : task.agentId, 'task_completed', 'Task completed: ' + task.title);
          } else if (task.status !== 'Completed') task.completedAt = null;
        }
        task.updatedAt = now;
        persist(); return task;
      });
    },

    completeTask: function (id) {
      return request('PATCH', '/tasks/' + encodeURIComponent(id) + '/complete', null, function () {
        var task = (db().tasks || []).find(function (t) { return t.id === id; });
        if (!task) throw new Error('Task not found.');
        var lead = leadById(task.leadId);
        var session = EQ.auth && EQ.auth.current();
        if (session && session.role !== 'admin' && (task.agentId !== session.id || (lead && lead.agentId !== session.id))) throw new Error('Task not found.');
        var now = new Date().toISOString();
        task.status = 'Completed';
        task.completedAt = now;
        task.updatedAt = now;
        activity(task.leadId, session ? session.id : task.agentId, 'task_completed', 'Task completed: ' + task.title);
        persist(); return task;
      });
    },

    deleteTask: function (id) {
      return request('DELETE', '/tasks/' + encodeURIComponent(id), null, function () {
        var task = (db().tasks || []).find(function (t) { return t.id === id; });
        if (!task) throw new Error('Task not found.');
        var lead = leadById(task.leadId);
        var session = EQ.auth && EQ.auth.current();
        if (session && session.role !== 'admin' && (task.agentId !== session.id || (lead && lead.agentId !== session.id))) throw new Error('Task not found.');
        db().tasks = db().tasks.filter(function (t) { return t.id !== id; });
        activity(task.leadId, session ? session.id : task.agentId, 'task_deleted', 'Task deleted: ' + task.title);
        persist(); return { deleted: true };
      });
    },

    /* ------------------------------------------------------------------
       Phase 1 — communications (manual logging + drafts, no sending)
       ------------------------------------------------------------------ */
    getCommunications: function (leadId) {
      return request('GET', '/leads/' + encodeURIComponent(leadId) + '/communications', null, function () {
        var lead = leadById(leadId);
        if (!lead) throw new Error('Lead not found.');
        var session = EQ.auth && EQ.auth.current();
        if (session && session.role !== 'admin' && lead.agentId !== session.id) throw new Error('Lead not found.');
        return (db().communications || []).filter(function (c) { return c.leadId === leadId; })
          .sort(function (a, b) { return new Date(b.occurredAt) - new Date(a.occurredAt) || String(b.id).localeCompare(String(a.id)); });
      });
    },

    createCommunication: function (leadId, payload) {
      return request('POST', '/leads/' + encodeURIComponent(leadId) + '/communications', payload, function () {
        var lead = leadById(leadId);
        if (!lead) throw new Error('Lead not found.');
        var session = EQ.auth && EQ.auth.current();
        if (session && session.role !== 'admin' && lead.agentId !== session.id) throw new Error('Lead not found.');
        var channel = payload.channel;
        var direction = payload.direction || 'Outbound';
        var status = payload.status || 'Logged';
        if (['Call', 'WhatsApp', 'SMS', 'Email', 'Meeting', 'Note'].indexOf(channel) === -1) throw new Error('Channel is invalid.');
        if (['Outbound', 'Inbound', 'Internal'].indexOf(direction) === -1) throw new Error('Direction is invalid.');
        if (['Logged', 'Draft', 'Sent', 'Delivered', 'Read', 'Failed', 'Received'].indexOf(status) === -1) throw new Error('Status is invalid.');
        if (status === 'Draft' && direction !== 'Outbound') throw new Error('Only outbound communications can be drafts.');
        if (['Sent', 'Delivered', 'Read'].indexOf(status) !== -1 && direction !== 'Outbound') throw new Error('Only outbound communications can be marked Sent, Delivered or Read.');
        if (status === 'Received' && direction !== 'Inbound') throw new Error('Only inbound communications can be marked Received.');
        if (lead.doNotContact && direction === 'Outbound' && ['Call', 'WhatsApp', 'SMS', 'Email'].indexOf(channel) !== -1) {
          throw new Error('This lead is set to Do Not Contact. Outbound messages and drafts are blocked.');
        }
        if (direction === 'Outbound' && ['WhatsApp', 'SMS', 'Email', 'Call'].indexOf(channel) !== -1 && ['Sent', 'Delivered', 'Read'].indexOf(status) !== -1) {
          var consents = (db().consents || []).filter(function (c) { return c.leadId === leadId && c.channel === channel; })
            .sort(function (a, b) { return new Date(b.recordedAt) - new Date(a.recordedAt); });
          if (!consents.length || consents[0].status !== 'Granted') {
            throw new Error('Recorded consent for ' + channel + ' is required before marking messages as sent.');
          }
        }
        var now = new Date().toISOString();
        var occurredAt = now;
        if (payload.occurredAt) {
          var parsedOcc = new Date(payload.occurredAt);
          if (!Number.isFinite(parsedOcc.getTime())) throw new Error('Occurred at must be a valid ISO 8601 date/time.');
          occurredAt = parsedOcc.toISOString();
        }
        var comm = {
          id: U.uid('comm'), leadId: leadId, agentId: session ? session.id : lead.agentId,
          channel: channel, direction: direction, status: status,
          subject: String(payload.subject || '').trim(), body: String(payload.body || '').trim(),
          outcome: String(payload.outcome || '').trim(), occurredAt: occurredAt, createdAt: now, updatedAt: now
        };
        db().communications = db().communications || [];
        db().communications.push(comm);
        syncMockContactClocks(leadId);
        lead.updatedAt = now;
        activity(leadId, comm.agentId, 'communication_logged', direction + ' ' + channel + ' (' + status + '): ' + (comm.subject || channel));
        persist(); return comm;
      });
    },

    updateCommunication: function (id, payload) {
      return request('PATCH', '/communications/' + encodeURIComponent(id), payload, function () {
        var comm = (db().communications || []).find(function (c) { return c.id === id; });
        if (!comm) throw new Error('Communication not found.');
        var lead = leadById(comm.leadId);
        var session = EQ.auth && EQ.auth.current();
        if (session && session.role !== 'admin' && (!lead || lead.agentId !== session.id)) throw new Error('Communication not found.');
        var merged = Object.assign({}, comm, payload);
        var channel = merged.channel, direction = merged.direction, status = merged.status;
        if (status === 'Draft' && direction !== 'Outbound') throw new Error('Only outbound communications can be drafts.');
        if (['Sent', 'Delivered', 'Read'].indexOf(status) !== -1 && direction !== 'Outbound') throw new Error('Only outbound communications can be marked Sent, Delivered or Read.');
        if (status === 'Received' && direction !== 'Inbound') throw new Error('Only inbound communications can be marked Received.');
        if (lead && lead.doNotContact && direction === 'Outbound' && ['Call', 'WhatsApp', 'SMS', 'Email'].indexOf(channel) !== -1) {
          throw new Error('This lead is set to Do Not Contact. Outbound messages and drafts are blocked.');
        }
        if (direction === 'Outbound' && ['WhatsApp', 'SMS', 'Email', 'Call'].indexOf(channel) !== -1 && ['Sent', 'Delivered', 'Read'].indexOf(status) !== -1) {
          var consents = (db().consents || []).filter(function (c) { return c.leadId === comm.leadId && c.channel === channel; })
            .sort(function (a, b) { return new Date(b.recordedAt) - new Date(a.recordedAt); });
          if (!consents.length || consents[0].status !== 'Granted') {
            throw new Error('Recorded consent for ' + channel + ' is required before marking messages as sent.');
          }
        }
        if (payload.channel != null) comm.channel = channel;
        if (payload.direction != null) comm.direction = direction;
        if (payload.status != null) comm.status = status;
        if (payload.subject != null) comm.subject = String(payload.subject).trim();
        if (payload.body != null) comm.body = String(payload.body).trim();
        if (payload.outcome != null) comm.outcome = String(payload.outcome).trim();
        if (payload.occurredAt != null) {
          var parsedUpdatedOcc = new Date(payload.occurredAt);
          if (!Number.isFinite(parsedUpdatedOcc.getTime())) throw new Error('Occurred at must be a valid ISO 8601 date/time.');
          comm.occurredAt = parsedUpdatedOcc.toISOString();
        }
        comm.updatedAt = new Date().toISOString();
        syncMockContactClocks(comm.leadId);
        persist(); return comm;
      });
    },

    deleteCommunication: function (id) {
      return request('DELETE', '/communications/' + encodeURIComponent(id), null, function () {
        var comm = (db().communications || []).find(function (c) { return c.id === id; });
        if (!comm) throw new Error('Communication not found.');
        var lead = leadById(comm.leadId);
        var session = EQ.auth && EQ.auth.current();
        if (session && session.role !== 'admin' && (!lead || lead.agentId !== session.id)) throw new Error('Communication not found.');
        db().communications = db().communications.filter(function (c) { return c.id !== id; });
        activity(comm.leadId, session ? session.id : comm.agentId, 'communication_deleted', comm.channel + ' record deleted');
        syncMockContactClocks(comm.leadId);
        persist(); return { deleted: true };
      });
    },

    /* ------------------------------------------------------------------
       Phase 1 — consent / do-not-contact
       ------------------------------------------------------------------ */
    getConsents: function (leadId) {
      return request('GET', '/leads/' + encodeURIComponent(leadId) + '/consents', null, function () {
        var lead = leadById(leadId);
        if (!lead) throw new Error('Lead not found.');
        var session = EQ.auth && EQ.auth.current();
        if (session && session.role !== 'admin' && lead.agentId !== session.id) throw new Error('Lead not found.');
        return (db().consents || []).filter(function (c) { return c.leadId === leadId; })
          .sort(function (a, b) { return new Date(b.recordedAt) - new Date(a.recordedAt); });
      });
    },

    recordConsent: function (leadId, payload) {
      return request('POST', '/leads/' + encodeURIComponent(leadId) + '/consents', payload, function () {
        var lead = leadById(leadId);
        if (!lead) throw new Error('Lead not found.');
        var session = EQ.auth && EQ.auth.current();
        if (session && session.role !== 'admin' && lead.agentId !== session.id) throw new Error('Lead not found.');
        var channel = payload.channel, status = payload.status;
        if (['WhatsApp', 'SMS', 'Email', 'Call'].indexOf(channel) === -1) throw new Error('Channel is invalid.');
        if (['Granted', 'Denied', 'OptedOut', 'Unknown'].indexOf(status) === -1) throw new Error('Consent status is invalid.');
        var now = new Date().toISOString();
        var consent = {
          id: U.uid('consent'), leadId: leadId, channel: channel, status: status,
          source: String(payload.source || 'Manual').trim() || 'Manual',
          recordedBy: session ? session.id : null, recordedAt: now, notes: String(payload.notes || '').trim()
        };
        db().consents = db().consents || [];
        db().consents.push(consent);
        if ((status === 'OptedOut' || status === 'Denied') && !lead.doNotContact) {
          lead.doNotContact = true; lead.updatedAt = now;
          activity(leadId, consent.recordedBy, 'consent_changed', channel + ' consent: ' + status + ' — do-not-contact enabled');
        } else if (status === 'Granted' && lead.doNotContact) {
          lead.doNotContact = false; lead.updatedAt = now;
          activity(leadId, consent.recordedBy, 'consent_changed', channel + ' consent: ' + status + ' — do-not-contact cleared');
        } else {
          activity(leadId, consent.recordedBy, 'consent_changed', channel + ' consent recorded: ' + status);
        }
        persist(); return consent;
      });
    },

    /* ------------------------------------------------------------------
       Phase 1 — tags
       ------------------------------------------------------------------ */
    getTags: function () {
      return request('GET', '/tags', null, function () {
        return clone(db().tags || []).sort(function (a, b) {
          var an = String(a.name || '').toLowerCase(), bn = String(b.name || '').toLowerCase();
          return an < bn ? -1 : an > bn ? 1 : 0;
        });
      });
    },

    createTag: function (payload) {
      return request('POST', '/tags', payload, function () {
        var name = String(payload.name || '').trim();
        if (!name) throw new Error('Tag name is required.');
        if (name.length > 40) throw new Error('Tag name must be 40 characters or fewer.');
        var color = String(payload.color || '').trim();
        if (color && !/^#[0-9a-fA-F]{6}$/.test(color)) throw new Error('Color must be a hex value like #4d8de8.');
        var tags = db().tags || (db().tags = []);
        if (tags.some(function (t) { return t.name.toLowerCase() === name.toLowerCase(); })) throw new Error("Tag '" + name + "' already exists.");
        var tag = { id: U.uid('tag'), name: name, color: color, createdBy: (EQ.auth.current() || {}).id || null, createdAt: new Date().toISOString() };
        tags.push(tag); persist(); return tag;
      });
    },

    deleteTag: function (id) {
      return request('DELETE', '/tags/' + encodeURIComponent(id), null, function () {
        var session = EQ.auth && EQ.auth.current();
        if (!session || session.role !== 'admin') throw new Error('Administrator access is required for this action.');
        db().tags = (db().tags || []).filter(function (t) { return t.id !== id; });
        db().leadTags = (db().leadTags || []).filter(function (t) { return t.tagId !== id; });
        persist(); return { deleted: true };
      });
    },

    attachLeadTag: function (leadId, tagId) {
      return request('POST', '/leads/' + encodeURIComponent(leadId) + '/tags', { tagId: tagId }, function () {
        var lead = leadById(leadId);
        if (!lead) throw new Error('Lead not found.');
        var session = EQ.auth && EQ.auth.current();
        if (session && session.role !== 'admin' && lead.agentId !== session.id) throw new Error('Lead not found.');
        if (!(db().tags || []).some(function (t) { return t.id === tagId; })) throw new Error('Tag not found.');
        db().leadTags = db().leadTags || [];
        if (!db().leadTags.some(function (t) { return t.leadId === leadId && t.tagId === tagId; })) {
          db().leadTags.push({ leadId: leadId, tagId: tagId, createdAt: new Date().toISOString() });
          persist();
        }
        return EQ.api.getLeadTagsSync(leadId);
      });
    },

    detachLeadTag: function (leadId, tagId) {
      return request('DELETE', '/leads/' + encodeURIComponent(leadId) + '/tags/' + encodeURIComponent(tagId), null, function () {
        var lead = leadById(leadId);
        if (!lead) throw new Error('Lead not found.');
        var authSession = EQ.auth && EQ.auth.current();
        if (authSession && authSession.role !== 'admin' && lead.agentId !== authSession.id) throw new Error('Lead not found.');
        db().leadTags = (db().leadTags || []).filter(function (t) { return !(t.leadId === leadId && t.tagId === tagId); });
        persist();
        return EQ.api.getLeadTagsSync(leadId);
      });
    },

    getLeadTags: function (leadId) {
      return request('GET', '/leads/' + encodeURIComponent(leadId) + '/tags', null, function () {
        var lead = leadById(leadId);
        if (!lead) throw new Error('Lead not found.');
        var session = EQ.auth && EQ.auth.current();
        if (session && session.role !== 'admin' && lead.agentId !== session.id) throw new Error('Lead not found.');
        return EQ.api.getLeadTagsSync(leadId);
      });
    },

    getLeadTagsSync: function (leadId) {
      var tags = db().tags || [];
      return (db().leadTags || []).filter(function (t) { return t.leadId === leadId; }).map(function (t) {
        return tags.find(function (x) { return x.id === t.tagId; });
      }).filter(Boolean);
    },

    /* ------------------------------------------------------------------
       Phase 1 — campaigns
       ------------------------------------------------------------------ */
    getCampaigns: function (filters) {
      filters = filters || {};
      return request('GET', '/campaigns' + queryString(filters), null, function () {
        var rows = (db().campaigns || []).slice();
        if (filters.status) rows = rows.filter(function (c) { return c.status === filters.status; });
        rows.sort(function (a, b) { return new Date(b.createdAt) - new Date(a.createdAt); });
        return rows.map(function (c) {
          return Object.assign({}, c, {
            leadCount: db().leads.filter(function (l) { return l.campaignId === c.id; }).length
          });
        });
      });
    },

    createCampaign: function (payload) {
      return request('POST', '/campaigns', payload, function () {
        var session = EQ.auth && EQ.auth.current();
        if (!session || session.role !== 'admin') throw new Error('Administrator access is required for this action.');
        var name = String(payload.name || '').trim();
        if (!name) throw new Error('Campaign name is required.');
        var now = new Date().toISOString();
        var campaign = {
          id: U.uid('camp'), name: name, source: payload.source || '',
          status: payload.status || 'Active', notes: String(payload.notes || '').trim(),
          createdBy: session.id, createdAt: now, updatedAt: now
        };
        db().campaigns = db().campaigns || [];
        db().campaigns.push(campaign); persist(); return campaign;
      });
    },

    updateCampaign: function (id, payload) {
      return request('PATCH', '/campaigns/' + encodeURIComponent(id), payload, function () {
        var session = EQ.auth && EQ.auth.current();
        if (!session || session.role !== 'admin') throw new Error('Administrator access is required for this action.');
        var campaign = (db().campaigns || []).find(function (c) { return c.id === id; });
        if (!campaign) throw new Error('Campaign not found.');
        if (payload.name != null) campaign.name = String(payload.name).trim();
        if (!campaign.name) throw new Error('Campaign name is required.');
        if (payload.status != null) campaign.status = payload.status;
        if (payload.notes != null) campaign.notes = String(payload.notes).trim();
        campaign.updatedAt = new Date().toISOString();
        persist(); return campaign;
      });
    },

    /* ------------------------------------------------------------------
       Phase 1 — automation rules & runs (stored, never executed yet)
       ------------------------------------------------------------------ */
    getAutomationRules: function () {
      return request('GET', '/automation/rules', null, function () {
        var session = EQ.auth && EQ.auth.current();
        if (!session || session.role !== 'admin') throw new Error('Administrator access is required for this action.');
        return clone(db().automationRules || []).map(function (r) {
          r.executionEnabled = false; // Phase 1 stores rules but never executes them
          return r;
        });
      });
    },

    createAutomationRule: function (payload) {
      return request('POST', '/automation/rules', payload, function () {
        var session = EQ.auth && EQ.auth.current();
        if (!session || session.role !== 'admin') throw new Error('Administrator access is required for this action.');
        var name = String(payload.name || '').trim();
        if (!name) throw new Error('Rule name is required.');
        if (!payload.action || typeof payload.action !== 'object') throw new Error('An action object is required.');
        var now = new Date().toISOString();
        var rule = {
          id: U.uid('rule'), name: name, triggerType: String(payload.triggerType || '').trim(),
          condition: payload.condition || {}, action: payload.action, isActive: !!payload.isActive,
          createdBy: session.id, createdAt: now, updatedAt: now, executionEnabled: false
        };
        db().automationRules = db().automationRules || [];
        db().automationRules.push(rule); persist(); return rule;
      });
    },

    updateAutomationRule: function (id, payload) {
      return request('PATCH', '/automation/rules/' + encodeURIComponent(id), payload, function () {
        var session = EQ.auth && EQ.auth.current();
        if (!session || session.role !== 'admin') throw new Error('Administrator access is required for this action.');
        var rule = (db().automationRules || []).find(function (r) { return r.id === id; });
        if (!rule) throw new Error('Rule not found.');
        if (payload.name != null) rule.name = String(payload.name).trim();
        if (!rule.name) throw new Error('Rule name is required.');
        if (payload.triggerType != null) rule.triggerType = String(payload.triggerType).trim();
        if (payload.condition != null) rule.condition = payload.condition;
        if (payload.action != null) rule.action = payload.action;
        if (!rule.action || typeof rule.action !== 'object') throw new Error('An action object is required.');
        if (payload.isActive != null) rule.isActive = !!payload.isActive;
        rule.updatedAt = new Date().toISOString();
        rule.executionEnabled = false;
        persist(); return rule;
      });
    },

    getAutomationRuns: function (filters) {
      return request('GET', '/automation/runs' + queryString(filters || {}), null, function () {
        var session = EQ.auth && EQ.auth.current();
        if (!session || session.role !== 'admin') throw new Error('Administrator access is required for this action.');
        var rows = (db().automationRuns || []).slice();
        if (filters && filters.leadId) rows = rows.filter(function (r) { return r.leadId === filters.leadId; });
        if (filters && filters.ruleId) rows = rows.filter(function (r) { return r.ruleId === filters.ruleId; });
        return rows.sort(function (a, b) { return new Date(b.createdAt) - new Date(a.createdAt); }).slice(0, 200);
      });
    },

    /* ------------------------------------------------------------------
       Phase 1 — SLA policies
       ------------------------------------------------------------------ */
    getSLAPolicies: function () {
      return request('GET', '/sla/policies', null, function () {
        return clone(db().slaPolicies || []);
      });
    },

    createSLAPolicy: function (payload) {
      return request('POST', '/sla/policies', payload, function () {
        var session = EQ.auth && EQ.auth.current();
        if (!session || session.role !== 'admin') throw new Error('Administrator access is required for this action.');
        var name = String(payload.name || '').trim();
        if (!name) throw new Error('Policy name is required.');
        var policies = db().slaPolicies || (db().slaPolicies = []);
        if (policies.some(function (p) { return p.name.toLowerCase() === name.toLowerCase(); })) throw new Error("An SLA policy named '" + name + "' already exists.");
        var now = new Date().toISOString();
        var policy = {
          id: U.uid('sla'), name: name,
          firstResponseHours: Number(payload.firstResponseHours) || 24,
          followupOverdueHours: Number(payload.followupOverdueHours) || 24,
          escalateToAdmin: payload.escalateToAdmin !== false, isActive: payload.isActive !== false,
          createdAt: now, updatedAt: now
        };
        policies.push(policy); persist(); return policy;
      });
    },

    updateSLAPolicy: function (id, payload) {
      return request('PATCH', '/sla/policies/' + encodeURIComponent(id), payload, function () {
        var session = EQ.auth && EQ.auth.current();
        if (!session || session.role !== 'admin') throw new Error('Administrator access is required for this action.');
        var policy = (db().slaPolicies || []).find(function (p) { return p.id === id; });
        if (!policy) throw new Error('SLA policy not found.');
        if (payload.name != null) policy.name = String(payload.name).trim();
        if (payload.firstResponseHours != null) policy.firstResponseHours = Number(payload.firstResponseHours) || policy.firstResponseHours;
        if (payload.followupOverdueHours != null) policy.followupOverdueHours = Number(payload.followupOverdueHours) || policy.followupOverdueHours;
        if (payload.escalateToAdmin != null) policy.escalateToAdmin = !!payload.escalateToAdmin;
        if (payload.isActive != null) policy.isActive = !!payload.isActive;
        policy.updatedAt = new Date().toISOString();
        persist(); return policy;
      });
    },

    downloadBackup: function () {
      if (!C.apiBaseUrl) return Promise.reject(new Error('Backups run in live API mode.'));
      var session = EQ.storage.getSession(C.storageKeys.session, null);
      var token = session && session.token;
      var url = String(C.apiBaseUrl).replace(/\/$/, '') + '/backup';
      return fetch(url, {
        headers: token ? { Authorization: 'Bearer ' + token, 'X-EstateIQ-Token': token } : {},
        credentials: 'include'
      }).then(function (res) {
        if (!res.ok) throw new Error('Backup failed (' + res.status + ').');
        return res.blob();
      });
    },

    resetDemo: function () {
      return request('POST', '/demo/reset', {}, function () { return EQ.db.reset(); });
    }
  };
})();
