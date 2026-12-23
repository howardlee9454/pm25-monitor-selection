"""Fit and score the k=9 statewide comparison in three chronological folds."""
import argparse
import csv
import json
import math
from pathlib import Path
import platform
import subprocess

import pandas as pd
import scipy

from .statewide_compare import (ATOL, INPUT_FILES, NoIncumbent, data_from_episodes,
                               dump, load_data, optimize, score, sha, source_hashes)
from .statewide_labels import WINDOWS, audit_window, extract_reference, load_training, support_audit

PANEL = Path("runs/statewide_feasibility/statewide_training_hourly.csv.gz")
BUDGET = 9
RETENTION = .90
FOLDS = tuple(dict(fold=name.replace("fit_", "fold_"), fit_start_utc=start,
                   fit_end_utc=end, evaluation_start_utc=end, evaluation_end_utc=stop)
              for (name, start, end), stop in zip(
                  WINDOWS[:3], ("2024-01-01", "2024-07-01", "2025-01-01")))


def block(panel, start, end):
    return panel.loc[(panel.index >= pd.Timestamp(start, tz="UTC")) &
                     (panel.index < pd.Timestamp(end, tz="UTC"))]


def write_labels(directory, sites, episodes, hours, support):
    directory.mkdir(parents=True)
    sites.to_csv(directory / "sites.csv")
    for name, frame in [("episodes", episodes), ("reference_hours", hours), ("support", support)]:
        frame.to_csv(directory / f"{name}.csv", index=False)


def write_csv(path, rows, fields):
    with path.open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def solve(data, time_limit, robust=False, floor=0.):
    try:
        return optimize(data, BUDGET, time_limit, robust=robust, pooled_floor=floor)
    except NoIncumbent as exc:
        primary = exc.fields
        return (), dict(primary=primary, phases=[dict(phase="primary", **primary)],
                        runtime_seconds=primary["runtime_seconds"], tiebreaks_certified=False)


def certified(solved):
    phase = solved["primary"]
    return (phase["status"] == 0 and phase["gap"] is not None and 0 <= phase["gap"] <= ATOL
            and phase["objective"] is not None and phase["upper_bound"] is not None
            and math.isclose(phase["objective"], phase["upper_bound"], abs_tol=ATOL))


def episode_counts(data):
    return {f"{region}_{year}": data.event_groups.count((region, year)) for region, year in data.groups}


def result_scores(prefix, pooled, worst, data):
    return {
        f"{prefix}_pooled_coverage": pooled,
        f"{prefix}_worst_outage_coverage": worst["coverage"] if worst else None,
        f"{prefix}_worst_region": worst["region"] if worst else None,
        f"{prefix}_worst_year": worst["year"] if worst else None,
        f"{prefix}_failed_site": worst["failed_site"] if worst else None,
        f"{prefix}_group_episode_counts": json.dumps(episode_counts(data)),
        f"{prefix}_empty_groups": ";".join(k for k, n in episode_counts(data).items() if not n),
    }


def run_fold(panel, output, fold, time_limit):
    name = fold["fold"]
    print(f"{name}: {fold['fit_start_utc']} to {fold['fit_end_utc']} fitting", flush=True)
    fit = block(panel, fold["fit_start_utc"], fold["fit_end_utc"])
    sites, labels, hours, support = audit_window(fit)
    fit_path = output / name / "fit"
    write_labels(fit_path, sites, labels, hours, support)
    fitting = load_data(fit_path, expected_sites=None, expected_episodes=None,
                        years=tuple(sorted(set(fit.index.year))))

    pooled_sites, pooled_solver = solve(fitting, time_limit)
    pooled_fit = score(fitting, pooled_sites)[0] if pooled_sites else None
    pooled_certified = certified(pooled_solver)
    floor = RETENTION * pooled_fit if pooled_fit is not None else None
    floor_basis = ("certified_pooled_optimum" if pooled_certified else
                   "pooled_incumbent" if floor is not None else "unavailable")
    # An incumbent-relative run is explicitly exploratory if the pooled solve
    # stops before proving P*. Without a pooled incumbent, no floor can be set.
    robust_sites, robust_solver = (solve(fitting, time_limit, robust=True, floor=floor)
                                   if floor is not None else ((), None))
    solvers = dict(pooled=pooled_solver, outage_robust=robust_solver,
                   pooled_optimum_certified=pooled_certified, fitting_coverage_floor=floor,
                   floor_basis=floor_basis)
    dump(output / name / "solver.json", solvers)

    # Evaluate only after both selections have been made. Use the fitting
    # assignments and thresholds for both methods and every outage scenario.
    later = block(panel, fold["evaluation_start_utc"], fold["evaluation_end_utc"])
    evaluation_labels, evaluation_hours = extract_reference(later, sites.threshold_95, sites)
    evaluation_support = support_audit(evaluation_labels, evaluation_hours)
    evaluation_path = output / name / "evaluation"
    write_labels(evaluation_path, sites, evaluation_labels, evaluation_hours, evaluation_support)
    evaluation = data_from_episodes(sites.reset_index(), evaluation_labels.loc[evaluation_labels.scored],
                                    list(zip(evaluation_hours.region, evaluation_hours.year)))

    rows, scenarios = [], []
    for method, selected, solver in [("pooled", pooled_sites, pooled_solver),
                                     ("outage_robust", robust_sites, robust_solver)]:
        row = dict(**fold, method=method, k=BUDGET, fit_eligible_sites=len(fitting.sites),
                   selected_sites=";".join(selected), fit_coverage_floor=floor, floor_basis=floor_basis,
                   floor_certified=pooled_certified)
        primary = solver["primary"] if solver else {}
        row.update(solver_status=primary.get("status"), solver_message=primary.get("message"),
                   solver_objective=primary.get("objective"), solver_upper_bound=primary.get("upper_bound"),
                   solver_gap=primary.get("gap"), primary_seconds=primary.get("runtime_seconds"),
                   runtime_seconds=solver["runtime_seconds"] if solver else None,
                   tiebreaks_certified=solver["tiebreaks_certified"] if solver else False,
                   optimum_certified=bool(solver and certified(solver) and
                                          (method == "pooled" or pooled_certified)))
        for phase, data in [("fit", fitting), ("evaluation", evaluation)]:
            pooled, worst, cases = score(data, selected) if selected else (None, None, [])
            row.update(result_scores(phase, pooled, worst, data))
            scenarios.extend(dict(fold=name, method=method, phase=phase, **case) for case in cases)
        if selected:
            if len(set(selected)) != len(selected) or len(selected) != BUDGET:
                raise RuntimeError(f"{name} {method} does not meet the monitor budget")
            objective = row["fit_pooled_coverage"] if method == "pooled" else row["fit_worst_outage_coverage"]
            if row["fit_pooled_coverage"] < floor - ATOL:
                raise RuntimeError(f"{name} {method} violates the fitting floor")
            if primary["objective"] > objective + ATOL or (
                    certified(solver) and not math.isclose(primary["objective"], objective, abs_tol=ATOL)):
                raise RuntimeError(f"{name} {method} solver objective disagrees with direct scoring")
        rows.append(row)
    diagnostics = [frame.assign(fold=name, phase=phase, sparse=~frame.sufficient_episodes,
                                coverage_defined=frame.episodes.gt(0))
                   for phase, frame in [("fit", support), ("evaluation", evaluation_support)]]
    return rows, scenarios, pd.concat(diagnostics, ignore_index=True)


def comparison(fold_rows):
    pooled, robust = fold_rows
    def delta(field):
        a, b = pooled[field], robust[field]
        return 100 * (b - a) if a is not None and b is not None else None
    pooled_eval = pooled["evaluation_pooled_coverage"]
    robust_eval = robust["evaluation_pooled_coverage"]
    worst_delta = delta("evaluation_worst_outage_coverage")
    return dict(fold=pooled["fold"], fitting_coverage_floor_pct=(
                    100 * pooled["fit_coverage_floor"] if pooled["fit_coverage_floor"] is not None else None),
                evaluation_pooled_delta_pp=delta("evaluation_pooled_coverage"),
                evaluation_worst_outage_delta_pp=worst_delta,
                evaluation_retention_pct=100 * robust_eval / pooled_eval if robust_eval is not None and pooled_eval else None,
                improved_evaluation_worst_outage=worst_delta > 100 * ATOL if worst_delta is not None else None,
                both_optima_certified=pooled["optimum_certified"] and robust["optimum_certified"])


def run(panel_path, output, time_limit):
    if not math.isfinite(time_limit) or time_limit <= 0:
        raise ValueError("Time limit must be finite and positive")
    output.mkdir(parents=True, exist_ok=False)
    panel = load_training(panel_path)
    dump(output / "folds.json", FOLDS)
    results, scenarios, groups, comparisons = [], [], [], []
    for fold in FOLDS:
        rows, cases, diagnostics = run_fold(panel, output, fold, time_limit)
        results.extend(rows)
        scenarios.extend(cases)
        groups.append(diagnostics)
        comparisons.append(comparison(rows))
    write_csv(output / "results.csv", results, results[0].keys())
    write_csv(output / "fold_summary.csv", comparisons, comparisons[0].keys())
    write_csv(output / "scenario_coverage.csv", scenarios,
              ["fold", "method", "phase", "region", "year", "failed_site", "numerator", "denominator", "coverage"])
    pd.concat(groups, ignore_index=True).to_csv(output / "group_support.csv", index=False)
    git = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True)
    dump(output / "provenance.json", dict(
        panel=str(panel_path), panel_sha256=sha(panel_path), used_2025=False, k=BUDGET, retention=RETENTION,
        solver="HiGHS via scipy.optimize.milp", scipy=scipy.__version__, python=platform.python_version(),
        pandas=pd.__version__, time_limit_per_phase_seconds=time_limit,
        source="Archived EPA AirNow via USFS AirFire",
        git_base=git.stdout.strip() if git.returncode == 0 else None,
        code_sha256=source_hashes(
            "statewide/statewide_validate.py", "verification/verify_statewide_validation.py",
            "statewide/statewide_compare.py", "verification/verify_statewide_comparison.py",
            "statewide/statewide_labels.py", "pilot/pilot.py",
        ),
        label_input_sha256={str(path.relative_to(output)): sha(path)
                            for path in sorted(output.glob("fold_*/*/*.csv")) if path.name in INPUT_FILES},
        empty_group_policy="Blank group coverage. Minimum over nonempty groups, blank if all are empty.",
    ))
    print(pd.DataFrame(comparisons).to_string(index=False), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--panel", type=Path, default=PANEL)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--time-limit", type=float, default=300., help="Seconds per solve phase")
    args = parser.parse_args()
    run(args.panel, args.output, args.time_limit)
