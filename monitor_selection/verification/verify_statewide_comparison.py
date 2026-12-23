"""Independent CSV/set-based verification. Uses only the Python standard library.

Does not import the optimizer, NumPy, SciPy, or its coverage-variable matrices.
"""
import argparse
import csv
import hashlib
import json
import math
from pathlib import Path

TOL = 1e-7


def require(condition, message):
    if not condition:
        raise ValueError(message)


def finite(value, field):
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Invalid numeric value in {field}: {value!r}") from exc
    require(math.isfinite(number), f"Non-finite value in {field}: {value!r}")
    return number


def read_csv(path):
    with path.open(newline="") as stream:
        return list(csv.DictReader(stream))


def read_events(directory, *, years=(2023, 2024)):
    raw = read_csv(directory / "episodes.csv")
    require(all(r["scored"].lower() in ["true", "false"] for r in raw), "Malformed scored flag")
    events = []
    for row in raw:
        if row["scored"].lower() != "true":
            continue
        require(int(row["year"]) in years, "Episode year outside the verification window")
        events.append(dict(event_id=row["event_id"], group=(row["region"], int(row["year"])),
                           weight=float(row["weight"]), detectors=frozenset(row["detectors"].split(";"))))
    require(all(math.isfinite(e["weight"]) and e["weight"] > 0 for e in events), "Invalid weights")
    return events


def direct_scores(events, all_sites, selected, groups=None):
    selected = set(selected)
    groups = sorted({e["group"] for e in events} if groups is None else groups)
    total = math.fsum(e["weight"] for e in events)
    pooled = (math.fsum(e["weight"] for e in events if selected.intersection(e["detectors"])) / total
              if total else None)
    scenarios = []
    for region, year in groups:
        use = [e for e in events if e["group"] == (region, year)]
        denominator = math.fsum(e["weight"] for e in use)
        for failed in ["no_outage", *sorted(all_sites)]:
            survivors = selected.difference([failed])
            numerator = math.fsum(e["weight"] for e in use if survivors.intersection(e["detectors"]))
            scenarios.append(dict(region=region, year=year, failed_site=failed,
                                  numerator=numerator, denominator=denominator,
                                  coverage=numerator / denominator if denominator else None))
    defined = [s for s in scenarios if s["coverage"] is not None]
    worst = min((s for s in defined if s["failed_site"] in selected),
                key=lambda s: (s["coverage"], s["region"], s["year"], s["failed_site"]), default=None)
    if worst is not None:
        require(abs(worst["coverage"] - min(s["coverage"] for s in defined)) < TOL,
                "Selected outages disagree with all-candidate/no-outage minimum")
    return pooled, worst, scenarios


def verify(directory, output, report_path=None):
    rows = read_csv(output / "results.csv")
    require(len(rows) == 2 and {r["method"] for r in rows} == {"pooled", "outage_robust"}, "Expected exactly two result rows")
    provenance = json.loads((output / "provenance.json").read_text())
    solvers = json.loads((output / "solver.json").read_text())
    for name, digest in provenance["input_sha256"].items():
        require(hashlib.sha256((directory / name).read_bytes()).hexdigest() == digest, f"Input hash changed: {name}")
    sites = read_csv(directory / "sites.csv")
    known = {s["site"] for s in sites}
    require(len(known) == len(sites) == 30, "Expected 30 unique eligible sites")
    events = read_events(directory)
    require(len(events) == 786 and len({e["event_id"] for e in events}) == 786, "Expected 786 unique scored episodes")
    require(all(e["detectors"] <= known for e in events), "Unknown detector")
    denominators = {g: math.fsum(e["weight"] for e in events if e["group"] == g) for g in {e["group"] for e in events}}
    require(len(denominators) == 6, "Expected six region-year groups")
    support = read_csv(directory / "support.csv")
    require(len(support) == 6, "Expected six support records")
    for s in support:
        g = (s["region"], int(s["year"]))
        require(s["supported"].lower() == "true", f"Unsupported group: {g}")
        require(abs(denominators[g] - finite(s["total_weight"], "support.total_weight")) < TOL,
                "Audited denominator mismatch")
        require(sum(e["group"] == g for e in events) == int(s["episodes"]), "Audited episode count mismatch")
    pooled_row = next(r for r in rows if r["method"] == "pooled")
    floor = .9 * finite(pooled_row["pooled_coverage"], "results.pooled_coverage")
    require(abs(floor - finite(solvers["guarantee"]["coverage_floor"], "guarantee.coverage_floor")) < TOL,
            "Incorrect coverage floor")
    saved_scenarios = read_csv(output / "scenario_coverage.csv")
    require(len(saved_scenarios) == 372, "Expected 372 complete scenario rows")
    lookup = {(s["method"], s["region"], int(s["year"]), s["failed_site"]): s for s in saved_scenarios}
    require(len(lookup) == len(saved_scenarios), "Duplicate scenarios")
    report, max_error = [], 0.
    for row in rows:
        name = row["method"]
        selected = row["selected_sites"].split(";")
        require(int(row["k"]) == len(selected) == len(set(selected)) == 9, f"Budget failed: {name}")
        require(set(selected) <= known, "Unknown selected site")
        pooled, worst, scenarios = direct_scores(events, known, selected)
        require(pooled + TOL >= floor, f"Coverage floor failed: {name}")
        values = [(pooled, finite(row["pooled_coverage"], "results.pooled_coverage")),
                  (worst["coverage"], finite(row["worst_outage_coverage"], "results.worst_outage_coverage")),
                  (floor * 100, finite(row["coverage_floor_pct"], "results.coverage_floor_pct"))]
        objective = pooled if name == "pooled" else worst["coverage"]
        primary = solvers[name]["primary"]
        upper = finite(primary["upper_bound"], "solver.primary.upper_bound")
        gap = finite(primary["gap"], "solver.primary.gap")
        values.extend([(objective, finite(row["objective"], "results.objective")),
                       (objective, finite(primary["objective"], "solver.primary.objective")),
                       (upper, finite(row["objective_upper_bound"], "results.objective_upper_bound"))])
        require(int(row["solver_status"]) == primary["status"], "Solver status mismatch")
        require(abs(finite(row["optimality_gap"], "results.optimality_gap") - gap) < TOL, "Gap mismatch")
        require(upper + TOL >= objective, "Objective exceeds solver bound")
        if primary["status"] == 0:
            require(0 <= gap <= TOL and abs(upper - objective) < TOL,
                    "Claimed optimum lacks matching bound")
        key = (row["worst_region"], int(row["worst_year"]), row["failed_site"])
        require(key == (worst["region"], worst["year"], worst["failed_site"]), "Worst scenario identity mismatch")
        for scenario in scenarios:
            saved = lookup[(name, scenario["region"], scenario["year"], scenario["failed_site"])]
            values.extend((scenario[field], finite(saved[field], f"scenario_coverage.{field}"))
                          for field in ["coverage", "numerator", "denominator"])
        error = max(abs(a - b) for a, b in values)
        require(error < TOL, f"Metric/objective mismatch: {name}: {error}")
        max_error = max(max_error, error)
        report.append(dict(method=name, selected_sites=selected, budget_verified=True,
                           coverage_floor_verified=True, pooled_coverage=pooled,
                           worst_outage_coverage=worst["coverage"], worst_scenario=worst,
                           solver_objective_verified=True, scenario_rows_verified=len(scenarios)))
    guarantee = solvers["guarantee"]
    require(guarantee["pooled_optimum_certified"] == (solvers["pooled"]["primary"]["status"] == 0), "Certificate status mismatch")
    result = dict(passed=True, independent_method="stdlib CSV parsing, detector sets, math.fsum; no model or solver imports",
                  sites=30, scored_episodes=786, scenarios_verified=372, coverage_floor_pct=100 * floor,
                  pooled_optimum_certified=guarantee["pooled_optimum_certified"],
                  max_absolute_discrepancy=max_error, tolerance=TOL, networks=report)
    report_path = output / "verification.json" if report_path is None else report_path
    report_path.write_text(json.dumps(result, indent=2, allow_nan=False) + "\n")
    print(f"Independent verification PASSED: 2 networks, 372 scenarios, max discrepancy {max_error:.3g}", flush=True)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input-dir", type=Path, default=Path("runs/statewide_reference_audit/full_training"))
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--report", type=Path, help="Write the verification report to this path")
    args = parser.parse_args()
    verify(args.input_dir, args.output, args.report)
