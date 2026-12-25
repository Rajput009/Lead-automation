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

test('workflow builder endpoints encode IDs and send AI prompt', async () => {
  const { api, calls } = setup({ ok: true, text: async () => '{"id":"wf_1"}' });
  await api.aiDraftWorkflow('When score exceeds 80 notify agent');
  await api.duplicateWorkflow('wf/1');
  await api.confirmAiWorkflow('wf/1');
  await api.restoreWorkflowVersion('wf/1', 2);
  await api.dryRunWorkflow('wf/1', 'lead/9');
  assert.deepEqual(calls.map(c => [c.options.method, c.url]), [
    ['POST', '/api/workflows/ai-draft'],
    ['POST', '/api/workflows/wf%2F1/duplicate'],
    ['POST', '/api/workflows/wf%2F1/confirm-ai'],
    ['POST', '/api/workflows/wf%2F1/versions/2/restore'],
    ['POST', '/api/workflows/wf%2F1/dry-run']
  ]);
  assert.equal(JSON.parse(calls[0].options.body).prompt, 'When score exceeds 80 notify agent');
  assert.equal(JSON.parse(calls[4].options.body).leadId, 'lead/9');
});
