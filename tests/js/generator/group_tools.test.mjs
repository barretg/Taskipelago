// Region / item group tools: reordering groups, bulk assignment of selected rows,
// and the count badges next to every region and group name.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { setupDom, bootApp, importModule, $ } from '../helpers/env.mjs';

const window = setupDom({
  config: {
    mode: 'hosted', version: '1.1.0', communityEndpoint: '',
    features: { insecureWs: false, localStorageService: false }, launch: null, token: null,
  },
  fetch: async () => ({ ok: false, status: 404, json: async () => ({}) }),
});
await bootApp();

const { generatorModel, applyDoc } = await importModule('generator/generator.js');
const { defaultModel, newTask, newItem, groupingCounts, moveRow } = await importModule('generator/model.js');
const { buildExport } = await importModule('generator/yaml_export.js');
const { importDoc } = await importModule('generator/yaml_import.js');

const root = () => $('generator-root');
const all = sel => [...root().querySelectorAll(sel)];
const button = (scope, label) => [...scope.querySelectorAll('button')].find(b => b.textContent === label);
const click = (el, props = {}) => el.dispatchEvent(new window.MouseEvent('click', { bubbles: true, ...props }));
const fire = (el, type, props) => {
  Object.assign(el, props);
  el.dispatchEvent(new window.Event(type, { bubbles: true }));
};
const choose = (select, label) => fire(select, 'change', {
  selectedIndex: [...select.options].findIndex(o => o.textContent === label),
});

function countsModel() {
  const m = defaultModel();
  m.regions = ['Cave', 'Town'].map(name => ({ name, pct: 100, color: '', prereq: '', parent: '' }));
  m.tasks = [['A', 'Cave', 2], ['B', 'Cave', '3'], ['', 'Cave', 9], ['C', 'Town', 1], ['D', '', 1]]
    .map(([name, region, count]) => ({ ...newTask(), name, region, count }));
  m.progGroups = ['Keys', 'Gold', 'Silver'];
  m.items = [['K', 'Keys', 1], ['G', 'Gold', 4], ['S', 'Silver', 2], ['', 'Keys', 5]]
    .map(([name, progGroup, count]) => ({ ...newItem(), name, progGroup, count }));
  return m;
}

test('groupingCounts: copies count, unnamed rows do not, picks resolve like export', () => {
  const m = countsModel();
  const region = () => groupingCounts(m).regions.get('Cave');
  const group = name => groupingCounts(m).progGroups.get(name);
  assert.deepEqual(region(), { random: false, keep: null, own: 5, nested: 0 });

  for (const [pick, keep] of [['2', 2], ['50%', 3], ['1%', 1], ['9', 9], ['', null], ['x', null]]) {
    m.regionRandom.Cave = { on: true, pick };
    assert.equal(region().keep, keep, `region pick '${pick}'`);
  }

  m.groupSettings = { Gold: { type: 'random-choice', pick: '3', parent: 'Keys' }, Silver: { parent: 'Keys' } };
  assert.deepEqual(group('Gold'), { random: true, keep: 3, own: 4, nested: 0 });
  assert.deepEqual(group('Keys'), { random: false, keep: null, own: 1, nested: 5 });
  m.groupSettings.Gold.pick = '';
  assert.equal(group('Gold').keep, 4, 'a blank group pick keeps everything');
  m.groupSettings.Silver.disabled = true;
  assert.equal(group('Keys').nested, 4, 'a disabled subgroup adds nothing');
});

test('reordering groups keeps every setting with its group through export and import', async () => {
  const m = countsModel();
  m.playerName = 'Order';
  m.items.pop();
  m.items.push({ ...newItem(), name: 'Extra', count: 9 });
  m.tasks = [{ ...newTask(), name: 'T', count: 16, itemPrereq: 'Gold*2 && 1' }];
  m.groupSettings = { Gold: { type: 'aesthetic', pct: '40', early: true }, Silver: { parent: 'Keys' } };
  m.progGroupColors = { Keys: '#111111', Gold: '#222222', Silver: '#333333' };
  assert.ok(moveRow(m, 'progGroups', 1, 0, true));
  assert.deepEqual(m.progGroups, ['Gold', 'Keys', 'Silver']);
  assert.equal(m.tasks[0].itemPrereq, 'Gold*2 && 1');

  const { data, error } = await buildExport(m, { confirm: async () => true });
  assert.equal(error, undefined);
  const back = importDoc(defaultModel(), data).model;
  assert.deepEqual(back.progGroups, ['Gold', 'Keys', 'Silver']);
  assert.deepEqual(back.items.map(it => it.progGroup), m.items.map(it => it.progGroup));
  assert.equal(back.groupSettings.Gold.type, 'aesthetic');
  assert.equal(back.groupSettings.Silver.parent, 'Keys');
  assert.deepEqual(m.progGroups.map(g => back.progGroupColors[g]), ['#222222', '#111111', '#333333']);
});

async function loadEditor() {
  assert.equal(await applyDoc({
    name: 'Bulk', game: 'Taskipelago',
    Taskipelago: {
      tasks: ['A', 'B', 'C', 'D', 'E'], task_count: ['1', '1', '1', '2', '1'],
      regions: ['Cave', 'Town'], region_default_pcts: ['100', '100'],
      items: ['K1', 'K2', 'K3', 'Fill'], item_count: ['1', '1', '1', '3'], item_fillers: [false, false, false, true],
      progressive_groups: ['Keys', 'Gems'],
    },
  }), true);
  return generatorModel();
}
const section = kind => all('details.gen-section').find(d => d.querySelector('summary').textContent === kind);
const bar = kind => section(kind).querySelector('.select-bar');
const boxes = kind => [...section(kind).querySelectorAll('.gen-table .gt-row:not(.gt-head) .row-select')];
const badge = name => all('.group-count').find(b => b.dataset.countName === name).textContent;

test('groups move with the carets and the item dropdowns follow', async () => {
  const m = await loadEditor();
  const row = i => all('.gen-group-row')[i];
  assert.ok(row(0).querySelectorAll('.caret-btn')[0].disabled);
  row(1).querySelectorAll('.caret-btn')[0].click();
  assert.deepEqual(m.progGroups, ['Gems', 'Keys']);
  assert.equal(row(0).querySelector('.region-name').value, 'Gems');
  assert.equal(window.document.activeElement, row(0).querySelectorAll('.caret-btn')[1]);
  const options = [...root().querySelector('.gt-item').querySelectorAll('select')].at(-1).options;
  assert.deepEqual([...options].map(o => o.value), ['', 'Gems', 'Keys']);
});

test('selected tasks go to a region together, and badges follow', async () => {
  const m = await loadEditor();
  assert.ok(bar('Tasks').classList.contains('hidden'));
  click(boxes('Tasks')[1]);
  click(boxes('Tasks')[3], { shiftKey: true });
  assert.equal(bar('Tasks').querySelector('.select-count').textContent, '3 selected');
  assert.equal(boxes('Tasks')[2].getAttribute('aria-checked'), 'true');

  // The selection belongs to the rows, not their positions.
  root().querySelectorAll('.gt-task')[1].querySelectorAll('.caret-btn')[0].click();
  assert.deepEqual(boxes('Tasks').map(b => b.getAttribute('aria-checked')), ['true', 'false', 'true', 'true', 'false']);

  const apply = button(bar('Tasks'), 'Apply');
  assert.ok(apply.disabled, 'nothing chosen yet');
  choose(bar('Tasks').querySelector('select'), 'Cave');
  apply.click();
  assert.deepEqual(m.tasks.map(t => [t.name, t.region]), [['B', 'Cave'], ['A', ''], ['C', 'Cave'], ['D', 'Cave'], ['E', '']]);
  assert.ok(bar('Tasks').classList.contains('hidden'));
  assert.equal(badge('Cave'), '4');
  assert.equal(badge('Town'), '0');

  fire(root().querySelector('[aria-label="Randomize Cave"]'), 'change', { checked: true });
  assert.equal(badge('Cave'), '?/4');
  fire(root().querySelector('[aria-label="Tasks kept from Cave"]'), 'input', { value: '50%' });
  assert.equal(badge('Cave'), '2/4');
  fire(root().querySelector('[aria-label="Tasks kept from Cave"]'), 'input', { value: '7' });
  assert.equal(badge('Cave'), '7/4');

  // Select all, then take everything out again.
  const head = section('Tasks').querySelector('.gt-head .row-select');
  click(head);
  assert.equal(head.getAttribute('aria-checked'), 'true');
  choose(bar('Tasks').querySelector('select'), '(none)');
  button(bar('Tasks'), 'Apply').click();
  assert.ok(m.tasks.every(t => t.region === ''));
});

test('selected items go to a group together; filler rows are skipped and reported', async () => {
  const m = await loadEditor();
  for (const i of [0, 2, 3]) click(boxes('Items')[i]);
  choose(bar('Items').querySelector('select'), 'Keys');
  button(bar('Items'), 'Apply').click();
  assert.deepEqual(m.items.map(it => it.progGroup), ['Keys', '', 'Keys', '']);
  assert.equal(m.items[0].type, 'progression', 'progressive group lock applies');
  assert.equal(badge('Keys'), '2');
  assert.equal(bar('Items').querySelector('.select-count').textContent, '1 selected');
  assert.match(bar('Items').querySelector('.select-note').textContent, /^1 skipped/);
  button(bar('Items'), 'Clear selection').click();
  assert.ok(bar('Items').classList.contains('hidden'));

  // Removing a selected row drops it from the selection.
  click(boxes('Items')[1]);
  button(root().querySelectorAll('.gt-item')[1], 'Remove').click();
  await new Promise(r => setTimeout(r, 5));
  assert.equal(m.items.length, 3);
  assert.ok(bar('Items').classList.contains('hidden'));
});
