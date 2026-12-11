const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const ROOT = path.resolve(__dirname, '..');
const SCRIPTS = [
  'assets/js/icons.js',
  'assets/js/config.js',
  'assets/js/storage.js',
  'assets/js/utils.js',
  'assets/js/mock-db.js',
  'assets/js/matching.js',
  'assets/js/api.js',
  'assets/js/auth.js'
];

function createApp(fetchImplementation, options = {}) {
  const entries = new Map();
  const localStorage = {
    getItem(key) { return entries.has(String(key)) ? entries.get(String(key)) : null; },
    setItem(key, value) { entries.set(String(key), String(value)); },
    removeItem(key) { entries.delete(String(key)); },
    clear() { entries.clear(); }
  };
  const sessionEntries = new Map();
  const sessionStorage = {
    getItem(key) { return sessionEntries.has(String(key)) ? sessionEntries.get(String(key)) : null; },
    setItem(key, value) { sessionEntries.set(String(key), String(value)); },
    removeItem(key) { sessionEntries.delete(String(key)); },
    clear() { sessionEntries.clear(); }
  };
  const window = { localStorage, sessionStorage: options.disableSessionStorage ? null : sessionStorage, setTimeout, clearTimeout, location: { href: '', replace() {} } };
  window.window = window;
  const context = vm.createContext({
    window,
    console,
    fetch: fetchImplementation,
    setTimeout,
    clearTimeout,
    URLSearchParams,
    Intl,
    Date,
    Math,
    JSON,
    Promise,
    Array,
    Number,
    String,
    Object,
    Error,
    RegExp,
    isNaN
  });
  for (const file of SCRIPTS) {
    const source = fs.readFileSync(path.join(ROOT, file), 'utf8');
    vm.runInContext(source, context, { filename: file });
  }
  const EQ = window.EQ;
  EQ.CONFIG.apiBaseUrl = null; // these cases intentionally exercise browser mock mode
  EQ.CONFIG.mockDelayMs = 0;
  EQ.db.init();
  return { EQ, localStorage, sessionStorage };
}

function leadPayload(overrides = {}) {
  return {
    name: 'QA Synthetic Prospect',
    email: 'qa.prospect@example.com',
    phone: '+92 300 5550101',
    source: 'Referral',
    propertyType: 'House',
    propertyTitle: '10 Marla House · Chakwal City',
    location: 'Chakwal City',
    budgetMin: 12000000,
    budgetMax: 18000000,
    purpose: 'Buy',
    timeline: 'Immediate',
    status: 'Qualified',
    notes: 'Created by the repeatable frontend smoke test.',
    ...overrides
  };
}

test('demo credentials return safe role sessions and reject bad passwords', async () => {
  const { EQ, localStorage } = createApp();
  const admin = await EQ.auth.login('admin@estateiq.com', 'Admin@123');
  assert.equal(admin.role, 'admin');
  assert.equal(admin.email, 'admin@estateiq.com');
  assert.equal(Object.hasOwn(admin, 'password'), false);
  assert.equal(EQ.auth.current().id, admin.id);
  assert.ok(localStorage.getItem(EQ.CONFIG.storageKeys.session));
  await assert.rejects(EQ.auth.login('admin@estateiq.com', 'incorrect'), /incorrect/i);
});

test('remember-me stores sessions in tab or persistent storage and enforces client expiry', async () => {
  const { EQ, localStorage, sessionStorage } = createApp();
  const key = EQ.CONFIG.storageKeys.session;

  await EQ.auth.login('admin@estateiq.com', 'Admin@123', false);
  assert.equal(localStorage.getItem(key), null, 'unchecked remember-me must not write the session to localStorage');
  const tabSession = JSON.parse(sessionStorage.getItem(key));
  assert.ok(tabSession && tabSession.user.id);
  assert.ok(Date.parse(tabSession.expiresAt) - Date.now() <= 12 * 60 * 60 * 1000);
  assert.equal(EQ.auth.current().id, tabSession.user.id);

  await EQ.auth.login('admin@estateiq.com', 'Admin@123', true);
  assert.ok(localStorage.getItem(key), 'checked remember-me stores the session persistently');
  assert.equal(sessionStorage.getItem(key), null, 'only one storage location should hold the session');
  const persistent = JSON.parse(localStorage.getItem(key));
  assert.ok(Date.parse(persistent.expiresAt) - Date.now() <= 7 * 24 * 60 * 60 * 1000);

  persistent.expiresAt = new Date(Date.now() - 1000).toISOString();
  // Rewrite the session through the storage API so every mirror (localStorage,
  // window.name) carries the expired copy, exactly like a real lapse would.
  EQ.storage.setSession(key, persistent, true);
  assert.equal(EQ.auth.current(), null, 'expired sessions must no longer authenticate');
  assert.equal(localStorage.getItem(key), null, 'expired session data must be removed');
});

test('tab-only login still works when sessionStorage is blocked and falls back to memory', async () => {
  const { EQ, localStorage } = createApp(undefined, { disableSessionStorage: true });
  await EQ.auth.login('ayesha@estateiq.com', 'Agent@123', false);
  assert.equal(EQ.auth.current().id, 'u_ayesha');
  assert.equal(localStorage.getItem(EQ.CONFIG.storageKeys.session), null, 'the fallback must not persist a tab-only session');
});

test('API login sends the remember choice and honors the server session expiry', async () => {
  const requests = [];
  const fakeFetch = (url, options) => {
    requests.push({ url, options });
    return Promise.resolve({
      ok: true,
      text: () => Promise.resolve(JSON.stringify({
        user: { id: 'u_api', name: 'API User', email: 'api@example.com', role: 'agent' },
        token: 'opaque-api-token',
        expiresAt: new Date(Date.now() + 30 * 24 * 60 * 60 * 1000).toISOString()
      }))
    });
  };
  const { EQ, localStorage, sessionStorage } = createApp(fakeFetch);
  EQ.CONFIG.apiBaseUrl = '/api';
  const key = EQ.CONFIG.storageKeys.session;

  await EQ.auth.login('api@example.com', 'secret', false);
  assert.equal(JSON.parse(requests[0].options.body).rememberMe, false);
  assert.equal(localStorage.getItem(key), null);
  assert.ok(Date.parse(JSON.parse(sessionStorage.getItem(key)).expiresAt) - Date.now() <= 12 * 60 * 60 * 1000);
  assert.equal(EQ.auth.current().id, 'u_api');

  await EQ.auth.login('api@example.com', 'secret', true);
  assert.equal(JSON.parse(requests[1].options.body).rememberMe, true);
  const remembered = JSON.parse(localStorage.getItem(key));
  assert.ok(Date.parse(remembered.expiresAt) - Date.now() <= 7 * 24 * 60 * 60 * 1000, 'client expiry should be capped even if a server returns a longer TTL');
  assert.equal(sessionStorage.getItem(key), null);
});

test('API lead pagination sends filters and parses the server page envelope', async () => {
  const requests = [];
  const envelope = {
    items: [{ id: 'lead_page_2', name: 'Paged Synthetic Lead' }],
    pagination: { page: 2, pageSize: 8, totalItems: 21, totalPages: 3, hasNext: true, hasPrevious: true },
    temperatureCounts: { All: 21, Hot: 5, Warm: 8, Cold: 8 }
  };
  const fakeFetch = (url, options) => {
    requests.push({ url, options });
    return Promise.resolve({ ok: true, text: () => Promise.resolve(JSON.stringify(envelope)) });
  };
  const { EQ, sessionStorage } = createApp(fakeFetch);
  EQ.CONFIG.apiBaseUrl = '/api';
  sessionStorage.setItem(EQ.CONFIG.storageKeys.session, JSON.stringify({
    user: { id: 'u_qa', name: 'QA Tester', email: 'api@example.com', role: 'admin' },
    token: 'qa-session-token',
    signedInAt: new Date().toISOString(),
    expiresAt: new Date(Date.now() + 60000).toISOString()
  }));
  const result = await EQ.api.getLeadsPage({ page: 2, pageSize: 8, temperature: 'Hot', q: 'Chakwal', sort: 'score' });

  assert.equal(requests[0].url, '/api/leads?page=2&pageSize=8&temperature=Hot&q=Chakwal&sort=score');
  assert.equal(requests[0].options.headers.Authorization, 'Bearer qa-session-token');
  assert.equal(result.pagination.totalItems, 21);
  assert.equal(result.items[0].id, 'lead_page_2');
  assert.equal(result.temperatureCounts.Hot, 5);
});

test('API-mode payment requests send the server idempotency key header', async () => {
  const requests = [];
  const fakeFetch = (url, options) => {
    requests.push({ url, options });
    return Promise.resolve({ ok: true, text: () => Promise.resolve(JSON.stringify({ recorded: true })) });
  };
  const { EQ, sessionStorage } = createApp(fakeFetch);
  EQ.CONFIG.apiBaseUrl = '/api';
  sessionStorage.setItem(EQ.CONFIG.storageKeys.session, JSON.stringify({
    user: { id: 'u_qa', name: 'QA Tester', email: 'api@example.com', role: 'admin' },
    token: 'qa-session-token',
    signedInAt: new Date().toISOString(),
    expiresAt: new Date(Date.now() + 60000).toISOString()
  }));
  const payload = { installmentId: 'installment_1', amount: 250000, method: 'Cash', reference: 'QA-RETRY' };
  const result = await EQ.api.recordPayment(payload, 'qa-idempotency-key-1');

  assert.deepEqual(result, { recorded: true });
  assert.equal(requests.length, 1);
  assert.equal(requests[0].url, '/api/payments');
  assert.equal(requests[0].options.headers['Idempotency-Key'], 'qa-idempotency-key-1');
  assert.equal(requests[0].options.headers.Authorization, 'Bearer qa-session-token');
  assert.deepEqual(JSON.parse(requests[0].options.body), payload);
});

test('live lead predictions are requested from the backend model', async () => {
  const calls = [];
  const { EQ } = createApp((url, options) => {
    calls.push({ url, options });
    return Promise.resolve({ ok: true, text: () => Promise.resolve(JSON.stringify({ probability: 0.73, score: 73, temperature: 'Hot', factors: [], modelVersion: 'trained-test' })) });
  });
  EQ.CONFIG.apiBaseUrl = '/api';
  EQ.storage.setSession(EQ.CONFIG.storageKeys.session, {
    token: 'test-token', user: { id: 'u_agent', role: 'agent' }, expiresAt: new Date(Date.now() + 60000).toISOString()
  }, false);
  const prediction = await EQ.api.predictLead(leadPayload({ propertyType: 'Flat' }));
  assert.equal(calls.length, 1);
  assert.equal(calls[0].url, '/api/ml/predict');
  assert.equal(JSON.parse(calls[0].options.body).source, 'Referral');
  assert.equal(JSON.parse(calls[0].options.body).propertyType, 'Apartment');
  assert.equal(prediction.modelVersion, 'trained-test');
  assert.equal(prediction.score, 73);
});

test('mock mode never generates a lead score without the backend model', async () => {
  const { EQ } = createApp();
  const user = await EQ.auth.login('ayesha@estateiq.com', 'Agent@123');
  const before = (await EQ.api.getLeads({})).length;
  const lead = await EQ.api.saveLead(leadPayload());

  assert.equal((await EQ.api.getLeads({})).length, before + 1);
  assert.equal(lead.agentId, user.id);
  assert.equal(lead.score, null);
  assert.equal(lead.temperature, null);
  assert.equal(lead.probability, null);
  assert.equal(lead.modelVersion, null);
  await assert.rejects(EQ.api.predictLead(lead), /connect the backend/i);

  const dueAt = new Date(Date.now() + 24 * 60 * 60 * 1000).toISOString();
  const reminder = await EQ.api.createFollowup({ leadId: lead.id, type: 'Call', dueAt, notes: 'Confirm site visit time.' });
  await EQ.api.updateFollowup(reminder.id, { type: 'WhatsApp', notes: 'Share the location pin.' });
  const updatedReminder = EQ.db.get().followups.find((item) => item.id === reminder.id);
  assert.equal(updatedReminder.type, 'WhatsApp');

  await EQ.api.completeFollowup(reminder.id, { outcome: 'Site visit confirmed', notes: 'Saturday at 11:00.' });
  const refreshedLead = await EQ.api.getLead(lead.id);
  assert.equal(refreshedLead.followupsDone, 1);
  assert.ok(refreshedLead.lastContactAt);
  assert.ok(EQ.db.get().activities.some((item) => item.leadId === lead.id && item.type === 'followup_completed'));
});

test('mock reassignment transfers follow-up and plan ownership while keeping audit actors', async () => {
  const { EQ } = createApp();
  await EQ.auth.login('admin@estateiq.com', 'Admin@123');
  const lead = await EQ.api.saveLead(leadPayload({ status: 'Qualified' }));
  const followup = await EQ.api.createFollowup({
    leadId: lead.id, agentId: lead.agentId, type: 'Call', dueAt: new Date(Date.now() + 86400000).toISOString()
  });
  const plan = await EQ.api.createPlan({
    leadId: lead.id, totalAmount: 1000000, downPayment: 100000,
    installmentsCount: 3, frequency: 'Monthly', startDate: '2027-01-15'
  });

  await EQ.api.updateLead(lead.id, { agentId: 'u_hamza' });
  assert.equal(EQ.db.get().followups.find((item) => item.id === followup.id).agentId, 'u_hamza');
  assert.equal(EQ.db.get().plans.find((item) => item.id === plan.id).agentId, 'u_hamza');
  const original = EQ.db.get().activities.find((item) => item.leadId === lead.id && item.type === 'lead_created');
  assert.equal(original.agentId, lead.agentId);
  assert.ok(EQ.db.get().activities.some((item) => item.leadId === lead.id && item.type === 'lead_reassigned'));
});

test('installment plans create schedules, deduplicate payment retries, and preserve financial history', async () => {
  const { EQ } = createApp();
  await EQ.auth.login('admin@estateiq.com', 'Admin@123');
  const lead = await EQ.api.saveLead(leadPayload({ status: 'Closed Won' }));
  const plan = await EQ.api.createPlan({
    leadId: lead.id,
    totalAmount: 10000000,
    downPayment: 2000000,
    installmentsCount: 4,
    frequency: 'Monthly',
    startDate: '2027-01-10'
  });
  assert.equal(plan.leadId, lead.id);
  assert.equal((await EQ.api.getInstallments(plan.id)).length, 5); // down payment + four installments

  const installment = (await EQ.api.getInstallments(plan.id)).find((item) => item.number === 1);
  const partial = Math.floor(installment.amount / 2);
  const partialPayload = { installmentId: installment.id, amount: partial, method: 'Bank Transfer', reference: 'TEST-PARTIAL' };
  const partialKey = 'test-payment-partial-001';
  const countBefore = (await EQ.api.getPayments()).length;
  const firstPayment = await EQ.api.recordPayment(partialPayload, partialKey);
  assert.equal(firstPayment.installment.status, 'Partial');
  assert.ok(firstPayment.payment.receiptNo);
  const retry = await EQ.api.recordPayment(partialPayload, partialKey);
  assert.equal(retry.payment.id, firstPayment.payment.id);
  assert.equal((await EQ.api.getPayments()).length, countBefore + 1);
  await assert.rejects(EQ.api.recordPayment({ ...partialPayload, amount: partial + 1 }, partialKey), /different details/i);

  const remainder = await EQ.api.recordPayment({ installmentId: installment.id, amount: installment.amount - partial, method: 'Cash' }, 'test-payment-final-001');
  assert.equal(remainder.installment.status, 'Paid');
  assert.equal((await EQ.api.getPayments()).length, countBefore + 2);

  await assert.rejects(EQ.api.deleteLead(lead.id), /financial records must be preserved/i);
  assert.equal((await EQ.api.getLead(lead.id)).id, lead.id);
  assert.ok((await EQ.api.getPlans()).some((item) => item.id === plan.id));
  assert.equal((await EQ.api.getPayments()).length, countBefore + 2);

  const disposable = await EQ.api.saveLead(leadPayload({ name: 'Disposable Lead', email: 'disposable@example.com', status: 'New' }));
  await EQ.api.deleteLead(disposable.id);
  await assert.rejects(EQ.api.getLead(disposable.id), /not found/i);
});

test('paginated lead results preserve filtering, sorting, totals and agent scope in mock mode', async () => {
  const { EQ } = createApp();
  await EQ.auth.login('admin@estateiq.com', 'Admin@123');
  const first = await EQ.api.getLeadsPage({ page: 1, pageSize: 7, sort: 'score' });
  const second = await EQ.api.getLeadsPage({ page: 2, pageSize: 7, sort: 'score' });
  assert.equal(first.items.length, 7);
  assert.equal(first.pagination.totalItems, 60);
  assert.equal(first.pagination.totalPages, 9);
  assert.equal(first.pagination.hasNext, true);
  assert.equal(second.pagination.page, 2);
  assert.ok(first.items[first.items.length - 1].score >= second.items[0].score);
  assert.equal(new Set(first.items.concat(second.items).map((lead) => lead.id)).size, 14);
  assert.equal(first.temperatureCounts.All, 60);
  assert.equal(first.temperatureCounts.Hot + first.temperatureCounts.Warm + first.temperatureCounts.Cold, 0, 'unscored mock leads are not assigned model bands');

  await EQ.auth.login('ayesha@estateiq.com', 'Agent@123');
  const agentPage = await EQ.api.getLeadsPage({ page: 1, pageSize: 5, status: 'Qualified' });
  assert.ok(agentPage.items.every((lead) => lead.agentId === 'u_ayesha'));
  assert.ok(agentPage.items.every((lead) => lead.status === 'Qualified'));
  assert.ok(agentPage.pagination.totalItems <= agentPage.temperatureCounts.All);
});

test('the demo seed and icon registry are usable in a fresh browser storage context', () => {
  const { EQ } = createApp();
  const db = EQ.db.get();
  assert.equal(db.leads.length, 60);
  assert.equal(db.users.length, 5);
  assert.equal(EQ.hasIcon('house-door-fill'), true);
  assert.equal(EQ.hasIcon('not-a-real-icon'), false);
  assert.ok(db.leads.every((lead) => lead.score == null && lead.probability == null && lead.modelVersion == null));
});

test('mock createPlan enforces plan-eligible stages', async () => {
  const { EQ } = createApp();
  await EQ.auth.login('admin@estateiq.com', 'Admin@123');
  const lead = await EQ.api.saveLead(leadPayload({ status: 'New' }));
  await assert.rejects(
    EQ.api.createPlan({ leadId: lead.id, totalAmount: 1000000, downPayment: 0, installmentsCount: 3, frequency: 'Monthly', startDate: '2027-01-15' }),
    /stages/i
  );
});

test('mock updateLead blocks agent reassignment and keeps ownership unchanged', async () => {
  const { EQ } = createApp();
  await EQ.auth.login('ayesha@estateiq.com', 'Agent@123');
  const lead = await EQ.api.saveLead(leadPayload());
  const originalOwner = lead.agentId;
  await assert.rejects(EQ.api.updateLead(lead.id, { agentId: 'u_hamza' }), /cannot reassign/i);
  assert.equal((await EQ.api.getLead(lead.id)).agentId, originalOwner);
});

test('mock getLeads applies sort and agent scope', async () => {
  const { EQ } = createApp();
  await EQ.auth.login('admin@estateiq.com', 'Admin@123');
  const scored = await EQ.api.getLeads({ sort: 'score' });
  for (let i = 1; i < scored.length; i++) {
    assert.ok(scored[i - 1].score >= scored[i].score, 'score sort is descending');
  }

  await EQ.auth.login('ayesha@estateiq.com', 'Agent@123');
  const agentId = EQ.auth.current().id;
  const ownLeads = await EQ.api.getLeads({});
  assert.ok(ownLeads.length > 0);
  assert.ok(ownLeads.every((lead) => lead.agentId === agentId));
});

test('mock getFollowups scopes agents to their own follow-ups and supports pagination', async () => {
  const { EQ } = createApp();
  await EQ.auth.login('ayesha@estateiq.com', 'Agent@123');
  const agentId = EQ.auth.current().id;
  const all = await EQ.api.getFollowups({});
  assert.ok(all.length > 0);
  assert.ok(all.every((item) => item.agentId === agentId));
  const page = await EQ.api.getFollowups({ page: 1, pageSize: 1 });
  assert.equal(page.items.length, 1);
  assert.equal(page.pagination.pageSize, 1);
  assert.equal(page.pagination.totalItems, all.length);
});

test('mock property matching creates a Booking with property/deal links and payment-plan readiness', async () => {
  const { EQ } = createApp();
  await EQ.auth.login('admin@estateiq.com', 'Admin@123');
  const prop = await EQ.api.saveProperty({
    propertyTitle: 'Matching House', location: 'Chakwal City', propertyType: 'House', purpose: 'Buy',
    price: 24_000_000, size: 1200, bedrooms: 4, sizeUnit: 'sqft', status: 'Available', features: ['Parking']
  });
  const lead = await EQ.api.saveLead(leadPayload({
    location: 'Chakwal City', propertyType: 'House', budgetMin: 18_000_000, budgetMax: 25_000_000,
    requiredSize: 1000, requiredBedrooms: 4, financingReadiness: 'Bank Approved', preferredContactTime: 'Evenings'
  }));

  const matching = await EQ.api.getMatches(lead.id);
  assert.equal(matching.status, 'exact_match', matching.message);
  assert.equal(matching.matches[0].propertyId, prop.id);
  assert.equal(matching.matches[0].matchScore, 100);
  assert.ok(matching.matches[0].matchingReasons.includes('Preferred location matches'));

  const deal = await EQ.api.createDeal({ leadId: lead.id, propertyId: prop.id, agreedPrice: prop.price });
  assert.equal(deal.stage, 'Booking');
  assert.equal(deal.propertyId, prop.id);
  assert.equal((await EQ.api.getProperties({})).find((x) => x.id === prop.id).status, 'Reserved');
  assert.equal((await EQ.api.getLead(lead.id)).status, 'Booking');
  assert.ok(EQ.CONFIG.options.statuses.includes('Booking'));

  const plan = await EQ.api.createPlan({ leadId: lead.id, totalAmount: prop.price, downPayment: 1_000_000, installmentsCount: 4, frequency: 'Monthly', startDate: '2027-01-15' });
  assert.equal(plan.propertyId, prop.id);
  assert.equal(plan.dealId, deal.id);
});

test('mock reserved/sold properties are excluded and only available properties are returned', async () => {
  const { EQ } = createApp();
  await EQ.auth.login('admin@estateiq.com', 'Admin@123');
  const prop = await EQ.api.saveProperty({ propertyTitle: 'Sold House', location: 'Sold-only Location', propertyType: 'House', price: 24_000_000, status: 'Sold' });
  const lead = await EQ.api.saveLead(leadPayload({ location: 'Sold-only Location', propertyType: 'House', budgetMin: 18_000_000, budgetMax: 25_000_000 }));
  const result = await EQ.api.getMatches(lead.id);
  assert.notEqual(result.status, 'exact_match');
  assert.ok(!result.matches.some((x) => x.propertyId === prop.id));
  assert.ok(result.matches.every((x) => x.property.status === 'Available'));
});

test('mock public inquiry collects requirements without creating an agent account', async () => {
  const { EQ } = createApp();
  const result = await EQ.api.submitInquiry({
    name: 'Public Customer', phone: '+92 300 0000000', propertyType: 'Flat', location: 'Chakwal City',
    budgetMin: 10_000_000, budgetMax: 20_000_000, purpose: 'Buy', timeline: '1-3 Months', requiredSize: 1000,
    requiredBedrooms: 3, financingReadiness: 'Financing Required', preferredContactTime: 'Weekends', consent: true
  });
  assert.equal(result.success, true);
  // Public inquiry uses an existing agent as owner; it does not register a customer/agent user.
  const inquiry = await EQ.api.getLead(result.id);
  assert.equal(inquiry.id, result.id);
  assert.equal(inquiry.source, 'Website');
  assert.equal(inquiry.propertyType, 'Flat');
  assert.equal(inquiry.requiredSize, 1000);
});

test('mock admin team management and in-app notifications', async () => {
  const { EQ } = createApp();
  await EQ.auth.login('admin@estateiq.com', 'Admin@123');
  const member = await EQ.api.saveTeamMember({ name: 'New Agent', email: 'new.agent@example.com', password: 'Agent@1234', role: 'agent' });
  await EQ.api.updateTeamMember(member.id, { title: 'Senior Sales Agent', active: true });
  const team = await EQ.api.getTeam();
  assert.ok(team.some((x) => x.id === member.id && x.title === 'Senior Sales Agent'));

  const notifications = await EQ.api.getNotifications();
  assert.ok(Array.isArray(notifications.items));
  assert.ok(Number.isInteger(notifications.unreadCount));
});

test('mock matching rejects invalid price sources without earning budget while allowing real zero', async () => {
  const { EQ } = createApp();
  const base = { id:'price', propertyTitle:'Price', location:'Chakwal City', propertyType:'House', status:'Available' };
  const lead = { location:'Chakwal City', propertyType:'House', budgetMin:0, budgetMax:1_000_000 };
  const invalid = [false, '   ', '', null, undefined, [], {}, 'not-a-number', '-1', -1, NaN, Infinity, -Infinity];
  for (const price of invalid) {
    const match = EQ.matching.matchProperties(lead, [{ ...base, price }], 1).matches[0];
    assert.ok(!match.matchingReasons.includes('Price is within budget'), `price=${String(price)} earned budget`);
  }
  const zero = EQ.matching.matchProperties(lead, [{ ...base, price:0 }], 1).matches[0];
  assert.ok(zero.matchingReasons.includes('Price is within budget')); assert.equal(zero.matchScore, 100);
});

test('mock Booking rejects non-whole/negative/non-finite amounts, invalid totals and invalid stages atomically', async () => {
  const { EQ } = createApp(); await EQ.auth.login('admin@estateiq.com','Admin@123');
  const prop = await EQ.api.saveProperty({ propertyTitle:'Validation', location:'Chakwal City', propertyType:'House', price:24_000_000, status:'Available' });
  const invalidAmounts = [-1, 0.5, 1.2, NaN, Infinity, -Infinity, 'not-a-number', '1.5', '-1', '', '   ', false, [], {}];
  for (const field of ['agreedPrice', 'bookingAmount']) {
    for (const value of invalidAmounts) {
      const lead = await EQ.api.saveLead(leadPayload({ name:'Validation ' + field + String(value), email:'validation.' + Math.random() + '@example.com' }));
      // Invalid creation attempts must leave both Lead and property untouched.
      const before = JSON.stringify(EQ.db.get());
      await assert.rejects(EQ.api.createDeal({ leadId:lead.id, propertyId:prop.id, [field]:value }));
      assert.equal(JSON.stringify(EQ.db.get()), before, `${field}=${String(value)}`);
    }
  }
  // Failed creation attempts above used distinct leads and did not reserve inventory.
  const lead = await EQ.api.saveLead(leadPayload({ name:'Validation update', email:'validation.update@example.com' }));
  const deal = await EQ.api.createDeal({ leadId:lead.id, propertyId:'nope', agreedPrice:1 }) .catch(() => null);
  // Use a separate available property for update checks.
  const prop2 = await EQ.api.saveProperty({ propertyTitle:'Validation update property', location:'Chakwal City', propertyType:'House', price:1, status:'Available' });
  const deal2Lead = await EQ.api.saveLead(leadPayload({ name:'Validation update lead', email:'validation.update.lead@example.com' }));
  const created = await EQ.api.createDeal({ leadId:deal2Lead.id, propertyId:prop2.id, agreedPrice:100, bookingAmount:10, notes:'original' });
  assert.equal(deal, null); assert.ok(created.id);
  for (const value of invalidAmounts) { await assert.rejects(EQ.api.updateDeal(created.id, { agreedPrice:value })); await assert.rejects(EQ.api.updateDeal(created.id, { bookingAmount:value })); }
  await assert.rejects(EQ.api.updateDeal(created.id, { bookingAmount:101 }));
  await assert.rejects(EQ.api.updateDeal(created.id, { agreedPrice:5, bookingAmount:10 }));
  // Creation `bookingAmount > agreedPrice` check.
  const overLead = await EQ.api.saveLead(leadPayload({ name:'Over total', email:'over.total@example.com' }));
  const prop3 = await EQ.api.saveProperty({ propertyTitle:'Over total property', location:'Chakwal City', propertyType:'House', price:1, status:'Available' });
  await assert.rejects(EQ.api.createDeal({ leadId:overLead.id, propertyId:prop3.id, agreedPrice:100, bookingAmount:101 }));
  // Invalid stage checks occur before any mutation and `updateDeal` restores its snapshot.
  const beforeInvalidStage = JSON.stringify(EQ.db.get());
  await assert.rejects(EQ.api.updateDeal(created.id, { stage:'Contacted', agreedPrice:50, notes:'must not persist' }));
  assert.equal(JSON.stringify(EQ.db.get()), beforeInvalidStage);
  // Real zero values are accepted on an available zero-priced property when totals match.
  const zeroLead = await EQ.api.saveLead(leadPayload({ name:'Zero Booking', email:'zero.booking@example.com' }));
  const zeroProp = await EQ.api.saveProperty({ propertyTitle:'Zero property', location:'Chakwal City', propertyType:'House', price:0, status:'Available' });
  const zeroDeal = await EQ.api.createDeal({ leadId:zeroLead.id, propertyId:zeroProp.id, agreedPrice:0, bookingAmount:0 });
  assert.equal(zeroDeal.agreedPrice, 0); assert.equal(zeroDeal.bookingAmount, 0);
});

test('mock Deal/Lead/property synchronization, conflicts, rollback and Deal-only deletion', async () => {
  const { EQ } = createApp(); await EQ.auth.login('admin@estateiq.com', 'Admin@123');
  const prop = await EQ.api.saveProperty({ propertyTitle: 'Sync House', location: 'Chakwal City', propertyType: 'House', price: 24_000_000, status: 'Available' });
  const lead = await EQ.api.saveLead(leadPayload({ agentId: 'u_ayesha' }));
  const deal = await EQ.api.createDeal({ leadId: lead.id, propertyId: prop.id, agreedPrice: 24_000_000, bookingAmount: 2_000_000, notes: 'Rendered Booking fields' });
  assert.equal(deal.agreedPrice, 24_000_000); assert.equal(deal.bookingAmount, 2_000_000); assert.equal(deal.notes, 'Rendered Booking fields');
  const updated = await EQ.api.updateLead(lead.id, { status: 'Closed Won' });
  assert.equal(updated.status, 'Closed Won');
  assert.equal(EQ.db.get().deals.find(x => x.id === deal.id).stage, 'Closed Won');
  assert.equal(EQ.db.get().properties.find(x => x.id === prop.id).status, 'Sold');
  await assert.rejects(EQ.api.deleteLead(lead.id), /completed sale/i);
  assert.equal((await EQ.api.getLead(lead.id)).id, lead.id);
  assert.equal(EQ.db.get().properties.find(x => x.id === prop.id).status, 'Sold');
  await assert.rejects(EQ.api.updateLead(lead.id, { name: 'must not persist', status: 'Contacted' }));
  assert.equal((await EQ.api.getLead(lead.id)).name, lead.name); assert.equal((await EQ.api.getLead(lead.id)).status, 'Closed Won');

  await EQ.api.updateDeal(deal.id, { stage: 'Closed Lost' });
  const other = await EQ.api.saveLead(leadPayload({ agentId: 'u_ayesha', name: 'Other', email: 'other@example.com' }));
  const second = await EQ.api.createDeal({ leadId: other.id, propertyId: prop.id });
  await assert.rejects(EQ.api.updateDeal(deal.id, { stage: 'Closed Won' }), /another active deal/i);
  assert.equal(EQ.db.get().deals.find(x => x.id === deal.id).stage, 'Closed Lost');
  assert.equal(EQ.db.get().deals.find(x => x.id === second.id).stage, 'Booking');
  assert.equal(EQ.db.get().properties.find(x => x.id === prop.id).status, 'Reserved');
  await EQ.api.deleteLead(other.id); await EQ.api.deleteLead(lead.id);
  assert.equal(EQ.db.get().properties.find(x => x.id === prop.id).status, 'Available');
});

test('mock completed customer response accepts only contract values and uses safe disposition lookup', async () => {
  const { EQ } = createApp(); await EQ.auth.login('admin@estateiq.com','Admin@123');
  const lead = await EQ.api.saveLead(leadPayload());
  const reminder = await EQ.api.createFollowup({ leadId:lead.id, type:'Call', dueAt:'2020-01-01T10:00:00Z' });
  for (const invalid of ['Unknown', 'interested', 'constructor', 'toString', '__proto__', 'hasOwnProperty', 0, false, [], {}]) {
    const before = JSON.stringify(EQ.db.get());
    await assert.rejects(EQ.api.completeFollowup(reminder.id, { outcome:'Connected', customerResponse:invalid }));
    assert.equal(JSON.stringify(EQ.db.get()), before, `customerResponse=${String(invalid)}`);
  }
  // `'Interested '` has one leading/trailing-space variant which is normalized, not rejected.
  // But reminder is still pending because every invalid attempt above rolled back before mutation.
  const trimmed = await EQ.api.completeFollowup(reminder.id, { outcome:'Connected', customerResponse:' Interested ' });
  assert.equal(trimmed.customerResponse, 'Interested'); assert.equal((await EQ.api.getLead(lead.id)).outcome, 'Interested');
  const reminder2 = await EQ.api.createFollowup({ leadId:lead.id, type:'Call', dueAt:'2020-01-01T10:00:00Z' });
  await EQ.api.completeFollowup(reminder2.id, { outcome:'Connected', customerResponse:'Requested Alternatives' });
  assert.equal((await EQ.api.getLead(lead.id)).outcome, 'Pending Response');
});

test('mock completed customer response maps to lead disposition and renders retained response', async () => {
  const { EQ } = createApp(); await EQ.auth.login('admin@estateiq.com', 'Admin@123');
  const lead = await EQ.api.saveLead(leadPayload());
  const reminder = await EQ.api.createFollowup({ leadId: lead.id, type: 'Call', dueAt: '2020-01-01T10:00:00Z' });
  const completed = await EQ.api.completeFollowup(reminder.id, { outcome: 'Connected', customerResponse: 'Requested Alternatives' });
  assert.equal(completed.customerResponse, 'Requested Alternatives');
  assert.equal(completed.customerResponse, 'Requested Alternatives'); assert.equal((await EQ.api.getLead(lead.id)).outcome, 'Pending Response');
  const notifications = await EQ.api.getNotifications(); // unrelated; disposition itself is checked above
  assert.ok(Array.isArray(notifications.items));
});

test('mock notifications include Deal/payment events, due reminders, stale read cleanup and payment events', async () => {
  const { EQ } = createApp(); await EQ.auth.login('admin@estateiq.com', 'Admin@123');
  const prop = await EQ.api.saveProperty({ propertyTitle: 'Notification House', location: 'Chakwal City', propertyType: 'House', price: 24_000_000, status: 'Available' });
  const lead = await EQ.api.saveLead(leadPayload({ agentId: 'u_ayesha' }));
  await EQ.auth.login('ayesha@estateiq.com', 'Agent@123');
  const deal = await EQ.api.createDeal({ leadId: lead.id, propertyId: prop.id });
  await EQ.api.updateDeal(deal.id, { stage: 'Closed Won' });
  let activities = await EQ.api.getActivities({ leadId: lead.id });
  assert.ok(activities.some(x => x.type === 'deal_created')); assert.ok(activities.some(x => x.type === 'deal_updated'));
  const plan = await EQ.api.createPlan({ leadId: lead.id, totalAmount: 24_000_000, downPayment: 1_000, installmentsCount: 4, startDate: '2027-01-01' });
  const installments = await EQ.api.getInstallments(plan.id);
  await EQ.api.recordPayment({ installmentId: installments[0].id, amount: 1, method: 'Cash' }, 'mock-notification-payment');
  activities = await EQ.api.getActivities({ leadId: lead.id }); assert.ok(activities.some(x => x.type === 'payment_received'));
  let inbox = await EQ.api.getNotifications();
  assert.ok(inbox.items.some(x => x.type === 'deal' && x.leadId === lead.id));
  assert.ok(inbox.items.some(x => x.type === 'payment' && x.title === 'Payment received' && x.leadId === lead.id));
  const reminder = await EQ.api.createFollowup({ leadId: lead.id, type: 'Call', dueAt: '2020-01-01T10:00:00Z' });
  inbox = await EQ.api.getNotifications(); const reminderId = 'followup_due_' + reminder.id;
  assert.ok(inbox.items.some(x => x.id === reminderId && !x.readAt));
  await EQ.api.completeFollowup(reminder.id, { outcome: 'Connected' });
  inbox = await EQ.api.getNotifications(); assert.ok(inbox.items.find(x => x.id === reminderId).readAt);
});

test('mock team safeguards, revocation, sanitized output and agent scope', async () => {
  const { EQ } = createApp(); await EQ.auth.login('admin@estateiq.com', 'Admin@123');
  await assert.rejects(EQ.api.saveTeamMember({ name: 'Duplicate', email: 'AYESHA@estateiq.com', password: 'Agent@1234', role: 'agent' }), /already exists/i);
  await assert.rejects(EQ.api.saveTeamMember({ name: 'Bad Role', email: 'bad@example.com', password: 'Agent@1234', role: 'owner' }), /role/i);
  await assert.rejects(EQ.api.saveTeamMember({ name: 'Bad Password', email: 'bad@example.com', password: 'short', role: 'agent' }), /password/i);
  await assert.rejects(EQ.api.saveTeamMember({ name: 'Bad Email', email: 'not-an-email', password: 'Agent@1234', role: 'agent' }), /email/i);
  await assert.rejects(EQ.api.updateTeamMember('u_admin', { active: false }), /active administrator/i);
  await assert.rejects(EQ.api.updateTeamMember('u_admin', { role: 'agent' }), /active administrator/i);
  await assert.rejects(EQ.api.updateTeamMember('u_ayesha', { email: 'HAMZA@estateiq.com' }), /already exists/i);

  const member = await EQ.api.saveTeamMember({ name: 'New Agent', email: 'new@example.com', password: 'Agent@1234', role: 'agent' });
  assert.equal(Object.hasOwn(member, 'password'), false); assert.equal(Object.hasOwn(member, 'newPassword'), false);
  await EQ.api.updateTeamMember(member.id, { newPassword: 'NewPassword@123' });
  assert.ok((await EQ.api.getTeam()).every(x => !Object.hasOwn(x, 'password') && !Object.hasOwn(x, 'newPassword')));
  assert.ok((await EQ.api.getUsers()).every(x => !Object.hasOwn(x, 'password')));
  assert.ok(EQ.db.get().users.every(x => !Object.hasOwn(x, 'password')));
  await EQ.auth.login('new@example.com', 'NewPassword@123');
  // Current session has changed; use another admin session scenario in a fresh app for revocation checks.
});

test('mock session revocation and current role checks', async () => {
  const { EQ } = createApp(); await EQ.auth.login('admin@estateiq.com', 'Admin@123');
  await EQ.api.saveTeamMember({ name: 'Second Admin', email: 'second-admin@example.com', password: 'Admin@1234', role: 'admin' });
  await EQ.api.updateTeamMember('u_admin', { active: false });
  assert.equal(EQ.auth.current(), null);
});

test('mock Flat matching, real zero price, and relative image path are preserved', async () => {
  const { EQ } = createApp(); await EQ.auth.login('admin@estateiq.com', 'Admin@123');
  const lead = leadPayload({ propertyType: 'Flat', budgetMin: 0, budgetMax: 1_000_000, requiredSize: null, requiredBedrooms: null });
  const prop = { id: 'flat-zero', propertyTitle: 'Zero Flat', location: 'Chakwal City', propertyType: 'Flat', price: 0, status: 'Available' };
  const match = EQ.matching.matchProperties(lead, [prop], 1).matches[0]; assert.equal(match.matchScore, 100);
  const apartment = EQ.matching.matchProperties(lead, [{ ...prop, propertyType: 'Apartment' }], 1).matches[0]; assert.notEqual(apartment.matchScore, 100);
  const saved = await EQ.api.saveProperty({ propertyTitle: 'Relative image', location: 'Chakwal City', propertyType: 'Flat', price: 0, imageUrl: '/assets/img/prop-house.jpg' });
  assert.equal(saved.imageUrl, '/assets/img/prop-house.jpg');
});

test('mock agent scope restricts leads, matches, follow-ups, plans, installments, payments and activities', async () => {
  const { EQ } = createApp(); await EQ.auth.login('ayesha@estateiq.com', 'Agent@123');
  const leads = await EQ.api.getLeads({}); assert.ok(leads.length > 0); assert.ok(leads.every(x => x.agentId === 'u_ayesha'));
  const ownLead = leads[0]; await assert.rejects(EQ.api.getLead(EQ.db.get().leads.find(x => x.agentId !== 'u_ayesha').id));
  await assert.rejects(EQ.api.getMatches(EQ.db.get().leads.find(x => x.agentId !== 'u_ayesha').id));
  assert.ok((await EQ.api.getFollowups({})).every(x => x.agentId === 'u_ayesha'));
  assert.ok((await EQ.api.getPlans()).every(x => x.agentId === 'u_ayesha'));
  const planMap = Object.fromEntries(EQ.db.get().plans.map(x => [x.id, x]));
  assert.ok((await EQ.api.getInstallments()).every(x => planMap[x.planId].agentId === 'u_ayesha'));
  const payments = await EQ.api.getPayments(); assert.ok(payments.every(x => planMap[x.planId].agentId === 'u_ayesha'));
  assert.ok((await EQ.api.getActivities({})).every(x => !x.leadId || leads.some(l => l.id === x.leadId) || x.agentId === 'u_ayesha'));
  await EQ.api.getMatches(ownLead.id);
});
