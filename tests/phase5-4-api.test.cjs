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

test('nurture sequence CRUD and enrollment encode IDs properly', async () => {
  const { api, calls } = setup({ ok: true, text: async () => '{"id":"seq_1","status":"Active"}' });
  await api.getNurtureSequences();
  await api.createNurtureSequence({ name: '14d', steps: [{ actionType: 'notify' }] });
  await api.updateNurtureSequence('seq/1', { status: 'Active' });
  await api.deleteNurtureSequence('seq/1');
  await api.enrollLeadInSequence('seq/1', 'lead_1');
  assert.deepEqual(calls.map(c => [c.options.method, c.url]), [
    ['GET', '/api/nurture/sequences'],
    ['POST', '/api/nurture/sequences'],
    ['PATCH', '/api/nurture/sequences/seq%2F1'],
    ['DELETE', '/api/nurture/sequences/seq%2F1'],
    ['POST', '/api/nurture/sequences/seq%2F1/enroll']
  ]);
});

test('nurture enrollment pause, resume, exit and process routes match contract', async () => {
  const { api, calls } = setup({ ok: true, text: async () => '{"status":"Paused"}' });
  await api.getNurtureEnrollments({ status: 'Active' });
  await api.pauseNurtureEnrollment('enr/1');
  await api.resumeNurtureEnrollment('enr/1');
  await api.exitNurtureEnrollment('enr/1', 'Done');
  await api.processNurture();
  assert.deepEqual(calls.map(c => [c.options.method, c.url]), [
    ['GET', '/api/nurture/enrollments?status=Active'],
    ['POST', '/api/nurture/enrollments/enr%2F1/pause'],
    ['POST', '/api/nurture/enrollments/enr%2F1/resume'],
    ['POST', '/api/nurture/enrollments/enr%2F1/exit'],
    ['POST', '/api/nurture/process']
  ]);
});
