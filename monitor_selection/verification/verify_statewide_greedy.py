"""Verify greedy picks by rescanning archived detector lists at each step."""
import argparse
from dataclasses import dataclass
import hashlib
import json
import math
from pathlib import Path

from .verify_statewide_comparison import TOL, direct_scores, finite, read_csv, read_events, require

BUDGET = 9
METHODS = ("greedy", "pooled", "outage_robust")


@dataclass(frozen=True)
class Case:
    fit: str
    phase: str
    period: str
    years: tuple
    labels: Path
    site_filename: str
    results: Path

    @property
    def episodes(self):
        return self.labels / "episodes.csv"

    @property
    def sites(self):
        return self.labels / self.site_filename

    @property
    def selected_outages_only(self):
        return self.years == (2025,)


def cases(runs):
    full = runs / "statewide_reference_audit/full_training"
    fit = runs / "statewide_k9_20261126"
    blocked = runs / "statewide_k9_blocked_validation"
    retro = runs / "statewide_k9_retrospective_2025"
    result = [Case("full", "fit", "Jan 2023–Dec 2024", (2023, 2024), full, "sites.csv", fit / "results.csv")]
    for i, (before, after, fit_years, eval_year) in enumerate((
        ("Jan–Jun 2023", "Jul–Dec 2023", (2023,), 2023),
        ("Jan–Dec 2023", "Jan–Jun 2024", (2023,), 2024),
        ("Jan 2023–Jun 2024", "Jul–Dec 2024", (2023, 2024), 2024),
    ), 1):
        fold = f"fold_{i}"
        for phase, period, years in (("fit", before, fit_years), ("evaluation", after, (eval_year,))):
            result.append(Case(fold, phase, period, years, blocked / fold / phase, "sites.csv", blocked / "results.csv"))
    result.append(Case("full", "evaluation", "Jan–Dec 2025", (2025,), retro, "reference_sites.csv", retro / "results.csv"))
    return result


def input_hashes(files, runs):
    return {str(path.relative_to(runs)): hashlib.sha256(path.read_bytes()).hexdigest() for path in sorted(set(files))}


def verified_inputs(runs):
    full = runs / "statewide_k9_20261126"
    blocked = runs / "statewide_k9_blocked_validation"
    retro = runs / "statewide_k9_retrospective_2025"
    sources = [output / "verification.json" for output in (full, blocked, retro)]
    require(all(json.loads(path.read_text())["passed"] for path in sources), "Archived verification must pass")
    fit_provenance, blocked_provenance = [output / "provenance.json" for output in (full, blocked)]
    manifests = {folder: folder / "review_manifest.json" for folder in (full, blocked, retro)}
    fit_pins = json.loads(fit_provenance.read_text())["input_sha256"]
    fold_pins = json.loads(blocked_provenance.read_text())["label_input_sha256"]
    result_pins = {folder: json.loads(path.read_text())["files"] for folder, path in manifests.items()}
    sources.extend((fit_provenance, blocked_provenance, *manifests.values()))
    for folder, pins in result_pins.items():
        for name in ("results.csv", "verification.json"):
            path = folder / name
            expected = pins[f"runs/{path.relative_to(runs)}"]
            require(hashlib.sha256(path.read_bytes()).hexdigest() == expected, f"Archived result hash differs: {path}")
    for case in cases(runs):
        for path in (case.episodes, case.sites, case.labels / "reference_hours.csv"):
            if case.fit != "full":
                expected = fold_pins[str(path.relative_to(blocked))]
            elif case.phase == "fit":
                expected = fit_pins[path.name]
            else:
                expected = result_pins[retro][f"runs/{path.relative_to(runs)}"]
            require(hashlib.sha256(path.read_bytes()).hexdigest() == expected, f"Archived label hash differs: {path}")
            sources.append(path)
        sources.append(case.results)
    return sources


def keyed(rows, fields):
    table = {tuple(row[field] for field in fields): row for row in rows}
    require(len(table) == len(rows), f"Duplicate records for {fields}")
    return table


def archived_rows(case):
    rows = [row for row in read_csv(case.results) if row.get("fold", "full") == case.fit]
    values = {row["method"]: row for row in rows}
    require(len(rows) == 2 and set(values) == set(METHODS[1:]), "Missing archived exact networks")
    if case.phase == "fit":
        pooled = values["pooled"]
        if case.fit == "full":
            require(pooled["solver_status"] == "0" and abs(finite(pooled["optimality_gap"], "archived gap")) <= TOL,
                    "Full-fit pooled optimum lacks certification")
        else:
            require(all(row["optimum_certified"] == "True" for row in rows), "Fold optima lack certification")
    return values


def archived_coverage(case, row):
    if case.selected_outages_only:
        return row["pooled_coverage"], row["worst_region_outage_coverage"]
    prefix = f"{case.phase}_" if case.fit != "full" else ""
    return row[prefix + "pooled_coverage"], row[prefix + "worst_outage_coverage"]


def verify(runs, output):
    provenance = json.loads((output / "provenance.json").read_text())
    require(provenance["budget"] == BUDGET and not provenance["refitted_exact_networks"], "Incorrect benchmark scope")
    require(input_hashes(verified_inputs(runs), runs) == provenance["input_sha256"], "Benchmark source hashes changed")
    picks = keyed(read_csv(output / "selection_trace.csv"), ("fit", "step"))
    table = keyed(read_csv(output / "comparison.csv"), ("phase", "fit"))
    networks = keyed(read_csv(output / "network_scores.csv"), ("phase", "fit", "method"))
    scenarios = keyed(read_csv(output / "scenario_coverage.csv"), ("phase", "fit", "method", "region", "year", "failed_site"))
    n_scenarios = len(scenarios)
    max_error = 0.0

    def equal(expected, actual, field):
        nonlocal max_error
        if expected is None:
            require(actual == "", f"Expected blank {field}")
            return
        difference = abs(finite(expected, field) - finite(actual, field))
        require(difference <= TOL, f"{field} differs by {difference}")
        max_error = max(max_error, difference)

    fitted, exact_fits, reference_bytes, findings = {}, {}, {}, []
    for case in cases(runs):
        key = case.phase, case.fit
        compact = table.pop(key)
        require(compact["period"] == case.period, "Comparison period differs")
        assignments = keyed(read_csv(case.sites), ("site",))
        sites = {site for site, in assignments}
        groups = [(r, y) for r in ("Central", "East", "West") for y in case.years]
        events = read_events(case.labels, years=case.years)
        require(len({episode["event_id"] for episode in events}) == len(events), "Duplicate scored episode")
        require(all(e["group"] in groups and e["detectors"] <= sites and
                    all(assignments[s,]["region"] == e["group"][0] for s in e["detectors"]) for e in events),
                "Episode has unknown region or detectors")
        if case.phase == "fit":
            require(2025 not in case.years, "2025 cannot be used to select sites")
            reference_bytes[case.fit] = case.sites.read_bytes()
            chosen = []
            remaining = list(events)
            total = math.fsum(e["weight"] for e in remaining)
            for step in range(1, BUDGET + 1):
                trace = picks.pop((case.fit, str(step)))
                # Independent oracle: for each candidate, scan the raw remaining episodes.
                gains = {s: math.fsum(e["weight"] for e in remaining if s in e["detectors"])
                         for s in sites.difference(chosen)}
                best = min(gains, key=lambda s: (-gains[s], s))
                require(trace["site"] == best, f"Greedy marginal winner differs at {case.fit} pick {step}")
                equal(gains[best], trace["marginal_weight"], "marginal_weight")
                next_remaining = [e for e in remaining if best not in e["detectors"]]
                equal(len(remaining) - len(next_remaining), trace["newly_covered_episodes"], "new episodes")
                chosen.append(best)
                remaining = next_remaining
                cumulative = math.fsum(e["weight"] for e in events if set(chosen) & e["detectors"])
                equal(cumulative, trace["cumulative_weight"], "cumulative weight")
                equal(cumulative / total if total else None, trace["pooled_coverage"], "trace pooled coverage")
            fitted[case.fit] = ";".join(chosen)
        require(case.sites.read_bytes() == reference_bytes[case.fit], "Evaluation reference sites or thresholds changed")

        archived = archived_rows(case)
        exact_ids = {method: row["selected_sites"] for method, row in archived.items()}
        if case.phase == "fit":
            exact_fits[case.fit] = exact_ids
        require(exact_ids == exact_fits[case.fit], "Archived exact evaluation selections differ from fitting")
        observed, selections = {}, {}
        for method in METHODS:
            row = networks.pop((*key, method))
            require(row["period"] == case.period, "Network score period differs")
            selected = row["selected_sites"]
            expected = fitted[case.fit] if method == "greedy" else archived[method]["selected_sites"]
            require(selected == expected, f"Selections changed for {key} / {method}")
            ids = set(selected.split(";"))
            require(len(selected.split(";")) == len(ids) == BUDGET and ids <= sites, "Invalid k=9 network")
            selections[method] = ids
            pooled, worst, scores = direct_scores(events, sites, ids, groups)
            outage = worst["coverage"] if worst else None
            observed[method] = pooled
            equal(pooled, row["pooled_coverage"], "pooled coverage")
            equal(outage, row["worst_outage_coverage"], "worst outage coverage")
            equal(None if pooled is None else pooled * 100, compact[f"{method}_pooled_pct"], "pooled coverage percent")
            equal(None if outage is None else outage * 100, compact[f"{method}_worst_outage_pct"], "worst outage percent")
            for field, source in (("limiting_region", "region"), ("limiting_year", "year"), ("failed_site", "failed_site")):
                require(row[field] == (str(worst[source]) if worst else ""), f"Incorrect {field}")
            if method != "greedy":
                p, q = archived_coverage(case, archived[method])
                equal(pooled, p, "archived pooled score")
                equal(outage, q, "archived worst outage score")
            for score in scores:
                failed = score["failed_site"]
                if case.selected_outages_only and failed not in ids and failed != "no_outage":
                    continue
                saved = scenarios.pop((*key, method, score["region"], str(score["year"]), failed))
                for field in ("coverage", "denominator", "numerator"):
                    equal(score[field], saved[field], f"scenario {field}")
        if case.phase == "fit":
            gap = 100 * (observed["pooled"] - observed["greedy"])
            tie = abs(gap) <= 100 * TOL
            same = selections["pooled"] == selections["greedy"]
            require(gap >= -100 * TOL, "Greedy beats the archived certified optimum")
            equal(gap, compact["exact_pooled_minus_greedy_pp"], "fitting gap")
            require(compact["greedy_ties_pooled_optimum"] == str(tie)
                    and compact["greedy_same_sites_as_exact_pooled"] == str(same), "Incorrect tie or site-set flag")
            findings.append(dict(fit=case.fit, exact_pooled_minus_greedy_pp=gap, tied=tie, same_sites=same))
        else:
            require(all(compact[field] == "" for field in ("exact_pooled_minus_greedy_pp",
                    "greedy_ties_pooled_optimum", "greedy_same_sites_as_exact_pooled")), "Fitting gap belongs only to fit rows")
    require(not (picks or table or networks or scenarios), "Unexpected benchmark rows")
    report = dict(passed=True, greedy_steps_verified=BUDGET * len(findings), scenarios_verified=n_scenarios,
                  archived_exact_scores_matched=True, max_absolute_discrepancy=max_error, fitting_results=findings,
                  independent_method="Standard-library detector-list scans, set intersections, and math.fsum")
    (output / "verification.json").write_text(json.dumps(report, indent=2, allow_nan=False) + "\n")
    print(f"Independent verification PASSED: {report['greedy_steps_verified']} greedy picks and {n_scenarios} scenarios")
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runs-dir", type=Path, default=Path("runs"))
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    verify(args.runs_dir, args.output)
