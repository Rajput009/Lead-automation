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

test('routing endpoints encode IDs and pass policy/assignment payloads', async () => {
  const { api, calls } = setup({ ok: true, text: async () => '{"ok":true}' });
  await api.updateRoutingPolicy({ highValueThreshold: 25000000 });
  await api.updateRoutingProfile('agent/1', { isSenior: true, maxActiveLeads: 15 });
  await api.resolveRoutingReview('rev/2', 'agent/1');
  await api.markAgentUnavailable('agent/1', 'On leave');
  assert.deepEqual(calls.map(c => [c.options.method, c.url]), [
    ['PATCH', '/api/routing/policy'],
    ['PATCH', '/api/routing/profiles/agent%2F1'],
    ['POST', '/api/routing/review-queue/rev%2F2/resolve'],
    ['POST', '/api/routing/agents/agent%2F1/unavailable']
  ]);
  assert.equal(JSON.parse(calls[2].options.body).agentId, 'agent/1');
});
