from __future__ import annotations

import logging
import math as _math
import re as _re
from typing import Any, Dict, List, Tuple

from BaseClasses import Item, ItemClassification, Region
from worlds.AutoWorld import WebWorld, World

from worlds.LauncherComponents import Component, Type, components, launch_subprocess

from .items import (
    ITEM_NAME_TO_ID,
    MAX_TASKS,
    BASE_ITEM_ID,
    BASE_TOKEN_ID,
    TaskipelagoItem,
    get_item_classification,
    build_item_editor_rows,
    expand_rows,
    pad_or_trim_names,
)
from .locations import (
    LOCATION_NAME_TO_ID,
    BASE_COMPLETE_LOC_ID,
    BASE_REWARD_LOC_ID,
    TaskipelagoLocation,
)
from .clicker import (
    drop_manual_targets,
    parse_region_flags, parse_region_rates, parse_target_specs, parse_task_activations,
    parse_task_flags, parse_task_renewable,
    parse_value_expr, remap_spec_tasks, live_constants_used,
)
from .options import TaskipelagoOptions, MAX_TASK_DESCRIPTION_LEN
from .prereq_parser import (
    collect_leaves, collect_group_refs, collect_group_count_refs,
    collect_region_refs, collect_region_abs_refs,
    collect_cost_groups_per_branch,
    eval_node, parse_prereq, parse_cost_expr, resolve_ast_refs, Node,
    has_seq_flag, ast_to_text, RESERVED_WORDS, RESERVED_NAMES,
    has_scoped, map_scoped_text,
)
from .rules import set_rules as _set_rules
from .disable import OPTION_LISTS as _DISABLE_LISTS, apply_disabled
from .randomize import (
    parse_pick, resolve_pick, normalize_group_type, goal_minimal_sets,
    remap_int_tokens, remap_goal_ast, cost_indices_to_names,
)


class TaskipelagoWeb(WebWorld):
    game = "Taskipelago"


class TaskipelagoWorld(World):
    """
    Taskipelago: a manual-task multiworld game where players complete real-world
    tasks to send items to their multiworld allies.
    """

    game = "Taskipelago"
    web = TaskipelagoWeb()
    options_dataclass = TaskipelagoOptions

    # Static fallbacks used before any generation (e.g. server startup, data package requests).
    item_name_to_id: Dict[str, int] = ITEM_NAME_TO_ID
    location_name_to_id: Dict[str, int] = LOCATION_NAME_TO_ID

    # --- Per-generation state (set in generate_early) ---
    _tasks: List[str]
    _rewards: List[str]
    _reward_types: List[str]
    _item_consumable: List[bool]
    _raw_prereqs: List[str]
    _parsed_prereqs: List[Node | None]
    _raw_reward_prereqs: List[str]
    _parsed_reward_prereqs: List[Node | None]
    _raw_costs: List[str]
    _parsed_costs: List[Node | None]
    _task_cost_reqs: List[List[list]]  # per-task cost branches (OR of ANDs); see stage 12
    _forced_progression_rewards: set
    _lock_prereqs: bool
    _reward_location_names: List[str]
    _complete_location_names: List[str]
    _reward_item_names: List[str]
    _token_item_names: List[str]
    _death_link_pool: List[str]
    _death_link_weights: List[float]
    _death_link_amnesty: int
    _hide_unreachable_tasks: bool
    _progressive_groups: List[str]
    _reward_to_group: List[str]
    _group_to_reward_indices: Dict[str, List[int]]
    _task_progressive_reqs: List[List[Tuple[str, int]]]
    _group_item_display_names: Dict[str, List[str]]
    _group_parent: Dict[str, str]
    _regions: List[str]
    _region_default_pcts: Dict[str, int]
    _region_parent: Dict[str, str]
    _clicker_mode: bool
    _clicker_activations: List[int]
    _clicker_manual: List[bool]
    _clicker_auto_complete: List[bool]
    _clicker_renewable: "List[Tuple[str, int] | None]"
    _clicker_production: List[List[dict]]
    _clicker_click_power: List[List[dict]]
    _clicker_production_mult: List[List[dict]]
    _clicker_click_mult: List[List[dict]]
    _clicker_offline_mult: List[List[dict]]
    _clicker_distributed: Dict[str, bool]
    _clicker_distribute_global: bool
    _clicker_offline_progress: bool
    _clicker_offline_rate: Any
    _clicker_region_offline_rate: Dict[str, Any]
    _clicker_offline_cap_hours: int
    _task_region: List[str]
    _task_descriptions: List[str]
    _task_region_reqs: List[List[dict]]
    _region_to_task_indices: Dict[str, List[int]]
    _region_token_names: Dict[str, List[str]]
    _region_prereq_text: Dict[str, str]
    _region_prereq_exprs: Dict[str, str]
    _region_prereq_reqs: Dict[str, List[dict]]
    _parsed_region_prereqs: Dict[str, Node | None]
    _consumable_groups: Dict[str, List[int]]   # name -> [0-based item indices]

    def generate_early(self) -> None:
        import sys as _sys

        # Disabled regions / item groups: rewrite the option lists as if their
        # content had never been written, before anything else reads them.
        _pruned = apply_disabled({
            _k: list(getattr(self.options, _k).value or []) for _k in _DISABLE_LISTS
        })
        if _pruned is not None:
            for _k, _v in _pruned.items():
                getattr(self.options, _k).value = _v

        if not any(str(x).strip() for x in list(self.options.goal_tasks.value or [])):
            logging.info("Taskipelago goal_tasks array empty, default goal: Complete All Tasks")

        # ------------------------------------------------------------------ #
        # 1. Read raw option lists (pre-expansion, editor-indexed)            #
        # ------------------------------------------------------------------ #
        tasks_raw = [str(t).strip() for t in self.options.tasks.value if str(t).strip()]
        items_raw_input = [str(r).strip() for r in self.options.items.value]

        item_types_raw = [str(x).strip() for x in self.options.item_types.value]
        item_fillers_raw = [str(x).strip() for x in (self.options.item_fillers.value or [])]
        item_consumable_raw = [str(x).strip() for x in (self.options.item_consumable.value or [])]
        item_count_raw = [str(x).strip() for x in (self.options.item_count.value or [])]
        item_early_raw = [str(x).strip() for x in (self.options.item_early.value or [])]
        task_count_raw = [str(x).strip() for x in (self.options.task_count.value or [])]
        task_cost_raw = [str(x).strip() for x in (self.options.task_cost.value or [])]

        # Tasclickpelago: per-row clicker lists, all optional (see clicker.py).
        clicker_mode = bool(self.options.clicker_mode)
        task_activations_raw = [str(x).strip() for x in (self.options.task_activations.value or [])]
        task_manual_raw = [str(x).strip() for x in (self.options.task_manual.value or [])]
        task_auto_complete_raw = [str(x).strip() for x in (self.options.task_auto_complete.value or [])]
        task_renewable_raw = [str(x).strip() for x in (self.options.task_renewable.value or [])]
        item_production_raw = [str(x).strip() for x in (self.options.item_production.value or [])]
        item_click_power_raw = [str(x).strip() for x in (self.options.item_click_power.value or [])]
        item_production_mult_raw = [str(x).strip() for x in (self.options.item_production_mult.value or [])]
        item_click_mult_raw = [str(x).strip() for x in (self.options.item_click_mult.value or [])]
        item_offline_mult_raw = [str(x).strip() for x in (self.options.item_offline_mult.value or [])]
        if clicker_mode and bool(self.options.bingo_mode):
            raise Exception(
                "Taskipelago: clicker_mode and bingo_mode cannot both be enabled; "
                "they both take over the task pane."
            )

        if not tasks_raw:
            raise Exception("Taskipelago: tasks list is empty.")

        # Randomization options (all optional, parallel to regions / item groups).
        # When none is configured, generation follows the exact pre-randomization path.
        _opt_regions = [str(g).strip() for g in (self.options.regions.value or []) if str(g).strip()]
        _opt_groups = [str(g).strip() for g in (self.options.progressive_groups.value or []) if str(g).strip()]
        _rrp = [str(x).strip() for x in (self.options.region_random_pick.value or [])]
        region_picks: Dict[str, Tuple[int, bool]] = {}
        for _ri, _rname in enumerate(_opt_regions):
            _pk = parse_pick(_rrp[_ri] if _ri < len(_rrp) else "", f"region '{_rname}'")
            if _pk is not None:
                region_picks[_rname] = _pk
        _rro = [str(x).strip() for x in (self.options.region_random_order.value or [])]
        region_random_order: Dict[str, bool] = {
            _rname: (_rro[_ri].lower() == "true" if _ri < len(_rro) else False)
            for _ri, _rname in enumerate(_opt_regions)
        }
        # A subregion inherits Shuffle order from its parent. region_parent is validated
        # in section 7; here only a valid parent with order on matters.
        _rpar = [str(x).strip() for x in (self.options.region_parent.value or [])]
        for _ri, _rname in enumerate(_opt_regions):
            _p = _rpar[_ri] if _ri < len(_rpar) else ""
            if _p and _p != _rname and region_random_order.get(_p):
                region_random_order[_rname] = True
        # Shuffle-only regions (order on, no pick) are randomized regions that keep everything.
        _shuffle_only = {r for r, on in region_random_order.items() if on and r not in region_picks}
        for _rname in _shuffle_only:
            region_picks[_rname] = (100, True)
        _gt_raw = [str(x).strip() for x in (self.options.group_types.value or [])]
        group_types: Dict[str, str] = {
            g: normalize_group_type(_gt_raw[gi] if gi < len(_gt_raw) else "")
            for gi, g in enumerate(_opt_groups)
        }
        _grp_raw = [str(x).strip() for x in (self.options.group_random_pick.value or [])]
        group_picks: Dict[str, Tuple[int, bool]] = {}
        for _gi, _gname in enumerate(_opt_groups):
            if group_types[_gname] != "random-choice":
                continue
            _pk = parse_pick(_grp_raw[_gi] if _gi < len(_grp_raw) else "", f"item group '{_gname}'")
            if _pk is not None:
                group_picks[_gname] = _pk
        randomize_on = bool(region_picks or group_picks)

        # Duplicate name validation
        _task_name_seen: set = set()
        _task_name_dups: set = set()
        for _tn in tasks_raw:
            if _tn in _task_name_seen:
                _task_name_dups.add(_tn)
            _task_name_seen.add(_tn)
        if _task_name_dups:
            raise Exception(
                "Taskipelago: duplicate task names found (use the count field for multiple copies): "
                + ", ".join(repr(n) for n in sorted(_task_name_dups))
            )

        _item_name_seen: set = set()
        _item_name_dups: set = set()
        for _i, _in in enumerate(items_raw_input):
            _is_filler_item = _i < len(item_fillers_raw) and item_fillers_raw[_i].lower() == "true"
            if not _in or _is_filler_item:
                continue
            if _in in _item_name_seen:
                _item_name_dups.add(_in)
            else:
                _item_name_seen.add(_in)
        if _item_name_dups:
            raise Exception(
                "Taskipelago: duplicate item names found (use the count field for multiple copies): "
                + ", ".join(repr(n) for n in sorted(_item_name_dups))
            )
        for _in in items_raw_input:
            if _in.strip().lower() in RESERVED_NAMES:
                raise Exception(
                    f"Taskipelago: item name '{_in}' is a reserved word."
                )

        n_editor_tasks = len(tasks_raw)
        n_editor_items = len(items_raw_input)

        if n_editor_tasks > MAX_TASKS:
            raise Exception(
                f"Taskipelago: too many tasks ({n_editor_tasks}). Max is {MAX_TASKS}."
            )

        def _parse_count(s: str) -> int:
            try:
                return max(1, int(s)) if s else 1
            except ValueError:
                return 1

        # Parse per-editor-row counts
        task_counts_editor = [
            _parse_count(task_count_raw[i] if i < len(task_count_raw) else "")
            for i in range(n_editor_tasks)
        ]

        _n_yaml_tasks_expected = sum(task_counts_editor)

        # Items are an independent editor list from tasks (their own rows/counts);
        # only the summed totals need to match, so this is built without regard
        # to n_editor_tasks.
        items_raw_editor, item_types_editor, item_consumable_editor, item_counts_editor, item_fillers_editor = (
            build_item_editor_rows(
                items_raw_input, item_types_raw, item_consumable_raw, item_count_raw, item_fillers_raw
            )
        )
        _n_defined_expanded = sum(item_counts_editor)

        # Warn using expanded counts, not editor slot counts (final counts when randomized)
        if not randomize_on and _n_defined_expanded != _n_yaml_tasks_expected:
            print(
                f"[Taskipelago] WARNING: Unbalanced item and task counts can lead to generation failures. "
                f"Tasks: {_n_yaml_tasks_expected}, Items: {_n_defined_expanded}.",
                file=_sys.stderr,
            )

        # ------------------------------------------------------------------ #
        # 2. Build editor -> YAML index mappings                              #
        # ------------------------------------------------------------------ #
        # editor_to_yaml_task[i] = list of 0-based YAML indices for editor task i
        editor_to_yaml_task: List[List[int]] = []
        for i, count in enumerate(task_counts_editor):
            start = sum(task_counts_editor[:i])
            editor_to_yaml_task.append(list(range(start, start + count)))

        # editor_to_yaml_item[i] = list of 0-based YAML indices for editor item i
        editor_to_yaml_item: List[List[int]] = []
        for i, count in enumerate(item_counts_editor):
            start = sum(item_counts_editor[:i])
            editor_to_yaml_item.append(list(range(start, start + count)))

        n_yaml_tasks = sum(task_counts_editor)
        n_yaml_items = sum(item_counts_editor)

        # goal_tasks numbers editor rows, like task_prereqs (the generator
        # validates and renumbers it that way), so it is translated to YAML
        # indices here: a row with Count > 1 means every copy. Names resolve
        # against the editor rows first so digits inside them are not touched.
        raw_goal_yaml = ", ".join(
            str(x).strip() for x in list(self.options.goal_tasks.value or []) if str(x).strip()
        )
        # An item(...) scope holds an ordinary item prereq, translated the way item
        # prereqs are; its quoted item names resolve in step 5.
        if raw_goal_yaml:
            _goal_name_errs: List[str] = []

            def _goal_task_names(_t: str) -> str:
                _res, _errs = _resolve_quoted_names(_resolve_quoted_copy_names(_t, tasks_raw), tasks_raw)
                _goal_name_errs.extend(_errs)
                return _res

            raw_goal_yaml = map_scoped_text(raw_goal_yaml, task_fn=_goal_task_names, home="task")
            if _goal_name_errs:
                raise Exception(
                    "Taskipelago: goal_tasks references unknown task name(s): " + "; ".join(_goal_name_errs)
                )
            raw_goal_yaml = map_scoped_text(
                raw_goal_yaml,
                task_fn=lambda _t: _translate_prereq_indices(_t, editor_to_yaml_task, and_multi=True),
                item_fn=lambda _t: _translate_prereq_indices(
                    _resolve_quoted_copy_names(_t, items_raw_editor), editor_to_yaml_item, and_multi=False),
                home="task",
            )

        if n_yaml_tasks > MAX_TASKS:
            raise Exception(
                f"Taskipelago: expanded task count ({n_yaml_tasks}) exceeds maximum ({MAX_TASKS}). "
                f"Reduce task counts."
            )

        # ------------------------------------------------------------------ #
        # 3. Expand all parallel lists to YAML size                          #
        # ------------------------------------------------------------------ #
        tasks: List[str] = expand_rows(tasks_raw, task_counts_editor)

        items_raw = expand_rows(items_raw_editor, item_counts_editor)
        item_types = expand_rows(item_types_editor, item_counts_editor)
        item_consumable = expand_rows(item_consumable_editor, item_counts_editor)
        item_fillers = expand_rows(item_fillers_editor, item_counts_editor)
        item_early_editor = [
            i < len(item_early_raw) and item_early_raw[i].lower() == "true"
            for i in range(len(item_counts_editor))
        ]
        item_early = expand_rows(item_early_editor, item_counts_editor)
        # Unpadded copies: randomized selection draws from these and pads afterwards.
        items_full = list(items_raw)
        item_types_full = list(item_types)
        item_consumable_full = list(item_consumable)
        item_fillers_full = list(item_fillers)
        item_early_full = list(item_early)

        # Pad/trim items to n_yaml_tasks
        items_raw = pad_or_trim_names(items_raw, n_yaml_tasks)
        if len(item_types) < n_yaml_tasks:
            item_types += ["junk"] * (n_yaml_tasks - len(item_types))
        item_types = item_types[:n_yaml_tasks]
        if len(item_consumable) < n_yaml_tasks:
            item_consumable += [False] * (n_yaml_tasks - len(item_consumable))
        item_consumable = item_consumable[:n_yaml_tasks]
        # Padding entries are random filler flavor text (pad_or_trim_names).
        if len(item_fillers) < n_yaml_tasks:
            item_fillers += [True] * (n_yaml_tasks - len(item_fillers))
        item_fillers = item_fillers[:n_yaml_tasks]
        item_early = (item_early + [False] * n_yaml_tasks)[:n_yaml_tasks]
        rewards = list(items_raw)

        n = n_yaml_tasks

        # ------------------------------------------------------------------ #
        # 4. Translate editor-indexed prereq/cost strings to YAML indices    #
        # ------------------------------------------------------------------ #
        raw_task_prereqs_editor = [
            str(x).strip() for x in list(self.options.task_prereqs.value or [])
        ]
        if len(raw_task_prereqs_editor) < n_editor_tasks:
            raw_task_prereqs_editor += [""] * (n_editor_tasks - len(raw_task_prereqs_editor))
        raw_task_prereqs_editor = raw_task_prereqs_editor[:n_editor_tasks]

        raw_item_prereqs_editor = [
            str(x).strip() for x in list(self.options.item_prereqs.value or [])
        ]
        if len(raw_item_prereqs_editor) < n_editor_tasks:
            raw_item_prereqs_editor += [""] * (n_editor_tasks - len(raw_item_prereqs_editor))
        raw_item_prereqs_editor = raw_item_prereqs_editor[:n_editor_tasks]

        task_region_editor = [
            str(x).strip() for x in (self.options.task_region.value or [])
        ]
        if len(task_region_editor) < n_editor_tasks:
            task_region_editor += [""] * (n_editor_tasks - len(task_region_editor))
        task_region_editor = task_region_editor[:n_editor_tasks]

        task_cost_editor = [
            str(x).strip() for x in task_cost_raw
        ]
        if len(task_cost_editor) < n_editor_tasks:
            task_cost_editor += [""] * (n_editor_tasks - len(task_cost_editor))
        task_cost_editor = task_cost_editor[:n_editor_tasks]

        task_description_editor = [
            str(x).strip()[:MAX_TASK_DESCRIPTION_LEN] for x in (self.options.task_description.value or [])
        ]
        if len(task_description_editor) < n_editor_tasks:
            task_description_editor += [""] * (n_editor_tasks - len(task_description_editor))
        task_description_editor = task_description_editor[:n_editor_tasks]

        task_priority_raw = [str(x).strip() for x in (self.options.task_priority.value or [])]
        task_priority_editor = [
            (i < len(task_priority_raw) and task_priority_raw[i].lower() == "true")
            for i in range(n_editor_tasks)
        ]

        # Expand parallel task lists by count, translating indices in prereq strings
        raw_prereqs_input: List[str] = []
        raw_reward_prereqs_input: List[str] = []
        raw_task_region: List[str] = []
        raw_task_description: List[str] = []
        raw_costs_input: List[str] = []
        raw_task_priority: List[bool] = []
        # task_seq_prev_idx[j] = 0-based YAML index of the previous duplicate copy
        # of the same task, or None if j is the first copy (or count == 1).
        # Used to resolve the "sequential" keyword at generation time.
        task_seq_prev_idx: List[int | None] = []

        # Editor -> YAML index translation, per domain. A task(...) / item(...)
        # scope inside any prereq field translates as that domain.
        def _tr_task(_t: str) -> str:
            return _translate_prereq_indices(_t, editor_to_yaml_task, and_multi=True)

        def _tr_item(_t: str) -> str:
            return _translate_prereq_indices(
                _resolve_quoted_copy_names(_t, items_raw_editor), editor_to_yaml_item, and_multi=False
            )

        for i in range(n_editor_tasks):
            count = task_counts_editor[i]
            # Translate prereq indices from editor space to YAML space
            translated_tp = map_scoped_text(
                raw_task_prereqs_editor[i], task_fn=_tr_task, item_fn=_tr_item, home="task"
            )
            translated_ip = map_scoped_text(
                raw_item_prereqs_editor[i], task_fn=_tr_task, item_fn=_tr_item, home="item"
            )
            yaml_idxs = editor_to_yaml_task[i]
            for c in range(count):
                raw_prereqs_input.append(translated_tp)
                raw_reward_prereqs_input.append(translated_ip)
                raw_task_region.append(task_region_editor[i])
                raw_task_description.append(task_description_editor[i])
                raw_costs_input.append(task_cost_editor[i])
                raw_task_priority.append(task_priority_editor[i])
                task_seq_prev_idx.append(yaml_idxs[c - 1] if c > 0 else None)

        # Region "Depends on" expressions. The task(...) / item(...) contents are
        # ordinary task / item prereq expressions, so their indices translate out
        # of editor space exactly the way a task's own prereqs do; everything
        # outside a wrapper (region names) is left untouched.
        _region_prereqs_editor = [str(x).strip() for x in (self.options.region_prereqs.value or [])]
        if len(_region_prereqs_editor) < len(_opt_regions):
            _region_prereqs_editor += [""] * (len(_opt_regions) - len(_region_prereqs_editor))
        region_prereqs_input: Dict[str, str] = {
            _rname: map_scoped_text(_region_prereqs_editor[_ri], task_fn=_tr_task, item_fn=_tr_item)
            for _ri, _rname in enumerate(_opt_regions)
        }

        # ------------------------------------------------------------------ #
        # 5. Resolve quoted names in task/item prereqs                       #
        # ------------------------------------------------------------------ #
        # Quoted names resolve against the list of their own scope: task names
        # outside / inside task(...), item names inside item(...) (and outside, in
        # item prereqs).
        _item_name_list = items_full if randomize_on else items_raw
        _scope_name_errs: List[str] = []

        def _names_in(_names: list):
            def _fn(_t: str) -> str:
                _res, _errs = _resolve_quoted_names(_t, _names)
                _scope_name_errs.extend(_errs)
                return _res
            return _fn

        # Quoted task name references in task prereqs
        for _j, _txt in enumerate(raw_prereqs_input):
            _scope_name_errs.clear()
            _resolved = map_scoped_text(_txt, task_fn=_names_in(tasks),
                                        item_fn=_names_in(_item_name_list), home="task")
            if _scope_name_errs:
                raise Exception(
                    f"Taskipelago: task prereq for task {_j + 1} references unknown task or item name(s): "
                    + "; ".join(_scope_name_errs)
                )
            raw_prereqs_input[_j] = _resolved

        # Quoted item name references in item prereqs
        for _j, _txt in enumerate(raw_reward_prereqs_input):
            _scope_name_errs.clear()
            _resolved = map_scoped_text(_txt, task_fn=_names_in(tasks),
                                        item_fn=_names_in(_item_name_list), home="item")
            if _scope_name_errs:
                raise Exception(
                    f"Taskipelago: item prereq for task {_j + 1} references unknown item or task name(s): "
                    + "; ".join(_scope_name_errs)
                )
            raw_reward_prereqs_input[_j] = _resolved

        # Quoted item names inside the goal's item(...) scopes
        if raw_goal_yaml:
            _scope_name_errs.clear()
            raw_goal_yaml = map_scoped_text(raw_goal_yaml, item_fn=_names_in(_item_name_list), home="task")
            if _scope_name_errs:
                raise Exception(
                    "Taskipelago: goal_tasks references unknown item name(s): " + "; ".join(_scope_name_errs)
                )

        # Quoted task / item names inside a region's task(...) / item(...) wrappers
        _region_name_errors: List[str] = []

        def _region_quoted(_txt: str, _names: list) -> str:
            _res, _errs = _resolve_quoted_names(_txt, _names)
            _region_name_errors.extend(_errs)
            return _res

        for _rname in list(region_prereqs_input):
            _region_name_errors.clear()
            region_prereqs_input[_rname] = map_scoped_text(
                region_prereqs_input[_rname],
                task_fn=lambda _t: _region_quoted(_t, tasks),
                item_fn=lambda _t: _region_quoted(
                    _t, items_full if randomize_on else items_raw),
            )
            if _region_name_errors:
                raise Exception(
                    f"Taskipelago: region '{_rname}' depends on unknown task or item name(s): "
                    + "; ".join(_region_name_errors)
                )

        # ------------------------------------------------------------------ #
        # 5c. Tasclickpelago: activations, production and multipliers         #
        # ------------------------------------------------------------------ #
        # Parsed here so task targets resolve against the pre-randomization
        # task list; 5b renumbers them with the same map as the prereqs.
        _clicker_region_names = set(_opt_regions)

        clicker_activations = expand_rows(
            parse_task_activations(task_activations_raw, n_editor_tasks, n),
            task_counts_editor,
        )
        # A manual task is an ordinary task even in clicker mode: no clicking,
        # no production, and the client renders it as a normal task row.
        clicker_manual = expand_rows(
            parse_task_flags(task_manual_raw, n_editor_tasks, "task_manual"),
            task_counts_editor,
        )
        # Off by default: a full task waits for the player to press Complete.
        clicker_auto_complete = expand_rows(
            parse_task_flags(task_auto_complete_raw, n_editor_tasks, "task_auto_complete"),
            task_counts_editor,
        )
        # (currency, amount) per task, or None. Only meaningful in clicker mode.
        clicker_renewable = expand_rows(
            parse_task_renewable(task_renewable_raw, n_editor_tasks),
            task_counts_editor,
        ) if clicker_mode else [None] * len(clicker_auto_complete)

        def _clicker_specs(raw: List[str], label: str, **kw) -> List[List[dict]]:
            rows = [
                parse_target_specs(
                    raw[i] if i < len(raw) else "", label, f"item {i + 1}",
                    task_names=tasks, region_names=_clicker_region_names, n_tasks=n,
                    **kw,
                )
                for i in range(n_editor_items)
            ]
            return expand_rows(rows, item_counts_editor)

        # Every grant kind but "unlock only" carries a target, so all five parse
        # through the same '<target>-<value>' grammar. The three that used to be
        # slot-wide keep reading an untargeted value as '*' (bare_ok), so an
        # older YAML means exactly what it meant before.
        clicker_production_full = _clicker_specs(
            item_production_raw, "item_production", strictly_positive=True)
        clicker_offline_mult_full = _clicker_specs(
            item_offline_mult_raw, "item_offline_mult", strictly_positive=True)
        clicker_click_power_full = _clicker_specs(
            item_click_power_raw, "item_click_power", strictly_positive=False,
            minimum=0.0, allow_cps=False, bare_ok=True)
        clicker_production_mult_full = _clicker_specs(
            item_production_mult_raw, "item_production_mult", strictly_positive=True,
            round_2dp=True, bare_ok=True)
        clicker_click_mult_full = _clicker_specs(
            item_click_mult_raw, "item_click_mult", strictly_positive=True,
            round_2dp=True, allow_cps=False, bare_ok=True)

        # ------------------------------------------------------------------ #
        # 5b. Randomized selection and renumbering                           #
        # ------------------------------------------------------------------ #
        # Expanded (unpadded) item group per YAML item; step 8 uses the selected copy.
        raw_ipg_editor = [str(x).strip() for x in (self.options.item_progressive_group.value or [])]
        if len(raw_ipg_editor) < n_editor_items:
            raw_ipg_editor += [""] * (n_editor_items - len(raw_ipg_editor))
        raw_ipg_editor = raw_ipg_editor[:n_editor_items]
        item_group_selected: List[str] | None = None
        goal_text_override: str | None = None

        if randomize_on:
            item_group_full: List[str] = expand_rows(raw_ipg_editor, item_counts_editor)
            _region_names_set = set(_opt_regions)
            _group_names_set = set(_opt_groups)

            def _rand_region(j: int) -> str:
                r = raw_task_region[j]
                return r if r in region_picks else ""

            def _drop_region(j: int) -> str:
                # Regions that may drop tasks; shuffle-only regions keep every task, so their
                # tasks stay individually referenceable ('prev'/'sequential' resolve before the shuffle).
                r = _rand_region(j)
                return "" if r in _shuffle_only else r

            _n_item_range = max(n, len(items_full))
            # task(...) / item(...) scopes inside task prereqs, item prereqs and the goal.
            _field_scopes_pre = _prereq_scopes(n, _n_item_range, _region_names_set, _group_names_set)

            def _check_scoped_items(_ast, _home: str, _who: str) -> None:
                if _home == "item":
                    return  # item prereqs check every item leaf below
                for _leaf in collect_leaves(_ast, "item", _home):
                    _g = item_group_full[_leaf] if _leaf < len(item_group_full) else ""
                    if _g and group_types.get(_g) == "random-choice":
                        raise Exception(
                            f"Taskipelago: {_who} references item {_leaf + 1} inside "
                            f"random-choice group '{_g}'. Reference the group instead."
                        )

            # Forbidden refs, checked against the original YAML indices.
            for _j, _txt in enumerate(raw_prereqs_input):
                if not _txt:
                    continue
                _ast = parse_prereq(_txt, n, _j, "task prereq", known_regions=_region_names_set,
                                    scoped_domains=_field_scopes_pre)
                if _ast is None:
                    continue
                _check_scoped_items(_ast, "task", f"task {_j + 1} task prereq")
                if has_seq_flag(_ast) and _drop_region(_j):
                    raise Exception(
                        f"Taskipelago: task {_j + 1} uses 'sequential' inside randomized region "
                        f"'{_drop_region(_j)}'."
                    )
                for _leaf in collect_leaves(_ast, "task"):
                    if _drop_region(_leaf):
                        raise Exception(
                            f"Taskipelago: task {_j + 1} references task {_leaf + 1} inside randomized "
                            f"region '{_drop_region(_leaf)}'. Reference the region as a whole instead."
                        )
            for _j, _txt in enumerate(raw_reward_prereqs_input):
                if not _txt:
                    continue
                _ast = parse_prereq(_txt, _n_item_range, _j, "reward prereq", known_groups=_group_names_set,
                                    n_tasks_const=n, scoped_domains=_field_scopes_pre)
                for _leaf in collect_leaves(_ast, "task", "item"):
                    if _drop_region(_leaf):
                        raise Exception(
                            f"Taskipelago: task {_j + 1} item prereq references task {_leaf + 1} inside "
                            f"randomized region '{_drop_region(_leaf)}'. Reference the region as a whole instead."
                        )
                for _leaf in collect_leaves(_ast, "item"):
                    _g = item_group_full[_leaf] if _leaf < len(item_group_full) else ""
                    if _g and group_types.get(_g) == "random-choice":
                        raise Exception(
                            f"Taskipelago: task {_j + 1} item prereq references item {_leaf + 1} inside "
                            f"random-choice group '{_g}'. Reference the group instead."
                        )
            # The same two checks for a region's task(...) / item(...) scopes.
            _region_scopes_pre = {
                "task": {"n": n, "groups": None, "regions": _region_names_set,
                         "const": n, "label": "region task prereq"},
                "item": {"n": _n_item_range, "groups": _group_names_set, "regions": None,
                         "const": n, "label": "region item prereq"},
            }
            for _rname, _txt in region_prereqs_input.items():
                if not _txt:
                    continue
                _ast = parse_prereq(
                    _txt, 0, 0, "region prereq", known_groups=None,
                    known_regions=_region_names_set, location_label=f"region '{_rname}'",
                    n_tasks_const=n, scoped_domains=_region_scopes_pre,
                )
                for _leaf in collect_leaves(_ast, "task"):
                    if _drop_region(_leaf):
                        raise Exception(
                            f"Taskipelago: region '{_rname}' depends on task {_leaf + 1} inside "
                            f"randomized region '{_drop_region(_leaf)}'. Reference the region as "
                            f"a whole instead."
                        )
                for _leaf in collect_leaves(_ast, "item"):
                    _g = item_group_full[_leaf] if _leaf < len(item_group_full) else ""
                    if _g and group_types.get(_g) == "random-choice":
                        raise Exception(
                            f"Taskipelago: region '{_rname}' depends on item {_leaf + 1} inside "
                            f"random-choice group '{_g}'. Reference the group instead."
                        )

            # Region draws, with one satisfying goal set pinned.
            region_members: Dict[str, List[int]] = {
                r: [j for j in range(n) if raw_task_region[j] == r] for r in region_picks
            }
            region_keep_n: Dict[str, int] = {}
            for _rname in _opt_regions:
                if _rname not in region_picks:
                    continue
                _cnt = len(region_members[_rname])
                region_keep_n[_rname] = resolve_pick(region_picks[_rname], _cnt, f"region '{_rname}'")
                if region_keep_n[_rname] == _cnt and _rname not in _shuffle_only:
                    print(
                        f"[Taskipelago] WARNING: randomized region '{_rname}' keeps all {_cnt} task(s).",
                        file=_sys.stderr,
                    )

            _raw_goal = raw_goal_yaml
            _goal_ast0 = None
            if _raw_goal:
                _goal_errs: List[str] = []

                def _goal_names(_t: str) -> str:
                    _res, _errs = _resolve_quoted_names(_t, tasks)
                    _goal_errs.extend(_errs)
                    return _res

                _goal_res = map_scoped_text(_raw_goal, task_fn=_goal_names, home="task")
                if _goal_errs:
                    raise Exception(
                        "Taskipelago: goal_tasks references unknown task name(s): " + "; ".join(_goal_errs)
                    )
                _goal_ast0 = parse_prereq(_goal_res, n, 0, "goal_tasks", known_regions=_region_names_set,
                                          location_label="goal_tasks", scoped_domains=_field_scopes_pre)
                _check_scoped_items(_goal_ast0, "task", "goal_tasks")

            pinned: set = set()
            if _goal_ast0 is not None and region_picks:
                _feasible = [
                    gs for gs in goal_minimal_sets(_goal_ast0)
                    if all(
                        sum(1 for t in gs if raw_task_region[t] == r) <= region_keep_n[r]
                        for r in region_picks
                    )
                ]
                if not _feasible:
                    raise Exception(
                        "Taskipelago: goal_tasks cannot be satisfied: every way to meet the goal needs "
                        "more tasks from a randomized region than it keeps."
                    )
                _chosen = _feasible[0] if len(_feasible) == 1 else self.random.choice(_feasible)
                pinned = {t for t in _chosen if _rand_region(t)}

            region_kept_order: Dict[str, List[int]] = {}
            for _rname in _opt_regions:
                if _rname not in region_picks:
                    continue
                _members = region_members[_rname]
                _pins = [t for t in _members if t in pinned]
                _rest = [t for t in _members if t not in pinned]
                _kept = _pins + self.random.sample(_rest, region_keep_n[_rname] - len(_pins))
                _kept.sort()
                _order = list(_kept)
                if region_random_order.get(_rname):
                    self.random.shuffle(_order)
                region_kept_order[_rname] = _order
            _kept_sets = {r: set(v) for r, v in region_kept_order.items()}
            _region_iters = {r: iter(v) for r, v in region_kept_order.items()}

            task_order: List[int] = []
            for _j in range(n):
                _r = _rand_region(_j)
                if not _r:
                    task_order.append(_j)
                elif _j in _kept_sets[_r]:
                    task_order.append(next(_region_iters[_r]))
            task_map: Dict[int, int] = {old: new for new, old in enumerate(task_order)}

            # Random-choice item draws; kept items stay in original relative order.
            _dropped_items: set = set()
            for _gname in _opt_groups:
                if _gname not in group_picks:
                    continue
                _members = [k for k, g in enumerate(item_group_full) if g == _gname]
                _keep_n = resolve_pick(group_picks[_gname], len(_members), f"item group '{_gname}'")
                if _keep_n == len(_members):
                    print(
                        f"[Taskipelago] WARNING: random-choice group '{_gname}' keeps all "
                        f"{len(_members)} item(s).",
                        file=_sys.stderr,
                    )
                    continue
                _keep = set(self.random.sample(_members, _keep_n))
                _dropped_items.update(k for k in _members if k not in _keep)
            item_order = [k for k in range(len(items_full)) if k not in _dropped_items]
            item_map: Dict[int, int] = {old: new for new, old in enumerate(item_order)}
            # Refs past the defined items point at padding filler; keep their offset.
            for _k in range(len(items_full), _n_item_range):
                item_map[_k] = len(item_order) + (_k - len(items_full))

            # Rewrite task-level lists into the final order.
            _new_prereqs: List[str] = []
            _new_seq_prev: List[int | None] = []
            for _old in task_order:
                _txt = raw_prereqs_input[_old]
                if _re.search(r'\bprev\b', _txt) and _old < 1:
                    raise Exception(
                        f"Taskipelago: 'prev' used on task {_old + 1} but there is no previous task."
                    )
                _new_prereqs.append(map_scoped_text(
                    _txt,
                    task_fn=lambda _t, _o=_old: remap_int_tokens(_t, task_map, prev_old=_o - 1 if _o > 0 else None),
                    item_fn=lambda _t: remap_int_tokens(_t, item_map),
                    home="task",
                ))
                _sp = task_seq_prev_idx[_old]
                _new_seq_prev.append(task_map[_sp] if _sp is not None and _sp in task_map else None)
            raw_prereqs_input = _new_prereqs
            task_seq_prev_idx = _new_seq_prev
            raw_reward_prereqs_input = [
                map_scoped_text(
                    raw_reward_prereqs_input[_old],
                    task_fn=lambda _t: remap_int_tokens(_t, task_map),
                    item_fn=lambda _t: remap_int_tokens(_t, item_map),
                    home="item",
                )
                for _old in task_order
            ]
            # Region "Depends on": only the task(...) / item(...) contents hold indices.
            for _rname in list(region_prereqs_input):
                try:
                    region_prereqs_input[_rname] = map_scoped_text(
                        region_prereqs_input[_rname],
                        task_fn=lambda _t: remap_int_tokens(_t, task_map),
                        item_fn=lambda _t: remap_int_tokens(_t, item_map),
                    )
                except Exception as _e:
                    raise Exception(f"Taskipelago: region '{_rname}' depends on a task or item "
                                    f"removed by randomization.") from _e
            if _dropped_items:
                raw_costs_input = [
                    cost_indices_to_names(raw_costs_input[_old], rewards) for _old in task_order
                ]
            else:
                raw_costs_input = [raw_costs_input[_old] for _old in task_order]
            tasks = [tasks[_old] for _old in task_order]
            clicker_activations = [clicker_activations[_old] for _old in task_order]
            clicker_manual = [clicker_manual[_old] for _old in task_order]
            clicker_auto_complete = [clicker_auto_complete[_old] for _old in task_order]
            clicker_renewable = [clicker_renewable[_old] for _old in task_order]
            clicker_production_full = [
                remap_spec_tasks(specs, task_map) for specs in clicker_production_full
            ]
            clicker_offline_mult_full = [
                remap_spec_tasks(specs, task_map) for specs in clicker_offline_mult_full
            ]
            clicker_click_power_full = [
                remap_spec_tasks(specs, task_map) for specs in clicker_click_power_full
            ]
            clicker_production_mult_full = [
                remap_spec_tasks(specs, task_map) for specs in clicker_production_mult_full
            ]
            clicker_click_mult_full = [
                remap_spec_tasks(specs, task_map) for specs in clicker_click_mult_full
            ]
            raw_task_region = [raw_task_region[_old] for _old in task_order]
            raw_task_description = [raw_task_description[_old] for _old in task_order]
            raw_task_priority = [raw_task_priority[_old] for _old in task_order]

            if _goal_ast0 is not None:
                goal_text_override = ast_to_text(remap_goal_ast(_goal_ast0, task_map, item_map))

            n_yaml_tasks = len(task_order)
            n = n_yaml_tasks

            # Final item lists, padded/trimmed to the final task count.
            items_raw = pad_or_trim_names([items_full[k] for k in item_order], n)
            item_types = [item_types_full[k] for k in item_order]
            item_consumable = [item_consumable_full[k] for k in item_order]
            item_fillers = [item_fillers_full[k] for k in item_order]
            item_early = [item_early_full[k] for k in item_order]
            item_group_selected = [item_group_full[k] for k in item_order]
            clicker_production_full = [clicker_production_full[k] for k in item_order]
            clicker_offline_mult_full = [clicker_offline_mult_full[k] for k in item_order]
            clicker_click_power_full = [clicker_click_power_full[k] for k in item_order]
            clicker_production_mult_full = [clicker_production_mult_full[k] for k in item_order]
            clicker_click_mult_full = [clicker_click_mult_full[k] for k in item_order]
            if len(item_order) != n:
                print(
                    f"[Taskipelago] WARNING: Unbalanced item and task counts can lead to generation "
                    f"failures. Tasks: {n}, Items: {len(item_order)}.",
                    file=_sys.stderr,
                )
            item_types = (item_types + ["junk"] * n)[:n]
            item_consumable = (item_consumable + [False] * n)[:n]
            item_fillers = (item_fillers + [True] * n)[:n]
            item_early = (item_early + [False] * n)[:n]
            rewards = list(items_raw)

        # Pad/trim the clicker per-item lists to the final item count, the same way
        # item_types and item_consumable are padded. Padding items are filler and
        # grant nothing.
        def _pad_clicker(values: list, blank) -> list:
            values = list(values)
            if len(values) < n:
                values += [blank] * (n - len(values))
            return values[:n]

        clicker_production = [list(v) for v in _pad_clicker(clicker_production_full, [])]
        clicker_offline_mult = [list(v) for v in _pad_clicker(clicker_offline_mult_full, [])]
        clicker_click_power = [list(v) for v in _pad_clicker(clicker_click_power_full, [])]
        clicker_production_mult = [list(v) for v in _pad_clicker(clicker_production_mult_full, [])]
        clicker_click_mult = [list(v) for v in _pad_clicker(clicker_click_mult_full, [])]
        clicker_activations = _pad_clicker(clicker_activations, 1)
        clicker_manual = _pad_clicker(clicker_manual, False)
        clicker_auto_complete = _pad_clicker(clicker_auto_complete, False)
        clicker_renewable = _pad_clicker(clicker_renewable, None)

        # ------------------------------------------------------------------ #
        # 6. DeathLink validation                                             #
        # ------------------------------------------------------------------ #
        if bool(self.options.death_link):
            dl_pool = [str(x).strip() for x in self.options.death_link_pool.value if str(x).strip()]
            if not dl_pool:
                raise Exception(
                    "Taskipelago: death_link is enabled but death_link_pool is empty."
                )

            raw_w = [str(x).strip() for x in self.options.death_link_weights.value or []]
            if len(raw_w) < len(dl_pool):
                raw_w += ["1"] * (len(dl_pool) - len(raw_w))
            raw_w = raw_w[:len(dl_pool)]

            parsed_w: List[float] = []
            for idx, txt in enumerate(raw_w):
                try:
                    parsed_w.append(max(0.0, float(txt) if txt else 1.0))
                except ValueError:
                    raise Exception(
                        f"Taskipelago: invalid death_link_weights[{idx}]={txt!r}. Must be a number."
                    )

            self._death_link_pool = dl_pool
            self._death_link_weights = parsed_w
        else:
            self._death_link_pool = []
            self._death_link_weights = []

        self._death_link_amnesty = int(self.options.death_link_amnesty.value or 0)

        # --- set hiding of unreachable tasks ---
        self._hide_unreachable_tasks = bool(self.options.hide_unreachable_tasks.value)

        # ------------------------------------------------------------------ #
        # 7. Parse regions                                                    #
        # ------------------------------------------------------------------ #
        raw_regions = [
            str(g).strip() for g in (self.options.regions.value or [])
            if str(g).strip()
        ]
        for rname in raw_regions:
            if _re.search(r'\d', rname):
                raise Exception(
                    f"Taskipelago: region name '{rname}' must not contain digits."
                )
            if rname.lower() in RESERVED_NAMES:
                raise Exception(
                    f"Taskipelago: region name '{rname}' is a reserved word."
                )
        if len(raw_regions) != len(set(raw_regions)):
            raise Exception("Taskipelago: duplicate region names.")
        region_set = set(raw_regions)

        raw_rdp = [str(x).strip() for x in (self.options.region_default_pcts.value or [])]
        if len(raw_rdp) < len(raw_regions):
            raw_rdp += ["100"] * (len(raw_regions) - len(raw_rdp))
        raw_rdp = raw_rdp[:len(raw_regions)]
        region_default_pcts: Dict[str, int] = {}
        for rname, pct_str in zip(raw_regions, raw_rdp):
            try:
                pct = int(pct_str) if pct_str else 100
            except ValueError:
                raise Exception(
                    f"Taskipelago: invalid default percentage '{pct_str}' for region '{rname}'."
                )
            if pct < 0 or pct > 100:
                raise Exception(
                    f"Taskipelago: region '{rname}' default percentage {pct} must be 0-100."
                )
            region_default_pcts[rname] = pct

        raw_rcolors = [str(x).strip() for x in (self.options.region_colors.value or [])]
        if len(raw_rcolors) < len(raw_regions):
            raw_rcolors += [""] * (len(raw_regions) - len(raw_rcolors))
        region_colors = raw_rcolors[:len(raw_regions)]

        # Subregions: region_parent names the region this one is displayed under.
        # A subregion is an ordinary region everywhere else, so nothing below cares.
        raw_rparent = [str(x).strip() for x in (self.options.region_parent.value or [])]
        if len(raw_rparent) < len(raw_regions):
            raw_rparent += [""] * (len(raw_regions) - len(raw_rparent))
        raw_rparent = raw_rparent[:len(raw_regions)]
        region_parent: Dict[str, str] = {}
        for rname, pname in zip(raw_regions, raw_rparent):
            if not pname:
                continue
            if pname == rname:
                raise Exception(
                    f"Taskipelago: region '{rname}' cannot be its own parent."
                )
            if pname not in region_set:
                raise Exception(
                    f"Taskipelago: region '{rname}' names unknown parent region '{pname}'."
                )
            region_parent[rname] = pname
        for rname, pname in region_parent.items():
            if region_parent.get(pname):
                raise Exception(
                    f"Taskipelago: region '{rname}' has parent '{pname}', which is itself a "
                    "subregion; region nesting is only one level deep."
                )
            if pname in region_picks and pname not in _shuffle_only:
                raise Exception(
                    f"Taskipelago: region '{pname}' is randomized and cannot be a parent region."
                )

        # --- Tasclickpelago: region-parallel and slot-level options ---
        def _clicker_warn(message: str) -> None:
            print(message, file=_sys.stderr)

        clicker_distributed = parse_region_flags(
            [str(x).strip() for x in (self.options.region_distributed_production.value or [])],
            raw_regions, "region_distributed_production", _clicker_warn,
        )
        clicker_region_manual = parse_region_flags(
            [str(x).strip() for x in (self.options.region_manual.value or [])],
            raw_regions, "region_manual", _clicker_warn,
        )
        clicker_region_offline_rate = parse_region_rates(
            [str(x).strip() for x in (self.options.region_offline_rate.value or [])],
            raw_regions, "region_offline_rate", n, _clicker_warn,
        )
        # A subregion inherits Manual and Distributed when its parent sets them,
        # and a blank offline rate falls back to the parent's before the slot's.
        for _rname, _pname in region_parent.items():
            if clicker_distributed.get(_pname):
                clicker_distributed[_rname] = True
            if clicker_region_manual.get(_pname):
                clicker_region_manual[_rname] = True
            if _rname not in clicker_region_offline_rate and _pname in clicker_region_offline_rate:
                clicker_region_offline_rate[_rname] = clicker_region_offline_rate[_pname]
        _cor_raw = [str(x).strip() for x in (self.options.clicker_offline_rate.value or []) if str(x).strip()]
        if len(_cor_raw) > 1:
            _clicker_warn(
                "[Taskipelago] WARNING: clicker_offline_rate takes a single entry; "
                "only the first is used."
            )
        clicker_offline_rate = (
            parse_value_expr(_cor_raw[0], "clicker_offline_rate", "the slot", n, minimum=0.0)
            if _cor_raw else 1
        )
        clicker_offline_progress = bool(self.options.clicker_offline_progress)
        clicker_offline_cap_hours = int(self.options.clicker_offline_cap_hours)
        clicker_distribute_global = bool(self.options.clicker_distribute_global)

        if clicker_mode:
            if not any(clicker_production) and not any(clicker_click_power) \
                    and not any(clicker_click_mult):
                _clicker_warn(
                    "[Taskipelago] WARNING: clicker_mode is on but no item grants production, "
                    "click power or a click multiplier. The slot is playable, but every task "
                    "has to be clicked out by hand."
                )
            if not clicker_offline_progress and (
                _cor_raw or clicker_region_offline_rate
                or any(clicker_offline_mult) or clicker_offline_cap_hours != 8
            ):
                _clicker_warn(
                    "[Taskipelago] WARNING: clicker_offline_progress is off, so the offline "
                    "rate, region overrides, offline multipliers and cap are never read."
                )

        for i, rname in enumerate(raw_task_region):
            if rname and rname not in region_set:
                raise Exception(
                    f"Taskipelago: task {i + 1} references unknown region '{rname}'."
                )
        task_region = raw_task_region

        # region_manual marks every task in the region manual, on top of any
        # per-task task_manual entry.
        clicker_manual = [
            bool(clicker_manual[i]) or bool(clicker_region_manual.get(task_region[i], False))
            for i in range(len(task_region))
        ]
        if clicker_mode and all(clicker_manual) and clicker_manual:
            _clicker_warn(
                "[Taskipelago] WARNING: clicker_mode is on but every task is manual, "
                "so the clicker board is empty."
            )
        for _i, _ren in enumerate(clicker_renewable):
            if _ren is not None and clicker_manual[_i]:
                raise Exception(
                    f"Taskipelago: task {_i + 1} is marked renewable but is a manual task; "
                    f"only clicker tasks can be renewable."
                )
        # A grant aimed straight at a manual task is dropped here rather than
        # forwarded: the client would discard it anyway, and slot_data should
        # not claim an upgrade that can never apply.
        for _label, _rows in (
            ("item_production", clicker_production),
            ("item_click_power", clicker_click_power),
            ("item_production_mult", clicker_production_mult),
            ("item_click_mult", clicker_click_mult),
            ("item_offline_mult", clicker_offline_mult),
        ):
            _dropped: List[int] = []
            for _k, _specs in enumerate(_rows):
                _rows[_k], _d = drop_manual_targets(_specs, clicker_manual)
                _dropped.extend(_d)
            if _dropped and clicker_mode:
                _clicker_warn(
                    f"[Taskipelago] WARNING: {_label} targets manual task(s) "
                    + ", ".join(str(t) for t in sorted(set(_dropped)))
                    + "; manual tasks are ordinary tasks and never read clicker "
                    + "grants, so those entries are ignored."
                )

        region_to_task_indices: Dict[str, List[int]] = {r: [] for r in raw_regions}
        for i, rname in enumerate(task_region):
            if rname:
                region_to_task_indices[rname].append(i)
        # A parent region counts its own tasks plus every task in its subregions,
        # for prereqs, goals and AP logic alike. Nesting is one level deep.
        for _rname, _pname in region_parent.items():
            if _pname:
                region_to_task_indices[_pname].extend(region_to_task_indices[_rname])
        for _idxs in region_to_task_indices.values():
            _idxs.sort()

        def _required_count(rname: str, pct: int | None, abs_n: int | None) -> int:
            size = len(region_to_task_indices.get(rname, []))
            return abs_n if abs_n is not None else _math.ceil(size * pct / 100)

        def _assert_parent_ref_satisfiable(own: str, rname: str, pct: int | None,
                                           abs_n: int | None, label: str) -> None:
            """A subregion's tasks count toward its parent, so a reference from inside
            the subregion to its parent must be satisfiable by the parent's other tasks."""
            if not own or region_parent.get(own) != rname:
                return
            outside = len(region_to_task_indices.get(rname, [])) - len(region_to_task_indices.get(own, []))
            need = _required_count(rname, pct, abs_n)
            if need > outside:
                raise Exception(
                    f"Taskipelago: {label} in subregion '{own}' needs {need} task(s) of its parent "
                    f"'{rname}', but '{rname}' only has {outside} task(s) outside '{own}'. "
                    f"A subregion's tasks count toward its parent, so it would have to unlock itself."
                )

        def _scoped_region_pcts(ast, task_i: int | None, label: str) -> Dict[str, int]:
            """Validate the region refs a task(...) scope carries in an item prereq
            or goal_tasks and return their resolved percentages."""
            pcts: Dict[str, int] = {}
            own = task_region[task_i] if task_i is not None else ""
            for rname, pct_val in collect_region_refs(ast):
                if own and own == rname:
                    raise Exception(f"Taskipelago: {label} cannot depend on its own region '{rname}'.")
                pct = pct_val if pct_val is not None else region_default_pcts.get(rname, 100)
                if pct < 0 or pct > 100:
                    raise Exception(
                        f"Taskipelago: {label} region prereq '{rname}' percentage {pct} must be 0-100."
                    )
                if not region_to_task_indices.get(rname):
                    raise Exception(
                        f"Taskipelago: {label} references region '{rname}' which has no tasks assigned."
                    )
                if own:
                    _assert_parent_ref_satisfiable(own, rname, pct, None, label)
                pcts[rname] = pct
            for rname, abs_n in collect_region_abs_refs(ast):
                if own and own == rname:
                    raise Exception(f"Taskipelago: {label} cannot depend on its own region '{rname}'.")
                size = len(region_to_task_indices.get(rname, []))
                if size == 0:
                    raise Exception(
                        f"Taskipelago: {label} references region '{rname}' which has no tasks assigned."
                    )
                if abs_n < 1 or abs_n > size:
                    raise Exception(
                        f"Taskipelago: {label} uses '{rname}*{abs_n}' but region "
                        f"'{rname}' only has {size} task(s)."
                    )
                if own:
                    _assert_parent_ref_satisfiable(own, rname, None, abs_n, label)
            return pcts

        # ------------------------------------------------------------------ #
        # 8. Parse progressive groups                                         #
        # ------------------------------------------------------------------ #
        raw_prog_groups = [
            str(g).strip() for g in (self.options.progressive_groups.value or [])
            if str(g).strip()
        ]
        for gname in raw_prog_groups:
            if _re.search(r'\d', gname):
                raise Exception(
                    f"Taskipelago: progressive group name '{gname}' must not contain digits."
                )
            if gname.lower() in RESERVED_NAMES:
                raise Exception(
                    f"Taskipelago: progressive group name '{gname}' is a reserved word."
                )
        if len(raw_prog_groups) != len(set(raw_prog_groups)):
            raise Exception("Taskipelago: duplicate progressive group names.")
        prog_group_set = set(raw_prog_groups)

        raw_pgcolors = [str(x).strip() for x in (self.options.progressive_group_colors.value or [])]
        if len(raw_pgcolors) < len(raw_prog_groups):
            raw_pgcolors += [""] * (len(raw_prog_groups) - len(raw_pgcolors))
        progressive_group_colors = raw_pgcolors[:len(raw_prog_groups)]

        # Expand item progressive groups in parallel with items (own row count,
        # decoupled from task rows, same as items/item_types/item_consumable).
        raw_rpg: List[str] = (
            list(item_group_selected) if item_group_selected is not None
            else expand_rows(raw_ipg_editor, item_counts_editor)
        )
        if len(raw_rpg) < n:
            raw_rpg += [""] * (n - len(raw_rpg))
        raw_rpg = raw_rpg[:n]

        group_to_reward_indices: Dict[str, List[int]] = {g: [] for g in raw_prog_groups}
        reward_to_group: List[str] = []
        for i, gname in enumerate(raw_rpg):
            if gname:
                if gname not in prog_group_set:
                    raise Exception(
                        f"Taskipelago: reward {i + 1} references unknown progressive group '{gname}'."
                    )
                group_to_reward_indices[gname].append(i)
            reward_to_group.append(gname)

        # Subgroups: group_parent names the group this one sits under. A parent
        # group counts its own items plus every item in its subgroups, for prereqs,
        # goals and AP logic alike; reward_to_group keeps each item's own group.
        raw_gparent = [str(x).strip() for x in (self.options.group_parent.value or [])]
        if len(raw_gparent) < len(raw_prog_groups):
            raw_gparent += [""] * (len(raw_prog_groups) - len(raw_gparent))
        group_parent: Dict[str, str] = {}
        for gname, pname in zip(raw_prog_groups, raw_gparent):
            if not pname:
                continue
            if pname == gname:
                raise Exception(
                    f"Taskipelago: item group '{gname}' cannot be its own parent."
                )
            if pname not in prog_group_set:
                raise Exception(
                    f"Taskipelago: item group '{gname}' names unknown parent group '{pname}'."
                )
            group_parent[gname] = pname
        for gname, pname in group_parent.items():
            if group_parent.get(pname):
                raise Exception(
                    f"Taskipelago: item group '{gname}' has parent '{pname}', which is itself a "
                    "subgroup; group nesting is only one level deep."
                )
            if group_types.get(pname) == "random-choice":
                raise Exception(
                    f"Taskipelago: item group '{pname}' is random-choice and cannot be a parent group."
                )
        for _gname, _pname in group_parent.items():
            group_to_reward_indices[_pname].extend(group_to_reward_indices[_gname])
        for _idxs in group_to_reward_indices.values():
            _idxs.sort()

        # Item group types and default percentages (blank progressive default = legacy).
        raw_gdp = [str(x).strip() for x in (self.options.group_default_pcts.value or [])]
        group_default_pcts: Dict[str, int | None] = {}
        for gi, gname in enumerate(raw_prog_groups):
            gtype = group_types.get(gname, "progressive")
            pct_str = raw_gdp[gi] if gi < len(raw_gdp) else ""
            if not pct_str:
                group_default_pcts[gname] = None if gtype == "progressive" else 100
                continue
            try:
                pct = int(pct_str)
            except ValueError:
                raise Exception(
                    f"Taskipelago: invalid default percentage '{pct_str}' for item group '{gname}'."
                )
            if pct < 0 or pct > 100:
                raise Exception(
                    f"Taskipelago: item group '{gname}' default percentage {pct} must be 0-100."
                )
            group_default_pcts[gname] = pct
        # ------------------------------------------------------------------ #
        # 9. Parse item prereqs (reward prereqs)                             #
        # ------------------------------------------------------------------ #
        field_scopes = _prereq_scopes(n, n, region_set, prog_group_set)
        parsed_reward_prereqs_unresolved = []
        for i, txt in enumerate(raw_reward_prereqs_input):
            parsed_reward_prereqs_unresolved.append(
                parse_prereq(txt, n, i, "reward prereq", known_groups=prog_group_set, n_tasks_const=n,
                             scoped_domains=field_scopes)
            )

        # Typed group refs (random-choice, aesthetic, progressive with a default %) resolve
        # to plain counts of the group's items; the prereq text is rewritten to NAME*C so
        # every client evaluates the same count.
        if any(t != "progressive" for t in group_types.values()) or any(
            v is not None for v in group_default_pcts.values()
        ):
            for i, ast in enumerate(parsed_reward_prereqs_unresolved):
                for leaf in collect_leaves(ast, "item", "item"):
                    g = reward_to_group[leaf] if leaf < len(reward_to_group) else ""
                    if g and group_types.get(g) == "random-choice":
                        raise Exception(
                            f"Taskipelago: task {i + 1} item prereq references item {leaf + 1} inside "
                            f"random-choice group '{g}'. Reference the group instead."
                        )
                typed, changed = _resolve_typed_group_refs(
                    ast, i, group_types, group_default_pcts, group_to_reward_indices
                )
                if changed:
                    parsed_reward_prereqs_unresolved[i] = typed
                    raw_reward_prereqs_input[i] = ast_to_text(typed)

        # Collect ordering refs (group_ref: - notation or bare) and count refs (group_count: * notation)
        task_group_refs: List[List[Tuple[str, int | None]]] = [
            collect_group_refs(ast) for ast in parsed_reward_prereqs_unresolved
        ]
        task_group_count_refs: List[List[Tuple[str, int]]] = [
            collect_group_count_refs(ast) for ast in parsed_reward_prereqs_unresolved
        ]

        # Validate all referenced groups exist and have rewards
        for i, refs in enumerate(task_group_refs):
            for gname, n_val in refs:
                group_size = len(group_to_reward_indices.get(gname, []))
                if group_size == 0:
                    raise Exception(
                        f"Taskipelago: task {i + 1} references progressive group '{gname}' "
                        f"which has no rewards assigned to it."
                    )
                if n_val is not None and (n_val < 1 or n_val > group_size):
                    raise Exception(
                        f"Taskipelago: task {i + 1} uses '{gname}-{n_val}' but group "
                        f"'{gname}' only has {group_size} reward(s)."
                    )
        for i, refs in enumerate(task_group_count_refs):
            for gname, cnt in refs:
                group_size = len(group_to_reward_indices.get(gname, []))
                if group_size == 0:
                    raise Exception(
                        f"Taskipelago: task {i + 1} references progressive group '{gname}' "
                        f"which has no rewards assigned to it."
                    )
                if cnt < 1 or cnt > group_size:
                    raise Exception(
                        f"Taskipelago: task {i + 1} uses '{gname}*{cnt}' but group "
                        f"'{gname}' only has {group_size} reward(s)."
                    )

        task_progressive_reqs: List[List[Tuple[str, int]]] = [[] for _ in range(n)]
        for gname in raw_prog_groups:
            # Ordering refs for this group (from group_ref nodes, - or bare)
            order_refs: List[Tuple[int, int | None]] = [
                (i, ref_n)
                for i, refs in enumerate(task_group_refs)
                for ref_name, ref_n in refs
                if ref_name == gname
            ]
            # Count refs for this group (from group_count nodes, *)
            count_refs: List[Tuple[int, int]] = [
                (i, cnt)
                for i, refs in enumerate(task_group_count_refs)
                for ref_name, cnt in refs
                if ref_name == gname
            ]

            if not order_refs and not count_refs:
                continue

            has_explicit_dash = any(n_val is not None for _, n_val in order_refs)
            has_explicit_star = bool(count_refs)

            if has_explicit_dash and has_explicit_star:
                raise Exception(
                    f"Taskipelago: progressive group '{gname}' cannot mix * (count mode) "
                    f"and - (ordering mode) notation."
                )

            group_size = len(group_to_reward_indices[gname])

            if has_explicit_star or (not has_explicit_dash and count_refs):
                # COUNT MODE: each task gets the explicit count (or 1 for bare refs)
                for ti, cnt in count_refs:
                    task_progressive_reqs[ti].append((gname, cnt))
                for ti, _ in order_refs:  # bare refs in count mode -> require 1
                    task_progressive_reqs[ti].append((gname, 1))
            else:
                # ORDERING MODE: each task gets a unique positional threshold
                explicit_pos: Dict[int, int] = {}  # position -> task_idx (one per position)
                implicit_tasks: List[int] = []
                for ti, n_val in order_refs:
                    if n_val is not None:
                        if n_val in explicit_pos:
                            raise Exception(
                                f"Taskipelago: progressive group '{gname}' has two tasks both "
                                f"requiring ordering position {n_val}. Use count mode ({gname}*N) "
                                f"if multiple tasks should unlock at the same threshold."
                            )
                        explicit_pos[n_val] = ti
                    else:
                        implicit_tasks.append(ti)
                implicit_tasks.sort()

                num_steps = len(explicit_pos) + len(implicit_tasks)
                if num_steps > group_size:
                    raise Exception(
                        f"Taskipelago: progressive group '{gname}' has {group_size} reward(s) but "
                        f"requires {num_steps} distinct ordering positions."
                    )

                free_thresholds = [p for p in range(1, group_size + 1) if p not in explicit_pos]
                for threshold, ti in explicit_pos.items():
                    task_progressive_reqs[ti].append((gname, threshold))
                for ti, threshold in zip(implicit_tasks, free_thresholds):
                    task_progressive_reqs[ti].append((gname, threshold))

        parsed_reward_prereqs = []
        for i, ast in enumerate(parsed_reward_prereqs_unresolved):
            # group_ref nodes need resolution; group_count nodes pass through
            group_thresh = {gname: count for gname, count in task_progressive_reqs[i]}
            # Region refs can only appear inside a task(...) scope here. They are
            # evaluated in place (never through task_region_reqs), so the resolved
            # expression is what ships to the client.
            scoped_region_pct = _scoped_region_pcts(ast, i, f"task {i + 1} item prereq")
            resolved = resolve_ast_refs(ast, group_thresh, scoped_region_pct)
            if has_scoped(ast):
                raw_reward_prereqs_input[i] = ast_to_text(resolved)
            parsed_reward_prereqs.append(resolved)

        # ------------------------------------------------------------------ #
        # 9b. Parse region-to-region prereqs                                  #
        # ------------------------------------------------------------------ #
        # Runs after the progressive groups and item prereqs so a region's
        # item(...) scope can resolve group names against the finished groups.
        # region_prereqs_input already carries editor->YAML index translation,
        # quoted-name resolution and randomization renumbering (steps 4, 5, 5b).
        raw_prereq_by_region: Dict[str, str] = {
            rname: region_prereqs_input.get(rname, "") for rname in raw_regions
        }
        region_prereq_text: Dict[str, str] = dict(raw_prereq_by_region)

        # A subregion inherits its parent's requirements: the parent's own
        # 'Depends on' expression is ANDed onto whatever the subregion's says.
        # It never depends on the parent's completion, since its tasks count
        # toward the parent's total. Nesting is one level, so parent text is
        # never itself rewritten here.
        for _rname, _pname in region_parent.items():
            if not _pname:
                continue
            _implicit = raw_prereq_by_region.get(_pname, "")
            if not _implicit:
                continue
            _own = region_prereq_text.get(_rname, "")
            region_prereq_text[_rname] = f"({_implicit}) && ({_own})" if _own else _implicit

        # task(...) / item(...) scopes: inside the wrapper the expression is an
        # ordinary task or item prereq. Items are padded/trimmed to the task
        # count, so both scopes index 1..n.
        region_scoped_domains = {
            "task": {"n": n, "groups": None, "regions": region_set,
                     "const": n, "label": "region task prereq"},
            "item": {"n": n, "groups": prog_group_set, "regions": None,
                     "const": n, "label": "region item prereq"},
        }

        region_prereqs_unresolved: Dict[str, Node | None] = {}
        for rname in raw_regions:
            ast_r = parse_prereq(
                region_prereq_text[rname], 0, 0, "region prereq",
                known_groups=None, known_regions=region_set,
                location_label=f"region '{rname}'",
                n_tasks_const=n,
                scoped_domains=region_scoped_domains,
            )
            region_prereqs_unresolved[rname] = ast_r

        # Validate the scoped task / item references.
        region_scoped_group_reqs: Dict[str, List[Tuple[str, int]]] = {r: [] for r in raw_regions}
        for rname, ast_r in region_prereqs_unresolved.items():
            if not has_scoped(ast_r):
                continue
            for leaf in collect_leaves(ast_r, "task"):
                if task_region[leaf] == rname:
                    raise Exception(
                        f"Taskipelago: region '{rname}' depends on task {leaf + 1}, which is in "
                        f"that same region, so the task would have to unlock itself."
                    )
            for leaf in collect_leaves(ast_r, "item"):
                g = reward_to_group[leaf] if leaf < len(reward_to_group) else ""
                if g and group_types.get(g) == "random-choice":
                    raise Exception(
                        f"Taskipelago: region '{rname}' depends on item {leaf + 1} inside "
                        f"random-choice group '{g}'. Reference the group instead."
                    )
                # Consumables are spent on task costs, so "received" is not a stable
                # gate: the region would lock itself again on the next purchase.
                if leaf < len(item_consumable) and item_consumable[leaf]:
                    _cname = rewards[leaf] if leaf < len(rewards) else f"item {leaf + 1}"
                    raise Exception(
                        f"Taskipelago: region '{rname}' depends on item {leaf + 1} "
                        f"('{_cname}'), which is a consumable currency. A region cannot "
                        f"depend on a currency item."
                    )
            for gname, _pos in collect_group_refs(ast_r):
                raise Exception(
                    f"Taskipelago: region '{rname}' uses progressive group '{gname}' in ordering "
                    f"mode. A region dependency must use count mode ('{gname}*N'), since an "
                    f"ordering position belongs to a single task."
                )
            for gname, cnt in collect_group_count_refs(ast_r):
                group_size = len(group_to_reward_indices.get(gname, []))
                if group_size == 0:
                    raise Exception(
                        f"Taskipelago: region '{rname}' references progressive group '{gname}' "
                        f"which has no rewards assigned to it."
                    )
                if cnt < 1 or cnt > group_size:
                    raise Exception(
                        f"Taskipelago: region '{rname}' uses '{gname}*{cnt}' but group "
                        f"'{gname}' only has {group_size} reward(s)."
                    )
                region_scoped_group_reqs[rname].append((gname, cnt))

        region_prereq_reqs: Dict[str, List[dict]] = {}
        for rname, ast_r in region_prereqs_unresolved.items():
            pct_refs = collect_region_refs(ast_r)
            abs_refs = collect_region_abs_refs(ast_r)
            reqs: List[dict] = []
            def _self_dep_error(rname=rname) -> Exception:
                _p = region_parent.get(rname, "")
                if _p and raw_prereq_by_region.get(_p):
                    return Exception(
                        f"Taskipelago: region '{_p}' depends on its own subregion '{rname}', "
                        f"which inherits that dependency. This is a dependency cycle."
                    )
                return Exception(f"Taskipelago: region '{rname}' cannot depend on itself.")
            for dep_name, pct_val in pct_refs:
                if dep_name == rname:
                    raise _self_dep_error()
                pct = pct_val if pct_val is not None else region_default_pcts.get(dep_name, 100)
                if pct < 0 or pct > 100:
                    raise Exception(
                        f"Taskipelago: region '{rname}' prereq on region '{dep_name}' "
                        f"percentage {pct} must be 0-100."
                    )
                if not region_to_task_indices.get(dep_name):
                    raise Exception(
                        f"Taskipelago: region '{rname}' depends on region '{dep_name}' "
                        f"which has no tasks assigned."
                    )
                _assert_parent_ref_satisfiable(rname, dep_name, pct, None, "the 'Depends on' expression")
                reqs.append({"region": dep_name, "pct": pct})
            for dep_name, abs_n in abs_refs:
                if dep_name == rname:
                    raise _self_dep_error()
                dep_size = len(region_to_task_indices.get(dep_name, []))
                if dep_size == 0:
                    raise Exception(
                        f"Taskipelago: region '{rname}' depends on region '{dep_name}' "
                        f"which has no tasks assigned."
                    )
                if abs_n < 1 or abs_n > dep_size:
                    raise Exception(
                        f"Taskipelago: region '{rname}' uses '{dep_name}*{abs_n}' but region "
                        f"'{dep_name}' only has {dep_size} task(s)."
                    )
                _assert_parent_ref_satisfiable(rname, dep_name, None, abs_n, "the 'Depends on' expression")
                reqs.append({"region": dep_name, "abs_count": abs_n})
            region_prereq_reqs[rname] = reqs

        _assert_no_region_cycles(raw_regions, region_prereq_reqs)

        parsed_region_prereqs: Dict[str, Node | None] = {}
        for rname, ast_r in region_prereqs_unresolved.items():
            region_pct = {
                req["region"]: req["pct"]
                for req in region_prereq_reqs[rname]
                if "pct" in req
            }
            parsed_region_prereqs[rname] = resolve_ast_refs(ast_r, {}, region_pct)

        # Regions that use a task(...) / item(...) scope ship their resolved
        # expression so the client can gate on it; a plain region-to-region
        # dependency keeps travelling as task_region_reqs alone, exactly as before.
        region_prereq_exprs: Dict[str, str] = {
            rname: ast_to_text(ast_r)
            for rname, ast_r in parsed_region_prereqs.items()
            if ast_r is not None and has_scoped(ast_r)
        }

        # ------------------------------------------------------------------ #
        # 10. Parse task prereqs                                              #
        # ------------------------------------------------------------------ #
        def _check_item_scope(ast, task_i: int, label: str):
            """Validate the item(...) scopes of a task prereq or goal_tasks and resolve
            their typed group refs. Returns (ast, changed). Like a region's item(...)
            scope, a group is referenced in count mode only: an ordering position
            belongs to one task's item prereq."""
            for leaf in collect_leaves(ast, "item", "task"):
                g = reward_to_group[leaf] if leaf < len(reward_to_group) else ""
                if g and group_types.get(g) == "random-choice":
                    raise Exception(
                        f"Taskipelago: {label} references item {leaf + 1} inside "
                        f"random-choice group '{g}'. Reference the group instead."
                    )
            ast, changed = _resolve_typed_group_refs(
                ast, task_i, group_types, group_default_pcts, group_to_reward_indices
            )
            for gname, _pos in collect_group_refs(ast):
                raise Exception(
                    f"Taskipelago: {label} uses item group '{gname}' in ordering mode inside "
                    f"item(...). Use count mode ('{gname}*N') there, or move the reference "
                    f"into the item prereq."
                )
            for gname, cnt in collect_group_count_refs(ast):
                group_size = len(group_to_reward_indices.get(gname, []))
                if group_size == 0:
                    raise Exception(
                        f"Taskipelago: {label} references item group '{gname}' "
                        f"which has no items assigned to it."
                    )
                if cnt < 1 or cnt > group_size:
                    raise Exception(
                        f"Taskipelago: {label} uses '{gname}*{cnt}' but group "
                        f"'{gname}' only has {group_size} item(s)."
                    )
            return ast, changed

        parsed_prereqs_unresolved = []
        for i, txt in enumerate(raw_prereqs_input):
            ast = parse_prereq(txt, n, i, "task prereq", known_regions=region_set,
                               scoped_domains=field_scopes)
            scoped_changed = False
            if ast is not None and has_scoped(ast):
                ast, scoped_changed = _check_item_scope(ast, i, f"task {i + 1} task prereq")
            if ast is not None and has_seq_flag(ast) and task_seq_prev_idx[i] is not None:
                ast = ("and", [ast, task_seq_prev_idx[i]])
            # The client-side runtime evaluators don't understand 'prev'/'sequential',
            # so rewrite their generation-time resolution back into plain text.
            if ast is not None and (scoped_changed or has_seq_flag(ast) or _re.search(r'\bprev\b', txt)):
                raw_prereqs_input[i] = ast_to_text(ast)
            parsed_prereqs_unresolved.append(ast)

        task_region_reqs: List[List[dict]] = []
        for i, ast in enumerate(parsed_prereqs_unresolved):
            pct_refs = collect_region_refs(ast)
            abs_refs = collect_region_abs_refs(ast)
            reqs: List[dict] = []
            for rname, pct_val in pct_refs:
                if task_region[i] == rname:
                    raise Exception(
                        f"Taskipelago: task {i + 1} cannot depend on its own region '{rname}'."
                    )
                pct = pct_val if pct_val is not None else region_default_pcts.get(rname, 100)
                if pct < 0 or pct > 100:
                    raise Exception(
                        f"Taskipelago: task {i + 1} region prereq '{rname}' percentage {pct} must be 0-100."
                    )
                if not region_to_task_indices.get(rname):
                    raise Exception(
                        f"Taskipelago: task {i + 1} references region '{rname}' which has no tasks assigned."
                    )
                _assert_parent_ref_satisfiable(task_region[i], rname, pct, None, f"task {i + 1}")
                reqs.append({"region": rname, "pct": pct})
            for rname, abs_n in abs_refs:
                if task_region[i] == rname:
                    raise Exception(
                        f"Taskipelago: task {i + 1} cannot depend on its own region '{rname}'."
                    )
                region_size = len(region_to_task_indices.get(rname, []))
                if region_size == 0:
                    raise Exception(
                        f"Taskipelago: task {i + 1} references region '{rname}' which has no tasks assigned."
                    )
                if abs_n < 1 or abs_n > region_size:
                    raise Exception(
                        f"Taskipelago: task {i + 1} uses '{rname}*{abs_n}' but region "
                        f"'{rname}' only has {region_size} task(s)."
                    )
                _assert_parent_ref_satisfiable(task_region[i], rname, None, abs_n, f"task {i + 1}")
                reqs.append({"region": rname, "abs_count": abs_n})
            task_region_reqs.append(reqs)

        parsed_prereqs = []
        task_own_region_count: List[int] = []
        for i, ast in enumerate(parsed_prereqs_unresolved):
            # Resolve the task's own region refs first, using only its own pct map -
            # region-level reqs are folded in below AFTER resolution (as an already-resolved
            # AST), since resolve_ast_refs cannot be safely re-run on already-resolved
            # "region"/"group" nodes, and a single shared pct map could otherwise clobber
            # an explicit task-level pct with a same-named region-level default.
            own_region_pct = {
                req["region"]: req["pct"]
                for req in task_region_reqs[i]
                if "pct" in req
            }
            ast = resolve_ast_refs(ast, {}, own_region_pct)
            # Region refs ship inline with their resolved pct ('chores-75') so the
            # client can evaluate them inside the expression, keeping OR semantics.
            if task_region_reqs[i]:
                raw_prereqs_input[i] = ast_to_text(ast)
            task_own_region_count.append(len(task_region_reqs[i]))

            rname_i = task_region[i]
            if rname_i and parsed_region_prereqs.get(rname_i) is not None:
                region_ast = parsed_region_prereqs[rname_i]
                ast = region_ast if ast is None else ("and", [ast, region_ast])

            if ast is not None and i in collect_leaves(ast, "task"):
                raise Exception(f"Taskipelago: task {i + 1} cannot require itself.")
            parsed_prereqs.append(ast)

            # Region-level reqs are appended here (display/gating channel only) so they
            # don't affect the pct map used to resolve the task's own ast above.
            if rname_i:
                task_region_reqs[i].extend(region_prereq_reqs.get(rname_i, []))
                # Count-mode progressive group refs from the region's item(...) scope
                # gate every task in the region; appended after the reward prereqs
                # were resolved, so a task's own thresholds are untouched.
                task_progressive_reqs[i].extend(region_scoped_group_reqs.get(rname_i, []))
        _assert_no_cycles(parsed_prereqs, n, parsed_reward_prereqs)

        # ------------------------------------------------------------------ #
        # 11. Parse and validate cost expressions                             #
        # ------------------------------------------------------------------ #
        # Build consumable groups: name -> list of 0-based item indices
        consumable_groups: Dict[str, List[int]] = {}
        for idx, (name, is_consumable) in enumerate(zip(rewards, item_consumable)):
            if is_consumable:
                consumable_groups.setdefault(name, []).append(idx)

        consumable_names: set = set(consumable_groups.keys())

        # Renewable clicker tasks: currency name -> task indices that produce it.
        # A currency whose items were all dropped by a random pick loses its
        # producers (and falls back to cumulative logic) instead of failing.
        _editor_consumables = {
            str(nm).strip() for nm, c in zip(items_raw_editor, item_consumable_editor) if c
        }
        renewable_producers: Dict[str, List[int]] = {}
        for i, ren in enumerate(clicker_renewable):
            if ren is None:
                continue
            if ren[0] not in consumable_names:
                if ren[0] in _editor_consumables:
                    _clicker_warn(
                        f"[Taskipelago] WARNING: task {i + 1} is renewable for '{ren[0]}', but no "
                        f"'{ren[0]}' item is in the final pool, so it is not renewable this seed."
                    )
                    clicker_renewable[i] = None
                    continue
                raise Exception(
                    f"Taskipelago: task {i + 1} is renewable for '{ren[0]}', which is not a "
                    f"consumable item."
                )
            renewable_producers.setdefault(ren[0], []).append(i)

        parsed_costs: List[Node | None] = []
        for i, cost_text in enumerate(raw_costs_input):
            if not cost_text:
                parsed_costs.append(None)
                continue
            try:
                ast = parse_cost_expr(
                    cost_text,
                    consumable_names,
                    item_names_ordered=rewards,
                    n_tasks=n,
                )
                parsed_costs.append(ast)
            except Exception as e:
                raise Exception(
                    f"Taskipelago: cost expression for task {i + 1} is invalid: {e}"
                )

        # Validate total consumable supply covers minimum possible task costs.
        # Uses min-cost (cheapest branch per currency per task) to check that the
        # world is theoretically beatable with optimal play. The Stage 12 threshold
        # model uses worst-case (max branch) costs to prevent drought regardless of
        # player choices; those thresholds are validated separately against supply.
        consumable_supply: Dict[str, int] = {name: len(idxs) for name, idxs in consumable_groups.items()}
        consumable_demand: Dict[str, int] = {}
        for cost_ast in parsed_costs:
            if cost_ast is None:
                continue
            branches = collect_cost_groups_per_branch(cost_ast)
            currencies_in_any_branch: set = set()
            for branch in branches:
                for name, _ in branch:
                    currencies_in_any_branch.add(name)
            for cname in currencies_in_any_branch:
                min_cost = min(
                    (sum(cnt for n, cnt in branch if n == cname) for branch in branches),
                    default=0,
                )
                consumable_demand[cname] = consumable_demand.get(cname, 0) + min_cost

        for cname, demand in consumable_demand.items():
            # A renewable currency is farmed, so supply only has to cover the
            # cheapest way into one of its producers (checked below).
            if cname in renewable_producers:
                continue
            supply = consumable_supply.get(cname, 0)
            if demand > supply:
                raise Exception(
                    f"Taskipelago: not enough consumable '{cname}' items to cover all task costs. "
                    f"Required: {demand}, available: {supply}."
                )

        # ------------------------------------------------------------------ #
        # 12. Compute cumulative cost thresholds for AP logic                #
        # ------------------------------------------------------------------ #
        # Every task that can spend currency C (AND or OR) advances the
        # per-currency cumulative by its worst-case (max branch) cost.
        # OR tasks' gold-branch threshold = cumulative_before + branch_gold_cost,
        # ensuring AP places enough currency even if the player never uses Make Change.
        # AP rule shape: at least one branch's thresholds all satisfied (OR of ANDs).

        topo_depth = _compute_topo_depths(parsed_prereqs, n, parsed_reward_prereqs)

        # per_currency_cb[cname][task_idx] = cumulative collected *before* this task
        per_currency_cb: Dict[str, Dict[int, int]] = {}

        for cname in consumable_names:
            if cname in renewable_producers:
                continue
            tasks_with_max_cost: List[Tuple[int, int]] = []  # (task_idx, max_cost)
            for i, cost_ast in enumerate(parsed_costs):
                if cost_ast is None:
                    continue
                branches = collect_cost_groups_per_branch(cost_ast)
                max_c = max(
                    (sum(cnt for nm, cnt in b if nm == cname) for b in branches),
                    default=0,
                )
                if max_c > 0:
                    tasks_with_max_cost.append((i, max_c))

            if not tasks_with_max_cost:
                continue

            tasks_with_max_cost.sort(key=lambda x: (topo_depth[x[0]], x[0]))

            cb: Dict[int, int] = {}
            cumulative = 0
            for task_idx, max_c in tasks_with_max_cost:
                cb[task_idx] = cumulative
                cumulative += max_c

            per_currency_cb[cname] = cb

        # task_cost_reqs[i] = list of branches; each branch is [(cname, threshold), ...].
        # AP rule: at least one branch must have all its thresholds satisfied.
        # A renewable currency's entry is (cname, threshold, producers) instead: it is
        # met once any producer task (other than this one) is complete, or, for a
        # producer itself, by `threshold` received (its own cost; None otherwise).
        # Nothing else spending that currency is in logic before some producer is.
        task_cost_reqs: List[List[list]] = [[] for _ in range(n)]

        for i, cost_ast in enumerate(parsed_costs):
            if cost_ast is None:
                continue
            branches = collect_cost_groups_per_branch(cost_ast)
            branch_reqs: List[List[Tuple[str, int]]] = []
            for branch in branches:
                req: List[Tuple[str, int]] = []
                for cname in sorted(renewable_producers):
                    branch_c_cost = sum(cnt for nm, cnt in branch if nm == cname)
                    if branch_c_cost <= 0:
                        continue
                    producers = renewable_producers[cname]
                    req.append((
                        cname,
                        branch_c_cost if i in producers else None,
                        [j for j in producers if j != i],
                    ))
                for cname in consumable_names:
                    if cname not in per_currency_cb or i not in per_currency_cb[cname]:
                        continue
                    cb_c = per_currency_cb[cname][i]
                    branch_c_cost = sum(cnt for nm, cnt in branch if nm == cname)
                    if branch_c_cost > 0:
                        req.append((cname, cb_c + branch_c_cost))
                branch_reqs.append(req)
            task_cost_reqs[i] = branch_reqs

        # Validate AND tasks (single branch): threshold must not exceed supply.
        # A threshold above supply means the rule can never be satisfied regardless
        # of item placement, making the world unbeatable.
        for i, branches in enumerate(task_cost_reqs):
            if len(branches) != 1:
                continue
            for cname, threshold, *_ in branches[0]:
                if cname in renewable_producers:
                    continue
                supply = consumable_supply.get(cname, 0)
                if threshold > supply:
                    raise Exception(
                        f"Taskipelago: task {i + 1} requires {threshold} '{cname}' item(s) "
                        f"in cumulative AP logic (including worst-case OR-task spending before it) "
                        f"but only {supply} exist. Add more '{cname}' items or reduce costs."
                    )

        # Some producer of each renewable currency must be affordable from the item
        # supply alone, or the currency can never start flowing.
        for cname, producers in renewable_producers.items():
            supply = consumable_supply.get(cname, 0)
            cheapest = min(
                min(
                    (sum(cnt for nm, cnt in b if nm == cname)
                     for b in collect_cost_groups_per_branch(parsed_costs[j])),
                    default=0,
                ) if parsed_costs[j] is not None else 0
                for j in producers
            )
            if cheapest > supply:
                raise Exception(
                    f"Taskipelago: every renewable task for '{cname}' costs more '{cname}' "
                    f"than exist ({supply}); at least one must be affordable from items alone."
                )

        # No task/item requirement graph can ever resolve unless at least one task
        # is completable with nothing collected yet - that's the only way Fill can
        # ever unlock a first location. Without one, generation always deadlocks,
        # surfacing later as an opaque Fill.FillError instead of this clear message.
        # Evaluated exactly as the access rules are, against an empty state, so
        # constant-true prereqs ('sequential', 'region-0', OR with either) count.
        class _EmptyState:
            def has(self, name, player):
                return False

            def has_from_list(self, names, player, count):
                return count <= 0

        _empty = _EmptyState()
        _names = {"task": [""] * n, "item": [""] * len(rewards)}
        if not any(
            eval_node(parsed_prereqs[i], _empty, 0, _names["task"],
                      group_to_reward_indices, region_to_task_indices, _names)
            and eval_node(parsed_reward_prereqs[i], _empty, 0, _names["item"],
                          group_to_reward_indices, region_to_task_indices, _names)
            and not task_cost_reqs[i]
            for i in range(n)
        ):
            raise Exception(
                "Taskipelago: no task can be completed without already holding an item, "
                "another task's token, a region requirement, or a progressive-group "
                "requirement. At least one task must be free of every prereq/cost so "
                "generation has somewhere to start - otherwise no location can ever "
                "become reachable."
            )

        # ------------------------------------------------------------------ #
        # 13. Parse goal tasks                                                #
        # ------------------------------------------------------------------ #
        raw_goal = raw_goal_yaml
        if goal_text_override is not None:
            raw_goal = goal_text_override

        _goal_errs: List[str] = []

        def _goal_names(_t: str) -> str:
            _res, _errs = _resolve_quoted_names(_t, tasks)
            _goal_errs.extend(_errs)
            return _res

        _goal_resolved = map_scoped_text(raw_goal, task_fn=_goal_names, home="task")
        if _goal_errs:
            raise Exception(
                "Taskipelago: goal_tasks references unknown task name(s): " + "; ".join(_goal_errs)
            )
        raw_goal = _goal_resolved

        goal_ast_unresolved = parse_prereq(
            raw_goal, n, 0, "goal_tasks", known_regions=region_set,
            location_label="goal_tasks", scoped_domains=field_scopes,
        ) if raw_goal else None
        if goal_ast_unresolved is not None and has_scoped(goal_ast_unresolved):
            goal_ast_unresolved, _goal_changed = _check_item_scope(goal_ast_unresolved, 0, "goal_tasks")
            if _goal_changed:
                raw_goal = ast_to_text(goal_ast_unresolved)

        goal_region_reqs: List[dict] = []
        if goal_ast_unresolved is not None:
            for rname, pct_val in collect_region_refs(goal_ast_unresolved):
                pct = pct_val if pct_val is not None else region_default_pcts.get(rname, 100)
                if pct < 0 or pct > 100:
                    raise Exception(
                        f"Taskipelago: goal_tasks region prereq '{rname}' percentage {pct} must be 0-100."
                    )
                if not region_to_task_indices.get(rname):
                    raise Exception(
                        f"Taskipelago: goal_tasks references region '{rname}' which has no tasks assigned."
                    )
                goal_region_reqs.append({"region": rname, "pct": pct})
            for rname, abs_n in collect_region_abs_refs(goal_ast_unresolved):
                region_size = len(region_to_task_indices.get(rname, []))
                if region_size == 0:
                    raise Exception(
                        f"Taskipelago: goal_tasks references region '{rname}' which has no tasks assigned."
                    )
                if abs_n < 1 or abs_n > region_size:
                    raise Exception(
                        f"Taskipelago: goal_tasks uses '{rname}*{abs_n}' but region "
                        f"'{rname}' only has {region_size} task(s)."
                    )
                goal_region_reqs.append({"region": rname, "abs_count": abs_n})

        goal_region_pct = {req["region"]: req["pct"] for req in goal_region_reqs if "pct" in req}
        goal_ast = resolve_ast_refs(goal_ast_unresolved, {}, goal_region_pct)
        if goal_region_reqs:
            raw_goal = ast_to_text(goal_ast)

        self._raw_goal = raw_goal
        self._goal_ast = goal_ast
        self._goal_region_reqs = goal_region_reqs
        self._goal_indices = sorted(set(collect_leaves(goal_ast, "task"))) if goal_ast is not None else []

        # ------------------------------------------------------------------ #
        # 14. Determine forced-progression rewards                           #
        # ------------------------------------------------------------------ #
        forced_prog: set = set()
        for ast in parsed_reward_prereqs:
            forced_prog.update(collect_leaves(ast, "item", "item"))
        # Items a region's item(...) scope depends on gate every task in that
        # region, so they must be progression just like an item prereq's. The
        # same holds for item(...) scopes in task prereqs and the goal.
        for ast in parsed_region_prereqs.values():
            forced_prog.update(collect_leaves(ast, "item"))
        for ast in parsed_prereqs:
            forced_prog.update(collect_leaves(ast, "item", "task"))
        forced_prog.update(collect_leaves(goal_ast, "item", "task"))
        referenced_groups: set = set()
        for ast in parsed_reward_prereqs:
            referenced_groups.update(_collect_group_names(ast))
        for ast in parsed_region_prereqs.values():
            referenced_groups.update(_collect_group_names(ast))
        for ast in parsed_prereqs:
            referenced_groups.update(_collect_group_names(ast))
        referenced_groups.update(_collect_group_names(goal_ast))
        for gname, indices in group_to_reward_indices.items():
            # Progressive groups are always forced; other types only when referenced.
            if group_types.get(gname, "progressive") == "progressive" or gname in referenced_groups:
                forced_prog.update(indices)
        # Consumable items used in costs must be progression so AP places them accessibly
        for cname, idxs in consumable_groups.items():
            if consumable_demand.get(cname, 0) > 0:
                forced_prog.update(idxs)

        # ------------------------------------------------------------------ #
        # 15. Store all world state                                           #
        # ------------------------------------------------------------------ #
        self._tasks = tasks
        self._rewards = rewards
        self._reward_types = item_types
        self._item_consumable = item_consumable
        self._item_fillers = item_fillers
        # Early items: own item_early flag, or membership in a group flagged group_early.
        raw_group_early = [str(x).strip() for x in (self.options.group_early.value or [])]
        early_groups = {
            g for gi, g in enumerate(raw_prog_groups)
            if gi < len(raw_group_early) and raw_group_early[gi].lower() == "true"
        }
        # A subgroup inherits its parent's Early flag.
        early_groups |= {g for g, p in group_parent.items() if p in early_groups}
        self._item_early = [
            (i < len(item_early) and bool(item_early[i]))
            or (i < len(reward_to_group) and reward_to_group[i] in early_groups)
            for i in range(len(rewards))
        ]

        # Filler Scout / Filler Hint: each filler item in the pool reveals one task's
        # reward. Tasks are dealt out without repeats until every task has one, then
        # the deck is reshuffled. Drawn only for these modes, so other seeds are unchanged.
        self._filler_preview_targets: List[int] = []
        if int(self.options.task_reward_previews) in (3, 4):
            _fillers = [i for i, f in enumerate(item_fillers) if f]
            _pool = [t for t in range(n)
                     if not self.options.task_reward_previews_purchasable_only or task_cost_reqs[t]]
            _deck: List[int] = []
            while _pool and len(_deck) < len(_fillers):
                _batch = list(_pool)
                self.random.shuffle(_batch)
                _deck.extend(_batch)
            self._filler_preview_targets = [-1] * len(item_fillers)
            for _k, _i in enumerate(_fillers):
                if _k < len(_deck):
                    self._filler_preview_targets[_i] = _deck[_k]

        self._raw_prereqs = raw_prereqs_input
        # Region reqs a task inherits from its region's 'Depends on' (always ANDed);
        # the task's own region refs are evaluated inline in its prereq text.
        self._task_inherited_region_reqs = [
            reqs[own:] for reqs, own in zip(task_region_reqs, task_own_region_count)
        ]
        self._parsed_prereqs = parsed_prereqs
        self._raw_reward_prereqs = raw_reward_prereqs_input
        self._parsed_reward_prereqs = parsed_reward_prereqs
        self._raw_costs = raw_costs_input
        self._parsed_costs = parsed_costs
        self._task_cost_reqs = task_cost_reqs
        self._forced_progression_rewards = forced_prog
        self._lock_prereqs = bool(self.options.lock_prereqs)

        self._progressive_groups = raw_prog_groups
        self._progressive_group_colors = progressive_group_colors
        self._group_types = [group_types.get(g, "progressive") for g in raw_prog_groups]
        self._group_default_pcts = [group_default_pcts.get(g) for g in raw_prog_groups]
        self._reward_to_group = reward_to_group
        self._group_to_reward_indices = group_to_reward_indices
        self._group_parent = group_parent
        self._task_progressive_reqs = task_progressive_reqs
        self._regions = raw_regions
        self._clicker_mode = clicker_mode
        self._clicker_activations = clicker_activations
        self._clicker_manual = clicker_manual
        self._clicker_auto_complete = clicker_auto_complete
        self._clicker_renewable = clicker_renewable
        self._clicker_production = clicker_production
        self._clicker_click_power = clicker_click_power
        self._clicker_production_mult = clicker_production_mult
        self._clicker_click_mult = clicker_click_mult
        self._clicker_offline_mult = clicker_offline_mult
        self._clicker_distributed = clicker_distributed
        self._clicker_distribute_global = clicker_distribute_global
        self._clicker_offline_progress = clicker_offline_progress
        self._clicker_offline_rate = clicker_offline_rate
        self._clicker_region_offline_rate = clicker_region_offline_rate
        self._clicker_offline_cap_hours = clicker_offline_cap_hours
        self._region_default_pcts = region_default_pcts
        self._region_colors = region_colors
        self._region_parent = region_parent
        self._task_region = task_region
        self._task_descriptions = raw_task_description
        self._task_region_reqs = task_region_reqs
        self._region_to_task_indices = region_to_task_indices
        self._region_prereq_text = region_prereq_text
        self._region_prereq_exprs = region_prereq_exprs
        self._region_prereq_reqs = region_prereq_reqs
        self._parsed_region_prereqs = parsed_region_prereqs
        self._consumable_groups = consumable_groups

        # Stable per-generation names
        multi_slot = len(list(self.multiworld.get_game_worlds(self.game))) > 1
        _pname = self.multiworld.player_name[self.player]
        prefix = f"[{_pname}] " if multi_slot else ""

        self._reward_location_names = [f"{prefix}Task {i + 1} (Reward): {tasks[i]}" for i in range(n)]
        self._complete_location_names = [f"{prefix}Task {i + 1} (Complete): {tasks[i]}" for i in range(n)]

        for i, is_priority in enumerate(raw_task_priority):
            if is_priority:
                self.options.priority_locations.value.add(self._reward_location_names[i])
        self._reward_item_names = [
            f"{prefix}Item {i + 1}: {rewards[i]}" if rewards[i].strip() else f"{prefix}Item {i + 1}"
            for i in range(n)
        ]
        self._reward_display_names = list(self._reward_item_names)
        self._token_item_names = [f"{prefix}Task {i + 1} Complete" for i in range(n)]
        self._group_item_display_names: Dict[str, List[str]] = {
            gname: [self._reward_item_names[idx] for idx in indices]
            for gname, indices in group_to_reward_indices.items()
        }
        self._region_token_names: Dict[str, List[str]] = {
            rname: [self._token_item_names[idx] for idx in indices]
            for rname, indices in region_to_task_indices.items()
        }
        # Consumable group display names for logic (name -> [reward_item_names])
        self._consumable_group_display_names: Dict[str, List[str]] = {
            cname: [self._reward_item_names[idx] for idx in idxs]
            for cname, idxs in consumable_groups.items()
        }

    @classmethod
    def stage_generate_early(cls, multiworld) -> None:
        import worlds as _worlds

        task_worlds = list(multiworld.get_game_worlds(cls.game))

        item_name_to_id: Dict[str, int] = {}
        location_name_to_id: Dict[str, int] = {}

        for world in task_worlds:
            p = world.player
            # generate_early already built the final (selected, renumbered) names; the
            # IDs stay index-based: BASE + (player - 1) * MAX_TASKS + index.
            for i in range(len(world._tasks)):
                item_name_to_id[world._reward_item_names[i]] = BASE_ITEM_ID + (p - 1) * MAX_TASKS + i
                item_name_to_id[world._token_item_names[i]] = BASE_TOKEN_ID + (p - 1) * MAX_TASKS + i
                location_name_to_id[world._reward_location_names[i]] = BASE_REWARD_LOC_ID + (p - 1) * MAX_TASKS + i
                location_name_to_id[world._complete_location_names[i]] = BASE_COMPLETE_LOC_ID + (p - 1) * MAX_TASKS + i

        cls.item_name_to_id = item_name_to_id
        cls.location_name_to_id = location_name_to_id
        _worlds.network_data_package["games"][cls.game] = cls.get_data_package_data()

    def create_regions(self) -> None:
        menu = Region("Menu", self.player, self.multiworld)
        fallback = Region("Tasks", self.player, self.multiworld)

        ap_region_map: Dict[str, Region] = {
            rname: Region(rname, self.player, self.multiworld)
            for rname in self._regions
        }

        for i in range(len(self._tasks)):
            rlocname = self._reward_location_names[i]
            clocname = self._complete_location_names[i]
            target = ap_region_map.get(self._task_region[i], fallback)
            target.locations.append(
                TaskipelagoLocation(self.player, rlocname, self.location_name_to_id[rlocname], target)
            )
            target.locations.append(
                TaskipelagoLocation(self.player, clocname, self.location_name_to_id[clocname], target)
            )

        all_regions = [menu, fallback] + list(ap_region_map.values())
        self.multiworld.regions += all_regions
        for region in [fallback] + list(ap_region_map.values()):
            menu.connect(region)

    def create_items(self) -> None:
        for i, name in enumerate(self._reward_item_names):
            rt = self._reward_types[i] if i < len(self._reward_types) else "junk"
            forced = i in self._forced_progression_rewards
            cls = get_item_classification(rt, forced)

            self.multiworld.itempool.append(
                TaskipelagoItem(
                    name,
                    cls,
                    self.item_name_to_id[name],
                    self.player,
                )
            )
            # Archipelago's early_items: Fill.distribute_early_items places these in
            # sphere 1 locations (any world) before the main fill.
            if i < len(self._item_early) and self._item_early[i]:
                self.multiworld.early_items[self.player][name] = 1

    def set_rules(self) -> None:
        _set_rules(self)

    def generate_basic(self) -> None:
        for i, cname in enumerate(self._complete_location_names):
            token_name = self._token_item_names[i]
            complete_loc = self.multiworld.get_location(cname, self.player)
            complete_loc.place_locked_item(
                TaskipelagoItem(
                    token_name,
                    ItemClassification.progression,
                    self.item_name_to_id[token_name],
                    self.player,
                )
            )

        if self._goal_ast is not None:
            def goal_condition(state, ast=self._goal_ast, p=self.player,
                                tn=self._token_item_names, gi=self._group_item_display_names,
                                rt=self._region_token_names,
                                sn={"task": self._token_item_names, "item": self._reward_display_names}):
                return eval_node(ast, state, p, tn, gi, rt, sn)
            self.multiworld.completion_condition[self.player] = goal_condition
        else:
            reward_tokens = list(self._token_item_names)
            player = self.player
            self.multiworld.completion_condition[self.player] = lambda state: state.has_all(
                reward_tokens, player
            )

    def fill_slot_data(self) -> Dict[str, Any]:
        sent_item_names: List[str] = []
        sent_player_names: List[str] = []

        for loc_name in self._reward_location_names:
            item_name = ""
            player_name = "Unknown"
            try:
                loc = self.multiworld.get_location(loc_name, self.player)
                item = getattr(loc, "item", None)
                if item is not None:
                    item_name = str(getattr(item, "name", "") or "").strip()
                    recipient = getattr(item, "player", None)
                    if recipient is not None:
                        player_name = self.multiworld.player_name.get(
                            recipient, f"Player {recipient}"
                        )
            except Exception:
                pass

            sent_item_names.append(item_name)
            sent_player_names.append(player_name)

        return {
            "tasks": list(self._tasks),
            "items": list(self._rewards),
            "item_types": list(self._reward_types),
            "item_consumable": list(self._item_consumable),
            "item_fillers": list(self._item_fillers),
            "task_costs": list(self._raw_costs),
            "task_prereqs": list(self._raw_prereqs),
            "item_prereqs": list(self._raw_reward_prereqs),
            "lock_prereqs": bool(self._lock_prereqs),
            "hide_unreachable_tasks": bool(self._hide_unreachable_tasks),
            "death_link_pool": [
                str(x).strip()
                for x in self.options.death_link_pool.value
                if str(x).strip()
            ],
            "death_link_weights": list(self._death_link_weights),
            "death_link_amnesty": int(self._death_link_amnesty),
            "death_link_enabled": bool(self.options.death_link),
            "death_link_lock_tasks": bool(self.options.death_link_lock_tasks),
            "base_reward_location_id": BASE_REWARD_LOC_ID + (self.player - 1) * MAX_TASKS,
            "base_complete_location_id": BASE_COMPLETE_LOC_ID + (self.player - 1) * MAX_TASKS,
            "base_item_id": BASE_ITEM_ID + (self.player - 1) * MAX_TASKS,
            "base_token_id": BASE_TOKEN_ID + (self.player - 1) * MAX_TASKS,
            "sent_item_names": sent_item_names,
            "sent_player_names": sent_player_names,
            "goal_indices": sorted(self._goal_indices),
            "goal_expression": self._raw_goal,
            "goal_region_reqs": list(self._goal_region_reqs),
            "progressive_groups": list(self._progressive_groups),
            "progressive_group_colors": list(self._progressive_group_colors),
            "item_progressive_group": list(self._reward_to_group),
            "group_types": list(self._group_types),
            "group_default_pcts": list(self._group_default_pcts),
            "task_progressive_reqs": [
                [{"group": g, "count": c} for g, c in reqs]
                for reqs in self._task_progressive_reqs
            ],
            "task_cost_reqs": [
                [
                    [
                        {"consumable": r[0], "threshold": r[1]}
                        if len(r) == 2 else
                        # Renewable currency: met by any listed producer task being
                        # complete, or by `threshold` received when it is not None.
                        {"consumable": r[0], "threshold": r[1], "producers": list(r[2])}
                        for r in branch
                    ]
                    for branch in branches
                ]
                for branches in self._task_cost_reqs
            ],
            "task_cost_amounts": [
                [
                    [[name, amt] for name, amt in branch]
                    for branch in collect_cost_groups_per_branch(cost_ast)
                ] if cost_ast is not None else []
                for cost_ast in self._parsed_costs
            ],
            "consumable_groups": {
                cname: list(idxs) for cname, idxs in self._consumable_groups.items()
            },
            "regions": list(self._regions),
            "region_default_pcts": dict(self._region_default_pcts),
            "region_colors": list(self._region_colors),
            "region_parent": dict(self._region_parent),
            # Region refs to a parent count its subregions' tasks too; older seeds
            # lack the key and keep counting only a region's own tasks.
            "region_rollup": True,
            # Group refs to a parent count its subgroups' items too; older clients
            # lack group_rollup and count only a group's own items.
            "group_parent": dict(self._group_parent),
            "group_rollup": True,
            # Newer clients evaluate region refs inside task prereqs and the goal
            # expression (OR-aware); task_region_reqs / goal_region_reqs stay for
            # older clients, which AND every entry.
            "region_refs_inline": True,
            "task_inherited_region_reqs": [list(r) for r in self._task_inherited_region_reqs],
            # Only regions that use task(...) / item(...); older clients ignore it.
            "region_prereq_exprs": dict(self._region_prereq_exprs),
            "task_region": list(self._task_region),
            "task_region_reqs": [list(reqs) for reqs in self._task_region_reqs],
            "task_description": list(self._task_descriptions),
            "clicker_mode": bool(self._clicker_mode),
            "task_activations": list(self._clicker_activations),
            "task_manual": [bool(v) for v in self._clicker_manual],
            "task_auto_complete": [bool(v) for v in self._clicker_auto_complete],
            # [currency, amount] per task, or None; older seeds lack it (nothing renews).
            "task_renewable": [list(v) if v else None for v in self._clicker_renewable],
            "item_production": [list(v) for v in self._clicker_production],
            "item_click_power": [list(v) for v in self._clicker_click_power],
            "item_production_mult": [list(v) for v in self._clicker_production_mult],
            "item_click_mult": [list(v) for v in self._clicker_click_mult],
            "item_offline_mult": [list(v) for v in self._clicker_offline_mult],
            "region_distributed_production": dict(self._clicker_distributed),
            "clicker_distribute_global": bool(self._clicker_distribute_global),
            "clicker_offline_progress": bool(self._clicker_offline_progress),
            "clicker_offline_rate": self._clicker_offline_rate,
            "region_offline_rate": dict(self._clicker_region_offline_rate),
            "clicker_offline_cap_hours": int(self._clicker_offline_cap_hours),
            "bingo_mode": bool(self.options.bingo_mode),
            "bingo_dimension_x": int(self.options.bingo_dimension_x),
            "bingo_dimension_y": int(self.options.bingo_dimension_y),
            "bingoal": int(self.options.bingoal),
            "task_reward_previews": int(self.options.task_reward_previews),
            "task_reward_previews_purchasable_only": bool(self.options.task_reward_previews_purchasable_only),
            # Filler Scout / Filler Hint: reward index -> task index it reveals (-1: none).
            **({"filler_preview_targets": list(self._filler_preview_targets)}
               if self._filler_preview_targets else {}),
            # v1.1 F7: "key:#rrggbb" client colors, applied only while connected.
            "style_colors": [
                str(x).strip()
                for x in (self.options.style_colors.value or [])
                if str(x).strip()
            ],
        }


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _resolve_quoted_names(text: str, names: list) -> Tuple[str, List[str]]:
    """Replace "Quoted Name" tokens with the 1-based index of the first matching entry."""
    errors: List[str] = []
    def _replacer(m: "_re.Match") -> str:
        name = m.group(1)
        for i, n in enumerate(names):
            if n == name:
                return str(i + 1)
        errors.append(f'No entry found named "{name}"')
        return m.group(0)
    result = _re.sub(r'"([^"]*)"', _replacer, text)
    return result, errors


def _resolve_quoted_copy_names(text: str, names: list) -> str:
    """Replace "Quoted Name"*Y with INDEX*Y (first matching editor row); unknown names are left
    for _resolve_quoted_names to report."""
    def _replacer(m: "_re.Match") -> str:
        name = m.group(1)
        for i, n in enumerate(names):
            if n == name:
                return f"{i + 1}*{m.group(2)}"
        return m.group(0)
    return _re.sub(r'"([^"]*)"\*(\d+)', _replacer, text) if text else text


def _prereq_scopes(n_tasks: int, n_items: int, regions, groups) -> dict:
    """scoped_domains for parse_prereq on task prereqs, item prereqs and goal_tasks:
    task(...) holds a task prereq (task indices, region names) and item(...) an
    item prereq (item indices, item group names)."""
    return {
        "task": {"n": n_tasks, "groups": None, "regions": regions,
                 "const": n_tasks, "label": "task(...) scope"},
        "item": {"n": n_items, "groups": groups, "regions": None,
                 "const": n_tasks, "label": "item(...) scope"},
    }


def _translate_prereq_indices(
    text: str,
    editor_to_yaml: List[List[int]],
    and_multi: bool,
) -> str:
    """
    Translate integer indices in a prereq string from editor-space to YAML-space.
    editor_to_yaml[i] = list of 0-based YAML indices for editor row i.
    If and_multi=True, multi-copy tasks become an AND expression (all copies required).
    If and_multi=False, multi-copy items become an OR expression (any copy sufficient).
    INDEX*Y always becomes an AND of the first Y copies of row INDEX.
    Integers in name tokens (e.g. "group-50") are left untouched.
    """
    if not text:
        return text

    result = []
    i = 0
    while i < len(text):
        c = text[i]

        if c.isspace():
            result.append(c)
            i += 1
            continue

        if text[i:i+2] in ("&&", "||"):
            result.append(text[i:i+2])
            i += 2
            continue

        if c in ("(", ")", ","):
            result.append(c)
            i += 1
            continue

        # Name token: consume until whitespace/operator/paren - leave as-is
        if c.isalpha() or c == '_':
            j = i
            while j < len(text):
                ch = text[j]
                if ch.isspace() or ch in ("(", ")", ","):
                    break
                if text[j:j+2] in ("&&", "||"):
                    break
                j += 1
            result.append(text[i:j])
            i = j
            continue

        # Integer: translate to YAML indices
        if c.isdigit():
            j = i
            while j < len(text) and text[j].isdigit():
                j += 1
            editor_idx_1 = int(text[i:j])
            editor_idx_0 = editor_idx_1 - 1
            k = j + 1
            while k < len(text) and text[k].isdigit():
                k += 1
            if j < len(text) and text[j] == '*' and k > j + 1:
                # INDEX*Y: the first Y copies of this row
                y = int(text[j+1:k])
                if not 0 <= editor_idx_0 < len(editor_to_yaml):
                    raise Exception(f"Taskipelago: prereq index '{editor_idx_1}' in '{text}' is out of range.")
                copies_1 = [c + 1 for c in editor_to_yaml[editor_idx_0]]
                if not 1 <= y <= len(copies_1):
                    raise Exception(
                        f"Taskipelago: '{editor_idx_1}*{y}' in '{text}' asks for {y} copies "
                        f"but row {editor_idx_1} has a count of {len(copies_1)}."
                    )
                if y == 1:
                    result.append(str(copies_1[0]))
                else:
                    result.append("(" + " && ".join(str(c) for c in copies_1[:y]) + ")")
                i = k
                continue
            if 0 <= editor_idx_0 < len(editor_to_yaml):
                yaml_idxs_0 = editor_to_yaml[editor_idx_0]
                yaml_idxs_1 = [k + 1 for k in yaml_idxs_0]
                if len(yaml_idxs_1) == 1:
                    result.append(str(yaml_idxs_1[0]))
                elif and_multi:
                    result.append("(" + " && ".join(str(k) for k in yaml_idxs_1) + ")")
                else:
                    result.append("(" + " || ".join(str(k) for k in yaml_idxs_1) + ")")
            else:
                result.append(text[i:j])
            i = j
            continue

        result.append(c)
        i += 1

    return "".join(result)


def _resolve_typed_group_refs(
    node: Node | None,
    task_idx: int,
    group_types: Dict[str, str],
    group_default_pcts: Dict[str, int | None],
    group_to_reward_indices: Dict[str, List[int]],
) -> Tuple[Node | None, bool]:
    """Turn typed group refs into ("group_count", name, C); a zero count becomes an empty
    AND (always true). Returns (node, changed). Plain progressive refs are left alone."""
    import math as _math
    if node is None or isinstance(node, int):
        return node, False
    op = node[0]
    if op in ("and", "or", "scoped_task", "scoped_item"):
        kids = [
            _resolve_typed_group_refs(c, task_idx, group_types, group_default_pcts, group_to_reward_indices)
            for c in node[1]
        ]
        if not any(ch for _, ch in kids):
            return node, False
        return (op, [k for k, _ in kids]), True
    if op not in ("group_ref", "group_count"):
        return node, False
    _, gname, val = node
    gtype = group_types.get(gname, "progressive")
    dpct = group_default_pcts.get(gname)
    size = len(group_to_reward_indices.get(gname, []))
    if gtype == "progressive" and not (op == "group_ref" and val is None and dpct is not None):
        return node, False
    if size == 0:
        raise Exception(
            f"Taskipelago: task {task_idx + 1} references item group '{gname}' "
            f"which has no items assigned to it."
        )
    if op == "group_count":
        if val < 1 or val > size:
            raise Exception(
                f"Taskipelago: task {task_idx + 1} uses '{gname}*{val}' but group "
                f"'{gname}' only has {size} item(s)."
            )
        return node, False
    pct = dpct if val is None else val
    if pct < 0 or pct > 100:
        raise Exception(
            f"Taskipelago: task {task_idx + 1} uses '{gname}-{pct}' but the percentage must be 0-100."
        )
    count = _math.ceil(size * pct / 100)
    return (("and", []) if count == 0 else ("group_count", gname, count)), True


def _collect_group_names(node: Node | None) -> set:
    """Group names referenced by resolved group/group_count nodes."""
    if node is None or isinstance(node, int):
        return set()
    op = node[0]
    if op in ("group", "group_count", "group_ref"):
        return {node[1]}
    if op in ("and", "or", "scoped_task", "scoped_item"):
        out: set = set()
        for c in node[1]:
            out |= _collect_group_names(c)
        return out
    return set()


def _compute_topo_depths(parsed_prereqs: list, n: int, parsed_reward_prereqs: list | None = None) -> List[int]:
    """Return a list of topological depths for each task (0 = no prereqs)."""
    depths = [-1] * n
    computing = [False] * n

    def depth(v: int) -> int:
        if depths[v] >= 0:
            return depths[v]
        if computing[v]:
            return 0  # cycle; handled elsewhere
        computing[v] = True
        prereq_ast = parsed_prereqs[v] if v < len(parsed_prereqs) else None
        deps = collect_leaves(prereq_ast, "task")
        if parsed_reward_prereqs is not None and v < len(parsed_reward_prereqs):
            deps = deps + collect_leaves(parsed_reward_prereqs[v], "task", "item")
        d = (max(depth(u) for u in deps) + 1) if deps else 0
        computing[v] = False
        depths[v] = d
        return d

    for i in range(n):
        depth(i)
    return depths


def _assert_no_cycles(parsed_prereqs: list, n: int, parsed_reward_prereqs: list | None = None) -> None:
    """DFS cycle detection on the prereq graph. An item prereq's task(...) scope
    adds task edges too."""
    visiting: set = set()
    visited: set = set()

    def dfs(v: int) -> None:
        if v in visiting:
            raise Exception("Taskipelago: prereq graph contains a cycle. Fix your prereqs.")
        if v in visited:
            return
        visiting.add(v)
        deps = collect_leaves(parsed_prereqs[v], "task")
        if parsed_reward_prereqs is not None:
            deps = deps + collect_leaves(parsed_reward_prereqs[v], "task", "item")
        for u in deps:
            dfs(u)
        visiting.discard(v)
        visited.add(v)

    for i in range(n):
        dfs(i)


def _assert_no_region_cycles(region_names: List[str], region_prereq_reqs: Dict[str, List[dict]]) -> None:
    """3-color DFS cycle detection on the region-dependency graph."""
    graph = {r: [req["region"] for req in region_prereq_reqs.get(r, [])] for r in region_names}
    visiting: set = set()
    visited: set = set()
    path: List[str] = []

    def dfs(r: str) -> None:
        if r in visiting:
            cycle_start = path.index(r)
            cycle_str = " -> ".join(path[cycle_start:] + [r])
            raise Exception(
                f"Taskipelago: region dependency cycle detected: {cycle_str}. "
                f"Fix your region prereqs."
            )
        if r in visited:
            return
        visiting.add(r)
        path.append(r)
        for dep in graph.get(r, []):
            dfs(dep)
        path.pop()
        visiting.discard(r)
        visited.add(r)

    for r in region_names:
        dfs(r)


# --- Client launcher registration ---

def launch_client(*args):
    from .webhost import launch
    launch_subprocess(launch, name="TaskipelagoClient", args=args)


components.append(
    Component(
        "Taskipelago Client",
        func=launch_client,
        component_type=Type.CLIENT,
        game_name="Taskipelago",
        supports_uri=True,
    )
)
