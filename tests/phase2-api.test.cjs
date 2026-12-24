const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const ROOT = path.resolve(__dirname, '..');

function loadApi() {
  const calls = [];
  const fetchStub = (url, opts) => {
    calls.push({ url, method: opts.method, headers: opts.headers, body: opts.body });
    return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve('{}') });
  };
  const window = {
    EQ: {
      CONFIG: { apiBaseUrl: '/api', storageKeys: { session: 'estateiq_session' }, pageSize: 50 },
      utils: { uid: (prefix) => prefix + '_1' },
      storage: {
        getSession: () => ({ token: 'test-token' }),
        removeSession() {},
        sessionChannel: () => 'test:tok'
      }
    },
    location: { pathname: '/pages/lead-detail.html', replace() {} }
  };
  const context = vm.createContext({ window, fetch: fetchStub, URLSearchParams, setTimeout });
  vm.runInContext(fs.readFileSync(path.join(ROOT, 'assets/js/api.js'), 'utf8'), context, { filename: 'api.js' });
  return { window, calls };
}

test('sendCommunication posts to the Phase 2 send endpoint with auth headers', async () => {
  const { window, calls } = loadApi();
  await window.EQ.api.sendCommunication('comm_abc');

  assert.equal(calls.length, 1);
  assert.equal(calls[0].url, '/api/communications/comm_abc/send');
  assert.equal(calls[0].method, 'POST');
  assert.equal(calls[0].body, '{}');
  assert.equal(calls[0].headers.Authorization, 'Bearer test-token');
  assert.equal(calls[0].headers['Content-Type'], 'application/json');
});

test('getChannelStatus reads the read-only provider indicator', async () => {
  const { window, calls } = loadApi();
  await window.EQ.api.getChannelStatus();

  assert.equal(calls.length, 1);
  assert.equal(calls[0].url, '/api/channels/status');
  assert.equal(calls[0].method, 'GET');
  assert.equal(calls[0].body, undefined);
});

test('lead-detail wires the Send action, status pill and send handler', () => {
  const source = fs.readFileSync(path.join(ROOT, 'assets/js/pages/lead-detail.js'), 'utf8');
  assert.match(source, /data-comm-send=/, 'draft timeline rows must render a Send button');
  assert.match(source, /EQ\.api\.sendCommunication\(/, 'the Send button must call the live send endpoint');
  assert.match(source, /commStatusPill/, 'delivery-status pill helper must exist');
  assert.match(source, /canSendCommunication/, 'Send must be limited to outbound drafts on sendable channels');
  // Send is only offered for Draft + Outbound + WhatsApp/SMS/Email.
  assert.match(source, /c\.status === 'Draft' && c\.direction === 'Outbound'/);
});

test('pipeline settings renders the provider indicator from the live endpoint', () => {
  const source = fs.readFileSync(path.join(ROOT, 'assets/js/pages/pipeline.js'), 'utf8');
  assert.match(source, /EQ\.api\.getChannelStatus\(/, 'pipeline settings must load the channel status');
  assert.match(source, /Sending providers/, 'a provider panel must be rendered');
  assert.match(source, /Mock fallback/, 'keyless installs must show the mock fallback honestly');
});
