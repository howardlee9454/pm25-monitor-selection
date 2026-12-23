"""Score the frozen statewide k=9 networks on calendar 2025, without fitting."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import csv
import json
import math
from pathlib import Path
import shutil

import pandas as pd

from monitor_selection.data.fetch_airnow import BASE, get_period, prepare_period
from .statewide_compare import data_from_episodes, dump, score, sha, source_hashes
from .statewide_labels import extract_reference, site_regions
from monitor_selection.verification.verify_statewide_comparison import verify as verify_fit

FIT_RUN = Path("runs/statewide_k9_20261126")
AUDIT = Path("runs/statewide_reference_audit/full_training")
CACHE = Path("data/airnow_cache")
REGIONS = ("Central", "East", "West")
YEAR = 2025
CALENDAR = pd.date_range("2025-01-01", "2026-01-01", freq="h", inclusive="left", tz="UTC", name="utc")
METHODS = ("pooled", "outage_robust")


def archive_panel(cache):
    cache.mkdir(parents=True, exist_ok=True)

    def fetch(month):
        try:
            files = get_period(YEAR, cache, month)
            panel, _ = prepare_period(files, YEAR, month, counties=None)
        except (OSError, ValueError) as exc:
            raise RuntimeError(f"Statewide AirNow inputs unavailable or invalid for 2025-{month:02d}: {exc}") from exc
        sources = [dict(month=month, kind=kind, file=path.name,
                        url=f"{BASE}/{YEAR}/data/{path.name}", sha256=sha(path),
                        bytes=path.stat().st_size) for kind, path in sorted(files.items())]
        return panel, sources

    with ThreadPoolExecutor(max_workers=4) as workers:
        months = list(workers.map(fetch, range(1, 13)))
    combined = pd.concat([panel for panel, _ in months]).sort_index().sort_index(axis=1)
    if combined.index.has_duplicates or not combined.index.isin(CALENDAR).all():
        raise ValueError("Expected unique hourly UTC timestamps within 2025")
    assignments = site_regions(combined.columns)
    populated = combined.notna().any()
    available_regions = set(assignments.loc[populated, "region"])
    if available_regions != set(REGIONS):
        raise ValueError(f"Statewide panel incomplete: no readings for {sorted(set(REGIONS) - available_regions)}. "
                         "Supply all statewide AirNow monthly data and metadata.")
    gaps = ~CALENDAR.isin(combined.index)
    return combined.reindex(CALENDAR), gaps, [record for _, records in months for record in records]


def reporting_gaps(panel, archive_missing, sites):
    masks = {"archive_timestamp_missing": archive_missing,
             "all_pennsylvania_values_missing": panel.isna().all(axis=1)}
    for region in REGIONS:
        ids = sites.index[sites.region == region]
        masks[f"{region}_reference_unavailable"] = panel.reindex(columns=ids).notna().sum(axis=1) < max(3, math.ceil(len(ids) / 2))
    rows = []
    for kind, mask in masks.items():
        affected = pd.Series(mask, index=CALENDAR)
        groups = affected.ne(affected.shift(fill_value=False)).cumsum()
        for _, times in affected[affected].groupby(groups):
            rows.append(dict(kind=kind, start_utc=times.index[0], end_utc=times.index[-1], hours=len(times)))
    return pd.DataFrame(rows, columns=["kind", "start_utc", "end_utc", "hours"])


def percentage_point_change(old, new):
    return 100 * (new - old) if old is not None and new is not None else None


def run(fit_run, audit, cache, output):
    output.mkdir(parents=True, exist_ok=False)
    verify_fit(audit, fit_run, output / "fit_verification.json")
    sites_path = audit / "sites.csv"
    sites = pd.read_csv(sites_path, index_col="site", float_precision="round_trip")
    if not all(math.isfinite(value) for value in sites.threshold_95):
        raise ValueError("Frozen reference thresholds must be finite")
    fit = pd.read_csv(fit_run / "results.csv").set_index("method")
    selections = {method: tuple(fit.loc[method, "selected_sites"].split(";")) for method in METHODS}
    shutil.copyfile(sites_path, output / "reference_sites.csv")
    shutil.copyfile(fit_run / "results.csv", output / "fit_results.csv")

    panel, archive_missing, sources = archive_panel(cache)
    panel_path = output / "statewide_hourly_2025.csv.gz"
    panel.to_csv(panel_path, compression={"method": "gzip", "mtime": 0})
    reference = panel.reindex(columns=sites.index)
    episodes, hours = extract_reference(reference, sites.threshold_95, sites)
    episodes.to_csv(output / "episodes.csv", index=False)
    hours.to_csv(output / "reference_hours.csv", index=False)
    gaps = reporting_gaps(panel, archive_missing, sites)
    gaps.to_csv(output / "reporting_gaps.csv", index=False)
    with (output / "site_reporting.csv").open("w", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(["site", "frozen_reference_site", "reported_hours", "reporting_fraction"])
        for site in sorted(set(panel.columns) | set(sites.index)):
            reported = int(panel[site].count()) if site in panel else 0
            writer.writerow([site, site in sites.index, reported, reported / len(CALENDAR)])

    scored = episodes.loc[episodes.scored]
    data = data_from_episodes(sites.reset_index(), scored, [(region, YEAR) for region in REGIONS])
    results, scenarios = [], []
    regional = {region: {"region": region} for region in REGIONS}
    for method, selected in selections.items():
        pooled, worst, rows = score(data, selected)
        results.append(dict(method=method, selected_sites=";".join(selected), pooled_coverage=pooled,
                            worst_region_outage_coverage=worst["coverage"] if worst else None,
                            worst_region=worst["region"] if worst else None,
                            failed_site=worst["failed_site"] if worst else None))
        cases = [r for r in rows if r["failed_site"] == "no_outage" or r["failed_site"] in selected]
        scenarios.extend(dict(method=method, **case) for case in cases)
        for region in REGIONS:
            online = next(r for r in cases if r["region"] == region and r["failed_site"] == "no_outage")
            outages = [r for r in cases if r["region"] == region and r["failed_site"] in selected and r["coverage"] is not None]
            limiting = min(outages, key=lambda r: (r["coverage"], r["failed_site"]), default=None)
            regional[region].update({f"{method}_online": online["coverage"],
                                     f"{method}_worst_outage": limiting["coverage"] if limiting else None,
                                     f"{method}_failed_site": limiting["failed_site"] if limiting else None})
    for h in hours.itertuples():
        row = regional[h.region]
        row.update(scored_episodes=h.scored_episodes, censored_episodes=h.censored_episodes_excluded,
                   reference_reporting_fraction=h.reference_reporting_fraction, coverage_defined=h.scored_episodes > 0,
                   online_delta_pp=percentage_point_change(row["pooled_online"], row["outage_robust_online"]),
                   worst_outage_delta_pp=percentage_point_change(row["pooled_worst_outage"], row["outage_robust_worst_outage"]))

    pd.DataFrame(results).to_csv(output / "results.csv", index=False)
    pd.DataFrame(regional.values()).to_csv(output / "regional_coverage.csv", index=False)
    pd.DataFrame(scenarios).to_csv(output / "scenario_coverage.csv", index=False)
    pooled, robust = results
    a, b = pooled["pooled_coverage"], robust["pooled_coverage"]
    dump(output / "summary.json", dict(
        pooled_delta_pp=percentage_point_change(a, b),
        worst_outage_delta_pp=percentage_point_change(pooled["worst_region_outage_coverage"],
                                                      robust["worst_region_outage_coverage"]),
        observed_pooled_retention_ratio=b / a if a and b is not None else None,
        scored_episodes=len(scored), censored_episodes=len(episodes) - len(scored),
        undefined_regions=[r for r, row in regional.items() if not row["coverage_defined"]],
        undefined_policy="Blank regional coverage, excluded from the minimum. The minimum is blank if all regions are undefined.",
    ))
    dump(output / "provenance.json", dict(
        evaluation="Later-year retrospective evaluation. 2025 readings were previously inspected in the southwest Pennsylvania pilot.",
        fit_years=[2023, 2024], fitting_floor_applied_to_2025=False, refitted=False,
        archive="Archived EPA AirNow via USFS AirFire (monthly files)", utc_hours=len(CALENDAR),
        calendar_start=CALENDAR[0].isoformat(), calendar_end=CALENDAR[-1].isoformat(),
        archive_missing_utc_hours=int(archive_missing.sum()),
        all_pennsylvania_values_missing_hours=int(panel.isna().all(axis=1).sum()),
        pennsylvania_sites_in_panel=len(panel.columns), frozen_reference_sites=len(sites),
        frozen_sites_absent_from_archive=sorted(set(sites.index) - set(panel.columns)),
        frozen_sites_without_any_readings=sorted(reference.columns[~reference.notna().any()]),
        panel_sha256=sha(panel_path), archive_sources=sources,
        archived_fit_sha256={"results.csv": sha(fit_run / "results.csv"), "sites.csv": sha(sites_path),
                             "provenance.json": sha(fit_run / "provenance.json"),
                             "solver.json": sha(fit_run / "solver.json")},
        code_sha256=source_hashes(
            "statewide/statewide_retrospective.py",
            "verification/verify_statewide_retrospective.py",
            "data/fetch_airnow.py",
            "statewide/statewide_labels.py",
            "pilot/pilot.py",
            "statewide/statewide_compare.py",
            "verification/verify_statewide_comparison.py",
        ),
    ))
    print(pd.DataFrame(results).to_string(index=False))
    print(pd.DataFrame(regional.values()).to_string(index=False))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--fit-run", type=Path, default=FIT_RUN)
    parser.add_argument("--audit", type=Path, default=AUDIT)
    parser.add_argument("--cache", type=Path, default=CACHE)
    args = parser.parse_args()
    run(args.fit_run, args.audit, args.cache, args.output)
