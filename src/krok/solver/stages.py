import math
from collections import defaultdict
from dataclasses import dataclass

from ortools.sat.python import cp_model

from krok.model import to_minutes
from krok.validation.context import meeting_end, min_between

from .domains import SolverContext, compress_to_intervals, meeting_min_between

SMALL_MEETINGS = 40
WEIGHT_SCALE = 100


@dataclass
class ScheduleSolution:
  day_of: dict[int, str]
  start_of: dict[int, int]
  end_of: dict[int, int]
  status: int
  objective: float
  best_bound: float


def _is_small_model(ctx: SolverContext) -> bool:
  return sum(1 for m in ctx.meetings if m.pinned is None) <= SMALL_MEETINGS


def _configure_solver(solver: cp_model.CpSolver, time_limit: float, small: bool, probing: int = 0) -> None:
  solver.parameters.max_time_in_seconds = max(0.01, time_limit)
  solver.parameters.random_seed = 42
  solver.parameters.cp_model_probing_level = probing
  solver.parameters.num_workers = 1 if small else 8


def _check_not_invalid(status: int, stage: str) -> None:
  if status == cp_model.MODEL_INVALID:
    raise RuntimeError(f"CP-SAT MODEL_INVALID in {stage}")


def _build_start_vars(model: cp_model.CpModel, ctx: SolverContext, idx: int, starts_allowed: list[int],
                      use_exact_overrides: bool):
  grid = ctx.ds.config.time_grid
  unit = ctx.time_unit
  base = ctx.day_start
  units = ctx.meetings[idx].cls.units_per_meeting
  k_ivs = compress_to_intervals(starts_allowed, unit, base)
  kv = model.new_int_var_from_domain(cp_model.Domain.from_intervals(k_ivs), f"k_{idx}")

  tuples = [(s, meeting_min_between(ctx, s), meeting_end(grid, s, units)) for s in starts_allowed]
  by_pair: dict[tuple[int, int], list[int]] = defaultdict(list)
  for s, mb, e in tuples:
    by_pair[(mb // unit, (e - s) // unit)].append(s)

  if len(by_pair) == 1:
    mb_u, dur_u = next(iter(by_pair))
    return kv, kv - mb_u, dur_u + mb_u, kv + dur_u, dur_u, mb_u

  if not use_exact_overrides:
    max_mb = max(p[0] for p in by_pair)
    max_dur = max(p[1] for p in by_pair)
    return kv, kv - max_mb, max_dur + max_mb, kv + max_dur, max_dur, max_mb

  if len(by_pair) == 2:
    (mb0, d0), (mb1, d1) = sorted(by_pair, key=lambda p: -len(by_pair[p]))
    b_ovr = model.new_bool_var(f"ovr_{idx}")
    model.add_linear_expression_in_domain(
      kv, cp_model.Domain.from_intervals(compress_to_intervals(by_pair[(mb1, d1)], unit, base)),
    ).only_enforce_if(b_ovr)
    model.add_linear_expression_in_domain(
      kv, cp_model.Domain.from_intervals(compress_to_intervals(by_pair[(mb0, d0)], unit, base)),
    ).only_enforce_if(b_ovr.Not())
    k_lo, k_hi = k_ivs[0][0], k_ivs[-1][1]
    esv = model.new_int_var(k_lo - max(mb0, mb1), k_hi - min(mb0, mb1), f"es_{idx}")
    ev = model.new_int_var(k_lo + min(d0, d1), k_hi + max(d0, d1), f"e_{idx}")
    iv_sz = model.new_int_var(min(d0 + mb0, d1 + mb1), max(d0 + mb0, d1 + mb1), f"isz_{idx}")
    model.add(esv == kv - mb0 - (mb1 - mb0) * b_ovr)
    model.add(ev == kv + d0 + (d1 - d0) * b_ovr)
    model.add(iv_sz == d0 + mb0 + (d1 + mb1 - d0 - mb0) * b_ovr)
    return kv, esv, iv_sz, ev, d0 + (d1 - d0) * b_ovr, mb0 + (mb1 - mb0) * b_ovr

  scaled = [((s - base) // unit, mb // unit, (e - base) // unit) for s, mb, e in tuples]
  mb_v = model.new_int_var(min(t[1] for t in scaled), max(t[1] for t in scaled), f"mb_{idx}")
  ev = model.new_int_var(min(t[2] for t in scaled), max(t[2] for t in scaled), f"e_{idx}")
  model.add_allowed_assignments([kv, mb_v, ev], scaled)
  esv = model.new_int_var(min(t[0] - t[1] for t in scaled), max(t[0] - t[1] for t in scaled), f"es_{idx}")
  iv_sz = model.new_int_var(min(t[2] - t[0] + t[1] for t in scaled), max(t[2] - t[0] + t[1] for t in scaled), f"isz_{idx}")
  model.add(esv == kv - mb_v)
  model.add(iv_sz == ev - esv)
  return kv, esv, iv_sz, ev, ev - kv, mb_v


def _min_possible_between(grid, check_break: bool) -> int:
  if not check_break:
    return 0
  values = [grid.breaks.min_between_classes_minutes,
            *(o.min_between_classes_minutes for o in grid.breaks.overrides if o.min_between_classes_minutes is not None)]
  return min(values)


def _max_meetings_in_window(grid, start: int, end: int, units: int, check_break: bool) -> int:
  day_start = to_minutes(grid.day_start)
  if grid.allowed_start_times is not None:
    starts = sorted(to_minutes(t) for t in grid.allowed_start_times if start <= to_minutes(t) < end)
  else:
    step = grid.start_step_minutes
    first = start if (start - day_start) % step == 0 else start + step - (start - day_start) % step
    starts = list(range(first, end, step))
  intervals = sorted((meeting_end(grid, s, units), s) for s in starts if meeting_end(grid, s, units) <= end)
  count = 0
  last_end = -10**9
  for e, s in intervals:
    req = min_between(grid, s) if check_break else 0
    if s >= last_end + req:
      count += 1
      last_end = e
  return count


def assign_lecturers(ctx: SolverContext, time_limit: float,
                     forbidden_loads: list[tuple[str, list[str]]] = ()) -> tuple[int, dict[str, str]]:
  ds = ctx.ds
  state = ctx.state
  grid = ds.config.time_grid
  check_break = ctx.enabled("przerwa-miedzy-zajeciami")
  min_mb = _min_possible_between(grid, check_break)
  model = cp_model.CpModel()
  use_lec: dict[tuple[str, str], cp_model.IntVar] = {}

  stab_w = ctx.soft_weight("stabilnosc-planu")
  lec_changes = []
  for c in ds.classes:
    cands = ctx.eligible_lecturers[c.id]
    if not cands:
      return cp_model.INFEASIBLE, {}
    lbools = [model.new_bool_var(f"l_{c.id}_{lid}") for lid in cands]
    for lid, b in zip(cands, lbools):
      use_lec[(c.id, lid)] = b
    model.add_exactly_one(lbools)
    pref_counts: dict[str, int] = defaultdict(int)
    for idx in ctx.class_meetings[c.id]:
      pref = ctx.meetings[idx].preferred
      if pref is not None and ctx.meetings[idx].pinned is None:
        pref_counts[pref.lecturer_id] += 1
    if pref_counts:
      best_pl = max(pref_counts, key=lambda lid: pref_counts[lid])
      if (c.id, best_pl) in use_lec:
        model.add_hint(use_lec[(c.id, best_pl)], 1)
      if stab_w > 0:
        for lid, cnt in pref_counts.items():
          if (c.id, lid) in use_lec:
            lec_changes.append(cnt * (1 - use_lec[(c.id, lid)]))

  for lid, cids in forbidden_loads:
    terms = [use_lec[(cid, lid)] for cid in cids if (cid, lid) in use_lec]
    if len(terms) == len(cids) and terms:
      model.add(sum(terms) <= len(terms) - 1)

  max_load = model.new_int_var(0, 1000, "max_load")
  check_limit = ctx.enabled("limit-godzin-prowadzacego")
  check_avail = ctx.enabled("dostepnosc-prowadzacego")
  check_lec_col = ctx.enabled("kolizja-prowadzacych")
  check_day_hours = ctx.enabled("godziny-dnia")
  distinct_units = sorted({c.units_per_meeting for c in ds.classes})

  for lec in ds.lecturers:
    for w in ctx.weeks:
      terms = [c.units_per_week * use_lec[(c.id, lec.id)] for c in ds.classes
               if (c.id, lec.id) in use_lec and c.parity in ("every", w)]
      if terms and check_limit:
        model.add(sum(terms) <= lec.max_units_weekly)
        if lec.max_units_weekly > 0:
          model.add(sum(terms) * 100 <= max_load * lec.max_units_weekly)
    if check_avail and check_lec_col and check_day_hours:
      av_days = state.lecturer_availability[lec.id]
      for mode, days in grid.days_by_study_mode.items():
        windows = [(s, e) for d in days for s, e in av_days.get(d, [])]
        if not windows:
          continue
        for u in distinct_units:
          cap_u = sum(_max_meetings_in_window(grid, s, e, u, check_break) for s, e in windows)
          for w in ctx.weeks:
            terms_u = [c.meetings_per_week * use_lec[(c.id, lec.id)] for c in ds.classes
                       if (c.id, lec.id) in use_lec and state.classes[c.id].study_mode == mode
                       and c.units_per_meeting >= u and c.parity in ("every", w)]
            if terms_u:
              model.add(sum(terms_u) <= cap_u)
        av_min = sum(e - s for s, e in windows)
        padded_cap = sum(e - s + min_mb for s, e in windows)
        for w in ctx.weeks:
          terms = [(state.classes[c.id].meeting_minutes + min_mb) * c.meetings_per_week * use_lec[(c.id, lec.id)]
                   for c in ds.classes
                   if (c.id, lec.id) in use_lec and state.classes[c.id].study_mode == mode and c.parity in ("every", w)]
          if terms and padded_cap > 0:
            model.add(sum(terms) <= padded_cap)
            if av_min > 0:
              model.add(sum(terms) * 100 <= max_load * av_min)

  if lec_changes:
    model.minimize(10000 * sum(lec_changes) + max_load)
  else:
    model.minimize(max_load)
  solver = cp_model.CpSolver()
  _configure_solver(solver, time_limit, small=_is_small_model(ctx), probing=0)
  status = solver.solve(model)
  _check_not_invalid(status, "assign_lecturers")
  if status not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
    return status, {}
  chosen = {c.id: next(lid for lid in ctx.eligible_lecturers[c.id] if solver.value(use_lec[(c.id, lid)]))
            for c in ds.classes}
  return status, chosen


def find_infeasible_lecturers(ctx: SolverContext, chosen_lecturers: dict[str, str],
                              remaining) -> list[tuple[str, list[str]]]:
  if not ctx.enabled("kolizja-prowadzacych"):
    return []
  grid = ctx.ds.config.time_grid
  by_lec: dict[str, list[int]] = defaultdict(list)
  for m in ctx.meetings:
    by_lec[chosen_lecturers[m.cls.id]].append(m.index)
  bad: list[tuple[str, list[str]]] = []
  for lid, idxs in by_lec.items():
    if len(idxs) <= 1:
      continue
    rem = remaining()
    if rem <= 0.05:
      break
    model = cp_model.CpModel()
    day_iv: dict[tuple[int, str], cp_model.IntervalVar] = {}
    feasible_local = True
    for i in idxs:
      m = ctx.meetings[i]
      dstarts = {d: ctx.lecturer_day_starts[(i, lid, d)] for d in m.days if (i, lid, d) in ctx.lecturer_day_starts}
      if not dstarts:
        feasible_local = False
        break
      all_s = sorted({s for ss in dstarts.values() for s in ss})
      kv, esv, iv_sz, ev, _, _ = _build_start_vars(model, ctx, i, all_s, True)
      dbools = []
      for d, ss in dstarts.items():
        b = model.new_bool_var(f"d_{i}_{d}")
        dbools.append(b)
        ivs = compress_to_intervals(ss, ctx.time_unit, ctx.day_start)
        model.add_linear_expression_in_domain(kv, cp_model.Domain.from_intervals(ivs)).only_enforce_if(b)
        day_iv[(i, d)] = model.new_optional_interval_var(esv, iv_sz, ev, b, f"iv_{i}_{d}")
      model.add_exactly_one(dbools)
    if not feasible_local:
      bad.append((lid, sorted({ctx.meetings[i].cls.id for i in idxs})))
      continue
    for w in _entity_weeks(ctx, idxs):
      for d in grid.days:
        ivs = [day_iv[(i, d)] for i in idxs if (i, d) in day_iv and ctx.meetings[i].cls.parity in ("every", w)]
        if len(ivs) > 1:
          model.add_no_overlap(ivs)
    solver = cp_model.CpSolver()
    _configure_solver(solver, min(0.5, rem), small=True, probing=0)
    if solver.solve(model) == cp_model.INFEASIBLE:
      bad.append((lid, sorted({ctx.meetings[i].cls.id for i in idxs})))
  return bad


def _entity_weeks(ctx: SolverContext, indices: list[int]) -> tuple[str, ...]:
  if len(ctx.weeks) == 1:
    return ctx.weeks
  if any(ctx.meetings[i].cls.parity != "every" for i in indices):
    return ctx.weeks
  return ("every",)


def _add_time_constraints(model: cp_model.CpModel, ctx: SolverContext, k_vars: list, end_vars: list,
                          dur_exprs: list, mb_exprs: list, on_day: dict, day_iv: dict,
                          extra_travel_pairs: list[tuple[int, int, int]], optimize: bool = True,
                          chosen_lecturers: dict[str, str] | None = None,
                          use_lec: dict[tuple[str, str], cp_model.IntVar] | None = None,
                          stability_only: bool = False):
  ds = ctx.ds
  state = ctx.state
  grid = ds.config.time_grid
  unit = ctx.time_unit
  base = ctx.day_start
  t_max = (ctx.day_end - base) // unit

  check_group_col = ctx.enabled("kolizja-grup")
  check_max_u = ctx.enabled("max-jednostek-dziennie")
  max_u = ctx.rules["max-jednostek-dziennie"].params["maxUnits"] if check_max_u else 0
  gap_w = ctx.soft_weight("okienka-studentow") if optimize and not stability_only else 0.0
  long_gap_w = ctx.soft_weight("najdluzsze-okienko") if optimize and not stability_only else 0.0
  longest_u = (math.ceil(ctx.rules["najdluzsze-okienko"].params["maxGapMinutes"] / unit)
               if long_gap_w > 0 else 0)
  even_w = ctx.soft_weight("rownomierny-rozklad") if optimize and not stability_only else 0.0
  gap_terms: dict[str, list] = defaultdict(list)
  long_gap_terms: dict[str, list] = defaultdict(list)
  even_terms: dict[str, list] = defaultdict(list)

  multi_week = len(ctx.weeks) > 1
  for leaf in state.leaf_groups:
    ancs = set(state.ancestors[leaf.id])
    mode = next(p.study_mode for p in ds.programs if p.id == leaf.program_id)
    mode_days = grid.days_by_study_mode[mode]
    days = mode_days if ctx.enabled("godziny-dnia") else grid.days
    lm_all = [m.index for m in ctx.meetings if m.cls.group_id in ancs]
    for w in _entity_weeks(ctx, lm_all):
      lm = [i for i in lm_all if ctx.meetings[i].cls.parity in ("every", w)]
      day_units_by_day: dict[str, object] = {}
      for d in days:
        present = [i for i in lm if (i, d) in on_day]
        if not present:
          day_units_by_day[d] = 0
          continue
        du_expr = sum(ctx.meetings[i].cls.units_per_meeting * on_day[(i, d)] for i in present)
        day_units_by_day[d] = du_expr
        if check_group_col and len(present) > 1:
          model.add_no_overlap([day_iv[(i, d)] for i in present])
        if check_max_u:
          model.add(du_expr <= max_u)
        if (gap_w > 0 or long_gap_w > 0) and len(present) > 1:
          if any(ctx.meetings[i].pinned is None for i in present):
            has_any = model.new_bool_var(f"ha_{leaf.id}_{d}_{w}")
            model.add_max_equality(has_any, [on_day[(i, d)] for i in present])
            min_s = model.new_int_var(0, t_max, f"ms_{leaf.id}_{d}_{w}")
            max_e = model.new_int_var(0, t_max, f"me_{leaf.id}_{d}_{w}")
            for i in present:
              model.add(min_s <= k_vars[i]).only_enforce_if(on_day[(i, d)])
              model.add(max_e >= end_vars[i]).only_enforce_if(on_day[(i, d)])
            dur_sum = sum(
              ((meeting_end(grid, ctx.meetings[i].starts[0], ctx.meetings[i].cls.units_per_meeting)
                - ctx.meetings[i].starts[0]) // unit) * on_day[(i, d)]
              for i in present
            )
            mb_base = grid.breaks.min_between_classes_minutes // unit if ctx.enabled("przerwa-miedzy-zajeciami") else 0
            sg = model.new_int_var(0, t_max, f"sg_{leaf.id}_{d}_{w}")
            active = dur_sum + mb_base * sum(on_day[(i, d)] for i in present)
            model.add(sg >= max_e - min_s - active + mb_base).only_enforce_if(has_any)
            if gap_w > 0:
              if w == "every" and multi_week:
                for wk in ctx.weeks:
                  gap_terms[wk].append(sg)
              else:
                gap_terms[w].append(sg)
            if long_gap_w > 0:
              if longest_u > 0:
                lg_cnt = model.new_int_var(0, t_max // longest_u, f"lg_{leaf.id}_{d}_{w}")
                slack = max(0, longest_u - mb_base - 1)
                model.add(sg <= longest_u * lg_cnt + slack).only_enforce_if(has_any)
              else:
                lg_cnt = model.new_int_var(0, len(present) - 1, f"lg_{leaf.id}_{d}_{w}")
                model.add(lg_cnt >= sum(on_day[(i, d)] for i in present) - 1).only_enforce_if(has_any)
              if w == "every" and multi_week:
                for wk in ctx.weeks:
                  long_gap_terms[wk].append(lg_cnt)
              else:
                long_gap_terms[w].append(lg_cnt)
          elif multi_week:
            pinned_ivs = sorted(
              (to_minutes(ctx.meetings[i].pinned.start),
               meeting_end(grid, to_minutes(ctx.meetings[i].pinned.start), ctx.meetings[i].cls.units_per_meeting))
              for i in present if ctx.meetings[i].pinned.day == d
            )
            if len(pinned_ivs) > 1:
              mb_base = grid.breaks.min_between_classes_minutes // unit if ctx.enabled("przerwa-miedzy-zajeciami") else 0
              span_u = (max(e for _, e in pinned_ivs) - min(s for s, _ in pinned_ivs)) // unit
              dur_u = sum((e - s) // unit for s, e in pinned_ivs)
              sg_const = max(0, span_u - dur_u - mb_base * (len(pinned_ivs) - 1))
              if gap_w > 0 and sg_const > 0:
                for wk in (ctx.weeks if w == "every" else (w,)):
                  gap_terms[wk].append(sg_const)
              if long_gap_w > 0:
                lg_const = (max(0, (sg_const + mb_base) // longest_u) if longest_u > 0 else len(pinned_ivs) - 1)
                if lg_const > 0:
                  for wk in (ctx.weeks if w == "every" else (w,)):
                    long_gap_terms[wk].append(lg_const)
      if even_w > 0 and len(mode_days) > 1:
        if any(ctx.meetings[i].pinned is None for i in lm):
          total_u = sum(ctx.meetings[i].cls.units_per_meeting for i in lm)
          du_cap = min(max_u, total_u) if check_max_u else total_u
          max_du = model.new_int_var(0, du_cap, f"mxd_{leaf.id}_{w}")
          min_du = model.new_int_var(0, du_cap, f"mnd_{leaf.id}_{w}")
          for d in mode_days:
            du_expr = day_units_by_day.get(d, 0)
            model.add(max_du >= du_expr)
            model.add(min_du <= du_expr)
          spread = max_du - min_du
          if w == "every" and multi_week:
            for wk in ctx.weeks:
              even_terms[wk].append(spread)
          else:
            even_terms[w].append(spread)
        elif multi_week:
          per_day = [
            sum(ctx.meetings[i].cls.units_per_meeting for i in lm if ctx.meetings[i].pinned.day == d)
            for d in mode_days
          ]
          spread_const = max(per_day) - min(per_day)
          if spread_const > 0:
            for wk in (ctx.weeks if w == "every" else (w,)):
              even_terms[wk].append(spread_const)

  if ctx.enabled("kolizja-sal"):
    check_type = ctx.enabled("typ-sali")
    check_cap = ctx.enabled("pojemnosc-sali")
    by_type: dict[str | None, list] = defaultdict(list)
    for (_, rt), rlist in ctx.rooms_by_bt.items():
      by_type[rt].extend(rlist)
    for rt, rlist in by_type.items():
      rt_m = [m.index for m in ctx.meetings if (m.cls.room_type if check_type else None) == rt]
      if not rt_m:
        continue
      sizes = sorted({ctx.meetings[i].group_size for i in rt_m}) if check_cap else [0]
      for sz in sizes:
        cap = sum(1 for r in rlist if not check_cap or r.capacity >= sz)
        big = [i for i in rt_m if not check_cap or ctx.meetings[i].group_size >= sz]
        if len(big) <= cap:
          continue
        for d in grid.days:
          cand = [i for i in big if (i, d) in day_iv]
          if len(cand) <= cap:
            continue
          for w in _entity_weeks(ctx, cand):
            ivs = [day_iv[(i, d)] for i in cand if ctx.meetings[i].cls.parity in ("every", w)]
            if len(ivs) > cap:
              model.add_cumulative(ivs, [1] * len(ivs), cap)

  for i, j, req_gap_u in extra_travel_pairs:
    common_days = [d for d in grid.days if (i, d) in on_day and (j, d) in on_day]
    for d in common_days:
      both = model.new_bool_var(f"tb_{i}_{j}_{d}")
      model.add_bool_and([on_day[(i, d)], on_day[(j, d)]]).only_enforce_if(both)
      model.add_bool_or([on_day[(i, d)].Not(), on_day[(j, d)].Not(), both])
      ibj = model.new_bool_var(f"tord_{i}_{j}_{d}")
      model.add(k_vars[j] >= end_vars[i] + req_gap_u).only_enforce_if([both, ibj])
      model.add(k_vars[i] >= end_vars[j] + req_gap_u).only_enforce_if([both, ibj.Not()])

  late_w = ctx.soft_weight("pozne-zajecia") if optimize and not stability_only else 0.0
  late_terms: dict[str, list] = defaultdict(list)
  if late_w > 0:
    late_rule = ctx.rules["pozne-zajecia"]
    after_u = (to_minutes(late_rule.params["after"]) - base) // unit
    late_modes = set(late_rule.params["studyModes"])
    for m in ctx.meetings:
      if m.study_mode not in late_modes:
        continue
      if after_u >= t_max:
        continue
      if m.pinned is not None:
        if multi_week:
          ps = to_minutes(m.pinned.start)
          pe = meeting_end(grid, ps, m.cls.units_per_meeting)
          late_const = max(0, (pe - base) // unit - max((ps - base) // unit, max(0, after_u)))
          if late_const > 0:
            for w in ctx.weeks:
              if m.cls.parity in ("every", w):
                late_terms[w].append(late_const)
        continue
      eff_s = model.new_int_var(max(0, after_u), t_max, f"ls_{m.index}")
      model.add_max_equality(eff_s, [k_vars[m.index], max(0, after_u)])
      lv = model.new_int_var(0, t_max - max(0, after_u), f"late_{m.index}")
      model.add_max_equality(lv, [0, end_vars[m.index] - eff_s])
      for w in ctx.weeks:
        if m.cls.parity in ("every", w):
          late_terms[w].append(lv)

  stab_w = ctx.soft_weight("stabilnosc-planu") if (optimize or stability_only) else 0.0
  stab_terms: dict[str, list] = defaultdict(list)
  if stab_w > 0:
    for m in ctx.meetings:
      if m.preferred is None or m.pinned is not None:
        continue
      pref = m.preferred
      pref_day = pref.day
      pref_start = to_minutes(pref.start)
      if (m.index, pref_day) not in on_day:
        continue
      if pref_start not in ctx.lecturer_day_starts.get((m.index, pref.lecturer_id, pref_day), ()):
        continue
      pref_k = (pref_start - base) // unit
      if chosen_lecturers is not None:
        if chosen_lecturers[m.cls.id] != pref.lecturer_id:
          continue
        same_k = model.new_bool_var(f"sk_{m.index}")
        model.add(k_vars[m.index] == pref_k).only_enforce_if(same_k)
        model.add(k_vars[m.index] != pref_k).only_enforce_if(same_k.Not())
        moved = model.new_bool_var(f"mv_{m.index}")
        model.add_bool_and([on_day[(m.index, pref_day)], same_k]).only_enforce_if(moved.Not())
        model.add_bool_or([on_day[(m.index, pref_day)].Not(), same_k.Not()]).only_enforce_if(moved)
      elif use_lec is not None:
        if (m.cls.id, pref.lecturer_id) not in use_lec:
          continue
        same_k = model.new_bool_var(f"sk_{m.index}")
        model.add(k_vars[m.index] == pref_k).only_enforce_if(same_k)
        model.add(k_vars[m.index] != pref_k).only_enforce_if(same_k.Not())
        moved = model.new_bool_var(f"mv_{m.index}")
        pl_var = use_lec[(m.cls.id, pref.lecturer_id)]
        model.add_bool_and([pl_var, on_day[(m.index, pref_day)], same_k]).only_enforce_if(moved.Not())
        model.add_bool_or([pl_var.Not(), on_day[(m.index, pref_day)].Not(), same_k.Not()]).only_enforce_if(moved)
      else:
        continue
      for w in ctx.weeks:
        if m.cls.parity in ("every", w):
          stab_terms[w].append(moved)

  scaled = _scaled_weights({
    "gap": gap_w if gap_terms else 0.0,
    "long_gap": long_gap_w if long_gap_terms else 0.0,
    "even": even_w if even_terms else 0.0,
    "late": late_w if late_terms else 0.0,
    "stab": stab_w if stab_terms else 0.0,
  })
  obj_parts = []
  if "gap" in scaled:
    wg = scaled["gap"] * unit
    if len(ctx.weeks) == 1:
      obj_parts.append(wg * sum(gap_terms[ctx.weeks[0]]))
    else:
      mg = model.new_int_var(0, 10**7, "max_gap_obj")
      for w in ctx.weeks:
        if gap_terms[w]:
          model.add(mg >= sum(gap_terms[w]))
      obj_parts.append(wg * mg)
  if "long_gap" in scaled:
    wlg = scaled["long_gap"]
    if len(ctx.weeks) == 1:
      obj_parts.append(wlg * sum(long_gap_terms[ctx.weeks[0]]))
    else:
      mlg = model.new_int_var(0, 10**5, "max_long_gap_obj")
      for w in ctx.weeks:
        if long_gap_terms[w]:
          model.add(mlg >= sum(long_gap_terms[w]))
      obj_parts.append(wlg * mlg)
  if "even" in scaled:
    we = scaled["even"]
    if len(ctx.weeks) == 1:
      obj_parts.append(we * sum(even_terms[ctx.weeks[0]]))
    else:
      mev = model.new_int_var(0, 10**5, "max_even_obj")
      for w in ctx.weeks:
        if even_terms[w]:
          model.add(mev >= sum(even_terms[w]))
      obj_parts.append(we * mev)
  if "late" in scaled:
    wl = scaled["late"] * unit
    if len(ctx.weeks) == 1:
      obj_parts.append(wl * sum(late_terms[ctx.weeks[0]]))
    else:
      ml = model.new_int_var(0, 10**6, "max_late_obj")
      for w in ctx.weeks:
        if late_terms[w]:
          model.add(ml >= sum(late_terms[w]))
      obj_parts.append(wl * ml)
  if "stab" in scaled:
    ws = scaled["stab"]
    if len(ctx.weeks) == 1:
      obj_parts.append(ws * sum(stab_terms[ctx.weeks[0]]))
    else:
      ms_obj = model.new_int_var(0, len(ctx.meetings), "max_stab_obj")
      for w in ctx.weeks:
        if stab_terms[w]:
          model.add(ms_obj >= sum(stab_terms[w]))
      obj_parts.append(ws * ms_obj)
  if obj_parts:
    model.minimize(sum(obj_parts))


def _scaled_weights(raw: dict[str, float]) -> dict[str, int]:
  positive = [w for w in raw.values() if w > 0]
  if not positive:
    return {}
  scale = min(10**6 / max(positive), WEIGHT_SCALE / min(positive))
  return {k: max(1, round(w * scale)) for k, w in raw.items() if w > 0}


def _disjoint_building_pairs(ctx: SolverContext, chosen_lecturers: dict[str, str]) -> list[tuple[int, int, int]]:
  if not ctx.enabled("czas-przejscia"):
    return []
  grid = ctx.ds.config.time_grid
  mb = grid.breaks.min_between_classes_minutes
  unit = ctx.time_unit
  pairs: set[tuple[int, int]] = set()
  for leaf in ctx.state.leaf_groups:
    ancs = set(ctx.state.ancestors[leaf.id])
    lm = [m.index for m in ctx.meetings if m.cls.group_id in ancs]
    for a_i in range(len(lm)):
      for b_i in range(a_i + 1, len(lm)):
        i, j = lm[a_i], lm[b_i]
        if {ctx.meetings[i].cls.parity, ctx.meetings[j].cls.parity} != {"A", "B"}:
          pairs.add((min(i, j), max(i, j)))
  by_lec: dict[str, list[int]] = defaultdict(list)
  for m in ctx.meetings:
    by_lec[chosen_lecturers[m.cls.id]].append(m.index)
  for lm in by_lec.values():
    for a_i in range(len(lm)):
      for b_i in range(a_i + 1, len(lm)):
        i, j = lm[a_i], lm[b_i]
        if {ctx.meetings[i].cls.parity, ctx.meetings[j].cls.parity} != {"A", "B"}:
          pairs.add((min(i, j), max(i, j)))

  out = []
  for i, j in sorted(pairs):
    bi_set = set(ctx.meetings[i].eligible_buildings)
    bj_set = set(ctx.meetings[j].eligible_buildings)
    if bi_set & bj_set:
      continue
    if not bi_set or not bj_set:
      continue
    min_tr = min(ctx.state.travel[ctx.buildings[a]][ctx.buildings[b]] for a in bi_set for b in bj_set)
    out.append((i, j, math.ceil((mb + min_tr) / unit)))
  return out


def solve_times(ctx: SolverContext, chosen_lecturers: dict[str, str], time_limit: float,
                extra_travel_pairs: list[tuple[int, int, int]] = (),
                use_exact_overrides: bool = False, optimize: bool = True,
                hint: ScheduleSolution | None = None,
                stability_only: bool = False) -> ScheduleSolution:
  grid = ctx.ds.config.time_grid
  unit = ctx.time_unit
  base = ctx.day_start
  model = cp_model.CpModel()
  k_vars, end_vars, dur_exprs, mb_exprs = [], [], [], []
  on_day: dict[tuple[int, str], cp_model.IntVar] = {}
  day_iv: dict[tuple[int, str], cp_model.IntervalVar] = {}

  for m in ctx.meetings:
    lid = chosen_lecturers[m.cls.id]
    day_starts = {d: ctx.lecturer_day_starts[(m.index, lid, d)]
                  for d in m.days if (m.index, lid, d) in ctx.lecturer_day_starts}
    if not day_starts:
      return ScheduleSolution({}, {}, {}, cp_model.INFEASIBLE, 0.0, 0.0)
    all_starts = sorted({s for ss in day_starts.values() for s in ss})
    kv, esv, iv_sz, ev, dur_expr, mb_expr = _build_start_vars(model, ctx, m.index, all_starts, use_exact_overrides)
    k_vars.append(kv)
    end_vars.append(ev)
    dur_exprs.append(dur_expr)
    mb_exprs.append(mb_expr)
    ref = (m.preferred or m.previous) if m.pinned is None else None
    ref_start = to_minutes(ref.start) if ref is not None else None
    if hint is not None and m.index in hint.start_of:
      model.add_hint(kv, (hint.start_of[m.index] - base) // unit)
    elif ref_start is not None and ref_start in all_starts:
      model.add_hint(kv, (ref_start - base) // unit)

    dbools = []
    for d, ss in day_starts.items():
      b = model.new_bool_var(f"od_{m.index}_{d}")
      on_day[(m.index, d)] = b
      dbools.append(b)
      if hint is not None and m.index in hint.day_of:
        model.add_hint(b, 1 if hint.day_of[m.index] == d else 0)
      elif ref is not None and ref.day in day_starts:
        model.add_hint(b, 1 if ref.day == d else 0)
      if len(day_starts) > 1 or len(ss) < len(all_starts):
        ivs = compress_to_intervals(ss, unit, base)
        model.add_linear_expression_in_domain(kv, cp_model.Domain.from_intervals(ivs)).only_enforce_if(b)
      day_iv[(m.index, d)] = model.new_optional_interval_var(esv, iv_sz, ev, b, f"div_{m.index}_{d}")
    model.add_exactly_one(dbools)

  if ctx.enabled("kolizja-prowadzacych"):
    by_lec: dict[str, list[int]] = defaultdict(list)
    for m in ctx.meetings:
      by_lec[chosen_lecturers[m.cls.id]].append(m.index)
    for m_all in by_lec.values():
      for w in _entity_weeks(ctx, m_all):
        lm = [i for i in m_all if ctx.meetings[i].cls.parity in ("every", w)]
        for d in grid.days:
          present = [i for i in lm if (i, d) in day_iv]
          if len(present) > 1:
            model.add_no_overlap([day_iv[(i, d)] for i in present])

  all_travel = list(extra_travel_pairs) + _disjoint_building_pairs(ctx, chosen_lecturers)
  _add_time_constraints(model, ctx, k_vars, end_vars, dur_exprs, mb_exprs, on_day, day_iv, all_travel,
                        optimize=optimize, chosen_lecturers=chosen_lecturers, stability_only=stability_only)

  solver = cp_model.CpSolver()
  _configure_solver(solver, time_limit, small=_is_small_model(ctx), probing=0)
  status = solver.solve(model)
  _check_not_invalid(status, "solve_times")
  if status not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
    return ScheduleSolution({}, {}, {}, status, 0.0, 0.0)

  day_of, start_of, end_of = {}, {}, {}
  for m in ctx.meetings:
    d = next(day for day in m.days if (m.index, day) in on_day and solver.value(on_day[(m.index, day)]))
    s = base + unit * solver.value(k_vars[m.index])
    day_of[m.index] = d
    start_of[m.index] = s
    end_of[m.index] = meeting_end(grid, s, m.cls.units_per_meeting)
  return ScheduleSolution(day_of, start_of, end_of, status, solver.objective_value, solver.best_objective_bound)


def solve_joint_lecturer_time(ctx: SolverContext, time_limit: float,
                              use_exact_overrides: bool = True,
                              optimize: bool = False,
                              stability_only: bool = False) -> tuple[ScheduleSolution, dict[str, str]]:
  ds = ctx.ds
  grid = ds.config.time_grid
  unit = ctx.time_unit
  base = ctx.day_start
  model = cp_model.CpModel()
  k_vars, end_vars, dur_exprs, mb_exprs = [], [], [], []
  es_vars, sz_vars = [], []
  on_day: dict[tuple[int, str], cp_model.IntVar] = {}
  day_iv: dict[tuple[int, str], cp_model.IntervalVar] = {}

  for m in ctx.meetings:
    all_starts = sorted({s for lid in ctx.eligible_lecturers[m.cls.id]
                         for d in m.days for s in ctx.lecturer_day_starts.get((m.index, lid, d), ())})
    if not all_starts:
      return ScheduleSolution({}, {}, {}, cp_model.INFEASIBLE, 0.0, 0.0), {}
    kv, esv, iv_sz, ev, dur_expr, mb_expr = _build_start_vars(model, ctx, m.index, all_starts, use_exact_overrides)
    k_vars.append(kv)
    es_vars.append(esv)
    sz_vars.append(iv_sz)
    end_vars.append(ev)
    dur_exprs.append(dur_expr)
    mb_exprs.append(mb_expr)
    if m.preferred is not None and m.pinned is None:
      pref_start = to_minutes(m.preferred.start)
      if pref_start in all_starts:
        model.add_hint(kv, (pref_start - base) // unit)

    valid_days = [d for d in m.days
                  if any((m.index, lid, d) in ctx.lecturer_day_starts for lid in ctx.eligible_lecturers[m.cls.id])]
    if not valid_days:
      return ScheduleSolution({}, {}, {}, cp_model.INFEASIBLE, 0.0, 0.0), {}
    dbools = []
    for d in valid_days:
      b = model.new_bool_var(f"od_{m.index}_{d}")
      on_day[(m.index, d)] = b
      dbools.append(b)
      if m.preferred is not None and m.pinned is None and m.preferred.day in valid_days:
        model.add_hint(b, 1 if m.preferred.day == d else 0)
      day_iv[(m.index, d)] = model.new_optional_interval_var(esv, iv_sz, ev, b, f"div_{m.index}_{d}")
    model.add_exactly_one(dbools)

  use_lec: dict[tuple[str, str], cp_model.IntVar] = {}
  lec_day_ivs: dict[tuple[str, str], list[tuple[str, cp_model.IntervalVar]]] = defaultdict(list)
  for c in ds.classes:
    cands = ctx.eligible_lecturers[c.id]
    if not cands:
      return ScheduleSolution({}, {}, {}, cp_model.INFEASIBLE, 0.0, 0.0), {}
    pref_lecs = [ctx.meetings[idx].preferred.lecturer_id for idx in ctx.class_meetings[c.id]
                 if ctx.meetings[idx].preferred is not None and ctx.meetings[idx].pinned is None]
    pref_lid = max(set(pref_lecs), key=pref_lecs.count) if pref_lecs else None
    lbools = []
    for lid in cands:
      b = model.new_bool_var(f"l_{c.id}_{lid}")
      use_lec[(c.id, lid)] = b
      lbools.append(b)
      if pref_lid is not None and pref_lid in cands:
        model.add_hint(b, 1 if lid == pref_lid else 0)
      for idx in ctx.class_meetings[c.id]:
        m = ctx.meetings[idx]
        for d in m.days:
          if (idx, d) not in on_day:
            continue
          ss = ctx.lecturer_day_starts.get((idx, lid, d))
          if not ss:
            model.add_bool_or([b.Not(), on_day[(idx, d)].Not()])
          else:
            ld = model.new_bool_var(f"ld_{idx}_{lid}_{d}")
            model.add_bool_and([b, on_day[(idx, d)]]).only_enforce_if(ld)
            model.add_bool_or([b.Not(), on_day[(idx, d)].Not(), ld])
            ivs = compress_to_intervals(ss, unit, base)
            model.add_linear_expression_in_domain(k_vars[idx], cp_model.Domain.from_intervals(ivs)).only_enforce_if(ld)
            oiv = model.new_optional_interval_var(es_vars[idx], sz_vars[idx], end_vars[idx], ld, f"liv_{idx}_{lid}_{d}")
            lec_day_ivs[(lid, d)].append((c.parity, oiv))
    model.add_exactly_one(lbools)

  if ctx.enabled("kolizja-prowadzacych"):
    for items in lec_day_ivs.values():
      ws = ctx.weeks if len(ctx.weeks) > 1 and any(p != "every" for p, _ in items) else (ctx.weeks[0],)
      for w in ws:
        ivs = [iv for p, iv in items if p in ("every", w)]
        if len(ivs) > 1:
          model.add_no_overlap(ivs)

  if ctx.enabled("limit-godzin-prowadzacego"):
    for lec in ds.lecturers:
      for w in ctx.weeks:
        terms = [c.units_per_week * use_lec[(c.id, lec.id)] for c in ds.classes
                 if (c.id, lec.id) in use_lec and c.parity in ("every", w)]
        if terms:
          model.add(sum(terms) <= lec.max_units_weekly)

  _add_time_constraints(model, ctx, k_vars, end_vars, dur_exprs, mb_exprs, on_day, day_iv, [],
                        optimize=optimize, use_lec=use_lec, stability_only=stability_only)

  solver = cp_model.CpSolver()
  _configure_solver(solver, time_limit, small=_is_small_model(ctx), probing=0)
  status = solver.solve(model)
  _check_not_invalid(status, "solve_joint_lecturer_time")
  if status not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
    return ScheduleSolution({}, {}, {}, status, 0.0, 0.0), {}

  chosen_lec = {c.id: next(lid for lid in ctx.eligible_lecturers[c.id] if solver.value(use_lec[(c.id, lid)]))
                for c in ds.classes}
  day_of, start_of, end_of = {}, {}, {}
  for m in ctx.meetings:
    d = next(day for day in m.days if (m.index, day) in on_day and solver.value(on_day[(m.index, day)]))
    s = base + unit * solver.value(k_vars[m.index])
    day_of[m.index] = d
    start_of[m.index] = s
    end_of[m.index] = meeting_end(grid, s, m.cls.units_per_meeting)
  return ScheduleSolution(day_of, start_of, end_of, status, solver.objective_value, solver.best_objective_bound), chosen_lec


def _room_unblocked(ctx: SolverContext, room_id: str, start: int, end: int) -> bool:
  return not any(cs < end and start < ce for cs, ce in ctx.room_cuts.get(room_id, ()))


def assign_buildings(ctx: SolverContext, chosen_lecturers: dict[str, str], schedule: ScheduleSolution,
                     time_limit: float) -> tuple[int, dict[int, int], float, list[tuple[int, int, int]]]:
  grid = ctx.ds.config.time_grid
  model = cp_model.CpModel()
  bldg_vars: list[cp_model.IntVar] = []
  use_b: dict[tuple[int, int], cp_model.IntVar] = {}
  check_type = ctx.enabled("typ-sali")
  check_cap = ctx.enabled("pojemnosc-sali")
  check_sal = ctx.enabled("kolizja-sal")
  check_travel = ctx.enabled("czas-przejscia")
  trans_w = ctx.soft_weight("przejscia-miedzy-budynkami")

  for m in ctx.meetings:
    s, e = schedule.start_of[m.index], schedule.end_of[m.index]
    if m.pinned is not None:
      pinned_room = ctx.rooms_by_id[m.pinned.room_id]
      pinned_b = ctx.building_index[pinned_room.building_id]
      fits_cap = not check_cap or pinned_room.capacity >= m.group_size
      elig_b = [pinned_b] if fits_cap and _room_unblocked(ctx, pinned_room.id, s, e) else []
    else:
      elig_b = sorted({
        ctx.building_index[r.building_id]
        for r in m.eligible_rooms if _room_unblocked(ctx, r.id, s, e)
      })
    if not elig_b:
      return cp_model.INFEASIBLE, {}, 0.0, []
    bv = model.new_int_var_from_domain(cp_model.Domain.from_values(elig_b), f"b_{m.index}")
    bldg_vars.append(bv)
    bbools = []
    for bi in elig_b:
      bb = model.new_bool_var(f"ub_{m.index}_{bi}")
      model.add(bv == bi).only_enforce_if(bb)
      model.add(bv != bi).only_enforce_if(bb.Not())
      use_b[(m.index, bi)] = bb
      bbools.append(bb)
    model.add_exactly_one(bbools)

  if check_sal:
    by_type_b: dict[str | None, dict[int, list]] = defaultdict(lambda: defaultdict(list))
    for (b_id, rt), rlist in ctx.rooms_by_bt.items():
      by_type_b[rt][ctx.building_index[b_id]].extend(rlist)
    for rt, by_b in by_type_b.items():
      for d in grid.days:
        for w in ctx.weeks:
          active = [m.index for m in ctx.meetings
                    if (m.cls.room_type if check_type else None) == rt
                    and schedule.day_of[m.index] == d and m.cls.parity in ("every", w)]
          if len(active) <= 1:
            continue
          pts = sorted({schedule.start_of[i] - meeting_min_between(ctx, schedule.start_of[i]) for i in active})
          for pt in pts:
            clq = [i for i in active
                   if schedule.start_of[i] - meeting_min_between(ctx, schedule.start_of[i]) <= pt < schedule.end_of[i]]
            if len(clq) <= 1:
              continue
            for bi, brooms in by_b.items():
              in_b = [i for i in clq if (i, bi) in use_b]
              if len(in_b) <= 1:
                continue
              sizes = sorted({ctx.meetings[i].group_size for i in in_b}) if check_cap else [0]
              for sz in sizes:
                fitting = [i for i in in_b if not check_cap or ctx.meetings[i].group_size >= sz]
                if len(fitting) <= 1:
                  continue
                cap = sum(
                  1 for r in brooms
                  if (not check_cap or r.capacity >= sz)
                  and any(_room_unblocked(ctx, r.id, schedule.start_of[i], schedule.end_of[i]) for i in fitting)
                )
                terms = [use_b[(i, bi)] for i in fitting]
                if len(terms) > cap:
                  model.add(sum(terms) <= cap)

  trans_by_week: dict[str, list] = defaultdict(list)
  forbid_done: set[tuple[int, int]] = set()
  tight_pairs: list[tuple[int, int, int]] = []
  b_count = len(ctx.buildings)

  def process_sequence(seq: list[int], w: str) -> None:
    seq.sort(key=lambda i: (schedule.start_of[i], schedule.end_of[i], i))
    last = seq[0]
    for y in seq[1:]:
      if schedule.start_of[y] >= schedule.end_of[last]:
        gap = schedule.start_of[y] - schedule.end_of[last]
        req_mb = min_between(grid, schedule.start_of[y])
        if check_travel and (last, y) not in forbid_done:
          forbid_done.add((last, y))
          max_need = 0
          any_forbidden = False
          for b1 in range(b_count):
            if (last, b1) not in use_b:
              continue
            for b2 in range(b_count):
              if b1 == b2 or (y, b2) not in use_b:
                continue
              need = req_mb + ctx.state.travel[ctx.buildings[b1]][ctx.buildings[b2]]
              if gap < need:
                model.add_bool_or([use_b[(last, b1)].Not(), use_b[(y, b2)].Not()])
                any_forbidden = True
                max_need = max(max_need, math.ceil(need / ctx.time_unit))
          if any_forbidden:
            tight_pairs.append((min(last, y), max(last, y), max_need))
        if trans_w > 0 and (ctx.meetings[last].pinned is None or ctx.meetings[y].pinned is None):
          diff = model.new_bool_var(f"tr_{w}_{last}_{y}_{len(trans_by_week[w])}")
          model.add(bldg_vars[last] != bldg_vars[y]).only_enforce_if(diff)
          model.add(bldg_vars[last] == bldg_vars[y]).only_enforce_if(diff.Not())
          trans_by_week[w].append(diff)
      if schedule.end_of[y] > schedule.end_of[last]:
        last = y

  for leaf in ctx.state.leaf_groups:
    ancs = set(ctx.state.ancestors[leaf.id])
    for w in ctx.weeks:
      by_d: dict[str, list[int]] = defaultdict(list)
      for m in ctx.meetings:
        if m.cls.group_id in ancs and m.cls.parity in ("every", w):
          by_d[schedule.day_of[m.index]].append(m.index)
      for seq in by_d.values():
        if len(seq) > 1:
          process_sequence(seq, w)

  by_lec: dict[str, list[int]] = defaultdict(list)
  for m in ctx.meetings:
    by_lec[chosen_lecturers[m.cls.id]].append(m.index)
  for m_all in by_lec.values():
    for w in ctx.weeks:
      by_d = defaultdict(list)
      for i in m_all:
        if ctx.meetings[i].cls.parity in ("every", w):
          by_d[schedule.day_of[i]].append(i)
      for seq in by_d.values():
        if len(seq) > 1:
          process_sequence(seq, w)

  stab_w = ctx.soft_weight("stabilnosc-planu")
  bldg_moves: dict[str, list] = defaultdict(list)
  for m in ctx.meetings:
    if m.preferred is None or m.pinned is not None:
      continue
    pref = m.preferred
    if (chosen_lecturers[m.cls.id] == pref.lecturer_id and schedule.day_of[m.index] == pref.day
        and schedule.start_of[m.index] == to_minutes(pref.start)):
      pref_room = ctx.rooms_by_id[pref.room_id]
      pref_b = ctx.building_index[pref_room.building_id]
      if (m.index, pref_b) in use_b:
        model.add_hint(use_b[(m.index, pref_b)], 1)
        pref_room_ok = (
          (not check_type or pref_room.type == m.cls.room_type)
          and (not check_cap or pref_room.capacity >= m.group_size)
          and _room_unblocked(ctx, pref_room.id, schedule.start_of[m.index], schedule.end_of[m.index])
        )
        if stab_w > 0 and pref_room_ok:
          for w in ctx.weeks:
            if m.cls.parity in ("every", w):
              bldg_moves[w].append(1 - use_b[(m.index, pref_b)])

  home_w = ctx.soft_weight("budynek-macierzysty")
  home_away: dict[str, list] = defaultdict(list)
  if home_w > 0:
    lec_home = {lec.id: ctx.building_index.get(lec.home_building_id) for lec in ctx.ds.lecturers}
    for m in ctx.meetings:
      hb = lec_home.get(chosen_lecturers[m.cls.id])
      if hb is None:
        continue
      if m.pinned is not None:
        pinned_b = ctx.building_index[ctx.rooms_by_id[m.pinned.room_id].building_id]
        if pinned_b != hb:
          for w in ctx.weeks:
            if m.cls.parity in ("every", w):
              home_away[w].append(m.cls.units_per_meeting)
      elif (m.index, hb) in use_b:
        if m.preferred is None:
          model.add_hint(use_b[(m.index, hb)], 1)
        for w in ctx.weeks:
          if m.cls.parity in ("every", w):
            home_away[w].append(m.cls.units_per_meeting * (1 - use_b[(m.index, hb)]))
      else:
        for w in ctx.weeks:
          if m.cls.parity in ("every", w):
            home_away[w].append(m.cls.units_per_meeting)

  b_scaled = _scaled_weights({
    "trans": trans_w if trans_by_week else 0.0,
    "home": home_w if home_away else 0.0,
    "stab": stab_w if bldg_moves else 0.0,
  })
  b_obj_parts = []
  if "trans" in b_scaled:
    wt = b_scaled["trans"]
    if len(ctx.weeks) == 1:
      b_obj_parts.append(wt * sum(trans_by_week[ctx.weeks[0]]))
    else:
      mt = model.new_int_var(0, 100000, "max_trans")
      for w in ctx.weeks:
        if trans_by_week[w]:
          model.add(mt >= sum(trans_by_week[w]))
      b_obj_parts.append(wt * mt)
  if "home" in b_scaled:
    wh = b_scaled["home"]
    if len(ctx.weeks) == 1:
      b_obj_parts.append(wh * sum(home_away[ctx.weeks[0]]))
    else:
      mh = model.new_int_var(0, sum(m.cls.units_per_meeting for m in ctx.meetings), "max_home_away")
      for w in ctx.weeks:
        if home_away[w]:
          model.add(mh >= sum(home_away[w]))
      b_obj_parts.append(wh * mh)
  if "stab" in b_scaled:
    ws = b_scaled["stab"]
    if len(ctx.weeks) == 1:
      b_obj_parts.append(ws * sum(bldg_moves[ctx.weeks[0]]))
    else:
      mb_obj = model.new_int_var(0, len(ctx.meetings), "max_bldg_stab")
      for w in ctx.weeks:
        if bldg_moves[w]:
          model.add(mb_obj >= sum(bldg_moves[w]))
      b_obj_parts.append(ws * mb_obj)
  if b_obj_parts:
    model.minimize(sum(b_obj_parts))

  solver = cp_model.CpSolver()
  _configure_solver(solver, time_limit, small=_is_small_model(ctx), probing=0)
  status = solver.solve(model)
  _check_not_invalid(status, "assign_buildings")
  if status not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
    return status, {}, 0.0, tight_pairs
  chosen = {m.index: solver.value(bldg_vars[m.index]) for m in ctx.meetings}
  return status, chosen, solver.objective_value, []


def _conflicts_in_room(ctx: SolverContext, s1: int, e1: int, p1: str, s2: int, e2: int, p2: str) -> bool:
  if {p1, p2} == {"A", "B"}:
    return False
  check_break = ctx.enabled("przerwa-miedzy-zajeciami")
  if s1 >= e2:
    return check_break and s1 - e2 < meeting_min_between(ctx, s1)
  if s2 >= e1:
    return check_break and s2 - e1 < meeting_min_between(ctx, s2)
  return ctx.enabled("kolizja-sal")


def _room_breaks_ok(ctx: SolverContext, entries: list[tuple[int, int, int, str]]) -> bool:
  for w in ctx.weeks:
    ms = sorted((e for e in entries if e[3] in ("every", w)), key=lambda x: (x[0], x[1], x[2]))
    if len(ms) < 2:
      continue
    last_end = ms[0][1]
    for s, e, _, _ in ms[1:]:
      if s >= last_end and s - last_end < meeting_min_between(ctx, s):
        return False
      if e > last_end:
        last_end = e
  return True


def _preferred_room(ctx: SolverContext, m, chosen_lecturers: dict[str, str], schedule: ScheduleSolution,
                    chosen_buildings: dict[int, int]) -> str | None:
  if m.pinned is not None or m.preferred is None:
    return None
  pref = m.preferred
  if (chosen_lecturers[m.cls.id] != pref.lecturer_id or schedule.day_of[m.index] != pref.day
      or schedule.start_of[m.index] != to_minutes(pref.start)):
    return None
  pref_room = ctx.rooms_by_id.get(pref.room_id)
  if pref_room is None or pref_room.building_id != ctx.buildings[chosen_buildings[m.index]]:
    return None
  return pref.room_id


def assign_rooms(ctx: SolverContext, chosen_lecturers: dict[str, str], schedule: ScheduleSolution,
                 chosen_buildings: dict[int, int], remaining) -> dict[int, str] | None:
  check_type = ctx.enabled("typ-sali")
  check_cap = ctx.enabled("pojemnosc-sali")
  check_sal = ctx.enabled("kolizja-sal")
  check_break = ctx.enabled("przerwa-miedzy-zajeciami")
  stab_w = ctx.soft_weight("stabilnosc-planu")

  by_btd: dict[tuple[str, str | None, str], list[int]] = defaultdict(list)
  for m in ctx.meetings:
    b = ctx.buildings[chosen_buildings[m.index]]
    rt = m.cls.room_type if check_type else None
    by_btd[(b, rt, schedule.day_of[m.index])].append(m.index)

  room_of: dict[int, str] = {}
  for (b, rt, _), idxs in by_btd.items():
    cands = ctx.rooms_by_bt[(b, rt)]
    cand_ids = {r.id for r in cands}
    pref_room = {i: _preferred_room(ctx, ctx.meetings[i], chosen_lecturers, schedule, chosen_buildings) for i in idxs}
    if not check_sal and not check_break:
      for i in idxs:
        m = ctx.meetings[i]
        s, e = schedule.start_of[i], schedule.end_of[i]
        if m.pinned is not None:
          pinned_room = ctx.rooms_by_id[m.pinned.room_id]
          if (check_cap and pinned_room.capacity < m.group_size) or not _room_unblocked(ctx, pinned_room.id, s, e):
            return None
          room_of[i] = pinned_room.id
        else:
          pr = pref_room[i]
          ordered = ([ctx.rooms_by_id[pr], *(r for r in cands if r.id != pr)] if pr in cand_ids else cands)
          chosen = next((r.id for r in ordered
                         if (not check_cap or r.capacity >= m.group_size) and _room_unblocked(ctx, r.id, s, e)), None)
          if chosen is None:
            return None
          room_of[i] = chosen
      continue

    used: dict[str, list[tuple[int, int, int, str]]] = defaultdict(list)
    pinned_idxs = [i for i in idxs if ctx.meetings[i].pinned is not None]
    free_idxs = [i for i in idxs if ctx.meetings[i].pinned is None]
    greedy_ok = True
    local_room: dict[int, str] = {}

    for i in pinned_idxs:
      m = ctx.meetings[i]
      pinned_room = ctx.rooms_by_id[m.pinned.room_id]
      rid = pinned_room.id
      s, e, par = schedule.start_of[i], schedule.end_of[i], m.cls.parity
      if (check_cap and pinned_room.capacity < m.group_size) or not _room_unblocked(ctx, rid, s, e):
        return None
      if check_sal and any(_conflicts_in_room(ctx, s, e, par, os_, oe, op) for os_, oe, _, op in used[rid]):
        return None
      used[rid].append((s, e, i, par))
      local_room[i] = rid

    if not check_sal and any(not _room_breaks_ok(ctx, entries) for entries in used.values()):
      greedy_ok = False

    if greedy_ok:
      missed_pref = False
      for i in sorted(free_idxs, key=lambda idx: (pref_room[idx] is None, -ctx.meetings[idx].group_size,
                                                  schedule.start_of[idx], idx)):
        m = ctx.meetings[i]
        s, e, par = schedule.start_of[i], schedule.end_of[i], m.cls.parity
        pr = pref_room[i]
        ordered = ([ctx.rooms_by_id[pr], *(r for r in cands if r.id != pr)] if pr in cand_ids else cands)
        if check_sal:
          chosen = next((
            r.id for r in ordered
            if (not check_cap or r.capacity >= m.group_size)
            and _room_unblocked(ctx, r.id, s, e)
            and not any(_conflicts_in_room(ctx, s, e, par, os_, oe, op) for os_, oe, _, op in used[r.id])
          ), None)
        else:
          chosen = next((
            r.id for r in ordered
            if (not check_cap or r.capacity >= m.group_size)
            and _room_unblocked(ctx, r.id, s, e)
            and _room_breaks_ok(ctx, [*used[r.id], (s, e, i, par)])
          ), None)
        if chosen is None:
          greedy_ok = False
          break
        if (stab_w > 0 and pr in cand_ids and chosen != pr
            and (not check_cap or ctx.rooms_by_id[pr].capacity >= m.group_size)
            and _room_unblocked(ctx, pr, s, e)):
          missed_pref = True
        used[chosen].append((s, e, i, par))
        local_room[i] = chosen

      if greedy_ok and not missed_pref:
        room_of.update(local_room)
        continue

    exact = _assign_rooms_cpsat(ctx, schedule, idxs, cands, pref_room, remaining)
    if exact is not None:
      room_of.update(exact)
      continue
    if greedy_ok:
      room_of.update(local_room)
      continue
    return None

  return room_of


def _assign_rooms_cpsat(ctx: SolverContext, schedule: ScheduleSolution, idxs: list[int], cands: list,
                        pref_room: dict[int, str | None], remaining) -> dict[int, str] | None:
  rem = remaining()
  if rem <= 0.05:
    return None
  check_cap = ctx.enabled("pojemnosc-sali")
  model = cp_model.CpModel()
  xr: dict[tuple[int, str], cp_model.IntVar] = {}
  for i in idxs:
    m = ctx.meetings[i]
    s, e = schedule.start_of[i], schedule.end_of[i]
    if m.pinned is not None:
      pinned_room = ctx.rooms_by_id[m.pinned.room_id]
      fits_cap = not check_cap or pinned_room.capacity >= m.group_size
      fits = [pinned_room.id] if fits_cap and _room_unblocked(ctx, pinned_room.id, s, e) else []
    else:
      fits = [r.id for r in cands if (not check_cap or r.capacity >= m.group_size) and _room_unblocked(ctx, r.id, s, e)]
    if not fits:
      return None
    bs = [model.new_bool_var(f"r_{i}_{rid}") for rid in fits]
    for rid, b in zip(fits, bs):
      xr[(i, rid)] = b
    model.add_exactly_one(bs)

  if ctx.enabled("kolizja-sal"):
    for a_i in range(len(idxs)):
      for b_i in range(a_i + 1, len(idxs)):
        i1, i2 = idxs[a_i], idxs[b_i]
        if _conflicts_in_room(ctx, schedule.start_of[i1], schedule.end_of[i1], ctx.meetings[i1].cls.parity,
                              schedule.start_of[i2], schedule.end_of[i2], ctx.meetings[i2].cls.parity):
          for r in cands:
            if (i1, r.id) in xr and (i2, r.id) in xr:
              model.add_bool_or([xr[(i1, r.id)].Not(), xr[(i2, r.id)].Not()])
  elif ctx.enabled("przerwa-miedzy-zajeciami"):
    for w in ctx.weeks:
      w_idxs = sorted(
        (i for i in idxs if ctx.meetings[i].cls.parity in ("every", w)),
        key=lambda i: (schedule.start_of[i], schedule.end_of[i], i),
      )
      for pos_y, y in enumerate(w_idxs):
        sy = schedule.start_of[y]
        need = meeting_min_between(ctx, sy)
        if need <= 0:
          continue
        preceding = w_idxs[:pos_y]
        violators = [x for x in preceding if sy - need < schedule.end_of[x] <= sy]
        if not violators:
          continue
        bridgers = [z for z in preceding if schedule.end_of[z] > sy]
        for r in cands:
          if (y, r.id) not in xr:
            continue
          bridge_vars = [xr[(z, r.id)] for z in bridgers if (z, r.id) in xr]
          for x in violators:
            if (x, r.id) in xr:
              model.add_bool_or([xr[(x, r.id)].Not(), xr[(y, r.id)].Not(), *bridge_vars])

  if ctx.soft_weight("stabilnosc-planu") > 0:
    pref_vars = [xr[(i, pr)] for i in idxs if (pr := pref_room[i]) is not None and (i, pr) in xr]
    if pref_vars:
      model.maximize(sum(pref_vars))

  solver = cp_model.CpSolver()
  _configure_solver(solver, min(5.0, rem), small=True, probing=0)
  status = solver.solve(model)
  _check_not_invalid(status, "assign_rooms_cpsat")
  if status not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
    return None
  return {i: next(r.id for r in cands if (i, r.id) in xr and solver.value(xr[(i, r.id)])) for i in idxs}


def extract_lecturer_unsat_classes(ctx: SolverContext, time_limit: float) -> list[str]:
  ds = ctx.ds
  state = ctx.state
  grid = ds.config.time_grid
  check_break = ctx.enabled("przerwa-miedzy-zajeciami")
  min_mb = _min_possible_between(grid, check_break)
  model = cp_model.CpModel()
  use_lec: dict[tuple[str, str], cp_model.IntVar] = {}
  assumptions: dict[int, str] = {}

  for c in ds.classes:
    cands = ctx.eligible_lecturers[c.id]
    if not cands:
      return [c.id]
    act = model.new_bool_var(f"ac_{c.id}")
    assumptions[act.index] = c.id
    model.add_assumption(act)
    lbools = [model.new_bool_var(f"ul_{c.id}_{lid}") for lid in cands]
    for lid, b in zip(cands, lbools):
      use_lec[(c.id, lid)] = b
    model.add(sum(lbools) == act)

  check_limit = ctx.enabled("limit-godzin-prowadzacego")
  check_avail = ctx.enabled("dostepnosc-prowadzacego")
  check_lec_col = ctx.enabled("kolizja-prowadzacych")
  check_day_hours = ctx.enabled("godziny-dnia")
  distinct_units = sorted({c.units_per_meeting for c in ds.classes})

  for lec in ds.lecturers:
    for w in ctx.weeks:
      terms = [c.units_per_week * use_lec[(c.id, lec.id)] for c in ds.classes
               if (c.id, lec.id) in use_lec and c.parity in ("every", w)]
      if terms and check_limit:
        model.add(sum(terms) <= lec.max_units_weekly)
    if check_avail and check_lec_col and check_day_hours:
      av_days = state.lecturer_availability[lec.id]
      for mode, days in grid.days_by_study_mode.items():
        windows = [(s, e) for d in days for s, e in av_days.get(d, [])]
        if not windows:
          continue
        for u in distinct_units:
          cap_u = sum(_max_meetings_in_window(grid, s, e, u, check_break) for s, e in windows)
          for w in ctx.weeks:
            terms_u = [c.meetings_per_week * use_lec[(c.id, lec.id)] for c in ds.classes
                       if (c.id, lec.id) in use_lec and state.classes[c.id].study_mode == mode
                       and c.units_per_meeting >= u and c.parity in ("every", w)]
            if terms_u:
              model.add(sum(terms_u) <= cap_u)
        padded_cap = sum(e - s + min_mb for s, e in windows)
        for w in ctx.weeks:
          terms = [(state.classes[c.id].meeting_minutes + min_mb) * c.meetings_per_week * use_lec[(c.id, lec.id)]
                   for c in ds.classes
                   if (c.id, lec.id) in use_lec and state.classes[c.id].study_mode == mode and c.parity in ("every", w)]
          if terms and padded_cap > 0:
            model.add(sum(terms) <= padded_cap)

  solver = cp_model.CpSolver()
  _configure_solver(solver, time_limit, small=True, probing=0)
  if solver.solve(model) != cp_model.INFEASIBLE:
    return []
  return sorted({assumptions[i] for i in solver.sufficient_assumptions_for_infeasibility() if i in assumptions})


def extract_joint_unsat_classes(ctx: SolverContext, time_limit: float) -> list[str]:
  ds = ctx.ds
  grid = ds.config.time_grid
  unit = ctx.time_unit
  base = ctx.day_start
  model = cp_model.CpModel()
  k_vars, end_vars, dur_exprs, mb_exprs = [], [], [], []
  es_vars, sz_vars = [], []
  on_day: dict[tuple[int, str], cp_model.IntVar] = {}
  day_iv: dict[tuple[int, str], cp_model.IntervalVar] = {}
  cls_act: dict[str, cp_model.IntVar] = {}
  assumptions: dict[int, str] = {}

  for c in ds.classes:
    act = model.new_bool_var(f"jc_{c.id}")
    cls_act[c.id] = act
    assumptions[act.index] = c.id
    model.add_assumption(act)

  for m in ctx.meetings:
    all_starts = sorted({s for lid in ctx.eligible_lecturers[m.cls.id]
                         for d in m.days for s in ctx.lecturer_day_starts.get((m.index, lid, d), ())})
    if not all_starts:
      return [m.cls.id]
    kv, esv, iv_sz, ev, dur_expr, mb_expr = _build_start_vars(model, ctx, m.index, all_starts, True)
    k_vars.append(kv)
    es_vars.append(esv)
    sz_vars.append(iv_sz)
    end_vars.append(ev)
    dur_exprs.append(dur_expr)
    mb_exprs.append(mb_expr)
    valid_days = [d for d in m.days
                  if any((m.index, lid, d) in ctx.lecturer_day_starts for lid in ctx.eligible_lecturers[m.cls.id])]
    if not valid_days:
      return [m.cls.id]
    dbools = []
    for d in valid_days:
      b = model.new_bool_var(f"jod_{m.index}_{d}")
      on_day[(m.index, d)] = b
      dbools.append(b)
      day_iv[(m.index, d)] = model.new_optional_interval_var(esv, iv_sz, ev, b, f"jdiv_{m.index}_{d}")
    model.add(sum(dbools) == cls_act[m.cls.id])

  use_lec: dict[tuple[str, str], cp_model.IntVar] = {}
  lec_day_ivs: dict[tuple[str, str], list[tuple[str, cp_model.IntervalVar]]] = defaultdict(list)
  for c in ds.classes:
    cands = ctx.eligible_lecturers[c.id]
    if not cands:
      return [c.id]
    lbools = []
    for lid in cands:
      b = model.new_bool_var(f"jl_{c.id}_{lid}")
      use_lec[(c.id, lid)] = b
      lbools.append(b)
      for idx in ctx.class_meetings[c.id]:
        m = ctx.meetings[idx]
        for d in m.days:
          if (idx, d) not in on_day:
            continue
          ss = ctx.lecturer_day_starts.get((idx, lid, d))
          if not ss:
            model.add_bool_or([b.Not(), on_day[(idx, d)].Not()])
          else:
            ld = model.new_bool_var(f"jld_{idx}_{lid}_{d}")
            model.add_bool_and([b, on_day[(idx, d)]]).only_enforce_if(ld)
            model.add_bool_or([b.Not(), on_day[(idx, d)].Not(), ld])
            ivs = compress_to_intervals(ss, unit, base)
            model.add_linear_expression_in_domain(k_vars[idx], cp_model.Domain.from_intervals(ivs)).only_enforce_if(ld)
            oiv = model.new_optional_interval_var(es_vars[idx], sz_vars[idx], end_vars[idx], ld, f"jliv_{idx}_{lid}_{d}")
            lec_day_ivs[(lid, d)].append((c.parity, oiv))
    model.add(sum(lbools) == cls_act[c.id])

  if ctx.enabled("kolizja-prowadzacych"):
    for items in lec_day_ivs.values():
      ws = ctx.weeks if len(ctx.weeks) > 1 and any(p != "every" for p, _ in items) else (ctx.weeks[0],)
      for w in ws:
        ivs = [iv for p, iv in items if p in ("every", w)]
        if len(ivs) > 1:
          model.add_no_overlap(ivs)

  if ctx.enabled("limit-godzin-prowadzacego"):
    for lec in ds.lecturers:
      for w in ctx.weeks:
        terms = [c.units_per_week * use_lec[(c.id, lec.id)] for c in ds.classes
                 if (c.id, lec.id) in use_lec and c.parity in ("every", w)]
        if terms:
          model.add(sum(terms) <= lec.max_units_weekly)

  _add_time_constraints(model, ctx, k_vars, end_vars, dur_exprs, mb_exprs, on_day, day_iv, [], optimize=False)

  solver = cp_model.CpSolver()
  _configure_solver(solver, time_limit, small=True, probing=0)
  if solver.solve(model) != cp_model.INFEASIBLE:
    return []
  return sorted({assumptions[i] for i in solver.sufficient_assumptions_for_infeasibility() if i in assumptions})
