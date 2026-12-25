/* ==========================================================================
   EstateIQ API adapter
   --------------------------------------------------------------------------
   Live-only adapter: every call goes to the Flask API at EQ.CONFIG.apiBaseUrl
   (same-origin '/api' by default). The browser mock database has been removed;
   sessions, validation, ownership, and permissions are enforced by the backend.
   ========================================================================== */
(function () {
  'use strict';
  var EQ = (window.EQ = window.EQ || {});
  var C = EQ.CONFIG;
  var U = EQ.utils;

  function queryString(filters) {
    var params = new URLSearchParams();
    Object.keys(filters || {}).forEach(function (key) {
      var val = filters[key];
      if (val != null && val !== '') params.set(key, val);
    });
    var text = params.toString();
    return text ? '?' + text : '';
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

  function request(method, path, payload, requestOptions) {
    requestOptions = requestOptions || {};
    var session = EQ.storage.getSession(C.storageKeys.session, null);
    var token = session && session.token;
    var publicPath = path.indexOf('/auth/login') === 0 || path.indexOf('/auth/register') === 0 ||
      path.indexOf('/auth/forgot') === 0 || path.indexOf('/auth/reset') === 0 ||
      path.indexOf('/inquiries') === 0;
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
    var base = String(C.apiBaseUrl || '/api').replace(/\/$/, '');
    // Keep credentials out of URLs and server/proxy request logs. Session
    // authentication uses Authorization, X-EstateIQ-Token, and HttpOnly cookie.
    return fetch(base + path, {
      method: method,
      headers: headers,
      credentials: 'include',
      keepalive: path === '/auth/logout',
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

  EQ.api = {
    mode: function () { return 'api'; },
    request: request,

    logout: function () {
      return request('POST', '/auth/logout', {});
    },

    getCurrentUser: function () {
      return request('GET', '/auth/me', null);
    },

    login: function (credentials) {
      return request('POST', '/auth/login', credentials);
    },

    register: function (payload) {
      return request('POST', '/auth/register', payload);
    },

    getUsers: function () {
      return request('GET', '/users', null);
    },

    getLeads: function (filters) {
      return request('GET', '/leads' + queryString(filters), null);
    },

    getLeadsPage: function (filters) {
      var params = Object.assign({}, filters || {});
      params.page = Math.max(1, Math.floor(Number(params.page) || 1));
      params.pageSize = Math.floor(Math.min(5000, Math.max(1, Number(params.pageSize) || C.pageSize)));
      params.sort = params.sort || 'newest';
      return request('GET', '/leads' + queryString(params), null);
    },

    getLead: function (id) {
      return request('GET', '/leads/' + encodeURIComponent(id), null);
    },

    predictLead: function (lead) {
      var features = predictionFeaturesFromLead(lead);
      return request('POST', '/ml/predict', features);
    },

    saveLead: function (payload) {
      return request('POST', '/leads', payload);
    },

    updateLead: function (id, payload) {
      return request('PATCH', '/leads/' + encodeURIComponent(id), payload);
    },

    deleteLead: function (id) {
      return request('DELETE', '/leads/' + encodeURIComponent(id), null);
    },

    getProperties: function (filters) {
      filters = filters || {};
      return request('GET', '/properties' + queryString(filters), null);
    },

    saveProperty: function (payload) {
      return request('POST', '/properties', payload);
    },

    updateProperty: function (id, payload) {
      return request('PATCH', '/properties/' + encodeURIComponent(id), payload);
    },

    deleteProperty: function (id) {
      return request('DELETE', '/properties/' + encodeURIComponent(id), null);
    },

    getMatchingSummary: function () {
      return request('GET', '/matching-summary', null);
    },

    getMatches: function (leadId, limit) {
      var query = limit ? '?limit=' + encodeURIComponent(limit) : '';
      return request('GET', '/leads/' + encodeURIComponent(leadId) + '/matches' + query, null);
    },

    refreshMatches: function (leadId, limit) {
      var query = limit ? '?limit=' + encodeURIComponent(limit) : '';
      return request('POST', '/leads/' + encodeURIComponent(leadId) + '/matches/refresh' + query, {});
    },

    getFollowups: function (filters) {
      return request('GET', '/followups' + queryString(filters), null);
    },

    createFollowup: function (payload) {
      return request('POST', '/followups', payload);
    },

    updateFollowup: function (id, payload) {
      return request('PATCH', '/followups/' + encodeURIComponent(id), payload);
    },

    completeFollowup: function (id, payload) {
      return request('PATCH', '/followups/' + encodeURIComponent(id) + '/complete', payload || {});
    },

    getPlans: function () {
      return request('GET', '/installments/plans', null);
    },

    createPlan: function (payload) {
      return request('POST', '/installments/plans', payload);
    },

    getInstallments: function (planId) {
      var path = '/installments' + (planId ? '?planId=' + encodeURIComponent(planId) : '');
      return request('GET', path, null);
    },

    getPayments: function () {
      return request('GET', '/payments?page=1&pageSize=5000', null)
        .then(function (result) { return result && result.items ? result.items : (result || []); });
    },

    recordPayment: function (payload, idempotencyKey) {
      idempotencyKey = idempotencyKey || U.uid('payment');
      // The Idempotency-Key header is the client half of the server's
      // replay contract: a replayed key returns the stored response with
      // Idempotent-Replay: true; the same key with a different body is a 409.
      return request('POST', '/payments', payload, { headers: { 'Idempotency-Key': idempotencyKey } });
    },

    getModelMetrics: function () {
      return request('GET', '/ml/metrics', null);
    },

    getActivities: function (filters) {
      return request('GET', '/activities' + queryString(filters), null);
    },

    selectMatch: function (leadId, propertyId, payload) {
      payload = payload || {};
      return request('POST', '/leads/' + encodeURIComponent(leadId) + '/matches/' + encodeURIComponent(propertyId) + '/select', payload);
    },

    createDeal: function (payload) {
      return request('POST', '/deals', payload);
    },

    getDeals: function () {
      return request('GET', '/deals', null);
    },

    updateDeal: function (id, payload) {
      return request('PATCH', '/deals/' + encodeURIComponent(id), payload);
    },

    submitInquiry: function (payload) {
      return request('POST', '/inquiries', payload);
    },

    getTeam: function () {
      return request('GET', '/team', null);
    },

    saveTeamMember: function (payload) {
      return request('POST', '/team', payload);
    },

    updateTeamMember: function (id, payload) {
      return request('PATCH', '/team/' + encodeURIComponent(id), payload);
    },

    getBootstrap: function () {
      return request('GET', '/bootstrap', null);
    },

    getNotifications: function () {
      return request('GET', '/notifications', null);
    },

    markNotificationRead: function (id) {
      return request('PATCH', '/notifications/' + encodeURIComponent(id) + '/read', {});
    },

    markAllNotificationsRead: function () {
      return request('POST', '/notifications/read-all', {});
    },

    forgotPassword: function (payload) {
      return request('POST', '/auth/forgot', payload);
    },

    resetPassword: function (payload) {
      return request('POST', '/auth/reset', payload);
    },

    quickLogLead: function (leadId, payload) {
      return request('POST', '/leads/' + encodeURIComponent(leadId) + '/quick-log', payload);
    },

    importLeads: function (payload) {
      var rows = (payload && payload.rows) || [];
      return request('POST', '/leads/import', { rows: rows });
    },

    /* ------------------------------------------------------------------
       Phase 1 — pipeline settings (admin-configurable stages)
       ------------------------------------------------------------------ */
    getPipelineStages: function (includeInactive) {
      return request('GET', '/pipeline/stages' + (includeInactive ? '?includeInactive=1' : ''), null);
    },

    createPipelineStage: function (payload) {
      return request('POST', '/pipeline/stages', payload);
    },

    updatePipelineStage: function (id, payload) {
      return request('PATCH', '/pipeline/stages/' + encodeURIComponent(id), payload);
    },

    deletePipelineStage: function (id) {
      return request('DELETE', '/pipeline/stages/' + encodeURIComponent(id), null);
    },

    reorderPipelineStages: function (order) {
      return request('POST', '/pipeline/stages/reorder', { order: order });
    },

    /* ------------------------------------------------------------------
       Phase 1 — general tasks (separate from legacy follow-ups)
       ------------------------------------------------------------------ */
    getTasks: function (filters) {
      filters = filters || {};
      return request('GET', '/tasks' + queryString(filters), null);
    },

    createTask: function (payload) {
      return request('POST', '/tasks', payload);
    },

    updateTask: function (id, payload) {
      return request('PATCH', '/tasks/' + encodeURIComponent(id), payload);
    },

    completeTask: function (id) {
      return request('PATCH', '/tasks/' + encodeURIComponent(id) + '/complete', null);
    },

    deleteTask: function (id) {
      return request('DELETE', '/tasks/' + encodeURIComponent(id), null);
    },

    /* ------------------------------------------------------------------
       Communications and reviewed sends
       ------------------------------------------------------------------ */
    getWorkQueue: function () {
      return request('GET', '/work-queue', null);
    },

    getIntelligence: function (leadId) {
      return request('GET', '/leads/' + encodeURIComponent(leadId) + '/intelligence', null);
    },

    queueMetrics: function () {
      return request('GET', '/work-queue/metrics', null);
    },

    getFacts: function (leadId) {
      return request('GET', '/leads/' + encodeURIComponent(leadId) + '/facts', null);
    },

    confirmFact: function (leadId, data) {
      return request('POST', '/leads/' + encodeURIComponent(leadId) + '/facts', data);
    },

    excerpts: function (propertyId, data, removeId) {
      var path = '/properties/' + encodeURIComponent(propertyId) + '/excerpts';
      if (removeId) return request('DELETE', path + '/' + encodeURIComponent(removeId), null);
      return request(data ? 'POST' : 'GET', path, data || null);
    },

    appointments: function (leadId, data, visitId) {
      var path = '/leads/' + encodeURIComponent(leadId) + '/appointments';
      if (visitId) return request('PATCH', path + '/' + encodeURIComponent(visitId), data);
      return request(data ? 'POST' : 'GET', path, data || null);
    },

    availability: function (leadId, slot) {
      return request('GET', '/leads/' + encodeURIComponent(leadId) + '/availability' + queryString(slot), null);
    },

    blocks: function (data, removeId) {
      if (removeId) return request('DELETE', '/agent-blocks/' + encodeURIComponent(removeId), null);
      return request(data ? 'POST' : 'GET', '/agent-blocks', data || null);
    },

    intelligenceProperties: function (leadId) {
      return request('GET', '/leads/' + encodeURIComponent(leadId) + '/intelligence/properties', null);
    },

    reviewMessage: function (item, decision, options) {
      return request('POST', '/leads/' + encodeURIComponent(item.leadId) + '/intelligence/' +
        encodeURIComponent(item.id), Object.assign({ revision: item.revision, decision: decision }, options));
    },

    phoneReviews: function (id, cid, body) {
      const path = id ? '/leads/' + encodeURIComponent(id) + '/phone-reviews' : '/phone-reviews';
      return body ? request('POST', path + '/' + encodeURIComponent(cid), body) : request('GET', path, null);
    },

    voiceHealth: function () {
      return request('GET', '/voice/health', null);
    },

    voiceCheck: function (id, cid, verdict) {
      return request('POST', '/leads/' + encodeURIComponent(id) + '/voice-checks/' +
        encodeURIComponent(cid), verdict ? {verdict} : {});
    },

    phoneAction: function (id, cid, action) {
      return request('POST', '/leads/' + encodeURIComponent(id) + '/voice/' + encodeURIComponent(cid) + '/' + action, {});
    },

    voice: function (leadId, payload) {
      return request(payload ? 'POST' : 'GET', '/leads/' + encodeURIComponent(leadId) + '/voice', payload || null);
    },

    webVoice: function (id, provider) {
      const path = '/leads/' + encodeURIComponent(id) + '/web-voice';
      return provider ? request('POST', path + '/' + provider, {}) : request('GET', path, null);
    },

    calls: function (leadId, payload, callId, operation) {
      var path = '/leads/' + encodeURIComponent(leadId) + '/calls';
      if (callId) path += '/' + encodeURIComponent(callId) + '/' + operation;
      return request(payload ? 'POST' : 'GET', path, payload || null);
    },

    getCommunications: function (leadId) {
      return request('GET', '/leads/' + encodeURIComponent(leadId) + '/communications', null);
    },

    createCommunication: function (leadId, payload) {
      return request('POST', '/leads/' + encodeURIComponent(leadId) + '/communications', payload);
    },

    suggestReply: function (leadId, messageId) {
      return request('POST', '/leads/' + encodeURIComponent(leadId) + '/communications/' +
        encodeURIComponent(messageId) + '/suggest-reply', {});
    },

    sendCommunication: function (id, review) {
      return request('POST', '/communications/' + encodeURIComponent(id) + '/send', review);
    },

    updateCommunication: function (id, payload) {
      return request('PATCH', '/communications/' + encodeURIComponent(id), payload);
    },

    deleteCommunication: function (id) {
      return request('DELETE', '/communications/' + encodeURIComponent(id), null);
    },

    /* ------------------------------------------------------------------
       Phase 1 — consent / do-not-contact
       ------------------------------------------------------------------ */
    getConsents: function (leadId) {
      return request('GET', '/leads/' + encodeURIComponent(leadId) + '/consents', null);
    },

    recordConsent: function (leadId, payload) {
      return request('POST', '/leads/' + encodeURIComponent(leadId) + '/consents', payload);
    },

    /* ------------------------------------------------------------------
       Phase 1 — tags
       ------------------------------------------------------------------ */
    getTags: function () {
      return request('GET', '/tags', null);
    },

    createTag: function (payload) {
      return request('POST', '/tags', payload);
    },

    deleteTag: function (id) {
      return request('DELETE', '/tags/' + encodeURIComponent(id), null);
    },

    attachLeadTag: function (leadId, tagId) {
      return request('POST', '/leads/' + encodeURIComponent(leadId) + '/tags', { tagId: tagId });
    },

    detachLeadTag: function (leadId, tagId) {
      return request('DELETE', '/leads/' + encodeURIComponent(leadId) + '/tags/' + encodeURIComponent(tagId), null);
    },

    getLeadTags: function (leadId) {
      return request('GET', '/leads/' + encodeURIComponent(leadId) + '/tags', null);
    },

    /* ------------------------------------------------------------------
       Phase 1 — campaigns
       ------------------------------------------------------------------ */
    getCampaigns: function (filters) {
      filters = filters || {};
      return request('GET', '/campaigns' + queryString(filters), null);
    },

    createCampaign: function (payload) {
      return request('POST', '/campaigns', payload);
    },

    updateCampaign: function (id, payload) {
      return request('PATCH', '/campaigns/' + encodeURIComponent(id), payload);
    },

    /* ------------------------------------------------------------------
       Automation rules and runs
       ------------------------------------------------------------------ */
    getAutomationRules: function () {
      return request('GET', '/automation/rules', null);
    },

    createAutomationRule: function (payload) {
      return request('POST', '/automation/rules', payload);
    },

    updateAutomationRule: function (id, payload) {
      return request('PATCH', '/automation/rules/' + encodeURIComponent(id), payload);
    },

    checkDueAutomation: function () {
      return request('POST', '/automation/check-due', {});
    },

    previewAutomationRule: function (id) {
      return request('POST', '/automation/rules/' + encodeURIComponent(id) + '/dry-run', {});
    },

    getAutomationRuns: function (filters) {
      return request('GET', '/automation/runs' + queryString(filters || {}), null);
    },

    /* ------------------------------------------------------------------
       Phase 5.3 — Controlled automatic messaging
       ------------------------------------------------------------------ */
    getAutoMessagingSettings: function () {
      return request('GET', '/automation/messaging/settings', null);
    },

    updateAutoMessagingSettings: function (payload) {
      return request('PATCH', '/automation/messaging/settings', payload);
    },

    getMessageTemplates: function () {
      return request('GET', '/automation/messaging/templates', null);
    },

    createMessageTemplate: function (payload) {
      return request('POST', '/automation/messaging/templates', payload);
    },

    updateMessageTemplate: function (id, payload) {
      return request('PATCH', '/automation/messaging/templates/' + encodeURIComponent(id), payload);
    },

    deleteMessageTemplate: function (id) {
      return request('DELETE', '/automation/messaging/templates/' + encodeURIComponent(id), null);
    },

    getAutoMessageQueue: function (filters) {
      return request('GET', '/automation/messaging/queue' + queryString(filters || {}), null);
    },

    processAutoMessageQueue: function () {
      return request('POST', '/automation/messaging/queue/process', {});
    },

    approveAutoMessage: function (id, payload) {
      return request('POST', '/automation/messaging/queue/' + encodeURIComponent(id) + '/approve', payload || {});
    },

    cancelAutoMessage: function (id) {
      return request('POST', '/automation/messaging/queue/' + encodeURIComponent(id) + '/cancel', {});
    },

    reconcileAutoMessage: function (id, payload) {
      return request('POST', '/automation/messaging/queue/' + encodeURIComponent(id) + '/reconcile', payload || {});
    },

    /* ------------------------------------------------------------------
       Phase 5.4 — Multi-step lead nurturing
       ------------------------------------------------------------------ */
    getNurtureSequences: function () {
      return request('GET', '/nurture/sequences', null);
    },

    createNurtureSequence: function (payload) {
      return request('POST', '/nurture/sequences', payload);
    },

    updateNurtureSequence: function (id, payload) {
      return request('PATCH', '/nurture/sequences/' + encodeURIComponent(id), payload);
    },

    deleteNurtureSequence: function (id) {
      return request('DELETE', '/nurture/sequences/' + encodeURIComponent(id), null);
    },

    enrollLeadInSequence: function (sequenceId, leadId) {
      return request('POST', '/nurture/sequences/' + encodeURIComponent(sequenceId) + '/enroll', { leadId: leadId });
    },

    getNurtureEnrollments: function (filters) {
      return request('GET', '/nurture/enrollments' + queryString(filters || {}), null);
    },

    getNurtureEnrollment: function (id) {
      return request('GET', '/nurture/enrollments/' + encodeURIComponent(id), null);
    },

    pauseNurtureEnrollment: function (id) {
      return request('POST', '/nurture/enrollments/' + encodeURIComponent(id) + '/pause', {});
    },

    resumeNurtureEnrollment: function (id) {
      return request('POST', '/nurture/enrollments/' + encodeURIComponent(id) + '/resume', {});
    },

    exitNurtureEnrollment: function (id, reason) {
      return request('POST', '/nurture/enrollments/' + encodeURIComponent(id) + '/exit', reason ? { reason: reason } : {});
    },

    processNurture: function () {
      return request('POST', '/nurture/process', {});
    },

    /* ------------------------------------------------------------------
       Phase 5.5 — AI-assisted visual workflow builder
       ------------------------------------------------------------------ */
    getWorkflows: function () {
      return request('GET', '/workflows', null);
    },

    createWorkflow: function (payload) {
      return request('POST', '/workflows', payload);
    },

    updateWorkflow: function (id, payload) {
      return request('PATCH', '/workflows/' + encodeURIComponent(id), payload);
    },

    deleteWorkflow: function (id) {
      return request('DELETE', '/workflows/' + encodeURIComponent(id), null);
    },

    duplicateWorkflow: function (id) {
      return request('POST', '/workflows/' + encodeURIComponent(id) + '/duplicate', {});
    },

    confirmAiWorkflow: function (id) {
      return request('POST', '/workflows/' + encodeURIComponent(id) + '/confirm-ai', {});
    },

    getWorkflowVersions: function (id) {
      return request('GET', '/workflows/' + encodeURIComponent(id) + '/versions', null);
    },

    restoreWorkflowVersion: function (id, version) {
      return request('POST', '/workflows/' + encodeURIComponent(id) + '/versions/' + encodeURIComponent(version) + '/restore', {});
    },

    dryRunWorkflow: function (id, leadId) {
      return request('POST', '/workflows/' + encodeURIComponent(id) + '/dry-run', leadId ? { leadId: leadId } : {});
    },

    executeWorkflow: function (id, leadId) {
      return request('POST', '/workflows/' + encodeURIComponent(id) + '/execute', leadId ? { leadId: leadId } : {});
    },

    getWorkflowRuns: function (id) {
      return request('GET', id ? '/workflows/' + encodeURIComponent(id) + '/runs' : '/workflow-runs', null);
    },

    aiDraftWorkflow: function (prompt) {
      return request('POST', '/workflows/ai-draft', { prompt: prompt });
    },

    /* ------------------------------------------------------------------
       Phase 5.6 — Autonomous appointment scheduling
       ------------------------------------------------------------------ */
    parseAppointmentRequest: function (leadId, payload) {
      return request('POST', '/leads/' + encodeURIComponent(leadId) + '/scheduling/parse', payload);
    },

    getSchedulingRequests: function (leadId) {
      return request('GET', '/leads/' + encodeURIComponent(leadId) + '/scheduling/requests', null);
    },

    createSchedulingRequest: function (leadId, payload) {
      return request('POST', '/leads/' + encodeURIComponent(leadId) + '/scheduling/requests', payload);
    },

    confirmSchedulingSlot: function (leadId, reqId, payload) {
      return request('POST', '/leads/' + encodeURIComponent(leadId) + '/scheduling/requests/' + encodeURIComponent(reqId) + '/confirm', payload);
    },

    cancelSchedulingRequest: function (leadId, reqId) {
      return request('POST', '/leads/' + encodeURIComponent(leadId) + '/scheduling/requests/' + encodeURIComponent(reqId) + '/cancel', {});
    },

    getAvailableSlots: function (leadId, filters) {
      return request('GET', '/leads/' + encodeURIComponent(leadId) + '/scheduling/slots' + queryString(filters || {}), null);
    },

    markAppointmentNoShow: function (leadId, visitId, note) {
      return request('POST', '/leads/' + encodeURIComponent(leadId) + '/appointments/' + encodeURIComponent(visitId) + '/no-show', note ? { note: note } : {});
    },

    /* ------------------------------------------------------------------
       Phase 5.7 — Automatic lead qualification & explainable routing
       ------------------------------------------------------------------ */
    getRoutingPolicy: function () {
      return request('GET', '/routing/policy', null);
    },

    updateRoutingPolicy: function (payload) {
      return request('PATCH', '/routing/policy', payload);
    },

    getRoutingProfiles: function () {
      return request('GET', '/routing/profiles', null);
    },

    updateRoutingProfile: function (agentId, payload) {
      return request('PATCH', '/routing/profiles/' + encodeURIComponent(agentId), payload);
    },

    evaluateLeadRouting: function (payload) {
      return request('POST', '/routing/evaluate', payload);
    },

    assignLeadByRouting: function (leadId, force) {
      return request('POST', '/routing/leads/' + encodeURIComponent(leadId) + '/assign', force ? { force: true } : {});
    },

    intakeLeadWithRouting: function (payload) {
      return request('POST', '/routing/intake', payload);
    },

    getRoutingDecisions: function (filters) {
      return request('GET', '/routing/decisions' + queryString(filters || {}), null);
    },

    getRoutingReviewQueue: function (status) {
      return request('GET', '/routing/review-queue' + queryString(status ? { status: status } : {}), null);
    },

    resolveRoutingReview: function (itemId, agentId) {
      return request('POST', '/routing/review-queue/' + encodeURIComponent(itemId) + '/resolve', { agentId: agentId });
    },

    markAgentUnavailable: function (agentId, reason) {
      return request('POST', '/routing/agents/' + encodeURIComponent(agentId) + '/unavailable', reason ? { reason: reason } : {});
    },

    /* ------------------------------------------------------------------
       Phase 5.8 — Automation monitoring & recovery
       ------------------------------------------------------------------ */
    getMonitoringSummary: function () {
      return request('GET', '/automation/monitoring/summary', null);
    },

    getMonitoringActions: function (filters) {
      return request('GET', '/automation/monitoring/actions' + queryString(filters || {}), null);
    },

    updateMonitoringControls: function (payload) {
      return request('PATCH', '/automation/monitoring/controls', payload);
    },

    getMonitoringRetries: function (status) {
      return request('GET', '/automation/monitoring/retries' + queryString(status ? { status: status } : {}), null);
    },

    retryMonitoringItem: function (itemId, confirmedNotDelivered) {
      return request('POST', '/automation/monitoring/retries/' + encodeURIComponent(itemId) + '/retry', { confirmedNotDelivered: !!confirmedNotDelivered });
    },

    resolveMonitoringRetry: function (itemId, resolution) {
      return request('POST', '/automation/monitoring/retries/' + encodeURIComponent(itemId) + '/resolve', { resolution: resolution });
    },

    getMonitoringAlerts: function (openOnly) {
      return request('GET', '/automation/monitoring/alerts' + queryString(openOnly ? { openOnly: '1' } : {}), null);
    },

    ackMonitoringAlert: function (alertId) {
      return request('POST', '/automation/monitoring/alerts/' + encodeURIComponent(alertId) + '/ack', {});
    },

    detectStuckAutomation: function () {
      return request('POST', '/automation/monitoring/detect-stuck', {});
    },

    getMonitoringTraces: function (filters) {
      return request('GET', '/automation/monitoring/traces' + queryString(filters || {}), null);
    },

    getMonitoringAiSpend: function (date) {
      return request('GET', '/automation/monitoring/ai-spend' + queryString(date ? { date: date } : {}), null);
    },

    /* ------------------------------------------------------------------
       Phase 1 — SLA policies
       ------------------------------------------------------------------ */
    getSLAPolicies: function () {
      return request('GET', '/sla/policies', null);
    },

    createSLAPolicy: function (payload) {
      return request('POST', '/sla/policies', payload);
    },

    updateSLAPolicy: function (id, payload) {
      return request('PATCH', '/sla/policies/' + encodeURIComponent(id), payload);
    },

    downloadBackup: function () {
      var session = EQ.storage.getSession(C.storageKeys.session, null);
      var token = session && session.token;
      var base = String(C.apiBaseUrl || '/api').replace(/\/$/, '');
      return fetch(base + '/backup', {
        headers: token ? { Authorization: 'Bearer ' + token, 'X-EstateIQ-Token': token } : {},
        credentials: 'include'
      }).then(function (res) {
        if (!res.ok) throw new Error('Backup failed (' + res.status + ').');
        return res.blob();
      });
    },

    restoreBackup: function (file) {
      var session = EQ.storage.getSession(C.storageKeys.session, null);
      var token = session && session.token;
      var base = String(C.apiBaseUrl || '/api').replace(/\/$/, '');
      var formData = new FormData();
      formData.append('file', file);
      return fetch(base + '/backup/restore', {
        method: 'POST',
        headers: token ? { Authorization: 'Bearer ' + token, 'X-EstateIQ-Token': token } : {},
        body: formData,
        credentials: 'include'
      }).then(function (res) {
        return res.json().catch(function () { return {}; }).then(function (data) {
          if (!res.ok) throw new Error(data.message || ('Restore failed (' + res.status + ').'));
          return data;
        });
      });
    },

    resetDemo: function () {
      return request('POST', '/demo/reset', {});
    }
  };
})();
