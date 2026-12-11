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
      const { port } = server.address();
      server.close((error) => (error ? reject(error) : resolve(port)));
    });
  });
}

function waitForServer(child, logs) {
  return new Promise((resolve, reject) => {
    const timer = setTimeout(() => reject(new Error('Developer server did not start: ' + logs.value)), 8000);
    const onData = (chunk) => {
      logs.value += chunk.toString();
      if (/EstateIQ frontend:/.test(logs.value)) {
        clearTimeout(timer);
        resolve();
      }
    };
    child.stdout.on('data', onData);
    child.stderr.on('data', (chunk) => { logs.value += chunk.toString(); });
    child.once('exit', (code) => {
      clearTimeout(timer);
      reject(new Error('Developer server exited (' + code + '): ' + logs.value));
    });
  });
}

test('the static server sends a strict Content-Security-Policy and hardening headers', async (t) => {
  const port = await freePort();
  const child = spawn(process.execPath, ['tools/dev-server.mjs'], {
    cwd: ROOT,
    env: { ...process.env, HOST: '127.0.0.1', PORT: String(port), ESTATEIQ_API_TARGET: '' },
    stdio: ['ignore', 'pipe', 'pipe']
  });
  const logs = { value: '' };
  t.after(async () => {
    if (child.exitCode === null) {
      child.kill('SIGTERM');
      await Promise.race([once(child, 'exit'), new Promise((resolve) => setTimeout(resolve, 1000))]);
    }
  });
  await waitForServer(child, logs);
  const base = 'http://127.0.0.1:' + port;

  const page = await fetch(base + '/login.html');
  assert.equal(page.status, 200);
  const csp = page.headers.get('content-security-policy') || '';
  assert.match(csp, /default-src 'self'/);
  assert.match(csp, /script-src 'self'/);
  // Inline scripts are forbidden; the UI ships only external script files.
  assert.doesNotMatch(csp, /script-src[^;]*unsafe-inline/);
  assert.equal(page.headers.get('x-frame-options'), 'SAMEORIGIN');
  assert.equal(page.headers.get('x-content-type-options'), 'nosniff');
  assert.equal(page.headers.get('referrer-policy'), 'strict-origin-when-cross-origin');

  // The HTML actually satisfies that policy: no inline <script> blocks.
  const html = await page.text();
  assert.doesNotMatch(html, /<script(?![^>]*\bsrc=)[^>]*>/i);

  // API routes served by the dev server still fail closed without a proxy target.
  const api = await fetch(base + '/api/health');
  assert.equal(api.status, 503);
  assert.match(api.headers.get('content-security-policy') || '', /default-src 'self'/);
});
