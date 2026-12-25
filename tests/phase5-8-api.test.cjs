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

test('monitoring endpoints encode IDs and pass pause/reconciliation flags', async () => {
  const { api, calls } = setup({ ok: true, text: async () => '{"ok":true}' });
  await api.updateMonitoringControls({ globalPause: true });
  await api.retryMonitoringItem('rty/1', true);
  await api.ackMonitoringAlert('alt/2');
  assert.deepEqual(calls.map(c => [c.options.method, c.url]), [
    ['PATCH', '/api/automation/monitoring/controls'],
    ['POST', '/api/automation/monitoring/retries/rty%2F1/retry'],
    ['POST', '/api/automation/monitoring/alerts/alt%2F2/ack']
  ]);
  assert.equal(JSON.parse(calls[1].options.body).confirmedNotDelivered, true);
});
