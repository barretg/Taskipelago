// YAML Generator editor state (UNIFY 5.3). Pure data plus the state rules the
// legacy Tk rows enforced (legacy_client/client.py:951-1291, 2521-2918), so
// yaml_export.js / yaml_import.js can be parity-tested without a DOM.
//
// Values are raw widget values, like the Tk variables: counts and percentages
// may be strings until export converts them. Each item keeps a `ui` object with
// the ItemRow's saved values and disabled flags; it is never exported.
import { RESERVED_WORDS, validateRefName } from '../shared/prereq_parser.js';
import { remapCostIndices, remapPrereqIndices, renameNameRefs } from '../shared/expr_rewrite.js';
import { mapScopedText } from '../shared/prereq_parser.js';
import { isFillerExact, randomFiller as defaultRandomFiller } from '../shared/filler.js';
import { pyInt, pyStrip } from '../shared/pyish.js';
import { defaultThemeColors, normalizeStyleColors } from '../shared/theme.js';
import { groupSetting, parsePick, regionRandom } from './randomize_check.js';

export const MAX_TASK_DESCRIPTION_LEN = 100;
export const MAX_PLAYER_NAME_LEN = 16;
export const REGION_COLOR_PALETTE = [
  '#e05c5c', '#e0955c', '#e0d45c', '#8de05c',
  '#5ce09a', '#5cd4e0', '#5c8de0', '#7b5ce0',
  '#c05ce0', '#e05cb4', '#a0a0a0', '#5ce0c8',
];
export const DEATHLINK_LOCK_TIP = 'When on, a pending DeathLink task card locks every other task '
  + '(completing, purchasing and consumable adjustments) until all DeathLink cards are completed.\n\n'
  + 'DeathLink task cards always appear when DeathLink is enabled; this only adds the lock.';
export const REWARD_TYPE_VALUES = ['junk', 'useful', 'progression', 'trap'];
export const DEFAULT_REWARD_TYPE = 'useful';
export const PREVIEWS_PURCHASABLE_TIP = 'When on, reward previews (scout or hint) only apply to tasks '
  + 'that have a cost, shown once the purchase is in logic. With Filler Scout or Filler Hint, '
  + 'filler items are only assigned tasks that have a cost.';
export const TASK_REWARD_PREVIEW_LABELS = [
  'No Previews', 'Scout Previews', 'Hint Previews', 'Filler Scout', 'Filler Hint',
];

// Clicker mode (Tasclickpelago). These fields ride along on the normal model and
// are only exported when model.clickerMode is on, so a slot stays a plain
// Taskipelago YAML until the author turns clicker mode on.
// 'none' is an item that grants nothing and exists purely as an AP unlock.
export const UPGRADE_KINDS = ['none', 'production', 'click_power', 'production_mult', 'click_mult', 'offline_mult'];

export const isReservedWord = name => RESERVED_WORDS.has(name.toLowerCase());

/** Code-point truncation, as _limit_var_length does on every write. */
export function limitPlayerName(name) {
  const chars = Array.from(name);
  return chars.length > MAX_PLAYER_NAME_LEN ? chars.slice(0, MAX_PLAYER_NAME_LEN).join('') : name;
}

export function newTask() {
  return {
    name: '', prereq: '', itemPrereq: '', cost: '', region: '', priority: false, count: 1, desc: '',
    activations: '',   // clicker mode
    manual: false,     // clicker mode: a normal task row, never clickable
    autoComplete: false, // clicker mode: completes on reaching its activations
    renewable: false,  // clicker mode: later completions pay renewableCurrency
    renewableCurrency: '', // a consumable item name
    renewableAmount: '', // per completion; blank means 1
  };
}

export function newItem() {
  return {
    name: '', filler: false, type: DEFAULT_REWARD_TYPE, progGroup: '', consumable: false, count: 1,
    clickerKind: 'none', clickerTarget: '*', clickerValue: '',   // clicker mode
    early: false,
    ui: {
      savedType: DEFAULT_REWARD_TYPE, savedItem: '', savedGroup: '',
      nameDisabled: false, typeDisabled: false, fillerDisabled: false,
      consumableDisabled: false, groupDisabled: false,
    },
  };
}

export const newDeathLink = () => ({ text: '', weight: '1' });

/** State after TaskipelagoApp.__init__ / reset_yaml_generator: one empty task row. */
export function defaultModel() {
  return {
    playerName: '',
    progressionBalancing: 50,
    accessibility: 'full',
    deathLinkEnabled: false,
    deathLinkAmnesty: 0,
    lockPrereqs: true,
    hideUnreachable: true,
    taskRewardPreviews: 0,
    goalTasks: '',
    progGroups: [],
    regions: [],
    nextColorIdx: 0,
    tasks: [newTask()],
    items: [],
    deathLink: [],
    // v1.1 (appended so older drafts and parity shapes keep their key order)
    progGroupColors: {}, // F6: group name -> hex color ('' = no color)
    deathLinkLockTasks: false, // F3
    regionRandom: {},  // region name -> { on, pick, order } ('N' or 'N%'; order shuffles kept tasks)
    groupSettings: {}, // group name -> { type, pick, pct } (see randomize_check.js)
    styleColors: defaultThemeColors(), // F7: theme key -> hex, applied while connected
    // Clicker mode, appended so older drafts keep their key order
    clickerMode: false,
    clickerDistributeGlobal: false,
    clickerOffline: true,
    clickerOfflineRate: '1',
    clickerOfflineCapHours: 8,
    previewsPurchasableOnly: false, // appended so older drafts keep their key order
  };
}

/** Disabled flags implied by an item's values, for drafts saved without row state. */
function impliedUi(it) {
  const ui = newItem().ui;
  if (it.filler) {
    Object.assign(ui, { nameDisabled: true, typeDisabled: true, consumableDisabled: true, groupDisabled: true });
  } else if (it.consumable) {
    Object.assign(ui, { typeDisabled: true, groupDisabled: true, savedType: DEFAULT_REWARD_TYPE });
  } else if (it.progGroup) {
    Object.assign(ui, { typeDisabled: true, fillerDisabled: true });
  }
  return ui;
}

/** Restore a saved draft onto a fresh model, tolerating missing or older fields. */
export function normalizeModel(raw) {
  const model = defaultModel();
  if (!raw || typeof raw !== 'object') return model;
  for (const k of Object.keys(model)) if (raw[k] !== undefined) model[k] = raw[k];
  model.tasks = (Array.isArray(model.tasks) ? model.tasks : []).map(t => ({ ...newTask(), ...t }));
  model.items = (Array.isArray(model.items) ? model.items : []).map(it => {
    const merged = { ...newItem(), ...it };
    return { ...merged, ui: { ...impliedUi(merged), ...(it && it.ui) } };
  });
  model.deathLink = (Array.isArray(model.deathLink) ? model.deathLink : []).map(d => ({ ...newDeathLink(), ...d }));
  model.regions = (Array.isArray(model.regions) ? model.regions : [])
    .map(r => ({
      name: '', pct: 100, color: '', prereq: '', parent: '',
      distributed: false, offlineRate: '', manual: false, disabled: false, ...r,
    }));
  normalizeRegionParents(model);
  model.progGroups = Array.isArray(model.progGroups) ? model.progGroups : [];
  const colors = model.progGroupColors;
  model.progGroupColors = colors && typeof colors === 'object' && !Array.isArray(colors) ? colors : {};
  model.deathLinkLockTasks = !!model.deathLinkLockTasks;
  model.previewsPurchasableOnly = !!model.previewsPurchasableOnly;
  const plainObj = v => (v && typeof v === 'object' && !Array.isArray(v) ? v : {});
  model.regionRandom = plainObj(model.regionRandom);
  model.groupSettings = plainObj(model.groupSettings);
  model.clickerMode = !!model.clickerMode;
  model.styleColors = normalizeStyleColors(model.styleColors);
  // Drafts saved before non-progressive groups existed may hold stale locks.
  refreshItemGroupLocks(model, { restoreType: false });
  return model;
}

/** IntVar.get() followed by max(1, int(...)), falling back to 1. */
export function rowCount(value) {
  try {
    return Math.max(1, pyInt(value));
  } catch (_) {
    return 1;
  }
}

/** TaskRow.get_data */
export function taskData(t) {
  return {
    name: pyStrip(t.name), prereq: pyStrip(t.prereq), itemPrereq: pyStrip(t.itemPrereq),
    cost: pyStrip(t.cost), region: pyStrip(t.region), priority: !!t.priority,
    count: rowCount(t.count), desc: pyStrip(t.desc),
    activations: pyStrip(t.activations), manual: !!t.manual, autoComplete: !!t.autoComplete,
    renewable: !!t.renewable, renewableCurrency: pyStrip(t.renewableCurrency || ''),
    renewableAmount: pyStrip(t.renewableAmount || ''),
  };
}

/** ItemRow.get_data */
export function itemData(it) {
  return {
    name: pyStrip(it.name), filler: !!it.filler,
    type: pyStrip(it.type).toLowerCase() || 'useful',
    progGroup: pyStrip(it.progGroup), consumable: !!it.consumable, early: !!it.early, count: rowCount(it.count),
    clickerKind: UPGRADE_KINDS.includes(it.clickerKind) ? it.clickerKind : 'none',
    clickerTarget: pyStrip(it.clickerTarget) || '*', clickerValue: pyStrip(it.clickerValue),
  };
}

/** Item counter label: "items/tasks items"; warn when they differ. */
export function slotCounts(model) {
  const sum = rows => {
    try {
      return rows.reduce((acc, r) => acc + Math.max(1, pyInt(r.count)), 0);
    } catch (_) {
      return rows.length;
    }
  };
  return { tasks: sum(model.tasks), items: sum(model.items) };
}

/** Rows a pick keeps out of total: null when it is invalid, or blank where one is required. */
function pickKeeps(text, total, blankKeepsAll) {
  let pick;
  try {
    pick = parsePick(text, '');
  } catch (_) {
    return null;
  }
  if (!pick) return blankKeepsAll ? total : null;
  return pick.pct ? Math.max(1, Math.ceil(total * pick.value / 100)) : pick.value;
}

/**
 * How many tasks each region and items each group holds, counted the way export
 * does (rows without a name are left out). Returns { regions, progGroups }, each a
 * Map of name -> { random, keep, own, nested }: keep is the per-seed pick when random
 * (null when unusable, possibly above own), nested is what enabled subgroups add,
 * since references to a parent group count those items too.
 */
export function groupingCounts(model) {
  const tally = (rows, key) => {
    const sums = new Map();
    for (const r of rows) {
      if (r[key] && !r.filler && pyStrip(r.name)) sums.set(r[key], (sums.get(r[key]) || 0) + rowCount(r.count));
    }
    return sums;
  };

  const taskSums = tally(model.tasks, 'region');
  const regions = new Map(model.regions.map(({ name }) => {
    const own = taskSums.get(name) || 0;
    const { on, pick } = regionRandom(model, name);
    return [name, { random: on, keep: on ? pickKeeps(pick, own, false) : null, own, nested: 0 }];
  }));

  const itemSums = tally(model.items, 'progGroup');
  const progGroups = new Map(model.progGroups.map(name => {
    const own = itemSums.get(name) || 0;
    const { type, pick } = groupSetting(model, name);
    const random = type === 'random-choice';
    return [name, { random, keep: random ? pickKeeps(pick, own, true) : null, own, nested: 0 }];
  }));
  for (const [name, { random, keep, own }] of progGroups) {
    const { parent, disabled } = groupSetting(model, name);
    const p = progGroups.get(parent);
    if (p && !disabled) p.nested += random ? Math.min(keep ?? own, own) : own;
  }
  return { regions, progGroups };
}

// ---------------------------------------------------------------------------
// ItemRow state machine. Each function mirrors the Tk command or variable trace
// of the same name, in the same statement order (traces fire mid-function).
// ---------------------------------------------------------------------------

/**
 * Only progressive groups force their items to Progression. random-choice and
 * aesthetic items are normal items, so they keep the type and filler controls.
 * A missing model (legacy callers) is treated as progressive, as before.
 */
function isProgressiveGroup(model, group) {
  if (!group) return false;
  if (!model) return true;
  return groupSetting(model, group).type === 'progressive';
}

function onProgGroupChange(it, model = null) {
  const u = it.ui;
  if (isProgressiveGroup(model, it.progGroup)) {
    if (!it.filler) {
      const current = pyStrip(it.type).toLowerCase();
      if (current !== 'progression') u.savedType = current;
    }
    it.type = 'progression';
    u.typeDisabled = true;
    u.fillerDisabled = true;
  } else {
    if (!it.consumable) {
      u.typeDisabled = false;
      it.type = u.savedType || DEFAULT_REWARD_TYPE;
    }
    if (!it.filler && !it.consumable) u.fillerDisabled = false;
  }
}

/** prog_group_var.set(group), firing its trace. */
export function setItemProgGroup(it, group, model = null) {
  it.progGroup = group;
  onProgGroupChange(it, model);
}

/**
 * Put every given item row in group ('' takes them out). Filler and consumable rows
 * cannot be in a group; they are left alone and returned.
 */
export function assignItemsToGroup(model, rows, group) {
  const skipped = rows.filter(it => it.ui.groupDisabled);
  for (const it of rows) if (!it.ui.groupDisabled) setItemProgGroup(it, group, model);
  return skipped;
}

/** Put every given task row in region ('' takes them out). Returns the rows left alone: none. */
export function assignTasksToRegion(rows, region) {
  for (const t of rows) t.region = region;
  return [];
}

/**
 * Re-apply the group locks after a group's type changed. With restoreType
 * false the stored type is left alone and only the disabled flags move, so
 * loading an older draft cannot silently change what it exports.
 */
export function refreshItemGroupLocks(model, { restoreType = true } = {}) {
  for (const it of model.items) {
    if (it.filler || it.consumable || !it.progGroup) continue;
    const saved = it.type;
    onProgGroupChange(it, model);
    if (!restoreType) it.type = saved;
  }
}

/** Checkbox command after filler_var changed to it.filler. */
export function onFillerToggle(it, randomFiller = defaultRandomFiller, model = null) {
  const u = it.ui;
  if (it.filler) {
    const current = pyStrip(it.name);
    if (current && !isFillerExact(current)) u.savedItem = current;
    const currentType = pyStrip(it.type).toLowerCase();
    if (currentType) u.savedType = currentType;
    u.savedGroup = it.progGroup;
    setItemProgGroup(it, '', model);
    u.groupDisabled = true;
    it.consumable = false;
    u.consumableDisabled = true;
    it.name = randomFiller();
    u.nameDisabled = true;
    it.type = 'junk';
    u.typeDisabled = true;
  } else {
    u.nameDisabled = false;
    it.name = u.savedItem;
    u.consumableDisabled = false;
    if (it.consumable) {
      onConsumableToggle(it, model);
    } else {
      u.groupDisabled = false;
      setItemProgGroup(it, u.savedGroup, model);
    }
  }
}

/** Checkbox command after consumable_var changed to it.consumable. */
export function onConsumableToggle(it, model = null) {
  const u = it.ui;
  if (it.consumable) {
    const currentType = pyStrip(it.type).toLowerCase();
    if (currentType !== 'progression') u.savedType = currentType || DEFAULT_REWARD_TYPE;
    it.type = 'progression';
    u.typeDisabled = true;
    if (!u.savedGroup) u.savedGroup = it.progGroup;
    setItemProgGroup(it, '', model);
    u.groupDisabled = true;
  } else if (!it.filler) {
    u.typeDisabled = false;
    it.type = u.savedType || DEFAULT_REWARD_TYPE;
    u.groupDisabled = false;
    setItemProgGroup(it, u.savedGroup, model);
  }
}

// ---------------------------------------------------------------------------
// Progressive groups and regions. Validation returns [title, message] or null.
// ---------------------------------------------------------------------------

export function addProgGroup(model, rawName) {
  const name = pyStrip(rawName);
  if (!name) return ['Error', 'Group name cannot be empty.'];
  const why = validateRefName(name);
  if (why) return ['Error', `Group name '${name}' ${why}.`];
  if (model.progGroups.includes(name)) return ['Error', `Progressive group '${name}' already exists.`];
  model.progGroups.push(name);
  // F6: auto-assign from the region palette.
  model.progGroupColors[name] = REGION_COLOR_PALETTE[(model.progGroups.length - 1) % REGION_COLOR_PALETTE.length];
  return null;
}

export function removeProgGroup(model, name) {
  const idx = model.progGroups.indexOf(name);
  if (idx >= 0) model.progGroups.splice(idx, 1);
  if (model.progGroupColors) delete model.progGroupColors[name];
  if (model.groupSettings) delete model.groupSettings[name];
  for (const g of groupChildren(model, name)) setGroupParent(model, g, '');
  for (const it of model.items) if (it.progGroup === name) setItemProgGroup(it, '', model);
  syncItemGroups(model);
}

/** ItemRow.update_groups on every row. */
export function syncItemGroups(model) {
  for (const it of model.items) {
    if (it.progGroup !== '' && !model.progGroups.includes(it.progGroup)) setItemProgGroup(it, '', model);
  }
}

export function addRegion(model, rawName, pct) {
  const name = pyStrip(rawName);
  if (!name) return ['Error', 'Region name cannot be empty.'];
  const why = validateRefName(name);
  if (why) return ['Error', `Region name '${name}' ${why}.`];
  if (model.regions.some(r => r.name === name)) return ['Error', `Region '${name}' already exists.`];
  const color = REGION_COLOR_PALETTE[model.nextColorIdx % REGION_COLOR_PALETTE.length];
  model.nextColorIdx += 1;
  model.regions.push({
    name, pct: pyInt(pct), color, prereq: '', parent: '', distributed: false, offlineRate: '',
  });
  return null;
}

/**
 * Subregions: a region may name another region as its Parent. A subregion
 * behaves exactly like a region everywhere (tasks, prereqs, randomization, colors);
 * only the play client's region progress list groups it under its parent.
 * Nesting is one level deep and randomized regions may not be parents.
 */

/** True when this region is randomized (parents may not be; shuffle-only is fine). */
export function isRegionRandomized(model, name) {
  const s = model.regionRandom && model.regionRandom[name];
  return !!(s && s.on);
}

/** Names of the regions whose parent is `name`. */
export function regionChildren(model, name) {
  if (!name) return [];
  return (model.regions || []).filter(r => r.parent === name).map(r => r.name);
}

/** Region names that may be picked as the parent of `region` (excludes blank). */
export function regionParentOptions(model, region) {
  return (model.regions || [])
    .filter(r => r.name !== region.name && !r.parent && !isRegionRandomized(model, r.name))
    .map(r => r.name);
}

/** True when `region` may be given a parent at all (a region with children may not). */
export function regionCanHaveParent(model, region) {
  return regionChildren(model, region.name).length === 0;
}

/** Drop parent links that no longer point at a legal parent (missing, self, nested, randomized). */
export function normalizeRegionParents(model) {
  const byName = new Map((model.regions || []).map(r => [r.name, r]));
  for (const r of model.regions || []) {
    if (!r.parent) {
      r.parent = '';
      continue;
    }
    const p = byName.get(r.parent);
    if (!p || p === r || isRegionRandomized(model, p.name)) r.parent = '';
  }
  // One level only: a region that is itself a child cannot be a parent.
  for (const r of model.regions || []) {
    const p = byName.get(r.parent);
    if (p && p.parent) r.parent = '';
  }
}

export function removeRegion(model, name) {
  model.regions = model.regions.filter(r => r.name !== name);
  for (const r of model.regions) if (r.parent === name) r.parent = '';
  if (model.regionRandom) delete model.regionRandom[name];
  for (const t of model.tasks) if (t.region === name) t.region = '';
  syncTaskRegions(model);
}

/** TaskRow.update_regions on every row. */
export function syncTaskRegions(model) {
  for (const t of model.tasks) {
    if (t.region !== '' && !model.regions.some(r => r.name === t.region)) t.region = '';
  }
}

/**
 * Validate a region rename without applying it. Returns { newName, error };
 * newName is null when there is nothing to do (unchanged, blank or invalid).
 */
export function checkRegionRename(model, oldName, rawNew) {
  const newName = pyStrip(rawNew);
  if (newName === oldName || !newName) return { newName: null, error: null };
  const why = validateRefName(newName);
  if (why) return { newName: null, error: ['Error', `Region name '${newName}' ${why}.`] };
  if (model.regions.some(r => r.name === newName)) {
    return { newName: null, error: ['Error', `Region '${newName}' already exists.`] };
  }
  return { newName, error: null };
}

/**
 * Rename the region and task-row assignments. Expression text is rewritten
 * separately (rewriteNameRefs) when the user chooses Update (F4).
 */
export function renameRegion(model, oldName, rawNew) {
  const { newName, error } = checkRegionRename(model, oldName, rawNew);
  if (!newName) return error;
  const region = model.regions.find(r => r.name === oldName);
  if (!region) return null;
  region.name = newName;
  moveKey(model.regionRandom, oldName, newName);
  for (const r of model.regions) if (r.parent === oldName) r.parent = newName;
  for (const t of model.tasks) if (t.region === oldName) t.region = newName;
  syncTaskRegions(model);
  return null;
}

function moveKey(obj, oldName, newName) {
  if (obj && Object.hasOwn(obj, oldName)) {
    obj[newName] = obj[oldName];
    delete obj[oldName];
  }
}

/**
 * Subgroups: an item group may name another group as its Parent (stored as
 * groupSettings[name].parent). References to the parent also count its
 * subgroups' items. Nesting is one level deep and random-choice groups may not
 * be parents, mirroring subregions.
 */

function setGroupParent(model, name, parent) {
  model.groupSettings[name] = { ...groupSetting(model, name), parent };
}

/** Names of the groups whose parent is `name`. */
export function groupChildren(model, name) {
  if (!name) return [];
  return (model.progGroups || []).filter(g => groupSetting(model, g).parent === name);
}

/** Group names that may be picked as the parent of `group` (excludes blank). */
export function groupParentOptions(model, group) {
  return (model.progGroups || []).filter(g => {
    const s = groupSetting(model, g);
    return g !== group && !s.parent && s.type !== 'random-choice';
  });
}

/** True when `group` may be given a parent at all (a group with subgroups may not). */
export function groupCanHaveParent(model, group) {
  return groupChildren(model, group).length === 0;
}

/** Drop parent links that no longer point at a legal parent (missing, self, nested, random-choice). */
export function normalizeGroupParents(model) {
  const groups = model.progGroups || [];
  for (const g of groups) {
    const p = groupSetting(model, g).parent;
    if (!p) continue;
    if (p === g || !groups.includes(p) || groupSetting(model, p).type === 'random-choice') {
      setGroupParent(model, g, '');
    }
  }
  // One level only: a group that is itself a child cannot be a parent.
  for (const g of groups) {
    const p = groupSetting(model, g).parent;
    if (p && groupSetting(model, p).parent) setGroupParent(model, g, '');
  }
}

/** Group rename checks, mirroring checkRegionRename. */
export function checkGroupRename(model, oldName, rawNew) {
  const newName = pyStrip(rawNew);
  if (newName === oldName || !newName) return { newName: null, error: null };
  const why = validateRefName(newName);
  if (why) return { newName: null, error: ['Error', `Group name '${newName}' ${why}.`] };
  if (model.progGroups.includes(newName)) {
    return { newName: null, error: ['Error', `Progressive group '${newName}' already exists.`] };
  }
  return { newName, error: null };
}

/** Rename a progressive group in the list and every item assignment, including saved ones. */
export function renameProgGroup(model, oldName, rawNew) {
  const { newName, error } = checkGroupRename(model, oldName, rawNew);
  if (!newName) return error;
  const idx = model.progGroups.indexOf(oldName);
  if (idx < 0) return null;
  model.progGroups[idx] = newName;
  moveKey(model.progGroupColors, oldName, newName);
  moveKey(model.groupSettings, oldName, newName);
  for (const g of groupChildren(model, oldName)) setGroupParent(model, g, newName);
  for (const it of model.items) {
    if (it.progGroup === oldName) it.progGroup = newName;
    if (it.ui?.savedGroup === oldName) it.ui.savedGroup = newName;
  }
  return null;
}

// ---------------------------------------------------------------------------
// Name references in expressions (v1.1 F4). kind is 'region' or 'group'.
// ---------------------------------------------------------------------------

/**
 * [object, key, home] for every expression field that can name a region or
 * group. home is the field's own domain: a group lives in the item domain and a
 * region in the task domain, so an item(...) scope can name a group and a
 * task(...) scope a region in any prereq field.
 */
export function nameRefFields(model, kind) {
  return [
    ...model.tasks.map(t => [t, 'prereq', 'task']), ...model.tasks.map(t => [t, 'itemPrereq', 'item']),
    ...model.regions.map(r => [r, 'prereq', null]), [model, 'goalTasks', 'task'],
  ];
}

/** renameNameRefs limited to the domain that holds `kind` names. */
function renameInDomain(text, kind, home, oldName, newName) {
  let count = 0;
  const fn = t => {
    const res = renameNameRefs(t, oldName, newName);
    count += res.count;
    return res.text;
  };
  // Region "Depends on" names regions outside its scopes too.
  const out = kind === 'group'
    ? mapScopedText(text, null, fn, home)
    : mapScopedText(text, fn, null, home ?? 'task');
  return { text: out, count };
}

/** Number of expression fields that reference name. */
export function countNameRefFields(model, kind, name) {
  return nameRefFields(model, kind)
    .filter(([obj, key, home]) => renameInDomain(obj[key], kind, home, name, name).count > 0).length;
}

/** Rewrite name references in place; returns the number of fields changed. */
export function rewriteNameRefs(model, kind, oldName, newName) {
  let fields = 0;
  for (const [obj, key, home] of nameRefFields(model, kind)) {
    const { text, count } = renameInDomain(obj[key], kind, home, oldName, newName);
    if (count) {
      obj[key] = text;
      fields++;
    }
  }
  return fields;
}

// ---------------------------------------------------------------------------
// Quoted "Name" references to task / item rows. kind is 'tasks' or 'items'.
// ---------------------------------------------------------------------------

/**
 * [object, key, map] for every field that can hold a quoted name of `kind`.
 * map(text, fn) applies fn to the parts of text in that name domain, the way
 * export resolves them (yaml_export resolveScopedNameRefs, clicker targets).
 */
function quotedRefFields(model, kind) {
  const scoped = home => kind === 'tasks'
    ? (text, fn) => mapScopedText(text, fn, null, home)
    : (text, fn) => mapScopedText(text, null, fn, home);
  const whole = (text, fn) => (text ? fn(text) : text);
  const out = [];
  for (const t of model.tasks) out.push([t, 'prereq', scoped('task')], [t, 'itemPrereq', scoped('item')]);
  out.push([model, 'goalTasks', scoped('task')]);
  for (const r of model.regions) out.push([r, 'prereq', scoped(null)]);
  // A renewable currency is a bare item name, so it is renamed as if quoted.
  const bare = (text, fn) => (text ? fn(`"${text}"`).slice(1, -1) : text);
  if (kind === 'items') for (const t of model.tasks) out.push([t, 'cost', whole], [t, 'renewableCurrency', bare]);
  else for (const it of model.items) out.push([it, 'clickerTarget', whole]);
  return out;
}

function renameQuoted(text, fn, oldName, newName) {
  let count = 0;
  const out = fn(text, t => t.replace(/"([^"]*)"/g, (w, name) => {
    if (name !== oldName) return w;
    count++;
    return `"${newName}"`;
  }));
  return { text: out, count };
}

/**
 * Old and new reference names when renaming row i from oldRaw is a rename that
 * quoted references follow, else null: the row was the one "oldName" resolves
 * to (first match) and no other row already answers to the new name.
 */
function rowRenameNames(model, kind, i, oldRaw) {
  const rows = model[kind];
  const oldName = pyStrip(oldRaw);
  const newName = pyStrip(rows[i]?.name ?? '');
  if (!oldName || !newName || oldName === newName || newName.includes('"')) return null;
  if (rows.some((r, k) => k < i && pyStrip(r.name) === oldName)) return null;
  if (rows.some((r, k) => k !== i && pyStrip(r.name) === newName)) return null;
  return { oldName, newName };
}

/** Number of fields with quoted references that renaming row i from oldRaw would update. */
export function countRowRenameRefs(model, kind, i, oldRaw) {
  const names = rowRenameNames(model, kind, i, oldRaw);
  if (!names) return 0;
  return quotedRefFields(model, kind)
    .filter(([obj, key, fn]) => renameQuoted(obj[key], fn, names.oldName, names.oldName).count > 0).length;
}

/** Point quoted references at row i's new name; returns the number of fields changed. */
export function rewriteRowRenameRefs(model, kind, i, oldRaw) {
  const names = rowRenameNames(model, kind, i, oldRaw);
  if (!names) return 0;
  let fields = 0;
  for (const [obj, key, fn] of quotedRefFields(model, kind)) {
    const { text, count } = renameQuoted(obj[key], fn, names.oldName, names.newName);
    if (count) {
      obj[key] = text;
      fields++;
    }
  }
  return fields;
}

/**
 * v1.1 F10: swap editor rows i and j of model.tasks, model.items,
 * model.regions or model.progGroups (row state
 * such as filler, consumable and saved values moves with the row). With
 * updateRefs, index references follow: task prereqs and goal tasks for tasks,
 * item prereqs and costs for items. `prev` is relative and never remapped.
 * Indices here are editor rows; rows with an empty name are skipped at export
 * (legacy_client/client.py:2993-2994), which reordering does not change.
 * Regions and item groups are referenced by name, so moving one only changes
 * display order.
 */
export function moveRow(model, kind, i, j, updateRefs = true) {
  const rows = model[kind];
  if (i === j || i < 0 || j < 0 || i >= rows.length || j >= rows.length) return false;
  [rows[i], rows[j]] = [rows[j], rows[i]];
  // Regions and groups are referenced by name, so their order holds no index references.
  if (!updateRefs || kind === 'regions' || kind === 'progGroups') return true;
  const indexMap = rows.map((_, k) => [k + 1]);
  indexMap[i] = [j + 1];
  indexMap[j] = [i + 1];
  remapRowRefs(model, kind, indexMap);
  return true;
}

/**
 * Rewrite every task ('tasks') or item ('items') index reference through a
 * one-to-one indexMap (as in remapPrereqIndices). Returns how many fields changed.
 */
function remapRowRefs(model, kind, indexMap) {
  let changed = 0;
  const set = (obj, key, text) => {
    if (text !== obj[key]) { obj[key] = text; changed++; }
  };
  const prereq = text => remapPrereqIndices(text, indexMap, false);
  // Each field's own domain holds index refs outside task(...) / item(...);
  // a region "Depends on" holds them only inside a scope.
  if (kind === 'tasks') {
    for (const t of model.tasks) {
      set(t, 'prereq', mapScopedText(t.prereq, prereq, null, 'task'));
      set(t, 'itemPrereq', mapScopedText(t.itemPrereq, prereq, null, 'item'));
    }
    set(model, 'goalTasks', mapScopedText(model.goalTasks, prereq, null, 'task'));
    for (const r of model.regions) set(r, 'prereq', mapScopedText(r.prereq, prereq, null));
  } else {
    for (const t of model.tasks) {
      set(t, 'prereq', mapScopedText(t.prereq, null, prereq, 'task'));
      set(t, 'itemPrereq', mapScopedText(t.itemPrereq, null, prereq, 'item'));
      set(t, 'cost', remapCostIndices(t.cost, indexMap));
    }
    set(model, 'goalTasks', mapScopedText(model.goalTasks, null, prereq, 'task'));
    for (const r of model.regions) set(r, 'prereq', mapScopedText(r.prereq, null, prereq));
  }
  return changed;
}

/** Number of expressions that reference task / item row i (0-based) by index. */
export function countRowRefs(model, kind, i) {
  const rows = model[kind];
  if (i < 0 || i >= rows.length) return 0;
  const indexMap = rows.map((_, k) => [k + 1]);
  indexMap[i] = [0];
  // Count on a scratch copy of the referencing fields so the model is untouched.
  const scratch = {
    tasks: model.tasks.map(t => ({ prereq: t.prereq, itemPrereq: t.itemPrereq, cost: t.cost })),
    regions: model.regions.map(r => ({ prereq: r.prereq })),
    goalTasks: model.goalTasks,
  };
  return remapRowRefs(scratch, kind, indexMap);
}

/**
 * Remove task / item row i. With updateRefs, references to later rows shift
 * down one and references to the removed row become index 0, which fails
 * export ("out of range") instead of silently pointing at the next row.
 */
export function removeRow(model, kind, i, updateRefs = true) {
  const rows = model[kind];
  if (i < 0 || i >= rows.length) return false;
  const indexMap = rows.map((_, k) => [k < i ? k + 1 : k]);
  indexMap[i] = [0];
  rows.splice(i, 1);
  if (updateRefs) remapRowRefs(model, kind, indexMap);
  return true;
}

/** _commit_region_pct: clamp to 0-100, keep the old value when not a number. */
export function commitRegionPct(region, raw) {
  try {
    region.pct = Math.max(0, Math.min(100, pyInt(raw)));
  } catch (_) { /* keep */ }
  return region.pct;
}
