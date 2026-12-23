"""Verify historical fold boundaries, frozen schedules, and permutation scores."""
import argparse
from datetime import datetime, timezone
import gzip
import hashlib
from itertools import permutations
import json
import math
from pathlib import Path
from statistics import median
import csv

from .verify_statewide_comparison import direct_scores, finite, read_csv, require
from .verify_statewide_seasonal import OBJECTIVES, PERIODS, REGIONS, SEASONS, TOL, direct_schedule, keyed, load_labels


def readings_by_year(path):
    with gzip.open(path, "rt", newline="") as stream:
        reader = csv.reader(stream)
        _, *sites = next(reader)
        counts, readings = {}, {}
        for timestamp, *values in reader:
            year = datetime.fromisoformat(timestamp).year
            require(2020 <= year <= 2024, "Unexpected historical year")
            if year not in counts:
                counts[year] = 0
                readings[year] = {site: [] for site in sites}
            counts[year] += 1
            for site, value in zip(sites, values, strict=True):
                if value:
                    readings[year][site].append(finite(value, "historical PM2.5"))
        for year, count in counts.items():
            expected = (datetime(year + 1, 1, 1, tzinfo=timezone.utc) - datetime(year, 1, 1, tzinfo=timezone.utc)).days * 24
            require(count == expected, f"Unexpected hourly row count for {year}")
    return sites, counts, readings


def verify(archive, output):
    provenance = json.loads((output / "provenance.json").read_text())
    intended = ";".join(SEASONS)
    require(not provenance["evaluation_used_for_fitting"] and provenance["deploy_assignment"] == intended
            and provenance["fitted_budget"] == 9 and provenance["fitting_retention"] == .90
            and provenance["tie_tolerance"] == TOL, "Wrong experiment definition")
    for base, field in ((archive, "source_sha256"), (output, "fold_file_sha256")):
        for name, digest in provenance[field].items():
            require(hashlib.sha256((base / name).read_bytes()).hexdigest() == digest, f"Input hash mismatch: {name}")
    eligible_columns, hours, readings = readings_by_year(archive / "inputs/historical_hourly.csv.gz")
    identity = ("evaluation_year", "objective")
    fold_rows = keyed(output / "folds.csv", ("evaluation_year",))
    fits = keyed(output / "fits.csv", ("evaluation_year", "trained_period", "objective"))
    selections = keyed(output / "selections.csv", (*identity, "schedule", "season"))
    deployment = keyed(output / "deployment.csv", (*identity, "schedule"))
    comparison = keyed(output / "comparison.csv", identity)
    timing = keyed(output / "rotation_summary.csv", identity)
    permutations_table = keyed(output / "permutations.csv", (*identity, "assignment"))
    scenarios = keyed(output / "scenario_scores.csv", (*identity, "assignment", "region", "group_year", "failed_site"))
    groups = keyed(output / "episode_groups.csv", ("evaluation_year", "phase", "period", "region", "group_year"))
    archived_scores = keyed(archive / "results/annual_2025.csv", ("window", "objective", "schedule"))
    archived_fits = keyed(archive / "results/fits.csv", ("window", "period", "objective"))
    solver = json.loads((output / "solver.json").read_text())
    n_cases, n_permutations, n_fits, errors = len(scenarios), len(permutations_table), len(fits), []

    def equal(expected, actual, field):
        if expected is None:
            require(actual in ("", None), f"Expected undefined {field}")
            return
        error = abs(finite(expected, field) - finite(actual, field))
        require(error <= TOL, f"{field} differs: {expected} vs {actual}")
        errors.append(error)

    for year in (2023, 2024, 2025):
        ys = str(year)
        train = tuple(range(2020, year))
        target = output / ys
        if year == 2025:
            for local, original in (("fit", "long"), ("evaluation", "evaluation")):
                for filename in ("episodes.csv", "sites.csv", "reference_hours.csv"):
                    require((target / local / filename).read_bytes() == (archive / "inputs" / original / filename).read_bytes(),
                            f"Archived 2025 inputs differ: {local}/{filename}")
            archived_log = json.loads((archive / "results/solver.json").read_text())["long"]
            require(solver[ys] == archived_log, "Archived solver records differ")
        else:
            require((target / "fit/sites.csv").read_bytes() == (target / "evaluation/sites.csv").read_bytes(),
                    "Evaluation changed eligible sites or thresholds")
        roster = keyed(target / "fit/sites.csv", ("site",))
        sites = sorted(site for site, in roster)
        expected = sorted(s for s in eligible_columns
                          if all(len(readings[y][s]) >= .75 * hours[y] for y in train))
        require(sites == expected, f"{year} eligible sites do not match the preceding training years")
        for site in sites:
            values = sorted(x for y in train for x in readings[y][site])
            position = .95 * (len(values) - 1)
            lo, hi = math.floor(position), math.ceil(position)
            expected_q = values[lo] + (position - lo) * (values[hi] - values[lo])
            equal(expected_q, roster[site,]["threshold_95"], "training-only 95th percentile")
        regions = {s: roster[s,]["region"] for s in sites}
        fitting = load_labels(target / "fit/episodes.csv", train, regions)
        evaluation = load_labels(target / "evaluation/episodes.csv", (year,), regions)
        summary = fold_rows.pop((ys,))
        for field, value in {
            "train_first": 2020, "train_last": year - 1, "eligible_sites": len(sites),
            "fitting_scored_episodes": len(fitting), "evaluation_scored_episodes": len(evaluation),
            "evaluation_censored_episodes": len(read_csv(target / "evaluation/episodes.csv")) - len(evaluation),
            **{f"{r.lower()}_sites": sum(r == region for region in regions.values()) for r in REGIONS},
        }.items():
            equal(value, summary[field], field)
        require(summary["archived_fit"] == str(year == 2025), "Wrong archive flag")
        frozen = json.loads((target / "frozen_rosters.json").read_text())

        for period in PERIODS:
            for phase, labels, years in (("fit", fitting, train), ("evaluation", evaluation, (year,))):
                winter = phase == "fit" and period == "DJF"
                group_years = (*years, year) if winter else years
                for region in REGIONS:
                    for group_year in group_years:
                        rows = [e for e in labels if e["region"] == region
                                and e["season_year" if winter else "year"] == group_year
                                and (period == "annual" or e["season"] == period)]
                        saved = groups.pop((ys, phase, period, region, str(group_year)))
                        n_detectors = len(set().union(*(e["detectors"] for e in rows)))
                        equal(len(rows), saved["episodes"], "group episodes")
                        equal(n_detectors, saved["detecting_sites"], "group detecting sites")
                        equal(math.fsum(row["weight"] for row in rows), saved["total_weight"], "group weight")
                        require(saved["empty"] == str(not rows)
                                and saved["sparse"] == str(len(rows) < 20 or n_detectors < 2), "Group flags differ")
            results = {}
            for objective in OBJECTIVES:
                record = fits.pop((ys, period, objective))
                ids = frozen[period][objective]
                require(record["selected_sites"] == ";".join(ids)
                        and len(ids) == len(set(ids)) == 9 and set(ids) <= set(sites), "Invalid frozen sites")
                if year == 2025:
                    require(record["selected_sites"] == archived_fits["long", period, objective]["selected_sites"],
                            "2025 selection differs from archived fit")
                pool, worst, _, _, _ = direct_schedule(fitting, train, "fit", period, sites, dict.fromkeys(SEASONS, ids))
                results[objective] = pool
                expected = pool if objective == "pooled" else worst[0]
                ran = solver[ys][period][objective]
                primary = ran["primary"]
                for field, actual in (("status", primary["status"]), ("gap", primary["gap"]),
                                      ("objective_value", primary["objective"]), ("upper_bound", primary["upper_bound"])):
                    equal(actual, record[field], f"solver {field}")
                optimal = (primary["status"] == 0 and abs(primary["objective"] - primary["upper_bound"]) <= TOL
                           and 0 <= primary["gap"] <= TOL)
                require(record["optimal"] == str(optimal) and record["archived"] == str(year == 2025)
                        and record["tiebreaks_certified"] == str(ran["tiebreaks_certified"]), "Solver flags differ")
                if optimal:
                    equal(expected, primary["objective"], "fitted objective")
                if objective == "outage_robust":
                    floor = .9 * results["pooled"]
                    equal(floor, record["retained_online_floor"], "retention floor")
                    require(pool >= floor - TOL, "Retention floor violated")

        for objective in OBJECTIVES:
            key = (ys, objective)
            policies = {"fixed": {}, "seasonal": {}}
            for policy, mapping in policies.items():
                for season in SEASONS:
                    row = selections.pop((*key, policy, season))
                    ids = frozen["annual" if policy == "fixed" else season][objective]
                    require(row["selected_sites"] == ";".join(ids), "Selection differs from frozen training roster")
                    mapping[season] = set(ids)
                d = deployment.pop((*key, policy))
                equal(len(set().union(*mapping.values())), d["distinct_sites"], "distinct sites")
                changes = []
                for start, end in zip(SEASONS, (*SEASONS[1:], SEASONS[0])):
                    changes.append(len(mapping[end] - mapping[start]))
                    equal(changes[-1], d[f"{start}_to_{end}"], "transition replacements")
                equal(sum(changes), d["replacements"], "total replacements")

            def audit_score(tag, schedule):
                pool, worst, cases, _, _ = direct_schedule(evaluation, (year,), "evaluation", "annual", sites, schedule)
                for (region, group_year, failed), values in cases.items():
                    saved = scenarios.pop((*key, tag, region, str(group_year), failed))
                    for value, field in zip(values, ("numerator", "denominator", "coverage")):
                        equal(value, saved[field], f"scenario {field}")
                return pool, worst

            pool, weakest = audit_score("fixed", policies["fixed"])
            flat = [dict(group=(e["region"], year), weight=e["weight"], detectors=e["detectors"]) for e in evaluation]
            fixed_pool, fixed_worst, _ = direct_scores(flat, sites, policies["fixed"][SEASONS[0]], [(r, year) for r in REGIONS])
            equal(fixed_pool, pool, "legacy fixed online")
            equal(fixed_worst["coverage"] if fixed_worst else None, weakest[0] if weakest else None, "legacy fixed outage")
            fixed = pool, weakest[0] if weakest else None
            pool, weakest, _, _, _ = direct_schedule(evaluation, (year,), "evaluation", "annual", sites, policies["seasonal"])
            correct = pool, weakest[0] if weakest else None
            all_values, realized = {}, set()
            for order in permutations(SEASONS):
                tag = ";".join(order)
                trial = {d: policies["seasonal"][s] for d, s in zip(SEASONS, order)}
                realized.add(tuple(frozenset(ids) for ids in trial.values()))
                pool, worst = audit_score(tag, trial)
                value = pool, worst[0] if worst else None
                saved = permutations_table.pop((*key, tag))
                require(saved["intended"] == str(tag == intended), "Wrong intended assignment flag")
                require((saved["worst_region"], saved["failed_site"]) == ((worst[1], worst[3]) if worst else ("", "")),
                        "Wrong limiting outage identity")
                equal(pool, saved["pooled_coverage"], "permutation online")
                equal(value[1], saved["worst_outage_coverage"], "permutation outage")
                all_values[tag] = value
            summary = comparison.pop(key)
            rank = timing.pop(key)
            equal(len(realized), rank["distinct_realized_assignments"], "distinct realized permutations")
            for i, (label, delta_field) in enumerate((("online", "online_difference_pp"),
                                                       ("worst_outage", "worst_outage_difference_pp"))):
                a, b = fixed[i], correct[i]
                equal(b, all_values[intended][i], "intended permutation matches seasonal")
                equal(100 * a if a is not None else None, summary[f"fixed_{label}_pct"], label)
                equal(100 * b if b is not None else None, summary[f"seasonal_{label}_pct"], label)
                equal(100 * (b - a) if a is not None and b is not None else None, summary[delta_field], delta_field)
                if year == 2025:
                    field = "pooled_coverage" if i == 0 else "worst_outage_coverage"
                    equal(a, archived_scores["long", objective, "fixed"][field], "archived fixed score")
                    equal(b, archived_scores["long", objective, "seasonal"][field], "archived seasonal score")
                others = [x[i] for tag, x in all_values.items() if tag != intended and x[i] is not None]
                beat = sum(x - b > TOL for x in others) if b is not None else None
                tie = sum(abs(x - b) <= TOL for x in others) if b is not None else None
                prefix = "online" if i == 0 else "outage"
                for field, value in dict(intended=b, median_other=median(others) if others else None,
                                         other_defined=len(others), other_beat=beat, other_tied=tie,
                                         other_beat_or_tied=beat + tie if beat is not None else None,
                                         of_24_beat_fixed=sum(x[i] - a > TOL for x in all_values.values() if x[i] is not None)
                                         if a is not None else None).items():
                    equal(value, rank[f"{prefix}_{field}"], field)
    require(not any((fold_rows, fits, selections, deployment, comparison, timing, permutations_table, scenarios, groups)),
            "Unexpected extra rows")
    report = dict(passed=True, archive_2025_reproduced=True, training_eligibility_and_thresholds_recomputed=True,
                  fixed_schedule_sanity_passed=True, intended_permutation_matches=True, fits_verified=n_fits,
                  assignments_verified=n_permutations, outage_scenarios_verified=n_cases, max_absolute_discrepancy=max(errors))
    (output / "verification.json").write_text(json.dumps(report, indent=2, allow_nan=False) + "\n")
    print(f"Verified {n_fits} fits, {n_permutations} assignments, {n_cases} scenarios, and the archived 2025 scores.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, default=Path("runs/statewide_k9_seasonal"))
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    verify(args.archive, args.output)
