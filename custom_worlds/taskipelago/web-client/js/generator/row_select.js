// Multi-select on the task and item tables: the row number doubles as a checkbox
// (Shift+click takes the range), and a bar under the table assigns every selected
// row to a region / item group at once. The selection holds row objects, so it
// follows reordering, and it is never saved with the draft.
import { h } from '../shared/dom.js';
import { assignItemsToGroup, assignTasksToRegion } from './model.js';

const KINDS = {
  tasks: {
    what: 'task', target: 'region', row: '.gt-task',
    names: model => model.regions.map(r => r.name),
    assign: (model, rows, name) => assignTasksToRegion(rows, name),
  },
  items: {
    what: 'item', target: 'group', row: '.gt-item',
    names: model => model.progGroups,
    assign: assignItemsToGroup,
  },
};
// Options ahead of the names in the target dropdown: the placeholder and "(none)".
const FIXED_OPTIONS = 2;

const newState = () => ({ selected: new Set(), anchor: null, container: null, bar: null });
const states = { tasks: newState(), items: newState() };

/** Reflect the selection on the rows, the header box and the bar. */
function sync(ctx, kind, note = '') {
  const { selected, container, bar } = states[kind];
  const rows = ctx.model[kind];
  container.querySelectorAll(KINDS[kind].row).forEach((el, i) => {
    const on = selected.has(rows[i]);
    el.classList.toggle('row-selected', on);
    el.querySelector('.row-select').setAttribute('aria-checked', String(on));
  });
  const all = selected.size > 0 && selected.size === rows.length;
  container.querySelector('.gt-head .row-select')
    .setAttribute('aria-checked', all ? 'true' : selected.size ? 'mixed' : 'false');
  bar.classList.toggle('hidden', !selected.size);
  bar.querySelector('.select-count').textContent = `${selected.size} selected`;
  bar.querySelector('.select-note').textContent = note;
}

function toggleRow(ctx, kind, i, range) {
  const state = states[kind];
  const rows = ctx.model[kind];
  const from = range ? rows.indexOf(state.anchor) : -1;
  if (from >= 0) {
    for (let k = Math.min(from, i); k <= Math.max(from, i); k++) state.selected.add(rows[k]);
  } else if (!state.selected.delete(rows[i])) {
    state.selected.add(rows[i]);
  }
  state.anchor = rows[i];
  sync(ctx, kind);
}

function toggleAll(ctx, kind) {
  const { selected } = states[kind];
  const rows = ctx.model[kind];
  const all = selected.size === rows.length;
  selected.clear();
  if (!all) for (const row of rows) selected.add(row);
  sync(ctx, kind);
}

const selectBox = (label, title, text, onclick) => h('button', {
  type: 'button', className: 'row-select', role: 'checkbox', title, onclick,
  'aria-checked': 'false', 'aria-label': label,
}, h('span', { className: 'row-num' }, text));

/** Row number that selects its row. */
export function rowSelectBox(ctx, kind, i) {
  return selectBox(`Select ${KINDS[kind].what} ${i + 1}`, 'Select this row. Shift+click selects a range.',
    String(i + 1), e => toggleRow(ctx, kind, i, e.shiftKey));
}

/** "#" header that selects or clears every row. */
export function selectAllBox(ctx, kind) {
  return selectBox(`Select all ${KINDS[kind].what}s`, 'Select or clear every row.', '#', () => toggleAll(ctx, kind));
}

/** Call after the table is drawn: drops rows that are gone and shows the rest as selected. */
export function syncSelection(ctx, kind, container) {
  const state = states[kind];
  const rows = new Set(ctx.model[kind]);
  for (const row of state.selected) if (!rows.has(row)) state.selected.delete(row);
  state.container = container;
  fillTargets(state.bar.querySelector('select'), KINDS[kind], ctx.model);
  sync(ctx, kind);
}

/** List the current regions / groups, keeping the picked one when it still exists. */
function fillTargets(select, { target, names }, model) {
  const picked = select.selectedIndex;
  const pickedName = picked >= FIXED_OPTIONS ? select.value : null;
  const list = names(model);
  select.replaceChildren(
    h('option', { value: '', disabled: true }, `Choose ${target}`),
    h('option', { value: '' }, '(none)'),
    ...list.map(n => h('option', { value: n }, n)));
  const at = list.indexOf(pickedName);
  select.selectedIndex = at >= 0 ? at + FIXED_OPTIONS : picked === 1 ? 1 : 0;
  select.dispatchEvent(new Event('change'));
}

/** The bar shown while rows are selected. Build it once, before the first render. */
export function buildSelectionBar(ctx, kind) {
  const spec = KINDS[kind];
  const state = states[kind];

  const apply = () => {
    const rows = ctx.model[kind].filter(r => state.selected.has(r));
    const skipped = spec.assign(ctx.model, rows, select.value);
    // Only the rows that could not be assigned stay selected.
    state.selected = new Set(skipped);
    select.selectedIndex = 0;
    ctx.changed({ [kind]: true });
    if (skipped.length) {
      sync(ctx, kind, `${skipped.length} skipped: filler and consumable items cannot be in a group.`);
      return;
    }
    const first = ctx.model[kind].indexOf(rows[0]);
    state.container.querySelectorAll(spec.row)[first]?.querySelector('.row-select').focus({ preventScroll: true });
  };
  const clear = () => {
    state.selected.clear();
    sync(ctx, kind);
  };

  const applyBtn = h('button', { type: 'button', className: 'primary', disabled: true, onclick: apply }, 'Apply');
  const select = h('select', {
    'aria-label': `Assign selected ${spec.what}s to ${spec.target}`,
    onchange: () => { applyBtn.disabled = select.selectedIndex < 1; },
  });
  state.bar = h('div', { className: 'select-bar hidden' },
    h('span', { className: 'select-count', role: 'status' }),
    h('label', { className: 'inline-label' }, `Assign to ${spec.target}:`, select),
    applyBtn,
    h('button', { type: 'button', onclick: clear }, 'Clear selection'),
    h('span', { className: 'select-note warning-text', role: 'status' }));
  return state.bar;
}
