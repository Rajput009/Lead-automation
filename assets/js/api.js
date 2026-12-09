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
  var PLAN_ELIGIBLE_STATUSES = ['Qualified', 'Site Visit', 'Negotiation', 'Closed Won'];

  function clone(value) {
    return value == null ? value : JSON.parse(JSON.stringify(value));
  }
  function db() { return EQ.db.get(); }
  function persist() { EQ.db.save(); }
  function leadById(id) { return db().leads.find(function (x) { return x.id === id; }); }
  function agentName(id) {
    var user = db().users.find(function (x) { return x.id === id; });
    return user ? user.name : 'Unassigned';
  }
  function activity(leadId, agentId, type, text) {
    db().activities.unshift({ id: U.uid('act'), leadId: leadId || null, agentId: agentId || null, type: type, text: text, at: new Date().toISOString() });
  }
  function wait(value) {
    return new Promise(function (resolve) {
      window.setTimeout(function () { resolve(clone(value)); }, Number(C.mockDelayMs) || 0);
    });
  }
  function request(method, path, payload, mock, requestOptions) {
    requestOptions = requestOptions || {};
    if (C.apiBaseUrl) {
      var headers = { Accept: 'application/json' };
      if (payload != null) headers['Content-Type'] = 'application/json';
      var session = EQ.storage.getSession(C.storageKeys.session, null);
      if (session && session.token) headers.Authorization = 'Bearer ' + session.token;
      Object.keys(requestOptions.headers || {}).forEach(function (name) { headers[name] = requestOptions.headers[name]; });
      return fetch(String(C.apiBaseUrl).replace(/\/$/, '') + path, {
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
                window.location.replace(pathname.indexOf('/pages/') >= 0 ? '../login.html' : 'login.html');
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
        try { resolve(clone(mock())); } catch (err) { reject(err); }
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
  function recalculate(lead) {
    if (!EQ.mockModel) return lead;
    var done = db().followups.filter(function (f) { return f.leadId === lead.id && f.status === 'Completed'; }).length;
    lead.followupsDone = done;
    var prediction = EQ.mockModel.predict(EQ.mockModel.featuresFromLead(lead, { followupsDone: done }));
    lead.score = prediction.score;
    lead.probability = prediction.probability;
    lead.temperature = prediction.temperature;
    lead.factors = prediction.factors;
    lead.modelVersion = prediction.modelVersion;
    return lead;
  }

  EQ.api = {
    mode: function () { return C.apiBaseUrl ? 'api' : 'mock'; },
    request: request,

    logout: function () {
      return request('POST', '/auth/logout', {}, function () { return { success: true }; });
    },

    login: function (credentials) {
      return request('POST', '/auth/login', credentials, function () {
        var email = String(credentials.email || '').trim().toLowerCase();
        var user = db().users.find(function (x) { return x.email.toLowerCase() === email && x.password === credentials.password && x.active !== false; });
        if (!user) throw new Error('Email or password is incorrect. Try one of the demo accounts below.');
        return { user: user, token: null };
      });
    },

    register: function (payload) {
      return request('POST', '/auth/register', payload, function () {
        var exists = db().users.some(function (x) { return x.email.toLowerCase() === String(payload.email).toLowerCase(); });
        if (exists) throw new Error('An account with this email already exists.');
        var user = {
          id: U.uid('user'), name: String(payload.name || '').trim(), email: String(payload.email || '').trim().toLowerCase(),
          password: payload.password, role: 'agent', phone: String(payload.phone || '').trim(), title: 'Sales Agent',
          active: true, createdAt: new Date().toISOString()
        };
        db().users.push(user);
        persist();
        return { user: user, token: null };
      });
    },

    getUsers: function () {
      return request('GET', '/users', null, function () { return db().users.filter(function (x) { return x.active !== false; }); });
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
        var lead = leadById(id);
        if (!lead) throw new Error('Lead not found.');
        return lead;
      });
    },

    predictLead: function (lead) {
      var features = EQ.mockModel.featuresFromLead(lead, { followupsDone: Number(lead.followupsDone || 0) });
      return request('POST', '/ml/predict', features, function () { return EQ.mockModel.predict(features); });
    },

    saveLead: function (payload) {
      return request('POST', '/leads', payload, function () {
        var session = EQ.auth && EQ.auth.current();
        var lead = {
          id: U.uid('lead'), name: String(payload.name || '').trim(), email: String(payload.email || '').trim(),
          phone: String(payload.phone || '').trim(), source: payload.source, propertyType: payload.propertyType,
          propertyTitle: String(payload.propertyTitle || '').trim(), location: String(payload.location || '').trim(),
          budgetMin: Number(payload.budgetMin) || 0, budgetMax: Number(payload.budgetMax) || 0,
          purpose: payload.purpose, timeline: payload.timeline, status: payload.status || 'New',
          temperature: 'Cold', score: 0, probability: 0, factors: [], modelVersion: EQ.mockModel.version,
          agentId: payload.agentId || (session && session.role === 'agent' ? session.id : (db().users.find(function (x) { return x.role === 'agent'; }) || {}).id),
          notes: String(payload.notes || '').trim(), createdAt: new Date().toISOString(), updatedAt: new Date().toISOString(),
          lastContactAt: null, followupsDone: 0
        };
        recalculate(lead);
        db().leads.unshift(lead);
        activity(lead.id, lead.agentId, 'lead_created', agentName(lead.agentId) + ' added lead ' + lead.name);
        persist();
        return lead;
      });
    },

    updateLead: function (id, payload) {
      return request('PATCH', '/leads/' + encodeURIComponent(id), payload, function () {
        var lead = leadById(id);
        if (!lead) throw new Error('Lead not found.');
        var previousOwner = lead.agentId;
        var session = EQ.auth && EQ.auth.current();
        if (session && session.role !== 'admin' && payload.agentId != null && payload.agentId !== '' && payload.agentId !== session.id) {
          throw new Error('Agents cannot reassign lead ownership.');
        }
        Object.keys(payload).forEach(function (key) {
          if (payload[key] !== undefined && ['id', 'createdAt', 'score', 'temperature', 'probability', 'factors', 'modelVersion'].indexOf(key) === -1) lead[key] = payload[key];
        });
        if (session && session.role !== 'admin') lead.agentId = session.id;
        lead.budgetMin = Number(lead.budgetMin) || 0;
        lead.budgetMax = Number(lead.budgetMax) || 0;
        lead.updatedAt = new Date().toISOString();
        recalculate(lead);
        if (lead.agentId !== previousOwner) {
          db().followups.filter(function (item) { return item.leadId === lead.id; }).forEach(function (item) { item.agentId = lead.agentId; });
          db().plans.filter(function (item) { return item.leadId === lead.id; }).forEach(function (item) { item.agentId = lead.agentId; });
          activity(lead.id, session ? session.id : lead.agentId, 'lead_reassigned', 'Lead ownership transferred from ' + previousOwner + ' to ' + lead.agentId);
        } else {
          activity(lead.id, session ? session.id : lead.agentId, 'lead_updated', 'Lead details updated for ' + lead.name);
        }
        persist();
        return lead;
      });
    },

    deleteLead: function (id) {
      return request('DELETE', '/leads/' + encodeURIComponent(id), null, function () {
        var lead = leadById(id);
        if (!lead) throw new Error('Lead not found.');
        if (db().plans.some(function (plan) { return plan.leadId === id; })) {
          throw new Error('A lead with an installment plan or payment history cannot be deleted; its financial records must be preserved.');
        }
        db().leads = db().leads.filter(function (x) { return x.id !== id; });
        db().followups = db().followups.filter(function (x) { return x.leadId !== id; });
        db().activities = db().activities.filter(function (x) { return x.leadId !== id; });
        persist();
        return { success: true };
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
        f.status = 'Completed';
        f.completedAt = new Date().toISOString();
        f.outcome = String((payload && payload.outcome) || 'Completed');
        f.notes = String((payload && payload.notes) || f.notes || '').trim();
        var lead = leadById(f.leadId);
        if (lead) {
          lead.lastContactAt = f.completedAt;
          lead.updatedAt = f.completedAt;
          recalculate(lead);
          activity(lead.id, session ? session.id : f.agentId, 'followup_completed', 'Completed a ' + f.type + ' follow-up with ' + lead.name + ': ' + f.outcome);
        }
        persist();
        return f;
      });
    },

    getPlans: function () {
      return request('GET', '/installments/plans', null, function () { return db().plans.slice().sort(function (a, b) { return new Date(b.createdAt) - new Date(a.createdAt); }); });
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
        var plan = {
          id: planId, leadId: lead.id, agentId: lead.agentId,
          propertyTitle: lead.propertyTitle, totalAmount: total, downPayment: down,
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
        return db().installments.filter(function (x) { return !planId || x.planId === planId; }).sort(function (a, b) { return new Date(a.dueDate) - new Date(b.dueDate); });
      });
    },

    getPayments: function () {
      return request('GET', '/payments', null, function () { return db().payments.slice().sort(function (a, b) { return new Date(b.date) - new Date(a.date); }); });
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
          amount: amount, date: ins.paidDate, method: payload.method || 'Bank Transfer',
          reference: String(payload.reference || ('TXN-' + Math.floor(100000 + Math.random() * 900000))),
          receiptNo: 'RCP-' + new Date().getFullYear() + '-' + String(Date.now()).slice(-6)
        };
        db().payments.unshift(payment);
        var siblings = db().installments.filter(function (x) { return x.planId === plan.id; });
        if (siblings.every(function (x) { return x.status === 'Paid'; })) plan.status = 'Completed';
        if (lead) activity(lead.id, plan.agentId, 'payment_received', 'Payment of ' + U.formatCurrency(amount) + ' received from ' + lead.name + ' · ' + payment.receiptNo);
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
        var rows = db().activities.slice();
        if (filters.leadId) rows = rows.filter(function (x) { return x.leadId === filters.leadId; });
        if (filters.agentId) rows = rows.filter(function (x) { return x.agentId === filters.agentId; });
        if (filters.limit) rows = rows.slice(0, Number(filters.limit));
        return rows.sort(function (a, b) { return new Date(b.at) - new Date(a.at); });
      });
    },

    resetDemo: function () {
      return request('POST', '/demo/reset', {}, function () { return EQ.db.reset(); });
    }
  };
})();
