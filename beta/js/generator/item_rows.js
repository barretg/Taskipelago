// Item table (legacy ItemRow, client.py:1094-1260, headers 2237-2313). The
// enable/disable rules live in model.js so they match the Tk variable traces.
import { h } from '../shared/dom.js';
import { tipHeader } from '../shared/tooltip.js';
import { TIPS } from './legacy_text.js';
import { removeRowWithRefs, rowNumberCell } from './reorder.js';
import { selectAllBox, syncSelection } from './row_select.js';
import { itemCells, itemHeadCells } from './clicker_cells.js';
import { watchRowRename } from './rename_refs.js';
import { isGroupDisabled } from './randomize_check.js';
import {
  REWARD_TYPE_VALUES, newItem, onConsumableToggle, onFillerToggle, setItemProgGroup,
} from './model.js';

const cell = (...children) => h('div', { className: 'gt-cell' }, ...children);

function itemRow(it, i, ctx, container) {
  const { model } = ctx;
  const name = h('input', {
    type: 'text', spellcheck: false, dataset: { field: `items.${i}.name` },
    oninput: e => { it.name = e.target.value; ctx.changed(); },
  });
  watchRowRename(name, ctx, 'items', i);
  const type = h('select', { onchange: e => { it.type = e.target.value; ctx.changed(); } });
  const filler = h('input', { type: 'checkbox', 'aria-label': 'Filler' });
  const consumable = h('input', { type: 'checkbox', 'aria-label': 'Consumable' });
  const early = h('input', {
    type: 'checkbox', 'aria-label': 'Early',
    onchange: e => { it.early = e.target.checked; ctx.changed(); },
  });
  const group = h('select', {});

  const sync = () => {
    name.value = it.name;
    name.disabled = it.ui.nameDisabled;
    const types = REWARD_TYPE_VALUES.includes(it.type) ? REWARD_TYPE_VALUES : [...REWARD_TYPE_VALUES, it.type];
    type.replaceChildren(...types.map(t => h('option', { value: t }, t)));
    type.value = it.type;
    type.disabled = it.ui.typeDisabled;
    filler.checked = !!it.filler;
    filler.disabled = it.ui.fillerDisabled;
    consumable.checked = !!it.consumable;
    consumable.disabled = it.ui.consumableDisabled;
    early.checked = !!it.early;
    group.replaceChildren(h('option', { value: '' }, ''), ...model.progGroups.map(g => h('option', { value: g }, g)));
    group.value = it.progGroup;
    group.disabled = it.ui.groupDisabled;
  };

  filler.addEventListener('change', () => {
    it.filler = filler.checked;
    onFillerToggle(it, undefined, model);
    sync();
    syncOff();
    ctx.changed();
  });
  consumable.addEventListener('change', () => {
    it.consumable = consumable.checked;
    onConsumableToggle(it, model);
    sync();
    ctx.changed();
  });
  // Items in a disabled group stay editable but are greyed out.
  const syncOff = () => row.classList.toggle('row-off', !it.filler && isGroupDisabled(model, it.progGroup));
  group.addEventListener('change', () => {
    setItemProgGroup(it, group.value, model);
    sync();
    syncOff();
    ctx.changed();
  });
  sync();

  const row = h('div', { className: 'gt-row gt-item' },
    cell(rowNumberCell(ctx, 'items', i, container)),
    cell(name), cell(type),
    cell(h('label', { className: 'check-label' }, filler, 'Filler')),
    cell(h('label', { className: 'check-label' }, consumable, 'Consumable')),
    cell(h('label', { className: 'check-label' }, early, 'Early')),
    cell(group),
    cell(h('input', {
      type: 'number', min: 1, max: 999, step: 1, value: it.count, className: 'count-input',
      oninput: e => { it.count = e.target.value; ctx.changed({ counter: true }); },
    })),
    ...(model.clickerMode ? itemCells(it, i, ctx).map(c => cell(c)) : []),
    cell(h('button', {
      type: 'button', className: 'remove-btn',
      onclick: () => removeRowWithRefs(ctx, 'items', i),
    }, 'Remove')));
  syncOff();
  return row;
}

export function renderItemTable(container, ctx) {
  const clicker = !!ctx.model.clickerMode;
  container.classList.toggle('clicker', clicker);
  const extraHead = clicker ? itemHeadCells().map(c => cell(c)) : [];
  const extraHint = clicker ? [cell(''), cell(''), cell('')] : [];
  container.replaceChildren(
    h('div', { className: 'gt-row gt-head' },
      cell(selectAllBox(ctx, 'items')), cell('Item'),
      cell(tipHeader('Type', TIPS.type)),
      cell(tipHeader('Filler', TIPS.filler)),
      cell(tipHeader('Consumable', TIPS.consumable)),
      cell(tipHeader('Early', TIPS.item_early)),
      cell(tipHeader('Item Group', TIPS.prog_group)),
      cell(tipHeader('Count', TIPS.count_item)),
      ...extraHead,
      cell('')),
    h('div', { className: 'gt-row gt-hint muted-text' },
      cell(''), cell('Multiworld item name (blank = filler)'), cell(''), cell(''), cell(''), cell(''), cell(''), cell(''),
      ...extraHint, cell('')),
    ...ctx.model.items.map((it, i) => itemRow(it, i, ctx, container)),
  );
  syncSelection(ctx, 'items', container);
}

export function addItem(ctx) {
  ctx.model.items.push(newItem());
  ctx.changed({ items: true, counter: true, focusLast: 'items' });
}
