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

test('autonomous scheduling endpoints encode IDs and send confirmation flags', async () => {
  const { api, calls } = setup({ ok: true, text: async () => '{"id":"sreq_1"}' });
  await api.createSchedulingRequest('lead/1', { text: 'Tomorrow at 4' });
  await api.confirmSchedulingSlot('lead/1', 'sreq/2', { slotId: 'slot_1', confirmed: true });
  await api.markAppointmentNoShow('lead/1', 'visit/3', 'No answer');
  assert.deepEqual(calls.map(c => [c.options.method, c.url]), [
    ['POST', '/api/leads/lead%2F1/scheduling/requests'],
    ['POST', '/api/leads/lead%2F1/scheduling/requests/sreq%2F2/confirm'],
    ['POST', '/api/leads/lead%2F1/appointments/visit%2F3/no-show']
  ]);
  assert.equal(JSON.parse(calls[1].options.body).confirmed, true);
});
