const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const ROOT = path.resolve(__dirname, '..');

function loadUtils() {
  const window = { EQ: { CONFIG: { currency: 'PKR', thresholds: { hot: 70, warm: 40 } } } };
  const context = vm.createContext({ window, document: { body: { appendChild() {} }, createElement() { return { click() {}, remove() {}, href: '', download: '' }; } }, Blob: class {}, URL: { createObjectURL() { return 'blob:test'; }, revokeObjectURL() {} }, setTimeout() {} });
  vm.runInContext(fs.readFileSync(path.join(ROOT, 'assets/js/utils.js'), 'utf8'), context, { filename: 'utils.js' });
  return window.EQ.utils;
}

test('parseCSV handles quotes, embedded commas/newlines, CRLF and a BOM', () => {
  const U = loadUtils();
  const input = '\uFEFFname,notes\r\n"Ahmed, Khan","First line\nSecond line"\r\nbare,"She said ""hi"""\r\n';
  // JSON round-trip: VM-realm arrays have a foreign Array.prototype.
  assert.deepEqual(JSON.parse(JSON.stringify(U.parseCSV(input))), [
    ['name', 'notes'],
    ['Ahmed, Khan', 'First line\nSecond line'],
    ['bare', 'She said "hi"']
  ]);
  assert.deepEqual(JSON.parse(JSON.stringify(U.parseCSV(''))), []);
  assert.deepEqual(JSON.parse(JSON.stringify(U.parseCSV('single'))), [['single']]);
});

test('parseCSV tolerates a trailing newline without inventing an empty row', () => {
  const U = loadUtils();
  assert.deepEqual(JSON.parse(JSON.stringify(U.parseCSV('a,b\n1,2\n'))), [['a', 'b'], ['1', '2']]);
  assert.deepEqual(JSON.parse(JSON.stringify(U.parseCSV('a,b\n1,2'))), [['a', 'b'], ['1', '2']]);
});

test('whatsappLink converts local Pakistani numbers and encodes the message', () => {
  const U = loadUtils();
  assert.equal(U.whatsappLink('0300 1234567'), 'https://wa.me/923001234567');
  assert.equal(U.whatsappLink('+92 300 1234567'), 'https://wa.me/923001234567');
  assert.equal(U.whatsappLink('042-111222333'), 'https://wa.me/9242111222333');
  assert.equal(U.whatsappLink('923001112233', 'Site visit Friday?'), 'https://wa.me/923001112233?text=Site%20visit%20Friday%3F');
  assert.equal(U.whatsappLink(''), 'https://wa.me/');
});

test('sign-in page links to the password recovery page', () => {
  const login = fs.readFileSync(path.join(ROOT, 'login.html'), 'utf8');
  assert.ok(login.includes('href="forgot.html"'), 'Forgot password link should open forgot.html');
  assert.ok(fs.existsSync(path.join(ROOT, 'forgot.html')), 'forgot.html should exist');
  assert.ok(fs.existsSync(path.join(ROOT, 'assets/js/forgot.js')), 'forgot.js should exist');
});
