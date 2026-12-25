const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

function helpers(EQ) {
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, '../assets/js/utils.js'), 'utf8'), { window: { EQ } });
  return EQ.utils;
}

test('mobile tables skip pending headers, actions and full-width empty states', () => {
  const value = { colSpan: 1, dataset: {} };
  const action = { colSpan: 1, dataset: {} };
  const empty = { colSpan: 2, dataset: {} };
  const table = {
    tHead: { rows: [{ cells: [{ textContent: 'Amount' }, { textContent: 'Actions' }] }] },
    tBodies: [{ rows: [{ cells: [value, action] }, { cells: [empty] }] }],
    classList: { add(name) { assert.equal(name, 'stack-table'); } }
  };
  const pending = { tHead: { rows: [] }, tBodies: [{}] };
  helpers({ CONFIG: {} }).labelTableRows({ querySelectorAll: () => [pending, table] });
  assert.equal(value.dataset.column, 'Amount');
  assert.equal(action.dataset.column, undefined);
  assert.equal(empty.dataset.column, undefined);
});

test('reports classify renamed stages and keep leads from historic stages visible', () => {
  const stages = [{ name: 'Sold', isWon: true }, { name: 'Declined', isLost: true }, { name: 'Viewing' }];
  const leads = ['Sold', 'Declined', 'Viewing', 'Archived stage'].map(status => ({ status }));
  const utils = helpers({ crm: { stages }, CONFIG: { options: { statuses: stages.map(s => s.name) } } });
  const pipeline = utils.pipelineFor(leads);
  assert.deepEqual(Array.from(pipeline.names), leads.map(l => l.status));
  assert.deepEqual(leads.filter(pipeline.won), [leads[0]]);
  assert.deepEqual(leads.filter(pipeline.lost), [leads[1]]);
  assert.deepEqual(leads.filter(pipeline.closed), leads.slice(0, 2));
  assert.deepEqual(leads.filter(pipeline.open), leads.slice(2));
});
