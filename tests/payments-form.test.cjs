const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

const source = fs.readFileSync(path.resolve(__dirname, '../assets/js/pages/payments.js'), 'utf8');

test('down-payment default is valid for whole-rupee budgets not aligned to 100,000', () => {
  const budget = 57_000_000;
  const defaultDownPayment = Math.round(budget * 0.25);
  assert.equal(defaultDownPayment, 14_250_000);
  assert.notEqual(defaultDownPayment % 100_000, 0);
  assert.equal(defaultDownPayment % 1, 0);
  assert.match(source, /id="createPlanDown" type="number" min="0" step="1"/);
  assert.doesNotMatch(source, /id="createPlanDown" type="number" min="0" step="100000"/);
});
