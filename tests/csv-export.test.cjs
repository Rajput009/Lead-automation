const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const ROOT = path.resolve(__dirname, '..');

test('CSV export neutralizes spreadsheet formulas without changing numeric cells', () => {
  let csv = '';
  class CapturingBlob {
    constructor(parts) { csv = parts.join(''); }
  }
  const anchor = { click() {}, remove() {}, href: '', download: '' };
  const document = {
    body: { appendChild() {} },
    createElement() { return anchor; }
  };
  const fakeUrl = { createObjectURL() { return 'blob:test'; }, revokeObjectURL() {} };
  const window = { EQ: { CONFIG: { currency: 'PKR', thresholds: { hot: 70, warm: 40 } } } };
  const context = vm.createContext({ window, document, Blob: CapturingBlob, URL: fakeUrl, setTimeout() {} });
  vm.runInContext(fs.readFileSync(path.join(ROOT, 'assets/js/utils.js'), 'utf8'), context, { filename: 'utils.js' });

  window.EQ.utils.exportCSV('report.csv', [
    { label: 'Name', value: (row) => row.name },
    { label: 'Reference', value: (row) => row.reference },
    { label: 'Minus', value: (row) => row.minus },
    { label: 'At', value: (row) => row.at },
    { label: 'Control', value: (row) => row.control },
    { label: 'Amount', value: (row) => row.amount }
  ], [{ name: '\t=HYPERLINK("https://attacker.test")', reference: '+cmd|malicious', minus: '-1+1', at: '@SUM(A1:A2)', control: '\u0000=1+1', amount: 125000 }]);

  assert.ok(csv.includes('"\'\t=HYPERLINK(""https://attacker.test"")"'));
  assert.ok(csv.includes('"\'+cmd|malicious"'));
  assert.ok(csv.includes('"\'-1+1"'));
  assert.ok(csv.includes('"\'@SUM(A1:A2)"'));
  assert.ok(csv.includes('"\'\u0000=1+1"'));
  assert.match(csv, /,"125000"$/);
});

test('CSV export is capped at MAX_EXPORT_ROWS and reports truncation to the caller', () => {
  let csv = '';
  class CapturingBlob {
    constructor(parts) { csv = parts.join(''); }
  }
  const anchor = { click() {}, remove() {}, href: '', download: '' };
  const document = { body: { appendChild() {} }, createElement() { return anchor; } };
  const fakeUrl = { createObjectURL() { return 'blob:test'; }, revokeObjectURL() {} };
  const window = { EQ: { CONFIG: { currency: 'PKR', thresholds: { hot: 70, warm: 40 } } } };
  const context = vm.createContext({ window, document, Blob: CapturingBlob, URL: fakeUrl, setTimeout() {} });
  vm.runInContext(fs.readFileSync(path.join(ROOT, 'assets/js/utils.js'), 'utf8'), context, { filename: 'utils.js' });

  const U = window.EQ.utils;
  const rows = Array.from({ length: U.MAX_EXPORT_ROWS + 1 }, (_, index) => ({ id: index + 1 }));
  const result = U.exportCSV('bounded.csv', [{ label: 'ID', value: (row) => row.id }], rows);

  assert.equal(result.exportedRows, 5000);
  assert.equal(result.totalRows, 5001);
  assert.equal(result.truncated, true);
  assert.equal(csv.split('\r\n').length, 5001, 'one header plus the bounded data rows');
  assert.ok(csv.includes('"5000"'));
  assert.ok(!csv.includes('"5001"'));
});
