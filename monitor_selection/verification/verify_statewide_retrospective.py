"""Independently verify the 2025 coverage scores using detector lists and site IDs."""
import argparse
import csv
from datetime import datetime, timedelta, timezone
import gzip
import hashlib
import json
from itertools import groupby
from pathlib import Path

from .verify_statewide_comparison import TOL, direct_scores, finite, read_csv, read_events, require

REGIONS = ("Central", "East", "West")
METHODS = ("pooled", "outage_robust")
YEAR = 2025
START = datetime(YEAR, 1, 1, tzinfo=timezone.utc)
HOUR_COUNT = 8760


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def unique(rows, fields):
    table = {tuple(row[field] for field in fields): row for row in rows}
    require(len(table) == len(rows), f"Duplicate rows for {fields}")
    return table


def verify(output, fit_run, audit, cache=None):
    provenance = json.loads((output / "provenance.json").read_text())
    require(provenance["fit_years"] == [2023, 2024] and not provenance["refitted"]
            and not provenance["fitting_floor_applied_to_2025"], "Invalid frozen-fit metadata")
    archived = {"results.csv": fit_run / "results.csv", "sites.csv": audit / "sites.csv",
                "solver.json": fit_run / "solver.json", "provenance.json": fit_run / "provenance.json"}
    require({name: sha(path) for name, path in archived.items()} == provenance["archived_fit_sha256"],
            "Archived fit hash mismatch")
    require(sha(output / "reference_sites.csv") == sha(audit / "sites.csv")
            and sha(output / "fit_results.csv") == sha(fit_run / "results.csv"),
            "Frozen selections, regions, or thresholds differ from the archived fit")
    original = json.loads((fit_run / "provenance.json").read_text())
    require(original["input_sha256"]["sites.csv"] == sha(audit / "sites.csv"),
            "Frozen site file differs from the original solver input")
    sources = provenance["archive_sources"]
    require(len(sources) == 24 and {(s["month"], s["kind"]) for s in sources} ==
            {(m, k) for m in range(1, 13) for k in ("data", "meta")}, "Incomplete monthly archive manifest")
    archive_missing = None
    if cache is not None:
        timestamps = set()
        for source in sources:
            name = f"airnow_PM2.5_2025{source['month']:02d}_{source['kind']}.csv.gz"
            require(source["file"] == name and (cache / name).stat().st_size == source["bytes"]
                    and sha(cache / name) == source["sha256"], f"Source file mismatch: {name}")
            if source["kind"] == "data":
                with gzip.open(cache / name, "rt") as stream:
                    require(stream.readline().split(",", 1)[0] == "datetime", f"Timestamp header changed: {name}")
                    for line in stream:
                        stamp = datetime.fromisoformat(line.split(",", 1)[0])
                        if stamp.year == YEAR and stamp.month == source["month"]:
                            require(stamp not in timestamps, f"Duplicate archive timestamp: {stamp}")
                            timestamps.add(stamp)
        archive_missing = [i for i in range(HOUR_COUNT) if START + timedelta(hours=i) not in timestamps]
        require(len(archive_missing) == provenance["archive_missing_utc_hours"], "Incorrect archive missing-hour count")

    sites = unique(read_csv(audit / "sites.csv"), ["site"])
    regions = {key[0]: row["region"] for key, row in sites.items()}
    require(len(regions) == len(sites) == 30 and set(regions.values()) == set(REGIONS), "Invalid frozen reference sites")
    for site in sites.values():
        finite(site["threshold_95"], "reference_site.threshold_95")
    all_sites = set(regions)
    fit = unique(read_csv(fit_run / "results.csv"), ["method"])
    raw = read_csv(output / "episodes.csv")
    events = read_events(output, years=(YEAR,))
    require(len({row["event_id"] for row in raw}) == len(raw), "Duplicate reference episode")
    for row in raw:
        require(row["region"] in REGIONS and int(row["year"]) == YEAR, "Invalid episode region or year")
        begin, end = (datetime.fromisoformat(row[field]) for field in ("start_utc", "end_utc"))
        require(START <= begin <= end < START + timedelta(hours=HOUR_COUNT), "Episode outside 2025")
        detectors = row["detectors"].split(";")
        require(len(detectors) == len(set(detectors)) == int(row["n_sites"])
                and all(regions.get(site) == row["region"] for site in detectors), "Invalid episode detectors")
        require(abs(finite(row["weight"], "episode.weight") - 1 / len(detectors)) <= TOL,
                "Episode weight disagrees with the frozen rule")

    results = unique(read_csv(output / "results.csv"), ["method"])
    scores = unique(read_csv(output / "scenario_coverage.csv"), ["method", "region", "year", "failed_site"])
    regional = unique(read_csv(output / "regional_coverage.csv"), ["region"])
    reference = unique(read_csv(output / "reference_hours.csv"), ["region", "year"])
    require(set(results) == set(fit) == {(m,) for m in METHODS}
            and set(regional) == {(r,) for r in REGIONS}, "Incomplete comparison tables")
    max_error = 0.

    def equal(actual, saved, field):
        nonlocal max_error
        if actual is None:
            require(saved in ("", None), f"Expected undefined {field}")
            return
        error = abs(finite(actual, field) - finite(saved, field))
        require(error <= TOL, f"{field} differs by {error}")
        max_error = max(max_error, error)

    panel = output / "statewide_hourly_2025.csv.gz"
    require(sha(panel) == provenance["panel_sha256"], "2025 hourly panel hash mismatch")
    reporting = dict.fromkeys(REGIONS, 0)
    counts = {}
    all_missing = 0
    gap_hours = {"all_pennsylvania_values_missing": []}
    reference_ids = {region: {site for site, r in regions.items() if r == region} for region in REGIONS}
    for region in REGIONS:
        gap_hours[f"{region}_reference_unavailable"] = []
    with gzip.open(panel, "rt", newline="") as stream:
        reader = csv.DictReader(stream)
        columns = set(reader.fieldnames) - {"utc"}
        require(len(columns) == len(reader.fieldnames) - 1, "Duplicate panel columns")
        counts = dict.fromkeys(columns | all_sites, 0)
        checked = 0
        for i, row in enumerate(reader):
            require(datetime.fromisoformat(row["utc"]) == START + timedelta(hours=i), "Incorrect hourly calendar")
            reporting_ids = {site for site in columns if row[site]}
            for site in reporting_ids:
                require(finite(row[site], "hourly reading") >= 0, "Negative hourly measurement")
                counts[site] += 1
            if not reporting_ids:
                all_missing += 1
                gap_hours["all_pennsylvania_values_missing"].append(i)
            for region, ids in reference_ids.items():
                if len(reporting_ids & ids) >= max(3, (len(ids) + 1) // 2):
                    reporting[region] += 1
                else:
                    gap_hours[f"{region}_reference_unavailable"].append(i)
            checked += 1
    require(checked == HOUR_COUNT == provenance["utc_hours"], "Incorrect evaluation duration")
    equal(all_missing, provenance["all_pennsylvania_values_missing_hours"], "all-site missing hours")
    equal(len(columns), provenance["pennsylvania_sites_in_panel"], "panel site count")
    require(sorted(all_sites - columns) == provenance["frozen_sites_absent_from_archive"]
            and sorted(s for s in all_sites if counts[s] == 0) == provenance["frozen_sites_without_any_readings"],
            "Incorrect list of unavailable frozen sites")
    if archive_missing is not None:
        gap_hours["archive_timestamp_missing"] = archive_missing
    saved_gaps = read_csv(output / "reporting_gaps.csv")
    for kind, offsets in gap_hours.items():
        intervals = []
        for _, run in groupby(enumerate(offsets), key=lambda item: item[1] - item[0]):
            hours = [offset for _, offset in run]
            intervals.append((START + timedelta(hours=hours[0]), START + timedelta(hours=hours[-1]), len(hours)))
        recorded = [(datetime.fromisoformat(row["start_utc"]), datetime.fromisoformat(row["end_utc"]), int(row["hours"]))
                    for row in saved_gaps if row["kind"] == kind]
        require(intervals == recorded, f"Incorrect reporting intervals: {kind}")
    site_rows = unique(read_csv(output / "site_reporting.csv"), ["site"])
    require(set(site_rows) == {(s,) for s in counts}, "Incomplete site reporting")
    for site, count in counts.items():
        saved = site_rows[site,]
        require(saved["frozen_reference_site"] == str(site in all_sites), "Reference membership mismatch")
        equal(count, saved["reported_hours"], "site reported hours")
        equal(count / HOUR_COUNT, saved["reporting_fraction"], "site reporting fraction")

    groups = [(region, YEAR) for region in REGIONS]
    evaluated, region_scores = {}, {}
    checked_scenarios = 0
    for method in METHODS:
        row = results[method,]
        require(row["selected_sites"] == fit[method,]["selected_sites"], f"{method} selected sites changed")
        selected = row["selected_sites"].split(";")
        require(len(selected) == len(set(selected)) == 9 and set(selected) <= all_sites, "Invalid nine-site selection")
        pooled, worst, scenarios = direct_scores(events, all_sites, selected, groups)
        evaluated[method] = (pooled, worst["coverage"] if worst else None)
        equal(pooled, row["pooled_coverage"], "pooled coverage")
        equal(evaluated[method][1], row["worst_region_outage_coverage"], "worst outage coverage")
        for field, key in [("worst_region", "region"), ("failed_site", "failed_site")]:
            require(row[field] == (worst[key] if worst else ""), f"Incorrect limiting {field}")
        cases = [s for s in scenarios if s["failed_site"] == "no_outage" or s["failed_site"] in selected]
        for case in cases:
            saved = scores.pop((method, case["region"], str(YEAR), case["failed_site"]))
            for field in ("coverage", "numerator", "denominator"):
                equal(case[field], saved[field], f"scenario.{field}")
            checked_scenarios += 1
        for region in REGIONS:
            online = next(s["coverage"] for s in cases if s["region"] == region and s["failed_site"] == "no_outage")
            outages = [(s["coverage"], s["failed_site"]) for s in cases if s["region"] == region
                       and s["failed_site"] in selected and s["coverage"] is not None]
            low, failed = min(outages, default=(None, ""))
            row = regional[region,]
            equal(online, row[f"{method}_online"], "regional online coverage")
            equal(low, row[f"{method}_worst_outage"], "regional worst outage coverage")
            require(failed == row[f"{method}_failed_site"], "Regional limiting site mismatch")
            region_scores[method, region] = (online, low)
    require(not scores, "Unexpected outage cases")

    undefined = []
    for region in REGIONS:
        row = regional[region,]
        scored = sum(e["group"] == (region, YEAR) for e in events)
        censored = sum(e["region"] == region for e in raw) - scored
        equal(scored, row["scored_episodes"], "regional scored count")
        equal(censored, row["censored_episodes"], "regional censored count")
        equal(reporting[region] / HOUR_COUNT, row["reference_reporting_fraction"], "regional reporting fraction")
        details = reference.pop((region, str(YEAR)))
        equal(reporting[region], details["reference_reporting_hours"], "regional reference hours")
        equal(scored, details["scored_episodes"], "reference scored count")
        equal(censored, details["censored_episodes_excluded"], "reference censored count")
        require(row["coverage_defined"] == str(bool(scored)), "Incorrect defined coverage flag")
        if not scored:
            undefined.append(region)
        for i, field in enumerate(("online_delta_pp", "worst_outage_delta_pp")):
            old, new = (region_scores[m, region][i] for m in METHODS)
            equal(None if old is None else 100 * (new - old), row[field], field)
    require(not reference, "Unexpected reporting groups")
    summary = json.loads((output / "summary.json").read_text())
    old, new = (evaluated[m] for m in METHODS)
    for i, field in enumerate(("pooled_delta_pp", "worst_outage_delta_pp")):
        equal(None if old[i] is None else 100 * (new[i] - old[i]), summary[field], field)
    equal(new[0] / old[0] if old[0] else None, summary["observed_pooled_retention_ratio"], "observed ratio")
    equal(len(events), summary["scored_episodes"], "scored count")
    equal(len(raw) - len(events), summary["censored_episodes"], "censored count")
    require(undefined == summary["undefined_regions"], "Undefined region list mismatch")
    require(checked_scenarios == 60, "Expected two methods × three regions × ten cases")
    report = dict(passed=True, archived_fit_inputs_match=True, original_selections_match=True,
                  reference_assignments_and_thresholds_match=True, archive_hashes_verified=cache is not None,
                  reporting_intervals_verified=True, raw_archive_timestamp_gaps_verified=cache is not None,
                  episodes_scored=len(events), censored_episodes=len(raw) - len(events),
                  scenarios_verified=checked_scenarios, max_absolute_discrepancy=max_error,
                  undefined_regions=undefined, independent_method="Standard-library CSV parsing and set intersections")
    (output / "verification.json").write_text(json.dumps(report, indent=2, allow_nan=False) + "\n")
    print(f"Independent 2025 verification PASSED: {checked_scenarios} scenarios, maximum discrepancy {max_error:.3g}")
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--fit-run", type=Path, default=Path("runs/statewide_k9_20261126"))
    parser.add_argument("--audit", type=Path, default=Path("runs/statewide_reference_audit/full_training"))
    parser.add_argument("--cache", type=Path, help="Also verify all 24 archived source files")
    args = parser.parse_args()
    verify(args.output, args.fit_run, args.audit, args.cache)
