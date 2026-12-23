"""Compare matched seasonal coverage fits using a frozen NEI proximity priority."""
import argparse
from collections import Counter
from dataclasses import replace
import json
import math
from pathlib import Path
from zipfile import ZipFile

import numpy as np
import pandas as pd

from .statewide_compare import ATOL, data_from_episodes, dump, sha
from .statewide_labels import normalize_site
from .statewide_seasonal import (BUDGET, REGIONS, SEASONS, combine_detector_patterns,
                                expected_groups, label_table, score_schedule)
from .statewide_validate import certified, solve, write_csv

ARCHIVE = Path("runs/statewide_k9_seasonal")
LOCATIONS = Path("runs/statewide_feasibility/statewide_locations.csv")
INVENTORY = Path("runs/nei_cache/2020_nei_facility_summary.zip")
OUTPUT = Path("runs/statewide_k9_industrial_weighting")
NEI_SHA = "763fcbad4226211c2b7b3f3da9e509be6be13b54e0e3e9f20e3d16d6943144dd"
NEI_URL = "https://gaftp.epa.gov/air/nei/nei_facility_summaries/2020_nei_facility_summary.zip"
NEI_MEMBER = "2020_NEI_Facility_summary/2020_NEI_Facility_summary.csv"
NEI_COLUMNS = dict(zip(
    ("eis facility id", "state", "primary naics code", "site latitude", "site longitude",
     "pollutant code", "total emissions", "emissions uom", "reporting period",
     "emissions operating type", "data set"),
    ("facility", "state", "naics", "lat", "lon", "pollutant", "tons", "unit", "period",
     "operation", "dataset"),
))
NEARBY_STATES = {"PA", "DE", "MD", "NJ", "NY", "OH", "WV"}
ARCHIVED_ARTIFACTS = ("inputs/audit.json", "inputs/common_sites.csv", "inputs/availability.csv",
                      "inputs/historical_hourly.csv.gz", "inputs/long/sites.csv",
                      "inputs/long/episodes.csv", "inputs/evaluation/sites.csv",
                      "inputs/evaluation/episodes.csv", "results/fits.csv",
                      "results/annual_2025.csv")
YEARS = tuple(range(2020, 2025))
EVALUATION_YEAR = 2025
RADIUS_KM = 10.0
EARTH_KM = 6371.0088
ARMS = {"baseline": 0.0, "industrial": 1.0}
QUANTILE = .75


def sector(naics):
    if naics.startswith("21"):
        return "mining_oil_gas"
    if naics[:2] in {"31", "32", "33"}:
        return "manufacturing"
    if naics.startswith("22111"):
        return "electric_power_generation"
    return None


def coordinate(text, limit):
    try:
        number = float(text)
    except ValueError:
        return None
    return number if math.isfinite(number) and abs(number) <= limit else None


def nearby_distance(lat1, lon1, lat2, lon2):
    a, b = map(math.radians, (lat1, lat2))
    delta_lon = math.radians(lon2 - lon1)
    h = math.sin((b - a) / 2)**2 + math.cos(a) * math.cos(b) * math.sin(delta_lon / 2)**2
    return 2 * EARTH_KM * math.asin(math.sqrt(min(h, 1.0)))


def read_inventory(path, monitors):
    """Retain every facility inside the enclosing rectangle, regardless of state."""
    if sha(path) != NEI_SHA:
        raise ValueError("NEI ZIP differs from the pinned EPA public file")
    south, north = min(monitors.lat) - 1, max(monitors.lat) + 1
    west, east = min(monitors.lon) - 1, max(monitors.lon) + 1
    primary, local = {}, {}
    counts = Counter()
    missing_geocoded_tons = []
    with ZipFile(path) as archive, archive.open(NEI_MEMBER) as stream:
        chunks = pd.read_csv(stream, usecols=NEI_COLUMNS, dtype=str, chunksize=150_000,
                             encoding="latin-1", keep_default_na=False)
        for chunk in chunks:
            rows = chunk.rename(columns=NEI_COLUMNS)
            primary_rows = rows.loc[rows.pollutant == "PM25-PRI"]
            counts.update(rows.loc[rows.pollutant.isin(["PM25-PRI", "PM25-FIL", "PM25-CON"]),
                                    "pollutant"])
            for row in primary_rows.itertuples(index=False):
                if (not row.facility or row.facility in primary
                        or (row.unit, row.period, row.operation, row.dataset) != ("TON", "A", "R", "2020NEI")):
                    raise ValueError(f"Duplicate facility or unexpected primary record: {row.facility}")
                tons = coordinate(row.tons, math.inf)
                if tons is None or tons < 0:
                    raise ValueError(f"Invalid annual primary PM₂.₅ total for {row.facility}")
                primary[row.facility] = tons
                industrial = sector(row.naics)
                if not row.naics.strip():
                    counts["primary_missing_naics_us"] += 1
                if coordinate(row.lat, 90) is None or coordinate(row.lon, 180) is None:
                    counts["primary_missing_coordinates_us"] += 1
                    if industrial and row.state in NEARBY_STATES:
                        counts["industrial_primary_missing_coordinates_neighbor_states"] += 1
                        missing_geocoded_tons.append(tons)
            lat = pd.to_numeric(rows.lat, errors="coerce")
            lon = pd.to_numeric(rows.lon, errors="coerce")
            in_rectangle = rows.loc[lat.between(south, north) & lon.between(west, east),
                                    ["facility", "state", "naics", "lat", "lon"]].drop_duplicates()
            for facility, state, naics, lat, lon in in_rectangle.itertuples(index=False, name=None):
                item = (state, naics.strip(), float(lat), float(lon))
                if not facility or local.setdefault(facility, item) != item:
                    raise ValueError(f"Missing facility ID or conflicting location/sector for {facility}")
    audit = dict(counts, national_duplicate_primary_ids=0, national_invalid_primary_totals=0,
                 rectangle_facilities=len(local), rectangle=[south, north, west, east],
                 industrial_primary_tons_missing_coordinates_neighbor_states=math.fsum(missing_geocoded_tons),
                 adjacent_states_in_missing_coordinate_audit=sorted(NEARBY_STATES))
    return [dict(facility=facility, state=state, naics=naics, lat=lat, lon=lon,
                 sector=sector(naics), reported_tons=primary.get(facility))
            for facility, (state, naics, lat, lon) in sorted(local.items())], audit


def proximity(monitors, facilities):
    summaries, links = [], []
    for monitor in monitors.itertuples(index=False):
        near = []
        for facility in facilities:
            if facility["naics"] and not facility["sector"]:
                continue
            distance = nearby_distance(monitor.lat, monitor.lon, facility["lat"], facility["lon"])
            if distance <= RADIUS_KM:
                near.append(dict(site=monitor.site, distance_km=distance, **facility))
        links.extend(near)
        known = [item for item in near if item["sector"] and item["reported_tons"] is not None]
        reported = math.fsum(item["reported_tons"] for item in known)
        unknown = sum(bool(item["sector"]) and item["reported_tons"] is None for item in near)
        unclassified = sum(not item["naics"] for item in near)
        if not known and (unknown or unclassified):
            status = "no_reported_primary_pm25"
        elif unknown or unclassified:
            status = "partial"
        elif reported == 0:
            status = "zero_in_inventory"
        else:
            status = "reported"
        summaries.append(dict(site=monitor.site, lat=monitor.lat, lon=monitor.lon,
                              reported_tons=reported,
                              reported_facilities=len(known),
                              positive_facilities=sum(item["reported_tons"] > 0 for item in known),
                              cross_border_reported_facilities=sum(item["state"] != "PA" for item in known),
                              unreported_industrial_facilities=unknown,
                              unclassified_facilities=unclassified, status=status))
    return summaries, links


def normalize(summaries):
    totals = [row["reported_tons"] for row in summaries]
    low, high = min(totals), max(totals)
    if low == high:
        raise ValueError("NEI proximity totals have no variation. Inspect site_inventory_totals.csv.")
    return [dict(row, normalized_score=(row["reported_tons"] - low) / (high - low)) for row in summaries]


def episode_priority(detectors, site_scores):
    return math.fsum(site_scores[site] for site in detectors) / len(detectors)


def weighted_fit(sites, labels, term, multiplier, time_limit):
    if not labels.year.isin(YEARS).all():
        raise ValueError("Evaluation-year records cannot enter the solver")
    events = labels.loc[labels.season == term]
    if term == "DJF":
        events = events.assign(year=events.season_year)
    data = data_from_episodes(sites, events, expected_groups(YEARS, term))
    if not len(data.weights):
        raise ValueError(f"No training episodes in {term}")
    weights = data.weights * (1 + multiplier * events.industrial_score.to_numpy())
    model = combine_detector_patterns(replace(data, weights=weights))
    ids, details = solve(model, time_limit)
    if len(ids) != BUDGET or not certified(details) or not details["tiebreaks_certified"]:
        raise RuntimeError(f"{term} fit lacks a certified optimum or tie-break: {details}")
    return ids, details


def archive_inputs(archive):
    manifest_path = archive / "review_manifest.json"
    manifest = json.loads(manifest_path.read_text())["files"]
    for artifact in ARCHIVED_ARTIFACTS:
        path = archive / artifact
        key = f"runs/statewide_k9_seasonal/{artifact}"
        if sha(path) != manifest[key]:
            raise ValueError(f"Archived seasonal artifact changed: {path}")
    sites = pd.read_csv(archive / "inputs/long/sites.csv")
    test_sites = pd.read_csv(archive / "inputs/evaluation/sites.csv")
    eligible = json.loads((archive / "inputs/audit.json").read_text())["common_sites"]
    common_sites = sorted(pd.read_csv(archive / "inputs/common_sites.csv").site)
    panel_header = pd.read_csv(archive / "inputs/historical_hourly.csv.gz", nrows=0)
    if (len(eligible) != 20 or common_sites != eligible or sorted(sites.site) != eligible
            or sorted(test_sites.site) != eligible or not set(eligible) <= set(panel_header.columns)):
        raise ValueError("The frozen pool must be the archived 20 eligible sites")
    if sites.set_index("site").region.to_dict() != test_sites.set_index("site").region.to_dict():
        raise ValueError("Archived training and evaluation regions disagree")
    return sites, tuple(eligible)


def fit_schedules(sites, labels, archive, time_limit):
    fits, schedules, solvers = [], {}, {}
    archived = pd.read_csv(archive / "results/fits.csv").query("window == 'long' and objective == 'pooled'")
    for arm, multiplier in ARMS.items():
        schedules[arm], solvers[arm] = {}, {}
        for term in SEASONS:
            ids, solver = weighted_fit(sites, labels, term, multiplier, time_limit)
            if arm == "baseline" and ";".join(ids) != archived.loc[archived.period == term, "selected_sites"].item():
                raise ValueError(f"The zero-multiplier fit did not reproduce the archived {term} roster")
            schedules[arm][term] = ids
            solvers[arm][term] = solver
            primary = solver["primary"]
            fits.append(dict(arm=arm, season=term, multiplier=multiplier, selected_sites=";".join(ids),
                             objective=primary["objective"], upper_bound=primary["upper_bound"],
                             gap=primary["gap"], status=primary["status"],
                             tiebreaks_certified=solver["tiebreaks_certified"],
                             runtime_seconds=solver["runtime_seconds"]))
    return schedules, fits, solvers


def results(evaluation, schedules, eligible, archive):
    annual, scenario, transitions = [], [], []
    high = evaluation.loc[evaluation.high_proximity]
    groups = [(region, EVALUATION_YEAR) for region in REGIONS]
    for arm, schedule in schedules.items():
        pooled, worst, scenarios = score_schedule(evaluation, schedule, eligible, groups)
        high_coverage, _, high_rows = score_schedule(high, schedule, eligible, groups)
        high_numerator = math.fsum(row["numerator"] for row in high_rows if row["failed_site"] == "no_outage")
        replacements = 0
        for term, next_term in zip(SEASONS, (*SEASONS[1:], SEASONS[0])):
            removed = sorted(set(schedule[term]) - set(schedule[next_term]))
            added = sorted(set(schedule[next_term]) - set(schedule[term]))
            replacements += len(added)
            transitions.append(dict(arm=arm, season=term, next_season=next_term,
                                    removed=";".join(removed), added=";".join(added), replacements=len(added)))
        annual.append(dict(arm=arm, scored_episodes=len(evaluation), high_episodes=len(high),
                           high_numerator=high_numerator, high_denominator=math.fsum(high.weight),
                           high_proximity_coverage=high_coverage, pooled_coverage=pooled,
                           worst_outage_coverage=worst["coverage"], worst_region=worst["region"],
                           failed_site=worst["failed_site"], distinct_sites=len(set().union(*schedule.values())),
                           annual_replacements=replacements))
        scenario.extend(dict(arm=arm, **row) for row in scenarios)
    archived = pd.read_csv(archive / "results/annual_2025.csv").query(
        "window == 'long' and schedule == 'seasonal' and objective == 'pooled'").iloc[0]
    for metric in ("pooled_coverage", "worst_outage_coverage"):
        if not math.isclose(annual[0][metric], archived[metric], abs_tol=ATOL):
            raise ValueError(f"Baseline did not reproduce archived 2025 {metric}")
    if len(evaluation) != archived.episodes or len(evaluation) != 259:
        raise ValueError("Expected 259 frozen scored evaluation episodes")
    comparison = [dict(metric=metric, baseline_pct=annual[0][metric] * 100,
                       industrial_pct=annual[1][metric] * 100,
                       difference_pp=(annual[1][metric] - annual[0][metric]) * 100)
                  for metric in ("high_proximity_coverage", "pooled_coverage", "worst_outage_coverage")]
    changes = []
    for term in SEASONS:
        baseline = set(schedules["baseline"][term])
        industrial = set(schedules["industrial"][term])
        changes.append(dict(season=term, removed=";".join(sorted(baseline - industrial)),
                            added=";".join(sorted(industrial - baseline)),
                            changed_slots=len(baseline - industrial)))
    return annual, scenario, transitions, comparison, changes


def run(archive, locations, inventory, output, time_limit):
    output.mkdir(parents=True, exist_ok=False)
    sites, eligible = archive_inputs(archive)
    monitors = pd.read_csv(locations, usecols=["AQSID", "lat", "lon"], dtype={"AQSID": str})
    monitors["site"] = monitors.AQSID.map(normalize_site)
    monitors = monitors.loc[monitors.site.isin(eligible)].sort_values("site")
    if (tuple(monitors.site) != eligible or not monitors.lat.between(39, 43).all()
            or not monitors.lon.between(-81, -74).all()):
        raise ValueError("Missing, duplicate or implausible coordinates for the archived candidate pool")
    facilities, audit = read_inventory(inventory, monitors)
    summaries, links = proximity(monitors, facilities)
    for name, rows in {"facility_inventory": facilities, "facility_links": links,
                       "site_inventory_totals": summaries}.items():
        if rows:
            write_csv(output / f"{name}.csv", rows, list(rows[0]))
    dump(output / "inventory_audit.json", audit)
    site_scores = normalize(summaries)
    write_csv(output / "site_scores.csv", site_scores, list(site_scores[0]))
    print(f"NEI reported-ton range: {min(r['reported_tons'] for r in site_scores):.6f} to "
          f"{max(r['reported_tons'] for r in site_scores):.6f}; "
          f"monitor statuses: {dict(Counter(r['status'] for r in site_scores))}", flush=True)
    scores = {row["site"]: row["normalized_score"] for row in site_scores}
    training = label_table(archive / "inputs/long/episodes.csv", YEARS)
    training["industrial_score"] = training.detectors.map(lambda ids: episode_priority(ids.split(";"), scores))
    threshold = float(np.quantile(training.industrial_score, QUANTILE, method="linear"))
    schedules, fits, solvers = fit_schedules(sites, training, archive, time_limit)

    evaluation = label_table(archive / "inputs/evaluation/episodes.csv", (EVALUATION_YEAR,))
    evaluation["industrial_score"] = evaluation.detectors.map(lambda ids: episode_priority(ids.split(";"), scores))
    strata = []
    for phase, labels in (("training", training), ("evaluation", evaluation)):
        labels["high_proximity"] = labels.industrial_score.ge(threshold)
        labels["threshold_tie"] = labels.industrial_score.eq(threshold)
        if phase == "training":
            labels["industrial_fit_weight"] = labels.weight * (1 + labels.industrial_score)
        labels.to_csv(output / f"{phase}_episodes.csv", index=False)
        for term in ("annual", *SEASONS):
            subset = labels if term == "annual" else labels.loc[labels.season == term]
            strata.append(dict(phase=phase, period=term, threshold=threshold, scored_episodes=len(subset),
                               high_episodes=int(subset.high_proximity.sum()),
                               threshold_ties=int(subset.threshold_tie.sum())))
    annual, scenario, transitions, comparison, changes = results(evaluation, schedules, eligible, archive)
    for name, rows in {"results": annual, "scenario_scores": scenario, "transitions": transitions,
                       "comparison": comparison, "roster_changes": changes, "fits": fits, "strata": strata}.items():
        write_csv(output / f"{name}.csv", rows, list(rows[0]))
    dump(output / "solver.json", solvers)
    paths = [archive / name for name in (*ARCHIVED_ARTIFACTS, "review_manifest.json")]
    dump(output / "provenance.json", dict(
        inventory=dict(year=2020, dataset="2020NEI", version="EPA facility summary, November 2024 snapshot",
                       last_modified_utc="2024-11-27T19:03:08Z", url=NEI_URL, zip_member=NEI_MEMBER,
                       sha256=NEI_SHA, pollutant="PM25-PRI", units="US short tons per year",
                       industrial_naics=["21", "31", "32", "33", "22111"],
                       base_inventory_release="2023-03-31",
                       missing_reporting_policy="Use the sum of reported PM25-PRI only. An empty reported sum is zero; nearby facilities with an absent total are flagged, with no emissions estimated."),
        radius_km=RADIUS_KM, budget=BUDGET, training_years=YEARS, evaluation_year=EVALUATION_YEAR,
        multipliers=ARMS, quantile=QUANTILE, training_threshold=threshold,
        coordinate_source="Archived AirNow 2023–2024 physical-site locations",
        input_sha256={str(path): sha(path) for path in [*paths, locations, inventory]},
        effect="Retrospective monitoring priority based on reported facility emissions, not source attribution.",
        evaluation_prior_inspection="2025 was previously used in the SWPA pilot and statewide seasonal backtest.",
    ))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, default=ARCHIVE)
    parser.add_argument("--locations", type=Path, default=LOCATIONS)
    parser.add_argument("--inventory", type=Path, default=INVENTORY)
    parser.add_argument("--output", type=Path, default=OUTPUT)
    parser.add_argument("--time-limit", type=float, default=300)
    options = parser.parse_args()
    run(options.archive, options.locations, options.inventory, options.output, options.time_limit)
