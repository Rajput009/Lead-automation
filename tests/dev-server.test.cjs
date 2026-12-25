const test = require('node:test');
const assert = require('node:assert/strict');
const http = require('node:http');
const { spawn } = require('node:child_process');
const { once } = require('node:events');
const path = require('node:path');
const ROOT = path.resolve(__dirname, '..');

function freePort() {
  return new Promise((resolve, reject) => {
    const server = http.createServer();
    server.once('error', reject);
    server.listen(0, '127.0.0.1', () => {
      const port = server.address().port;
      server.close((error) => error ? reject(error) : resolve(port));
    });
  });
}

function waitForLog(child, pattern, bufferRef) {
  return new Promise((resolve, reject) => {
    const timeout = setTimeout(() => reject(new Error('Timed out waiting for dev server startup. Logs: ' + bufferRef.value)), 7000);
    const check = (chunk) => {
      bufferRef.value += chunk.toString();
      if (pattern.test(bufferRef.value)) {
        clearTimeout(timeout);
        resolve();
      }
    };
    child.stdout.on('data', check);
    child.stderr.on('data', (chunk) => {
      bufferRef.value += chunk.toString();
      if (child.exitCode !== null) {
        clearTimeout(timeout);
        reject(new Error('Dev server exited: ' + bufferRef.value));
      }
    });
    child.once('exit', (code) => {
      clearTimeout(timeout);
      reject(new Error('Dev server exited before listening (' + code + '): ' + bufferRef.value));
    });
  });
}

test('the dev server serves the frontend and forwards same-origin API requests', async (t) => {
  let respondAfterNavigation;
  const pending = new Promise(resolve => { respondAfterNavigation = resolve; });
  const backend = http.createServer((req, res) => {
    if (req.url === '/api/slow-response') {
      respondAfterNavigation(res);
      return;
    }
    const chunks = [];
    req.on('data', (chunk) => chunks.push(chunk));
    req.on('end', () => {
      res.writeHead(200, { 'Content-Type': 'application/json' });
      res.end(JSON.stringify({ method: req.method, url: req.url, authorization: req.headers.authorization || '', idempotencyKey: req.headers['idempotency-key'] || '', body: Buffer.concat(chunks).toString() }));
    });
  });
  backend.listen(0, '127.0.0.1');
  await once(backend, 'listening');
  const backendPort = backend.address().port;
  const frontendPort = await freePort();
  const child = spawn(process.execPath, ['tools/dev-server.mjs'], {
    cwd: ROOT,
    env: { ...process.env, HOST: '127.0.0.1', PORT: String(frontendPort), ESTATEIQ_API_TARGET: 'http://127.0.0.1:' + backendPort },
    stdio: ['ignore', 'pipe', 'pipe']
  });
  const logs = { value: '' };
  t.after(async () => {
    if (child.exitCode === null) {
      child.kill('SIGTERM');
      await Promise.race([once(child, 'exit'), new Promise((resolve) => setTimeout(resolve, 1000))]);
    }
    await new Promise((resolve) => backend.close(() => resolve()));
  });
  await waitForLog(child, /API proxy: \/api\/\* → http:\/\/127\.0\.0\.1:/, logs);

  const base = 'http://127.0.0.1:' + frontendPort;
  const page = await fetch(base + '/login.html');
  assert.equal(page.status, 200);
  assert.match(await page.text(), /EstateIQ/);
  assert.equal((await fetch(base + '/assets/js/config.js')).status, 200);
  assert.equal((await fetch(base + '/pages/leads.html')).status, 200);

  const compressed = await fetch(base + '/assets/js/config.js', { headers: { 'Accept-Encoding': 'gzip' } });
  assert.equal(compressed.status, 200);
  assert.equal(compressed.headers.get('content-encoding'), 'gzip');
  assert.match(await compressed.text(), /apiBaseUrl/);
  const etag = compressed.headers.get('etag');
  assert.ok(etag, 'static assets must expose an ETag');
  const revalidated = await fetch(base + '/assets/js/config.js', { headers: { 'Accept-Encoding': 'gzip', 'If-None-Match': etag } });
  assert.equal(revalidated.status, 304);
  assert.equal(await revalidated.text(), '');
  for (const pathName of ['/backend/app.py', '/backend/instance/estateiq.sqlite3', '/.gitignore', '/README.md', '/ml/data/leads_synthetic.csv']) {
    assert.equal((await fetch(base + pathName)).status, 404, pathName + ' must not be public');
  }

  const response = await fetch(base + '/api/ml/predict?demo=1', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', Authorization: 'Bearer test-token', 'Idempotency-Key': 'retry-key-001' },
    body: JSON.stringify({ source: 'Referral' })
  });
  assert.equal(response.status, 200);
  const payload = await response.json();
  assert.equal(payload.method, 'POST');
  assert.equal(payload.url, '/api/ml/predict?demo=1');
  assert.equal(payload.authorization, 'Bearer test-token');
  assert.equal(payload.idempotencyKey, 'retry-key-001');
  assert.deepEqual(JSON.parse(payload.body), { source: 'Referral' });

  const compressedApi = await fetch(base + '/api/ping', { headers: { 'Accept-Encoding': 'gzip' } });
  assert.equal(compressedApi.status, 200);
  assert.equal(compressedApi.headers.get('content-encoding'), 'gzip');
  assert.equal(compressedApi.headers.get('vary'), 'Accept-Encoding');
  assert.equal((await compressedApi.json()).method, 'GET');
  const identityApi = await fetch(base + '/api/ping', { headers: { 'Accept-Encoding': 'identity' } });
  assert.equal(identityApi.status, 200);
  assert.equal(identityApi.headers.get('content-encoding'), null);
  assert.equal(identityApi.headers.get('vary'), 'Accept-Encoding');

  // A navigation can close the downstream socket before the API sends its headers.
  const abandoned = http.get(base + '/api/slow-response', { headers: { 'Accept-Encoding': 'gzip' } });
  abandoned.on('error', () => {});
  const lateResponse = await pending;
  abandoned.destroy();
  await once(abandoned, 'close').catch(() => {});
  lateResponse.writeHead(200, { 'Content-Type': 'application/json' });
  lateResponse.end('{}');
  await once(lateResponse, 'finish');
  assert.equal((await fetch(base + '/api/ping')).status, 200);
});
