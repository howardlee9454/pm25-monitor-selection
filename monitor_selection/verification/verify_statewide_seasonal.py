"""Independently verify seasonal fits and scores from saved episode and site IDs."""
import argparse
from collections import defaultdict
from datetime import datetime
import hashlib
import json
import math
from pathlib import Path

from .verify_statewide_comparison import direct_scores, finite, read_csv, require

SEASONS = ("DJF", "MAM", "JJA", "SON")
PERIODS = ("annual", *SEASONS)
REGIONS = ("Central", "East", "West")
OBJECTIVES = ("pooled", "outage_robust")
TOL = 1e-7


def keyed(path, fields):
    result = {}
    for row in read_csv(path):
        key = tuple(row[name] for name in fields)
        require(key not in result, f"Duplicate key in {path}: {key}")
        result[key] = row
    return result


def load_labels(path, years, site_regions):
    labels, seen = [], set()
    for row in read_csv(path):
        date = datetime.fromisoformat(row["start_utc"])
        year = date.year
        term = SEASONS[(date.month % 12) // 3]
        season_year = year + int(date.month == 12)
        require(year in years and int(row["year"]) == year
                and date.utcoffset().total_seconds() == 0, "Episode is outside its UTC calendar window")
        require(row["season"] == term and int(row["season_year"]) == season_year, "Wrong start-date season")
        require(row["event_id"] not in seen, "Duplicate episode")
        seen.add(row["event_id"])
        require(row["scored"] in ("True", "False"), "Invalid scored flag")
        if row["scored"] == "True":
            sites = row["detectors"].split(";")
            require(len(sites) == int(row["n_sites"]) == len(set(sites)) and sites
                    and all(site_regions.get(site) == row["region"] for site in sites), "Invalid detectors")
            weight = finite(row["weight"], "label weight")
            require(abs(weight * len(sites) - 1) < TOL, "Wrong reference weight")
            labels.append(dict(region=row["region"], year=year, season=term, season_year=season_year,
                               weight=weight, detectors=frozenset(sites)))
    return labels


def direct_schedule(labels, years, phase, period, sites, schedule):
    """Score each active schedule separately, then sum numerators for the same outage."""
    terms = SEASONS if period == "annual" else (period,)
    use_winter_year = phase == "fit" and period == "DJF"
    group_years = range(min(years), max(years) + 2) if use_winter_year else years
    groups = [(region, year) for region in REGIONS for year in group_years]
    parts = defaultdict(list)
    total = []
    for term in terms:
        active = schedule[term]
        events = [dict(group=(e["region"], e["season_year"] if use_winter_year else e["year"]),
                       weight=e["weight"], detectors=e["detectors"])
                  for e in labels if e["season"] == term]
        total.extend(e["weight"] for e in events)
        _, _, rows = direct_scores(events, sites, active, groups)
        for row in rows:
            parts[row["region"], row["year"], row["failed_site"]].append((row["numerator"], row["denominator"]))
    cases = {}
    for key, values in parts.items():
        numerator = math.fsum(v[0] for v in values)
        denominator = math.fsum(v[1] for v in values)
        cases[key] = (numerator, denominator, numerator / denominator if denominator else None)
    weight = math.fsum(total)
    count = len(total)
    pooled = math.fsum(v[0] for key, v in cases.items() if key[2] == "no_outage") / weight if weight else None
    active_any = set().union(*schedule.values())
    worst = min((v[2], *key) for key, v in cases.items() if v[2] is not None and key[2] in active_any) if weight else None
    return pooled, worst, cases, weight, count


def verify(inputs, output):
    audit = json.loads((inputs / "audit.json").read_text())
    provenance = json.loads((output / "provenance.json").read_text())
    require(not audit["used_2025_for_fitting"] and not provenance["used_2025_for_fitting"], "Unfrozen evaluation")
    windows = audit["windows"]
    require(provenance["windows"] == windows and provenance["k"] == 9 and provenance["retention"] == .90,
            "Incorrect experiment configuration")
    expected_paths = {"audit.json", "common_sites.csv", "availability.csv", "archived_fit_results.csv",
                      "archived_2025_results.csv",
                      *(f"{w}/{name}.csv" for w in (*windows, "evaluation")
                        for name in ("episodes", "sites", "reference_hours"))}
    require(set(provenance["input_sha256"]) == expected_paths, "Incomplete input manifest")
    for name, digest in provenance["input_sha256"].items():
        require(hashlib.sha256((inputs / name).read_bytes()).hexdigest() == digest, f"Input changed: {name}")
    require(hashlib.sha256((inputs / "historical_hourly.csv.gz").read_bytes()).hexdigest()
            == audit["historical_hourly_sha256"], "Historical inputs changed")
    common = keyed(inputs / "common_sites.csv", ("site",))
    sites = sorted(k[0] for k in common)
    require(sites == audit["common_sites"], "Candidate inventory disagrees with audit")
    regions = {s: common[s,]["region"] for s in sites}
    availability = keyed(inputs / "availability.csv", ("site", "period", "year"))
    years = windows.get("long", windows["short"])
    inventory = {s for s, p, _ in availability if p == "annual"}
    eligible = [s for s in sorted(inventory) if all(finite(availability[s, "annual", str(y)]["availability"],
                                                          "annual availability") >= .75 for y in years)]
    require(sites == eligible, "Candidate eligibility disagrees with annual reporting")
    for window in (*windows, "evaluation"):
        roster = keyed(inputs / window / "sites.csv", ("site",))
        require(roster.keys() == common.keys(), "Different reference network across windows")
        for s in sites:
            require(roster[s,]["region"] == regions[s], "Region changed across windows")
            finite(roster[s,]["threshold_95"], "threshold")
    if audit["removed_from_archive"] or audit["added_to_archive"]:
        fit = keyed(inputs / "short/sites.csv", ("site",))
        evaluation = keyed(inputs / "evaluation/sites.csv", ("site",))
        require(all(fit[s,]["threshold_95"] == evaluation[s,]["threshold_95"] for s in sites),
                "Common retrospective thresholds differ from the frozen short fit")

    identities = ("window", "schedule", "objective")
    scores = keyed(output / "results.csv", (*identities, "phase", "period"))
    annual = keyed(output / "annual_2025.csv", identities)
    selections = keyed(output / "selections.csv", (*identities, "season"))
    saved_selections = selections.copy()
    scenarios = keyed(output / "scenario_scores.csv", (*identities, "phase", "period", "region", "group_year", "failed_site"))
    n_scenarios = len(scenarios)
    worst_seasons = keyed(output / "worst_season.csv", (*identities, "phase"))
    fits = keyed(output / "fits.csv", ("window", "period", "objective"))
    counts = keyed(output / "training_group_counts.csv", ("window", "period", "region", "group_year"))
    solver = json.loads((output / "solver.json").read_text())
    comparison = keyed(output / "differences_2025.csv", ("comparison", "window_or_schedule", "objective", "period"))
    prior_comparison = keyed(output / "archived_30_site_comparison.csv", ("phase", "objective"))
    labels = {w: load_labels(inputs / w / "episodes.csv", ys, regions) for w, ys in windows.items()}
    evaluation = load_labels(inputs / "evaluation/episodes.csv", (2025,), regions)
    errors = []

    def equal(expected, actual, name):
        if expected is None:
            require(actual == "", f"Expected undefined {name}")
            return
        error = abs(finite(expected, name) - finite(actual, name))
        require(error <= TOL, f"Mismatch in {name}: {expected} vs {actual}")
        errors.append(error)

    saved_fits = fits.copy()
    for window, ys in windows.items():
        for term in PERIODS:
            fit_data = [e for e in labels[window] if term == "annual" or e["season"] == term]
            field = "season_year" if term == "DJF" else "year"
            group_years = range(min(ys), max(ys) + 2) if term == "DJF" else ys
            groups = [(region, y) for region in REGIONS for y in group_years]
            for region, year in groups:
                events = [e for e in fit_data if (e["region"], e[field]) == (region, year)]
                found = counts.pop((window, term, region, str(year)))
                detectors = set().union(*(e["detectors"] for e in events))
                equal(len(events), found["episodes"], "group count")
                equal(len(detectors), found["detecting_sites"], "group detectors")
                equal(math.fsum(e["weight"] for e in events), found["total_weight"], "group weight")
                require(found["empty"] == str(not events)
                        and found["sparse"] == str(len(events) < 20 or len(detectors) < 2), "Incorrect group flags")
            for objective in OBJECTIVES:
                fit_row = fits.pop((window, term, objective))
                selected = set(fit_row["selected_sites"].split(";"))
                require(len(selected) == len(fit_row["selected_sites"].split(";")) == 9
                        and selected <= set(sites), "Invalid fit sites")
                value, worst, _, _, _ = direct_schedule(labels[window], ys, "fit", term, sites,
                                                         dict.fromkeys(SEASONS, selected))
                solved = solver[window][term][objective]["primary"]
                measurement = value if objective == "pooled" else worst[0]
                equal(solved["status"], fit_row["status"], "solver status")
                equal(solved["upper_bound"], fit_row["upper_bound"], "solver bound")
                equal(solved["gap"], fit_row["gap"], "solver gap")
                certified = solved["status"] == 0 and abs(solved["objective"] - solved["upper_bound"]) <= TOL and solved["gap"] <= TOL
                require(fit_row["certified"] == str(certified), "Wrong certificate flag")
                if objective == "pooled":
                    require(certified, "Uncertified pooled fit")
                    floor = .90 * value
                    equal(floor, solver[window][term]["retention_floor"], "fitting floor")
                else:
                    require(value >= floor - TOL, "Selected sites violate the fitting floor")
                    equal(floor, fit_row["retention_floor"], "robust fitting floor")
                if certified:
                    equal(measurement, solved["objective"], "certified objective")
                else:
                    require(solved["upper_bound"] is None or solved["upper_bound"] + TOL >= measurement,
                            "Measured result exceeds solver bound")

    computed = {}
    for window, years in windows.items():
        for policy in ("fixed", "seasonal"):
            for objective in OBJECTIVES:
                identity = (window, policy, objective)
                network = {}
                for term in SEASONS:
                    row = selections.pop((*identity, term))
                    required = saved_fits[window, "annual" if policy == "fixed" else term, objective]["selected_sites"]
                    require(row["selected_sites"] == required, "Evaluation changed the fitted selection")
                    network[term] = set(row["selected_sites"].split(";"))
                repeats = []
                distinct = len(set().union(*network.values()))
                for i, term in enumerate(SEASONS):
                    row = saved_selections[*identity, term]
                    following = SEASONS[(i + 1) % len(SEASONS)]
                    require(row["transition_to"] == following, "Incorrect transition")
                    repeats.append(len(network[following] - network[term]))
                    equal(repeats[-1], row["replacements"], "transition replacements")
                    equal(distinct, row["distinct_sites"], "distinct sites")
                for phase, events, ys in (("fit", labels[window], years), ("evaluation", evaluation, (2025,))):
                    seasonal = []
                    for period in PERIODS:
                        key = (*identity, phase, period)
                        row = scores.pop(key)
                        if phase == "evaluation" and period == "annual":
                            require(annual.pop(identity) == row, "Annual summary differs from details")
                        pooled, worst, cases, weight, count = direct_schedule(events, ys, phase, period, sites, network)
                        equal(count, row["episodes"], "episode count")
                        equal(weight, row["total_weight"], "total episode weight")
                        equal(pooled, row["pooled_coverage"], "pooled coverage")
                        equal(worst[0] if worst else None, row["worst_outage_coverage"], "worst outage")
                        require((row["worst_region"], row["worst_group_year"], row["failed_site"])
                                == ((worst[1], str(worst[2]), worst[3]) if worst else ("", "", "")),
                                "Wrong worst outage identity")
                        equal(distinct, row["distinct_sites"], "score distinct sites")
                        equal(sum(repeats), row["annual_replacements"], "annual replacements")
                        if period != "annual" and worst:
                            seasonal.append((worst[0], period, worst[3], worst[1]))
                        computed[key] = (pooled, worst[0] if worst else None)
                        for (region, year, failed), (num, den, coverage) in cases.items():
                            saved = scenarios.pop((*key, region, str(year), failed))
                            for name, value in (("numerator", num), ("denominator", den), ("coverage", coverage)):
                                equal(value, saved[name], name)
                    worst = min(seasonal, default=(None, "", "", ""))
                    row = worst_seasons.pop((*identity, phase))
                    equal(worst[0], row["coverage"], "worst individual season")
                    require((row["worst_season"], row["failed_site"], row["region"]) == worst[1:],
                            "Incorrect worst individual season")

    def check_changes(name, setting, objective, period, first, second):
        old = computed[(*first, objective, "evaluation", period)]
        new = computed[(*second, objective, "evaluation", period)]
        row = comparison.pop((name, setting, objective, period))
        for a, b, field in zip(old, new, ("pooled_coverage_pp", "worst_outage_coverage_pp")):
            equal(100 * (b - a) if a is not None and b is not None else None, row[field], field)

    for objective in OBJECTIVES:
        for term in PERIODS:
            for window in windows:
                check_changes("seasonal_minus_fixed", window, objective, term, (window, "fixed"), (window, "seasonal"))
            if "long" in windows:
                for policy in ("fixed", "seasonal"):
                    check_changes("longer_minus_shorter", policy, objective, term, ("short", policy), ("long", policy))
    for phase, name, worst_field in (("fit", "archived_fit_results.csv", "worst_outage_coverage"),
                                     ("evaluation", "archived_2025_results.csv", "worst_region_outage_coverage")):
        for old in read_csv(inputs / name):
            objective = old["method"]
            row = prior_comparison.pop((phase, objective))
            new = computed["short", "fixed", objective, phase, "annual"]
            require(old["selected_sites"] == row["archived_selected_sites"], "Archived site list changed")
            for paired, original, current, field in zip(("pooled", "worst_outage"),
                    (old["pooled_coverage"], old[worst_field]), new, ("pooled_delta_pp", "worst_outage_delta_pp")):
                before = finite(original, "archived score")
                equal(before, row[f"archived_{paired}_coverage"], "archived coverage")
                equal(current, row[f"common_{paired}_coverage"], "common coverage")
                equal(100 * (current - before) if current is not None else None, row[field], field)
    require(not any((fits, counts, scores, annual, scenarios, selections, worst_seasons, comparison, prior_comparison)),
            "Unexpected extra records")
    result = dict(passed=True, fits_verified=len(saved_fits), score_rows_verified=len(computed),
                  scenario_rows_verified=n_scenarios, evaluation_episodes=len(evaluation),
                  max_absolute_discrepancy=max(errors),
                  method="Independent stdlib per-season detector intersections and fixed-ID outage aggregation")
    (output / "verification.json").write_text(json.dumps(result, indent=2, allow_nan=False) + "\n")
    print(f"Independent verification PASSED: {len(computed)} scores, {n_scenarios} outage scenarios, {len(saved_fits)} fits")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--inputs", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    verify(args.inputs, args.output)
