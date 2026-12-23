"""Retrospective k=9 seasonal backtest and all 24 roster assignments."""
import argparse
from itertools import permutations
import json
import math
from pathlib import Path
import shutil
from statistics import median

import pandas as pd

from .statewide_compare import ATOL, dump, sha
from .statewide_seasonal import (OBJECTIVES, PERIODS, BUDGET, RETENTION, difference, expected_groups,
                               fit_networks, group_audit, label_table, score_schedule)
from .statewide_seasonal_inputs import REGIONS, SEASONS, calendar, frozen_labels, site_regions
from .statewide_validate import certified, write_csv

FIRST_YEAR = 2020
TEST_YEARS = (2023, 2024, 2025)
INTENDED = ";".join(SEASONS)
METRICS = ("pooled_coverage", "worst_outage_coverage")


def source_paths(archive):
    inputs, results = archive / "inputs", archive / "results"
    paths = {"inputs/audit.json", "inputs/historical_hourly.csv.gz", "review_manifest.json",
             "results/annual_2025.csv", "results/fits.csv", "results/solver.json", "results/verification.json"}
    for directory in ("long", "evaluation"):
        paths.update(f"inputs/{directory}/{file}.csv" for file in ("sites", "episodes", "reference_hours"))
    pinned = json.loads((archive / "review_manifest.json").read_text())["files"]
    hashes = {name: sha(archive / name) for name in sorted(paths)}
    for name, digest in hashes.items():
        if name != "review_manifest.json" and pinned[f"runs/statewide_k9_seasonal/{name}"] != digest:
            raise ValueError(f"Seasonal archive changed: {name}")
    if not json.loads((results / "verification.json").read_text())["passed"]:
        raise ValueError("Expected a verified 2025 experiment")
    if hashes["inputs/historical_hourly.csv.gz"] != json.loads((inputs / "audit.json").read_text())["historical_hourly_sha256"]:
        raise ValueError("Historical panel differs from the audit")
    return hashes


def load_history(path):
    # The archived combined AirNow panel has an unlabeled UTC index column.
    data = pd.read_csv(path, index_col=0, parse_dates=[0], float_precision="round_trip")
    if (not data.index.equals(calendar(FIRST_YEAR, 2024)) or not data.columns.is_unique):
        raise ValueError("Expected the previously audited statewide 2020–2024 UTC panel")
    return data


def fitting_reference(history, test_year):
    years = tuple(range(FIRST_YEAR, test_year))
    training = history.loc[history.index < pd.Timestamp(test_year, 1, 1, tz="UTC")]
    if not training.index.equals(calendar(years[0], years[-1])):
        raise ValueError(f"Incomplete or invalid fitting calendar for {test_year}")
    coverage = training.notna().groupby(training.index.year).mean()
    eligible = sorted(coverage.columns[coverage.ge(.75).all()])
    assignments = site_regions(eligible)
    if len(eligible) < BUDGET or any((assignments.region == r).sum() < 3 for r in REGIONS):
        raise ValueError(f"Insufficient reference inventory for {test_year}")
    for year, values in coverage.iterrows():
        assignments[f"coverage_{year}"] = values
    thresholds = training[eligible].quantile(.95)
    return years, training, assignments, thresholds


def fit_preceding_years(history, test_year, target, time_limit):
    years, training, assignments, thresholds = fitting_reference(history, test_year)
    fit_dir = target / "fit"
    fit_dir.mkdir(parents=True)
    frozen_labels(training, assignments, thresholds, fit_dir)
    fit_labels = label_table(fit_dir / "episodes.csv", years)
    rosters, log = {}, {}
    for period in PERIODS:
        print(f"Fit preceding {test_year} years, period {period}", flush=True)
        rosters[period], _, log[period] = fit_networks(
            assignments.reset_index(), fit_labels, years, period, time_limit)
    dump(target / "frozen_rosters.json", rosters)
    # Evaluate only after the fit is written. Missing test-year readings leave eligibility unchanged.
    evaluation = history.loc[history.index.year == test_year]
    if not evaluation.index.equals(calendar(test_year, test_year)):
        raise ValueError(f"Incomplete evaluation calendar for {test_year}")
    eval_dir = target / "evaluation"
    eval_dir.mkdir()
    frozen_labels(evaluation, assignments, thresholds, eval_dir)
    return years, assignments, rosters, log


def restore_2025(archive, target):
    target.mkdir(parents=True)
    inputs = archive / "inputs"
    shutil.copytree(inputs / "long", target / "fit")
    shutil.copytree(inputs / "evaluation", target / "evaluation")
    years = tuple(json.loads((inputs / "audit.json").read_text())["windows"]["long"])
    roster = pd.read_csv(target / "fit/sites.csv", index_col="site")
    fits = pd.read_csv(archive / "results/fits.csv")
    rosters = {period: {} for period in PERIODS}
    for row in fits.loc[fits.window == "long"].itertuples():
        rosters[row.period][row.objective] = tuple(row.selected_sites.split(";"))
    dump(target / "frozen_rosters.json", rosters)
    log = json.loads((archive / "results/solver.json").read_text())["long"]
    return years, roster, rosters, log


def make_schedule(learned, order):
    return {destination: learned[source] for destination, source in zip(SEASONS, order, strict=True)}


def rotation_summary(fixed, intended, assignments):
    summary = {}
    for metric in METRICS:
        value = intended[metric]
        base = fixed[metric]
        alternative = [row[metric] for row in assignments if row["assignment"] != INTENDED
                       and row[metric] is not None]
        all_values = [row[metric] for row in assignments if row[metric] is not None]
        prefix = "online" if metric == "pooled_coverage" else "outage"
        exceeds = sum(x > value + ATOL for x in alternative) if value is not None else None
        ties = sum(abs(x - value) <= ATOL for x in alternative) if value is not None else None
        summary.update({f"{prefix}_intended": value,
                        f"{prefix}_median_other": median(alternative) if alternative else None,
                        f"{prefix}_other_defined": len(alternative),
                        f"{prefix}_other_beat": exceeds,
                        f"{prefix}_other_tied": ties,
                        f"{prefix}_other_beat_or_tied": exceeds + ties if exceeds is not None else None,
                        f"{prefix}_of_24_beat_fixed": sum(x > base + ATOL for x in all_values) if base is not None else None})
    return summary


def record_score(events, schedule, sites, test_year):
    pooled, worst, cases = score_schedule(events, schedule, sites, [(r, test_year) for r in REGIONS])
    return dict(pooled_coverage=pooled, worst_outage_coverage=worst["coverage"] if worst else None,
                worst_region=worst["region"] if worst else None,
                failed_site=worst["failed_site"] if worst else None), cases


def run(archive, output, time_limit):
    if not math.isfinite(time_limit) or time_limit <= 0:
        raise ValueError("Time limit must be finite and positive")
    hashes = source_paths(archive)
    history = load_history(archive / "inputs/historical_hourly.csv.gz")
    output.mkdir(parents=True, exist_ok=False)
    comparison, permutations_rows, timing, scenarios = [], [], [], []
    folds, fits, groups, deployment, selection_rows = [], [], [], [], []
    solver = {}
    for test_year in TEST_YEARS:
        target = output / str(test_year)
        if test_year == 2025:
            years, assignment, rosters, log = restore_2025(archive, target)
        else:
            years, assignment, rosters, log = fit_preceding_years(history, test_year, target, time_limit)
        solver[str(test_year)] = log
        sites = tuple(sorted(assignment.index))
        fitting = label_table(target / "fit/episodes.csv", years)
        evaluations = label_table(target / "evaluation/episodes.csv", (test_year,))
        reference = pd.read_csv(target / "evaluation/reference_hours.csv")
        folds.append(dict(evaluation_year=test_year, train_first=years[0], train_last=years[-1],
                          eligible_sites=len(sites), **{f"{r.lower()}_sites": int(assignment.region.eq(r).sum()) for r in REGIONS},
                          fitting_scored_episodes=len(fitting), evaluation_scored_episodes=len(evaluations),
                          evaluation_censored_episodes=int(reference.censored_episodes_excluded.sum()),
                          label_rule="archived common-panel 2023–2024 thresholds" if test_year == 2025 else "fold-only thresholds",
                          archived_fit=test_year == 2025))

        for period in PERIODS:
            for obj in OBJECTIVES:
                ids = rosters[period][obj]
                solution = log[period][obj]
                require_roster = len(ids) == len(set(ids)) == BUDGET and set(ids) <= set(sites)
                if not require_roster:
                    raise ValueError(f"Invalid training roster in {test_year}/{period}/{obj}")
                fits.append(dict(evaluation_year=test_year, trained_period=period, objective=obj, selected_sites=";".join(ids),
                                 archived=test_year == 2025, optimal=certified(solution), gap=solution["primary"]["gap"],
                                 status=solution["primary"]["status"], objective_value=solution["primary"]["objective"],
                                 upper_bound=solution["primary"]["upper_bound"],
                                 tiebreaks_certified=solution["tiebreaks_certified"],
                                 retained_online_floor=log[period]["retention_floor"] if obj == "outage_robust" else None))
            for phase, labels, years_used in (("fit", fitting, years), ("evaluation", evaluations, (test_year,))):
                use = labels if period == "annual" else labels.loc[labels.season == period]
                group_period = "annual"
                if phase == "fit" and period == "DJF":
                    use = use.assign(year=use.season_year)
                    group_period = "DJF"
                groups.extend(dict(evaluation_year=test_year, phase=phase, period=period, **row)
                              for row in group_audit(use, expected_groups(years_used, group_period)))

        for obj in OBJECTIVES:
            fixed = dict.fromkeys(SEASONS, rosters["annual"][obj])
            learned = {season: rosters[season][obj] for season in SEASONS}
            immutable_label = dict(evaluation_year=test_year, objective=obj)
            baseline, cases = record_score(evaluations, fixed, sites, test_year)
            named_seasonal, _ = record_score(evaluations, learned, sites, test_year)
            scenarios.extend(dict(**immutable_label, assignment="fixed", **case) for case in cases)
            trials = []
            for order in permutations(SEASONS):
                tag = ";".join(order)
                active = make_schedule(learned, order)
                values, cases = record_score(evaluations, active, sites, test_year)
                trials.append(dict(**immutable_label, assignment=tag, intended=tag == INTENDED, **values))
                scenarios.extend(dict(**immutable_label, assignment=tag, **case) for case in cases)
            intended = next(row for row in trials if row["intended"])
            if any(intended[key] != value for key, value in named_seasonal.items()):
                raise RuntimeError("Intended permutation changes the seasonal score")
            permutations_rows.extend(trials)
            timing.append(dict(**immutable_label,
                               distinct_realized_assignments=len({tuple(make_schedule(learned, order).values())
                                                                 for order in permutations(SEASONS)}),
                               **rotation_summary(baseline, intended, trials)))
            comparison.append(dict(**immutable_label,
                                   fixed_online_pct=None if baseline[METRICS[0]] is None else baseline[METRICS[0]] * 100,
                                   seasonal_online_pct=None if intended[METRICS[0]] is None else intended[METRICS[0]] * 100,
                                   online_difference_pp=difference(baseline[METRICS[0]], intended[METRICS[0]]),
                                   fixed_worst_outage_pct=None if baseline[METRICS[1]] is None else baseline[METRICS[1]] * 100,
                                   seasonal_worst_outage_pct=None if intended[METRICS[1]] is None else intended[METRICS[1]] * 100,
                                   worst_outage_difference_pp=difference(baseline[METRICS[1]], intended[METRICS[1]])))
            for kind, active in (("fixed", fixed), ("seasonal", learned)):
                changes = [len(set(active[b]) - set(active[a]))
                           for a, b in zip(SEASONS, (*SEASONS[1:], SEASONS[0]))]
                deployment.append(dict(**immutable_label, schedule=kind, distinct_sites=len(set().union(*active.values())),
                                       **{f"{a}_to_{b}": n for a, b, n in zip(SEASONS, (*SEASONS[1:], SEASONS[0]), changes)},
                                       replacements=sum(changes)))
                selection_rows.extend(dict(**immutable_label, schedule=kind, season=term, selected_sites=";".join(ids))
                                      for term, ids in active.items())

    for name, rows in (("comparison", comparison), ("rotation_summary", timing), ("permutations", permutations_rows),
                       ("scenario_scores", scenarios), ("folds", folds), ("fits", fits),
                       ("episode_groups", groups), ("deployment", deployment), ("selections", selection_rows)):
        write_csv(output / f"{name}.csv", rows, rows[0].keys())
    dump(output / "solver.json", solver)
    dump(output / "provenance.json", dict(
        experiment="retrospective historical backtest", evaluation_used_for_fitting=False,
        deploy_assignment=INTENDED, permutation_baselines_are_diagnostic=True,
        fitted_budget=BUDGET, fitting_retention=RETENTION, source_sha256=hashes,
        tie_tolerance=ATOL, winter="December maps to the next winter-year; evaluation uses calendar-year weights",
        archived_2025_labels="Original common-panel labels with archived 2023–2024 thresholds",
        fold_file_sha256={str(p.relative_to(output)): sha(p) for y in TEST_YEARS
                          for p in sorted((output / str(y)).rglob("*")) if p.is_file()},
    ))
    print(pd.DataFrame(comparison).to_string(index=False), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, default=Path("runs/statewide_k9_seasonal"))
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--time-limit", type=float, default=300.)
    args = parser.parse_args()
    run(args.archive, args.output, args.time_limit)
