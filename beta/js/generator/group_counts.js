// Count badge next to every region and item group name: how many tasks or items it
// holds, or "kept/total" when only some are picked per seed. The badges are filled
// in place on every edit, so the panels do not need a redraw.
import { h } from '../shared/dom.js';
import { groupingCounts } from './model.js';

const WHAT = { regions: ['task', 'tasks'], progGroups: ['item', 'items'] };
const plural = (n, [one, many]) => `${n} ${n === 1 ? one : many}`;

/** Empty badge for a name; syncCountBadges fills it in. kind is 'regions' or 'progGroups'. */
export function countBadge(kind, name) {
  return h('span', { className: 'group-count', dataset: { countKind: kind, countName: name } });
}

function describe(kind, { random, keep, own, nested }) {
  const what = WHAT[kind];
  const total = plural(own, what);
  if (random && keep === null) return `${total}; enter how many to keep per seed as N or N%.`;
  if (random && keep > own) return `Keeps ${keep} per seed but only has ${total}.`;
  if (random) return `Keeps ${keep} of ${total} per seed.`;
  if (nested) return `${total} here plus ${nested} in subgroups.`;
  return `${total}.`;
}

/** Refresh every badge under root. */
export function syncCountBadges(root, model) {
  const badges = root.querySelectorAll('.group-count');
  if (!badges.length) return;
  const counts = groupingCounts(model);
  for (const badge of badges) {
    const { countKind: kind, countName: name } = badge.dataset;
    const count = counts[kind].get(name);
    if (!count) continue;
    const { random, keep, own, nested } = count;
    badge.textContent = random ? `${keep ?? '?'}/${own}` : String(own + nested);
    badge.title = describe(kind, count);
    badge.classList.toggle('warning-text', random && (keep === null || keep > own));
  }
}
