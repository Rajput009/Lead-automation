const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

function setup(response) {
  const EQ = {
    CONFIG: { storageKeys: { session: 'session' } },
    storage: { getSession: () => ({ token: 'session-token' }), sessionChannel: () => 'ss' }
  };
  const calls = [];
  const fetch = async (url, options) => {
    calls.push({ url, options });
    return response;
  };
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, '../assets/js/api.js'), 'utf8'), {
    window: { EQ }, fetch, URLSearchParams
  });
  return { api: EQ.api, calls };
}

test('auto-messaging settings update sends authenticated PATCH', async () => {
  const { api, calls } = setup({ ok: true, text: async () => '{"killSwitch":true,"mode":"approval"}' });
  const res = await api.updateAutoMessagingSettings({ killSwitch: true, mode: 'approval' });
  assert.equal(res.killSwitch, true);
  assert.equal(calls.length, 1);
  assert.equal(calls[0].url, '/api/automation/messaging/settings');
  assert.equal(calls[0].options.method, 'PATCH');
  assert.equal(calls[0].options.headers.Authorization, 'Bearer session-token');
});

test('message template CRUD targets Phase 5.3 endpoints', async () => {
  const { api, calls } = setup({ ok: true, text: async () => '{"id":"tpl_1","isApproved":true}' });
  await api.createMessageTemplate({ name: 'Welcome', channel: 'WhatsApp', body: 'Hi {{name}}' });
  await api.updateMessageTemplate('tpl/1', { isApproved: true });
  await api.deleteMessageTemplate('tpl/1');
  assert.deepEqual(calls.map(c => [c.options.method, c.url]), [
    ['POST', '/api/automation/messaging/templates'],
    ['PATCH', '/api/automation/messaging/templates/tpl%2F1'],
    ['DELETE', '/api/automation/messaging/templates/tpl%2F1']
  ]);
});

test('queue approval, cancellation, processing and reconciliation encode IDs', async () => {
  const { api, calls } = setup({ ok: true, text: async () => '{"status":"Sent"}' });
  await api.getAutoMessageQueue({ status: 'PendingApproval' });
  await api.processAutoMessageQueue();
  await api.approveAutoMessage('amsg/1', { sendNow: true });
  await api.cancelAutoMessage('amsg/2');
  await api.reconcileAutoMessage('amsg/3', { resolution: 'failed' });
  assert.deepEqual(calls.map(c => [c.options.method, c.url]), [
    ['GET', '/api/automation/messaging/queue?status=PendingApproval'],
    ['POST', '/api/automation/messaging/queue/process'],
    ['POST', '/api/automation/messaging/queue/amsg%2F1/approve'],
    ['POST', '/api/automation/messaging/queue/amsg%2F2/cancel'],
    ['POST', '/api/automation/messaging/queue/amsg%2F3/reconcile']
  ]);
});
