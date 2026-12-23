"""Benchmark deterministic k=9 weighted-coverage greedy on saved statewide labels."""
import argparse
import csv
import math
from pathlib import Path

import pandas as pd

from .statewide_compare import data_from_episodes, dump, parse_boolean, score
from monitor_selection.verification.verify_statewide_greedy import (BUDGET, METHODS, TOL, archived_rows, cases,
                                     input_hashes, verify, verified_inputs)


def greedy_select(data, budget=BUDGET):
    """Select from fitting episodes only; sum the weight of new coverage."""
    if not 0 < budget <= len(data.sites):
        raise ValueError("Budget exceeds the available monitors or is nonpositive")
    if any(year not in (2023, 2024) for _, year in data.groups):
        raise ValueError("Greedy selection accepts only 2023–2024 fitting episodes")
    by_site = {site: set() for site in data.sites}
    for episode, detectors in enumerate(data.detectors):
        for index in detectors:
            by_site[data.sites[index]].add(episode)

    covered, picks, trace = set(), [], []
    available = sorted(by_site)
    total = math.fsum(data.weights)
    for step in range(1, budget + 1):
        new = {site: by_site[site] - covered for site in available}
        # max retains the first site on ties; available stays sorted.
        site = max(available, key=lambda s: math.fsum(data.weights[i] for i in new[s]))
        marginal = math.fsum(data.weights[i] for i in new[site])
        covered.update(new[site])
        cumulative = math.fsum(data.weights[i] for i in covered)
        picks.append(site)
        available.remove(site)
        trace.append(dict(step=step, site=site, marginal_weight=marginal,
                          newly_covered_episodes=len(new[site]), cumulative_weight=cumulative,
                          pooled_coverage=cumulative / total if total else None))
    return tuple(picks), trace


def load_case(case):
    sites = pd.read_csv(case.sites)
    events = pd.read_csv(case.episodes, float_precision="round_trip")
    scored = events.loc[parse_boolean(events.scored)]
    groups = [(r, y) for r in ("Central", "East", "West") for y in case.years]
    return data_from_episodes(sites, scored, groups)


def write_csv(path, rows):
    with path.open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)


def run(runs, output):
    files = verified_inputs(runs)
    provenance = input_hashes(files, runs)
    output.mkdir(parents=True, exist_ok=False)
    metrics, scenarios, trace_rows, compact = [], [], [], []
    frozen = {}
    for case in cases(runs):
        data = load_case(case)
        archive = archived_rows(case)
        if case.phase == "fit":
            frozen[case.fit], trace = greedy_select(data)
            trace_rows.extend(dict(fit=case.fit, **step) for step in trace)
        selected = {"greedy": frozen[case.fit]}
        selected.update({method: tuple(archive[method]["selected_sites"].split(";")) for method in METHODS[1:]})
        summary = dict(phase=case.phase, fit=case.fit, period=case.period)
        for method in METHODS:
            sites = selected[method]
            if len(set(sites)) != len(sites) or len(sites) != BUDGET or not set(sites) <= set(data.sites):
                raise ValueError(f"Wrong selection size or eligibility for {case.fit}/{case.phase}/{method}")
            pooled, worst, scores = score(data, sites)
            coverage = worst["coverage"] if worst else None
            summary[f"{method}_pooled_pct"] = 100 * pooled if pooled is not None else None
            summary[f"{method}_worst_outage_pct"] = 100 * coverage if coverage is not None else None
            metrics.append(dict(phase=case.phase, fit=case.fit, period=case.period, method=method,
                                selected_sites=";".join(sites), pooled_coverage=pooled, worst_outage_coverage=coverage,
                                limiting_region=worst["region"] if worst else None,
                                limiting_year=worst["year"] if worst else None,
                                failed_site=worst["failed_site"] if worst else None))
            scenarios.extend(dict(phase=case.phase, fit=case.fit, method=method, **item)
                             for item in scores if not case.selected_outages_only
                             or item["failed_site"] == "no_outage" or item["failed_site"] in sites)
        gap = same = tie = None
        if case.phase == "fit":
            gap = summary["pooled_pooled_pct"] - summary["greedy_pooled_pct"]
            tie = abs(gap) <= 100 * TOL
            if gap < -100 * TOL:
                raise ValueError("Greedy coverage exceeds the certified pooled optimum")
            same = set(selected["greedy"]) == set(selected["pooled"])
        summary.update(exact_pooled_minus_greedy_pp=gap, greedy_ties_pooled_optimum=tie,
                       greedy_same_sites_as_exact_pooled=same)
        compact.append(summary)
        print(f"{case.fit} {case.phase}: greedy pooled coverage {summary['greedy_pooled_pct']}", flush=True)
    compact.sort(key=lambda row: row["phase"] != "fit")
    for name, rows in [("comparison", compact), ("network_scores", metrics),
                       ("selection_trace", trace_rows), ("scenario_coverage", scenarios)]:
        write_csv(output / f"{name}.csv", rows)
    dump(output / "provenance.json", dict(
        budget=BUDGET, input_sha256=provenance, refitted_exact_networks=False,
        tie_break="Ascending physical site ID at equal marginal weight",
        undefined_policy="Blank regional coverage for zero denominator and minimum over defined groups",
        scope="Archived 2023–2024 fitting and chronological labels. 2025 used for scoring only.",
    ))
    verify(runs, output)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runs-dir", type=Path, default=Path("runs"))
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    run(args.runs_dir, args.output)
