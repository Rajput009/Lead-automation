const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

const ROOT = path.resolve(__dirname, '..');

test('auth copy explains live versus mock storage and wires the remember-me checkbox', () => {
  const registration = fs.readFileSync(path.join(ROOT, 'register.html'), 'utf8');
  const loginMarkup = fs.readFileSync(path.join(ROOT, 'login.html'), 'utf8');
  const loginScript = fs.readFileSync(path.join(ROOT, 'assets/js/login.js'), 'utf8');

  assert.match(registration, /live API mode, my account details are sent to the EstateIQ backend/);
  assert.match(registration, /in mock mode, they are stored in this browser/);
  assert.match(loginMarkup, /id="rememberMe" type="checkbox" checked/);
  assert.match(loginScript, /EQ\.auth\.login\(email\.value, password\.value, !!\(rememberMe && rememberMe\.checked\)\)/);
});
