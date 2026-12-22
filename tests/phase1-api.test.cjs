const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const { webcrypto } = require('node:crypto');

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

function createApp() {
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
  const window = { localStorage, sessionStorage, setTimeout, clearTimeout, location: { href: '', replace() {} }, crypto: webcrypto, TextEncoder };
  window.window = window;
  const context = vm.createContext({
    window, console, fetch: () => Promise.reject(new Error('network disabled')), setTimeout, clearTimeout,
    URLSearchParams, Intl, Date, Math, JSON, Promise, TextEncoder, Array, Number, String, Object, Error, RegExp, isNaN
  });
  for (const file of SCRIPTS) {
    const source = fs.readFileSync(path.join(ROOT, file), 'utf8');
    vm.runInContext(source, context, { filename: file });
  }
  const EQ = window.EQ;
  EQ.CONFIG.apiBaseUrl = null;
  EQ.CONFIG.mockDelayMs = 0;
  EQ.db.init();
  // Sign in as the mock admin so role-gated calls work.
  const session = EQ.db.get().users.find((u) => u.role === 'admin');
  EQ.storage.setSession(EQ.CONFIG.storageKeys.session, { token: 'mock-token', user: session, expiresAt: new Date(Date.now() + 60000).toISOString() }, true);
  return { EQ };
}

function leadPayload(overrides = {}) {
  return Object.assign({
    name: 'Phase One Prospect',
    email: 'phase1.prospect@example.com',
    phone: '+92 300 5550111',
    source: 'Referral',
    propertyType: 'House',
    propertyTitle: '10 Marla House · Chakwal City',
    location: 'Chakwal City',
    budgetMin: 12000000,
    budgetMax: 18000000,
    purpose: 'Buy',
    timeline: '1-3 Months'
  }, overrides);
}

test('mock bootstrap exposes configurable stages, tags, campaigns, SLA and task counts', async () => {
  const { EQ } = createApp();
  const result = await EQ.api.getBootstrap();
  assert.ok(result.crm, 'bootstrap must carry the crm config');
  assert.deepEqual(
    result.crm.stageNames,
    ['New', 'Contacted', 'Qualified', 'Site Visit', 'Negotiation', 'Booking', 'Closed Won', 'Closed Lost']
  );
  assert.ok(result.crm.tags.length >= 4);
  assert.ok(result.crm.campaigns.length >= 1);
  assert.equal(result.crm.sla.name, 'Default SLA');
  assert.ok(result.crm.options.taskTypes.includes('Escalation'));
  assert.ok(typeof result.taskCounts.open === 'number');
});

test('mock lead save/update validates against active pipeline stages', async () => {
  const { EQ } = createApp();
  await assert.rejects(EQ.api.saveLead(leadPayload({ status: 'Imaginary Stage' })), /Pipeline stage/i);
  const lead = await EQ.api.saveLead(leadPayload());
  await assert.rejects(EQ.api.updateLead(lead.id, { status: 'Also Imaginary' }), /Pipeline stage/i);
  const updated = await EQ.api.updateLead(lead.id, { status: 'Qualified' });
  assert.equal(updated.status, 'Qualified');
  assert.ok(updated.stageEnteredAt, 'stage changes stamp stageEnteredAt');
});

test('mock task lifecycle: create, filter, complete, delete', async () => {
  const { EQ } = createApp();
  const lead = await EQ.api.saveLead(leadPayload());
  const task = await EQ.api.createTask({
    leadId: lead.id, title: 'Send brochure', type: 'Document', priority: 'High',
    dueAt: '2099-01-01T10:00:00Z', notes: 'Phase 1'
  });
  assert.equal(task.status, 'Pending');
  const open = await EQ.api.getTasks({ status: 'Pending' });
  assert.ok(open.some((t) => t.id === task.id));
  const completed = await EQ.api.completeTask(task.id);
  assert.equal(completed.status, 'Completed');
  assert.ok(completed.completedAt);
  const doneList = await EQ.api.getTasks({ status: 'Completed' });
  assert.ok(doneList.some((t) => t.id === task.id));
  await EQ.api.deleteTask(task.id);
  const after = await EQ.api.getTasks({});
  assert.ok(!after.some((t) => t.id === task.id));
});

test('mock communications: drafts allowed, DNC blocks outbound, consent gates Sent', async () => {
  const { EQ } = createApp();
  const lead = await EQ.api.saveLead(leadPayload());

  const draft = await EQ.api.createCommunication(lead.id, {
    channel: 'WhatsApp', direction: 'Outbound', status: 'Draft', body: 'Hello'
  });
  assert.equal(draft.status, 'Draft');

  await assert.rejects(
    EQ.api.createCommunication(lead.id, { channel: 'WhatsApp', direction: 'Outbound', status: 'Sent', body: 'Hi' }),
    /consent/i
  );

  await EQ.api.recordConsent(lead.id, { channel: 'WhatsApp', status: 'Granted', source: 'Call' });
  const sent = await EQ.api.createCommunication(lead.id, {
    channel: 'WhatsApp', direction: 'Outbound', status: 'Sent', body: 'Hi'
  });
  assert.equal(sent.status, 'Sent');
  const afterSend = await EQ.api.getLead(lead.id);
  assert.ok(afterSend.lastOutboundAt, 'outbound sends stamp lastOutboundAt');

  await EQ.api.recordConsent(lead.id, { channel: 'WhatsApp', status: 'OptedOut' });
  const dncLead = await EQ.api.getLead(lead.id);
  assert.equal(dncLead.doNotContact, true);
  await assert.rejects(
    EQ.api.createCommunication(lead.id, { channel: 'SMS', direction: 'Outbound', status: 'Draft', body: 'x' }),
    /Do Not Contact/i
  );
  const inbound = await EQ.api.createCommunication(lead.id, {
    channel: 'SMS', direction: 'Inbound', status: 'Received', body: 'stop'
  });
  assert.equal(inbound.status, 'Received');

  await EQ.api.recordConsent(lead.id, { channel: 'WhatsApp', status: 'Granted' });
  const cleared = await EQ.api.getLead(lead.id);
  assert.equal(cleared.doNotContact, false);

  const timeline = await EQ.api.getCommunications(lead.id);
  assert.ok(timeline.length >= 3);
});

test('mock tags attach/detach and lead tag filter', async () => {
  const { EQ } = createApp();
  const tags = await EQ.api.getTags();
  assert.ok(tags.length >= 4);
  const lead = await EQ.api.saveLead(leadPayload());
  const attached = await EQ.api.attachLeadTag(lead.id, tags[0].id);
  assert.ok(attached.some((t) => t.id === tags[0].id));
  const filtered = await EQ.api.getLeads({ tagId: tags[0].id });
  assert.ok(filtered.some((l) => l.id === lead.id));
  const detached = await EQ.api.detachLeadTag(lead.id, tags[0].id);
  assert.ok(!detached.some((t) => t.id === tags[0].id));
  const after = await EQ.api.getLeads({ tagId: tags[0].id });
  assert.ok(!after.some((l) => l.id === lead.id));
});

test('mock campaign and priority/do-not-contact lead filters', async () => {
  const { EQ } = createApp();
  const campaign = await EQ.api.createCampaign({ name: 'Spring Push', source: 'Social Media' });
  const lead = await EQ.api.saveLead(leadPayload());
  await EQ.api.updateLead(lead.id, { campaignId: campaign.id, priority: 'Urgent', doNotContact: true });
  const byCampaign = await EQ.api.getLeads({ campaignId: campaign.id });
  assert.ok(byCampaign.some((l) => l.id === lead.id));
  const byPriority = await EQ.api.getLeads({ priority: 'Urgent' });
  assert.ok(byPriority.some((l) => l.id === lead.id));
  const byDnc = await EQ.api.getLeads({ doNotContact: 'true' });
  assert.ok(byDnc.some((l) => l.id === lead.id));
  const campaigns = await EQ.api.getCampaigns({});
  assert.equal(campaigns.find((c) => c.id === campaign.id).leadCount, 1);
});

test('mock pipeline settings are admin-only and stage rename moves leads', async () => {
  const { EQ } = createApp();
  const lead = await EQ.api.saveLead(leadPayload({ status: 'Qualified' }));
  const created = await EQ.api.createPipelineStage({ name: 'Nurture', position: 4, color: '#123456' });
  assert.equal(created.name, 'Nurture');

  const stages = await EQ.api.getPipelineStages(true);
  const qualified = stages.find((s) => s.name === 'Qualified');
  await EQ.api.updatePipelineStage(qualified.id, { name: 'Qualified v2' });
  const moved = await EQ.api.getLead(lead.id);
  assert.equal(moved.status, 'Qualified v2');

  const used = await EQ.api.getLeads({ status: 'Qualified v2' });
  assert.ok(used.some((l) => l.id === lead.id));

  await EQ.api.deletePipelineStage(created.id);
  const after = await EQ.api.getPipelineStages(true);
  assert.ok(!after.some((s) => s.id === created.id));
});

test('mock automation rules are stored with execution disabled and runs stay empty', async () => {
  const { EQ } = createApp();
  const rules = await EQ.api.getAutomationRules();
  assert.ok(rules.length >= 4);
  assert.ok(rules.every((r) => r.executionEnabled === false));
  assert.ok(rules.every((r) => r.isActive === false));
  const created = await EQ.api.createAutomationRule({
    name: 'Nudge rule', triggerType: 'lead_created', action: { action: 'create_task' }
  });
  assert.equal(created.executionEnabled, false);
  const runs = await EQ.api.getAutomationRuns({});
  assert.equal(runs.length, 0);
});

test('mock SLA policy update round-trips', async () => {
  const { EQ } = createApp();
  const policies = await EQ.api.getSLAPolicies();
  assert.ok(policies.length >= 1);
  const active = policies.find((p) => p.isActive) || policies[0];
  const updated = await EQ.api.updateSLAPolicy(active.id, { firstResponseHours: 6 });
  assert.equal(updated.firstResponseHours, 6);
});

test('mock agent role cannot manage pipeline, tags deletion or campaigns', async () => {
  const { EQ } = createApp();
  const agent = EQ.db.get().users.find((u) => u.role === 'agent');
  EQ.storage.setSession(EQ.CONFIG.storageKeys.session, { token: 'mock-token', user: agent, expiresAt: new Date(Date.now() + 60000).toISOString() }, true);
  await assert.rejects(EQ.api.createPipelineStage({ name: 'Sneaky' }), /Administrator/i);
  await assert.rejects(EQ.api.createCampaign({ name: 'Agent campaign' }), /Administrator/i);
  const tags = await EQ.api.getTags();
  await assert.rejects(EQ.api.deleteTag(tags[0].id), /Administrator/i);
  await assert.rejects(EQ.api.getAutomationRules(), /Administrator/i);
});

test('mock stage owner change reassigns tasks with the lead', async () => {
  const { EQ } = createApp();
  const agent = EQ.db.get().users.find((u) => u.role === 'agent');
  const otherAgent = EQ.db.get().users.filter((u) => u.role === 'agent').find((u) => u.id !== agent.id);
  const lead = await EQ.api.saveLead(leadPayload({ agentId: agent.id }));
  const task = await EQ.api.createTask({ leadId: lead.id, title: 'Call back', dueAt: '2099-06-01T10:00:00Z' });
  assert.equal(task.agentId, agent.id);
  await EQ.api.updateLead(lead.id, { agentId: otherAgent.id });
  const stored = EQ.db.get().tasks.find((t) => t.id === task.id);
  assert.equal(stored.agentId, otherAgent.id);
});

test('mock contact clocks: drafts never stamp, edits and deletes recompute', async () => {
  const { EQ } = createApp();
  const lead = await EQ.api.saveLead(leadPayload());
  assert.equal(lead.lastOutboundAt, null);

  const draft = await EQ.api.createCommunication(lead.id, {
    channel: 'Note', direction: 'Outbound', status: 'Draft', body: 'unsent',
    occurredAt: '2099-01-01T00:00:00.000Z'
  });
  let current = await EQ.api.getLead(lead.id);
  assert.notEqual(current.lastOutboundAt, '2099-01-01T00:00:00.000Z', 'draft must not stamp the SLA clock');
  assert.notEqual(current.lastContactAt, '2099-01-01T00:00:00.000Z');

  const stamp = '2098-06-01T00:00:00.000Z';
  await EQ.api.updateCommunication(draft.id, { status: 'Sent', occurredAt: stamp });
  current = await EQ.api.getLead(lead.id);
  assert.equal(current.lastOutboundAt, stamp, 'sent contact stamps the clock');

  await EQ.api.updateCommunication(draft.id, { status: 'Draft' });
  current = await EQ.api.getLead(lead.id);
  assert.notEqual(current.lastOutboundAt, stamp, 'reverting to Draft recomputes the clock away');

  await EQ.api.deleteCommunication(draft.id);
  current = await EQ.api.getLead(lead.id);
  assert.equal(current.lastOutboundAt, null, 'deleting the record recomputes to empty');
  assert.equal(current.lastContactAt, null);
});

test('mock SLA notifications: breach raised for admins, contact retires the alert', async () => {
  const { EQ } = createApp();
  const breach = EQ.db.get().leads.find((l) =>
    !l.doNotContact && l.stageEnteredAt &&
    ['Closed Won', 'Closed Lost'].indexOf(l.status) === -1 &&
    (!l.lastOutboundAt || l.lastOutboundAt < l.stageEnteredAt)
  );
  assert.ok(breach, 'seed must contain a first-response SLA breach');

  const first = await EQ.api.getNotifications();
  const alert = first.items.find((n) => n.id.indexOf('sla_first_' + breach.id) === 0);
  assert.ok(alert, 'first-response breach must raise an sla_first_<lead> notification');
  assert.equal(alert.type, 'sla');
  assert.equal(alert.readAt, null);

  await EQ.api.createCommunication(breach.id, {
    channel: 'Note', direction: 'Outbound', status: 'Logged', body: 'reached out',
    occurredAt: new Date().toISOString()
  });
  const second = await EQ.api.getNotifications();
  const retired = second.items.find((n) => n.id.indexOf('sla_first_' + breach.id) === 0);
  assert.ok(retired, 'retired alert stays visible with readAt set');
  assert.ok(retired.readAt, 'stale SLA alert must be retired once qualifying contact exists');
});
