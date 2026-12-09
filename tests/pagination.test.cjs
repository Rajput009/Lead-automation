const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const ROOT = path.resolve(__dirname, '..');

test('pagination controls stay compact even when the collection has many pages', () => {
  const window = { EQ: { CONFIG: { pageSize: 8, dateLocale: 'en-GB', currency: 'PKR', thresholds: { hot: 70, warm: 40 } } } };
  const context = vm.createContext({ window, document: {}, Array, Math, Number, String, Object, Date, Intl, URLSearchParams });
  vm.runInContext(fs.readFileSync(path.join(ROOT, 'assets/js/utils.js'), 'utf8'), context, { filename: 'utils.js' });

  const container = { innerHTML: '', querySelectorAll() { return []; } };
  window.EQ.utils.renderPagination(container, { page: 500000, pageSize: 8, total: 4_000_000 }, () => {});

  assert.match(container.innerHTML, /Showing <b>3999993–4000000<\/b> of <b>4000000<\/b>/);
  assert.match(container.innerHTML, /data-page="500000"/);
  assert.equal((container.innerHTML.match(/data-page=/g) || []).length, 8, 'previous, next and six numeric page buttons only');
  assert.ok(container.innerHTML.length < 2500);
});
