"""Independently score the chronological comparison from saved CSV detector lists."""
import argparse
import hashlib
import json
import math
from pathlib import Path

from .verify_statewide_comparison import TOL, direct_scores, finite, read_csv, read_events, require

EXPECTED_FOLDS = {
    "fold_1": ("2023-07-01", "2024-01-01"),
    "fold_2": ("2024-01-01", "2024-07-01"),
    "fold_3": ("2024-07-01", "2025-01-01"),
}
METHODS = ("pooled", "outage_robust")


def keyed(rows, keys):
    table = {tuple(row[key] for key in keys): row for row in rows}
    require(len(table) == len(rows), f"Duplicate records for {keys}")
    return table


def flag(value):
    require(value.lower() in {"true", "false"}, f"Invalid boolean: {value}")
    return value.lower() == "true"


def verified_labels(output, fold, phase, known, regions, years, begin, end):
    directory = output / fold / phase
    events = read_events(directory)
    raw = read_csv(directory / "episodes.csv")
    for row in raw:
        start, stop = row["start_utc"][:10], row["end_utc"][:10]
        require(begin <= start <= stop < end and int(start[:4]) == int(row["year"]),
                "Episode outside its chronological block")
    require(len({e["event_id"] for e in events}) == len(events), "Duplicate episode IDs")
    groups = {(r, y) for r in ("Central", "East", "West") for y in years}
    for event in events:
        require(event["group"] in groups and event["detectors"] and event["detectors"] <= known
                and all(regions[s] == event["group"][0] for s in event["detectors"]),
                "Invalid episode group or detector list")
    return events, groups


def certificate(primary):
    if primary is None:
        return False
    bound, objective, gap = (primary[key] for key in ("upper_bound", "objective", "gap"))
    require(bound is None or objective is None or bound + TOL >= objective, "Invalid solver upper bound")
    require(gap is None or gap >= 0, "Negative solver gap")
    if primary["status"] != 0:
        return False
    require(bound is not None and objective is not None and gap is not None
            and abs(bound - objective) <= TOL and gap <= TOL, "Optimal status lacks a matching bound")
    return True


def verify(output, panel=None):
    provenance = json.loads((output / "provenance.json").read_text())
    require(provenance["k"] == 9 and provenance["retention"] == .90 and not provenance["used_2025"],
            "Wrong experiment provenance")
    if panel is not None:
        require(hashlib.sha256(panel.read_bytes()).hexdigest() == provenance["panel_sha256"], "Panel hash mismatch")
    expected_files = {f"{fold}/{phase}/{file}.csv" for fold in EXPECTED_FOLDS
                      for phase in ("fit", "evaluation")
                      for file in ("episodes", "sites", "support", "reference_hours")}
    require(set(provenance["label_input_sha256"]) == expected_files, "Incomplete label manifest")
    for name, digest in provenance["label_input_sha256"].items():
        require(hashlib.sha256((output / name).read_bytes()).hexdigest() == digest, f"Input hash changed: {name}")
    definitions = keyed(json.loads((output / "folds.json").read_text()), ["fold"])
    results = keyed(read_csv(output / "results.csv"), ["fold", "method"])
    summary = keyed(read_csv(output / "fold_summary.csv"), ["fold"])
    saved_cases = keyed(read_csv(output / "scenario_coverage.csv"),
                        ["fold", "method", "phase", "region", "year", "failed_site"])
    group_rows = keyed(read_csv(output / "group_support.csv"), ["fold", "phase", "region", "year"])
    require(len(results) == 6 and len(definitions) == len(summary) == 3, "Incomplete fold comparison")
    discrepancies = []

    def equal(actual, saved, field):
        if actual is None:
            require(saved in ("", None), f"Expected undefined {field}")
            return
        error = abs(finite(actual, field) - finite(saved, field))
        require(error <= TOL, f"Mismatch in {field}: {actual} vs {saved}")
        discrepancies.append(error)

    folds = []
    for name, (cutoff, end) in EXPECTED_FOLDS.items():
        definition = definitions[name,]
        require(definition == dict(fold=name, fit_start_utc="2023-01-01", fit_end_utc=cutoff,
                                   evaluation_start_utc=cutoff, evaluation_end_utc=end),
                "Unexpected fold boundaries")
        fit_sites = output / name / "fit" / "sites.csv"
        require(fit_sites.read_bytes() == (output / name / "evaluation" / "sites.csv").read_bytes(),
                "Evaluation reference sites or thresholds changed")
        assignments = read_csv(fit_sites)
        known = {s["site"] for s in assignments}
        regions = {s["site"]: s["region"] for s in assignments}
        require(len(known) == len(assignments) and len(known) >= 9, "Invalid eligible site list")
        for site in assignments:
            finite(site["threshold_95"], "threshold_95")
        eval_year = int(cutoff[:4])
        last_fit_year = eval_year - 1 if cutoff.endswith("-01-01") else eval_year
        fit_years = range(2023, last_fit_year + 1)
        fold_data = {
            "fit": verified_labels(output, name, "fit", known, regions, fit_years, "2023-01-01", cutoff),
            "evaluation": verified_labels(output, name, "evaluation", known, regions, [eval_year], cutoff, end),
        }
        group_counts = {}
        for phase, (events, groups) in fold_data.items():
            group_counts[phase] = {}
            for region, year in sorted(groups):
                subset = [e for e in events if e["group"] == (region, year)]
                saved = group_rows.pop((name, phase, region, str(year)))
                equal(len(subset), saved["episodes"], "group_support.episodes")
                equal(math.fsum(e["weight"] for e in subset), saved["total_weight"], "group_support.total_weight")
                require(flag(saved["sparse"]) == (len(subset) < 20)
                        and flag(saved["coverage_defined"]) == bool(subset), "Incorrect group support flags")
                if phase == "fit":
                    require(flag(saved["supported"]), "Unsupported fitting group")
                group_counts[phase][f"{region}_{year}"] = len(subset)

        solver = json.loads((output / name / "solver.json").read_text())
        fit_floor = None
        evaluated = {}
        certified_both = True
        for method in METHODS:
            row = results[name, method]
            require(all(row[field] == value for field, value in definition.items()), "Result fold dates mismatch")
            selected = row["selected_sites"].split(";") if row["selected_sites"] else []
            equal(9, row["k"], "k")
            equal(len(known), row["fit_eligible_sites"], "fit_eligible_sites")
            require(not selected or len(set(selected)) == len(selected) == 9 and set(selected) <= known,
                    "Wrong monitor budget or unknown site")
            solved = solver[method]
            primary = solved["primary"] if solved else None
            status = primary["status"] if primary else None
            equal(status, row["solver_status"], "solver_status")
            for field, key in [("solver_objective", "objective"), ("solver_upper_bound", "upper_bound"),
                               ("solver_gap", "gap"), ("primary_seconds", "runtime_seconds")]:
                equal(primary[key] if primary else None, row[field], field)
            equal(solved["runtime_seconds"] if solved else None, row["runtime_seconds"], "runtime_seconds")
            require(flag(row["tiebreaks_certified"]) == bool(solved and solved["tiebreaks_certified"]),
                    "Tie-breaking status mismatch")
            require(bool(selected) == bool(primary and primary["objective"] is not None), "Incumbent mismatch")
            phase_scores = {}
            for phase, (events, groups) in fold_data.items():
                pooled, worst, scenarios = direct_scores(events, known, selected, groups) if selected else (None, None, [])
                phase_scores[phase] = (pooled, worst["coverage"] if worst else None)
                equal(pooled, row[f"{phase}_pooled_coverage"], f"{phase}_pooled_coverage")
                equal(phase_scores[phase][1], row[f"{phase}_worst_outage_coverage"],
                      f"{phase}_worst_outage_coverage")
                for suffix, key in [("worst_region", "region"), ("worst_year", "year"), ("failed_site", "failed_site")]:
                    require(row[f"{phase}_{suffix}"] == (str(worst[key]) if worst else ""), f"Wrong {phase} {suffix}")
                counts = group_counts[phase]
                require(json.loads(row[f"{phase}_group_episode_counts"]) == counts
                        and row[f"{phase}_empty_groups"] == ";".join(g for g, n in counts.items() if n == 0),
                        "Group counts or empty groups mismatch")
                for case in scenarios:
                    saved = saved_cases.pop((name, method, phase, case["region"], str(case["year"]), case["failed_site"]))
                    for field in ("numerator", "denominator", "coverage"):
                        equal(case[field], saved[field], f"scenario.{field}")
            proven = certificate(primary)
            fit_pooled, fit_worst = phase_scores["fit"]
            if method == "pooled":
                floor_certified = proven
                fit_floor = .9 * fit_pooled if fit_pooled is not None else None
                floor_basis = ("certified_pooled_optimum" if proven else
                               "pooled_incumbent" if fit_floor is not None else "unavailable")
                equal(fit_floor, solver["fitting_coverage_floor"], "solver.fitting_coverage_floor")
                require(solver["pooled_optimum_certified"] == proven and solver["floor_basis"] == floor_basis,
                        "Incorrect solver floor certificate")
            if selected:
                require(fit_floor is not None and fit_pooled + TOL >= fit_floor, "Fitting coverage floor violated")
                objective = fit_pooled if method == "pooled" else fit_worst
                require(primary["objective"] <= objective + TOL, "Solver overstates achieved objective")
                if proven:
                    equal(objective, primary["objective"], "certified objective")
                else:
                    require(primary["upper_bound"] is None or primary["upper_bound"] + TOL >= objective,
                            "Direct score exceeds solver bound")
            equal(fit_floor, row["fit_coverage_floor"], "fit_coverage_floor")
            require(row["floor_basis"] == floor_basis and flag(row["floor_certified"]) == floor_certified,
                    "Incorrect result floor certificate")
            proven = proven and (method == "pooled" or floor_certified)
            require(flag(row["optimum_certified"]) == proven, "Incorrect optimum certificate")
            certified_both &= proven
            evaluated[method] = phase_scores["evaluation"]
        a, b = evaluated["pooled"], evaluated["outage_robust"]
        pooled_delta, worst_delta = [100 * (y - x) if x is not None and y is not None else None for x, y in zip(a, b)]
        retention = 100 * b[0] / a[0] if a[0] and b[0] is not None else None
        row = summary[name,]
        equal(100 * fit_floor if fit_floor is not None else None, row["fitting_coverage_floor_pct"], "floor percent")
        equal(pooled_delta, row["evaluation_pooled_delta_pp"], "evaluation pooled difference")
        equal(worst_delta, row["evaluation_worst_outage_delta_pp"], "evaluation worst-outage difference")
        equal(retention, row["evaluation_retention_pct"], "evaluation retention")
        improved = worst_delta > 100 * TOL if worst_delta is not None else None
        require((flag(row["improved_evaluation_worst_outage"]) if row["improved_evaluation_worst_outage"] else None)
                == improved and flag(row["both_optima_certified"]) == certified_both, "Fold conclusion mismatch")
        folds.append(dict(fold=name, group_episode_counts=group_counts, fitting_floor=fit_floor,
                          evaluation_worst_outage_delta_pp=worst_delta, improved=improved,
                          evaluation_pooled_delta_pp=pooled_delta, evaluation_retention_pct=retention,
                          both_optima_certified=certified_both))
    require(not saved_cases and not group_rows, "Unexpected scenario or group records")
    count = len(read_csv(output / "scenario_coverage.csv"))
    report = dict(passed=True, independent_method="Python CSV parsing and set intersections over saved detectors",
                  scenario_rows_verified=count, max_absolute_discrepancy=max(discrepancies),
                  folds_with_evaluation_worst_outage_improvement=sum(f["improved"] is True for f in folds),
                  folds_with_defined_comparison=sum(f["improved"] is not None for f in folds), folds=folds)
    (output / "verification.json").write_text(json.dumps(report, indent=2, allow_nan=False) + "\n")
    print(f"Independent chronological verification PASSED: {count} scenarios, "
          f"maximum discrepancy {report['max_absolute_discrepancy']:.3g}")
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--panel", type=Path, help="Optionally verify the hourly panel hash")
    args = parser.parse_args()
    verify(args.output, args.panel)
