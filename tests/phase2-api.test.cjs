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
    window: { EQ }, fetch
  });
  return { api: EQ.api, calls };
}

test('reviewed send posts the draft identity and review snapshot with the session', async () => {
  const { api, calls } = setup({ ok: true, text: async () => '{"status":"Sent"}' });
  const review = { provider: 'mock', recipient: '+923001234567', updatedAt: '2026-12-01T00:00:00Z' };
  const sent = await api.sendCommunication('draft/1', review);
  assert.equal(sent.status, 'Sent');
  assert.equal(calls.length, 1);
  assert.equal(calls[0].url, '/api/communications/draft%2F1/send');
  assert.equal(calls[0].options.method, 'POST');
  assert.equal(calls[0].options.headers.Authorization, 'Bearer session-token');
  assert.deepEqual(JSON.parse(calls[0].options.body), review);
});

test('send errors are surfaced without retrying', async () => {
  const { api, calls } = setup({ ok: false, status: 403, text: async () => '{"message":"Consent required"}' });
  await assert.rejects(api.sendCommunication('draft'), /Consent required/);
  assert.equal(calls.length, 1);
});

test('suggesting a reply only requests text for the selected inbound message', async () => {
  const { api, calls } = setup({ ok: true, text: async () => '{"source":"template","text":"When can you visit?"}' });
  const suggestion = await api.suggestReply('lead/1', 'message/2');
  assert.equal(suggestion.text, 'When can you visit?');
  assert.equal(calls.length, 1);
  assert.equal(calls[0].url, '/api/leads/lead%2F1/communications/message%2F2/suggest-reply');
  assert.equal(calls[0].options.method, 'POST');
  assert.equal(calls[0].options.body, '{}');
});

test('automation preview uses the read-only dry-run route without enabling a rule', async () => {
  const { api, calls } = setup({ ok: true, text: async () => '{"matched":3}' });
  assert.equal((await api.previewAutomationRule('rule/1')).matched, 3);
  assert.equal(calls.length, 1);
  assert.equal(calls[0].url, '/api/automation/rules/rule%2F1/dry-run');
  assert.equal(calls[0].options.method, 'POST');
  assert.equal(calls[0].options.body, '{}');
});

test('due checks use a single authenticated request and return counts', async () => {
  const { api, calls } = setup({ ok: true, text: async () => '{"executed":2,"failed":0}' });
  assert.equal((await api.checkDueAutomation()).executed, 2);
  assert.equal(calls.length, 1);
  assert.equal(calls[0].url, '/api/automation/check-due');
  assert.equal(calls[0].options.method, 'POST');
  assert.equal(calls[0].options.headers.Authorization, 'Bearer session-token');
});
