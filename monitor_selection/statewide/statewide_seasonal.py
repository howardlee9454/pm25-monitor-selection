"""Compare fixed and independently fitted seasonal k=9 monitor schedules."""
import argparse
from collections import defaultdict
import json
import math
from pathlib import Path

import numpy as np
import pandas as pd

from .statewide_compare import ATOL, Data, data_from_episodes, dump, parse_boolean, score, sha, source_hashes
from .statewide_seasonal_inputs import REGIONS, SEASONS
from .statewide_validate import certified, solve, write_csv

BUDGET = 9
RETENTION = .90
PERIODS = ("annual", *SEASONS)
OBJECTIVES = ("pooled", "outage_robust")


def label_table(path, years):
    rows = pd.read_csv(path, float_precision="round_trip")
    dates = pd.to_datetime(rows.start_utc, utc=True)
    if not dates.dt.year.isin(years).all() or not rows.year.eq(dates.dt.year).all() or rows.event_id.duplicated().any():
        raise ValueError(f"Unexpected calendar year or duplicate episode at {path}")
    if not rows.season.isin(SEASONS).all():
        raise ValueError("Unknown episode season")
    return rows.loc[parse_boolean(rows.scored)].copy()


def slice_season(frame, term):
    return frame if term == "annual" else frame.loc[frame.season == term]


def expected_groups(years, term):
    labels = range(min(years), max(years) + 2) if term == "DJF" else years
    return [(r, year) for r in REGIONS for year in labels]


def group_audit(events, groups):
    rows = []
    for region, year in groups:
        subset = events.loc[(events.region == region) & (events.year == year)]
        detector_count = len({site for row in subset.detectors for site in row.split(";")})
        rows.append(dict(region=region, group_year=year, episodes=len(subset),
                         total_weight=math.fsum(subset.weight), detecting_sites=detector_count,
                         empty=len(subset) == 0, sparse=len(subset) < 20 or detector_count < 2))
    return rows


def combine_detector_patterns(data):
    """Identical detector sets in a group always have identical coverage."""
    grouped = defaultdict(list)
    for group, detectors, weight in zip(data.event_groups, data.detectors, data.weights):
        grouped[group, detectors].append(weight)
    keys = sorted(grouped)
    return Data(data.sites, data.groups, tuple(d for _, d in keys),
                np.array([math.fsum(grouped[key]) for key in keys]), tuple(g for g, _ in keys))


def fit_networks(sites, labels, years, term, time_limit):
    if any(year >= 2025 for year in years) or not labels.year.isin(years).all():
        raise ValueError("Evaluation data cannot enter optimization")
    events = slice_season(labels, term)
    if term == "DJF":
        events = events.assign(year=events.season_year)
    audit = group_audit(events, expected_groups(years, term))
    # A zero denominator is undefined. Retain every positive-weight group,
    # even if small or structurally vulnerable to a single-site outage.
    groups = [(g["region"], g["group_year"]) for g in audit if not g["empty"]]
    if not groups:
        raise ValueError(f"No fitting episodes for {term}")
    data = data_from_episodes(sites, events, groups)
    model_data = combine_detector_patterns(data)
    pooled_ids, p_solver = solve(model_data, time_limit)
    if not pooled_ids or not certified(p_solver):
        raise RuntimeError(f"Uncertified pooled fit for {term}: {p_solver['primary']}")
    pooled = score(data, pooled_ids)[0]
    floor = RETENTION * pooled
    robust_ids, r_solver = solve(model_data, time_limit, robust=True, floor=floor)
    if not robust_ids:
        raise RuntimeError(f"No robust incumbent for {term}: {r_solver['primary']}")
    rp, worst, _ = score(data, robust_ids)
    if rp < floor - ATOL or abs(pooled - p_solver["primary"]["objective"]) > ATOL:
        raise ValueError("Fitting floor or pooled optimum disagrees with the detector lists")
    if certified(r_solver) and abs(worst["coverage"] - r_solver["primary"]["objective"]) > ATOL:
        raise ValueError("Robust optimum disagrees with the detector lists")
    return {objective: tuple(sorted(ids)) for objective, ids in zip(OBJECTIVES, (pooled_ids, robust_ids))}, audit, {
        "pooled": p_solver, "outage_robust": r_solver, "retention_floor": floor,
        "observations": len(data.weights), "distinct_group_detector_patterns": len(model_data.weights),
    }


def score_schedule(labels, schedule, sites, groups, *, winter_group=False):
    """Keep a failed physical site offline across every seasonal network."""
    prepared = defaultdict(list)
    for e in labels.itertuples():
        group = (e.region, e.season_year if winter_group else e.year)
        prepared[group].append((set(e.detectors.split(";")), set(schedule[e.season]), e.weight))
    scenario = []
    all_weight = math.fsum(labels.weight)
    for region, year in groups:
        events = prepared[region, year]
        denominator = math.fsum(w for _, _, w in events)
        for failed in ("no_outage", *sites):
            numerator = math.fsum(w for ds, active, w in events if ds & (active - {failed}))
            scenario.append(dict(region=region, group_year=year, failed_site=failed,
                                 numerator=numerator, denominator=denominator,
                                 coverage=numerator / denominator if denominator else None))
    online = math.fsum(row["numerator"] for row in scenario if row["failed_site"] == "no_outage")
    active_ids = set().union(*schedule.values())
    worst = min((row for row in scenario if row["coverage"] is not None and row["failed_site"] in active_ids),
                key=lambda row: (row["coverage"], row["region"], row["group_year"], row["failed_site"]), default=None)
    return online / all_weight if all_weight else None, worst, scenario


def difference(left, right):
    return 100 * (right - left) if left is not None and right is not None else None


def benchmark_deltas(rows, windows):
    values = {(r["window"], r["schedule"], r["objective"], r["period"]): r for r in rows
              if r["phase"] == "evaluation"}
    measures = ("pooled_coverage", "worst_outage_coverage")
    for objective in OBJECTIVES:
        for term in PERIODS:
            for window in windows:
                a, b = (values[window, s, objective, term] for s in ("fixed", "seasonal"))
                yield dict(comparison="seasonal_minus_fixed", window_or_schedule=window, objective=objective,
                           period=term, **{m + "_pp": difference(a[m], b[m]) for m in measures})
            if "long" in windows:
                for policy in ("fixed", "seasonal"):
                    a, b = (values[w, policy, objective, term] for w in ("short", "long"))
                    yield dict(comparison="longer_minus_shorter", window_or_schedule=policy, objective=objective,
                               period=term, **{m + "_pp": difference(a[m], b[m]) for m in measures})


def archived_delta(inputs, records):
    output = []
    for phase, name in (("fit", "archived_fit_results.csv"), ("evaluation", "archived_2025_results.csv")):
        for old in pd.read_csv(inputs / name).to_dict("records"):
            objective = old["method"]
            prior_worst = old["worst_outage_coverage" if phase == "fit" else "worst_region_outage_coverage"]
            new = next(r for r in records if (r["window"], r["phase"], r["schedule"], r["period"], r["objective"])
                       == ("short", phase, "fixed", "annual", objective))
            output.append(dict(phase=phase, objective=objective,
                               archived_selected_sites=old["selected_sites"],
                               archived_pooled_coverage=old["pooled_coverage"], common_pooled_coverage=new["pooled_coverage"],
                               archived_worst_outage_coverage=prior_worst, common_worst_outage_coverage=new["worst_outage_coverage"],
                               pooled_delta_pp=difference(old["pooled_coverage"], new["pooled_coverage"]),
                               worst_outage_delta_pp=difference(prior_worst, new["worst_outage_coverage"])))
    return output


def run(inputs, output, time_limit):
    if not math.isfinite(time_limit) or time_limit <= 0:
        raise ValueError("Time limit must be finite and positive")
    output.mkdir(parents=True, exist_ok=False)
    audit = json.loads((inputs / "audit.json").read_text())
    windows = audit["windows"]
    sites = pd.read_csv(inputs / "common_sites.csv")
    known = tuple(sorted(sites.site))
    if not sites.site.is_unique or list(known) != audit["common_sites"]:
        raise ValueError("Common candidate IDs differ from the audited inventory")
    policies, fit_rows, counts, solver_log = {}, [], [], {}
    for window, years in windows.items():
        fitting = label_table(inputs / window / "episodes.csv", years)
        policies[window] = {}
        solver_log[window] = {}
        for term in PERIODS:
            print(f"Fitting {window}, {term}", flush=True)
            solutions, groups, phases = fit_networks(sites, fitting, years, term, time_limit)
            policies[window][term] = solutions
            solver_log[window][term] = phases
            dump(output / "solver.json", solver_log)
            counts.extend(dict(window=window, period=term, **g) for g in groups)
            for objective, ids in solutions.items():
                solved = phases[objective]
                fit_rows.append(dict(window=window, period=term, objective=objective,
                                     selected_sites=";".join(ids), certified=certified(solved),
                                     status=solved["primary"]["status"], gap=solved["primary"]["gap"],
                                     upper_bound=solved["primary"]["upper_bound"], runtime_seconds=solved["runtime_seconds"],
                                     retention_floor=phases["retention_floor"] if objective == "outage_robust" else None))

    records, scenario_rows, schedule_rows, worst_rows = [], [], [], []
    evaluation = label_table(inputs / "evaluation/episodes.csv", (2025,))
    for window, years in windows.items():
        fitting = label_table(inputs / window / "episodes.csv", years)
        for policy in ("fixed", "seasonal"):
            for objective in OBJECTIVES:
                calendar_schedule = {s: policies[window]["annual" if policy == "fixed" else s][objective] for s in SEASONS}
                distinct = len(set().union(*calendar_schedule.values()))
                transitions = [len(set(calendar_schedule[b]) - set(calendar_schedule[a]))
                               for a, b in zip(SEASONS, (*SEASONS[1:], SEASONS[0]))]
                identity = dict(window=window, schedule=policy, objective=objective)
                for term, next_term, replaces in zip(SEASONS, (*SEASONS[1:], SEASONS[0]), transitions):
                    schedule_rows.append(dict(**identity, season=term, selected_sites=";".join(calendar_schedule[term]),
                                              distinct_sites=distinct, transition_to=next_term, replacements=replaces))
                for phase, labels, use_years in (("fit", fitting, years), ("evaluation", evaluation, (2025,))):
                    by_period = []
                    for term in PERIODS:
                        events = slice_season(labels, term)
                        grouped_winter = term == "DJF" and phase == "fit"
                        group_term = term if phase == "fit" else "annual"
                        pool, worst, cases = score_schedule(events, calendar_schedule, known,
                                                             expected_groups(use_years, group_term), winter_group=grouped_winter)
                        row = dict(**identity, phase=phase, period=term, episodes=len(events),
                                   total_weight=math.fsum(events.weight), pooled_coverage=pool,
                                   worst_outage_coverage=worst["coverage"] if worst else None,
                                   worst_region=worst["region"] if worst else None,
                                   worst_group_year=worst["group_year"] if worst else None,
                                   failed_site=worst["failed_site"] if worst else None,
                                   distinct_sites=distinct, annual_replacements=sum(transitions))
                        records.append(row)
                        by_period.append(row)
                        scenario_rows.extend(dict(**identity, phase=phase, period=term, **case) for case in cases)
                    worst = min((r for r in by_period[1:] if r["worst_outage_coverage"] is not None),
                                key=lambda r: (r["worst_outage_coverage"], r["period"]), default=None)
                    worst_rows.append(dict(**identity, phase=phase, worst_season=worst["period"] if worst else None,
                                           coverage=worst["worst_outage_coverage"] if worst else None,
                                           failed_site=worst["failed_site"] if worst else None,
                                           region=worst["worst_region"] if worst else None))

    tables = {"results": records, "annual_2025": [r for r in records if r["phase"] == "evaluation" and r["period"] == "annual"],
              "selections": schedule_rows, "scenario_scores": scenario_rows, "worst_season": worst_rows,
              "fits": fit_rows, "training_group_counts": counts,
              "differences_2025": list(benchmark_deltas(records, windows)),
              "archived_30_site_comparison": archived_delta(inputs, records)}
    for name, rows in tables.items():
        write_csv(output / f"{name}.csv", rows, rows[0].keys())
    sources = [inputs / "audit.json", inputs / "common_sites.csv", inputs / "availability.csv",
               *(inputs / w / "episodes.csv" for w in (*windows, "evaluation")),
               *(inputs / w / "sites.csv" for w in (*windows, "evaluation")),
               *(inputs / w / "reference_hours.csv" for w in (*windows, "evaluation")),
               inputs / "archived_fit_results.csv", inputs / "archived_2025_results.csv"]
    dump(output / "provenance.json", dict(k=BUDGET, retention=RETENTION, windows=windows,
         used_2025_for_fitting=False, input_sha256={str(p.relative_to(inputs)): sha(p) for p in sources},
         code_sha256=source_hashes(
             "statewide/statewide_seasonal.py",
             "statewide/statewide_seasonal_inputs.py",
             "verification/verify_statewide_seasonal.py",
             "statewide/statewide_compare.py",
             "statewide/statewide_labels.py",
         ),
         primary_group_rules="Fixed: region/calendar year. Seasonal: region/season-year. Empty denominators are undefined.",
         annual_outage="One physical site failed in all four seasons; aggregate episode weights before taking the minimum."))
    print(pd.DataFrame(tables["annual_2025"]).to_string(index=False), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--inputs", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--time-limit", type=float, default=300.)
    args = parser.parse_args()
    run(args.inputs, args.output, args.time_limit)
