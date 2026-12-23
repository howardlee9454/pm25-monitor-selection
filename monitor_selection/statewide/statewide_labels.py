"""Step 2 only: fixed regional reference labels and support audit, using 2023-2024.

No monitor optimization, alert fitting, downloads, or 2025 evaluation occurs here.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
from pathlib import Path

import numpy as np
import pandas as pd

from monitor_selection.pilot.pilot import episodes

# County lists: PA DEP Regional Office Contacts, accessed November 9, 2026.
REGION_SOURCE = "https://www.pa.gov/agencies/dep/programs-and-services/waste-programs/solid-waste-programs/residual-waste-program/residual-waste-program-contacts"
COUNTIES_ALPHABETICAL = (
    "Adams Allegheny Armstrong Beaver Bedford Berks Blair Bradford Bucks Butler "
    "Cambria Cameron Carbon Centre Chester Clarion Clearfield Clinton Columbia "
    "Crawford Cumberland Dauphin Delaware Elk Erie Fayette Forest Franklin Fulton "
    "Greene Huntingdon Indiana Jefferson Juniata Lackawanna Lancaster Lawrence "
    "Lebanon Lehigh Luzerne Lycoming McKean Mercer Mifflin Monroe Montgomery "
    "Montour Northampton Northumberland Perry Philadelphia Pike Potter Schuylkill "
    "Snyder Somerset Sullivan Susquehanna Tioga Union Venango Warren Washington "
    "Wayne Westmoreland Wyoming York"
).split()
DEP_COUNTIES = {
    "Southeast": "Bucks Chester Delaware Montgomery Philadelphia",
    "Northeast": "Carbon Lackawanna Lehigh Luzerne Monroe Northampton Pike Schuylkill Susquehanna Wayne Wyoming",
    "Southcentral": "Adams Bedford Berks Blair Cumberland Dauphin Franklin Fulton Huntingdon Juniata Lancaster Lebanon Mifflin Perry York",
    "Northcentral": "Bradford Cameron Centre Clearfield Clinton Columbia Lycoming Montour Northumberland Potter Snyder Sullivan Tioga Union",
    "Southwest": "Allegheny Armstrong Beaver Cambria Fayette Greene Indiana Somerset Washington Westmoreland",
    "Northwest": "Butler Clarion Crawford Elk Erie Forest Jefferson Lawrence McKean Mercer Venango Warren",
}
STUDY_REGION = {"Northwest": "West", "Southwest": "West", "Northcentral": "Central",
                "Southcentral": "Central", "Northeast": "East", "Southeast": "East"}
COUNTY_NAMES = {f"{2 * i + 1:03d}": name for i, name in enumerate(COUNTIES_ALPHABETICAL)}
COUNTY_DEP = {name: region for region, names in DEP_COUNTIES.items() for name in names.split()}
SW_CASE_COUNTIES = {"003", "005", "007", "051", "125", "129"}
EVENT_COLUMNS = ["event_id", "region", "year", "start_utc", "end_utc", "confirmation_utc",
                 "hours", "n_sites", "weight", "detectors", "confirmation_offsets_h", "scored", "censor_reason", "season"]
WINDOWS = (("fit_1", "2023-01-01", "2023-07-01"),
           ("fit_2", "2023-01-01", "2024-01-01"),
           ("fit_3", "2023-01-01", "2024-07-01"),
           ("full_training", "2023-01-01", "2025-01-01"))


def normalize_site(site):
    raw = str(site).replace("-", "")
    if len(raw) != 9 or not raw.isdigit() or not raw.startswith("42"):
        raise ValueError(f"Expected a Pennsylvania physical-site AQSID: {site}")
    return f"42-{raw[2:5]}-{raw[5:]}"


def site_regions(sites):
    rows = []
    for raw in sites:
        site = normalize_site(raw)
        county = site[3:6]
        name = COUNTY_NAMES[county]
        dep = COUNTY_DEP[name]
        rows.append(dict(site=site, county_fips=county, county=name, dep_region=dep,
                         region=STUDY_REGION[dep], southwest_case=county in SW_CASE_COUNTIES))
    return pd.DataFrame(rows).set_index("site")


def load_training(path):
    panel = pd.read_csv(path, index_col="utc", parse_dates=["utc"])
    panel.index = pd.to_datetime(panel.index, utc=True)
    if panel.index.has_duplicates or not panel.index.is_monotonic_increasing:
        raise ValueError("Training timestamps must be unique and increasing")
    if panel.empty or panel.index.min() < pd.Timestamp("2023-01-01", tz="UTC") or panel.index.max() >= pd.Timestamp("2025-01-01", tz="UTC"):
        raise ValueError("Step 2 accepts only 2023-2024 data; 2025 must not enter this audit")
    if not panel.index.equals(panel.index.floor("h")):
        raise ValueError("Expected hourly UTC timestamps")
    panel.columns = [normalize_site(s) for s in panel.columns]
    if panel.columns.has_duplicates:
        raise ValueError("Collocated instruments must first be aggregated to physical sites")
    if np.isinf(panel.to_numpy()).any():
        raise ValueError("Infinite concentrations are invalid")
    index = pd.date_range("2023-01-01", "2025-01-01", freq="h", inclusive="left", tz="UTC")
    return panel.where(panel >= 0).reindex(index)


def season(timestamp):
    return ("DJF", "MAM", "JJA", "SON")[(timestamp.month % 12) // 3]


def extract_reference(panel, thresholds, assignments):
    """Pilot persistence and union rule, separately within each region/year/block.

    Boundary events mask active reference hours but do not enter scored coverage.
    Detection means membership in the qualifying detector set, with no deadline.
    """
    records, hour_records = [], []
    for region in ("West", "Central", "East"):
        sites = sorted(assignments.index[assignments.region == region])
        if len(sites) < 3:
            raise ValueError(f"{region} has fewer than three eligible reference sites")
        for year, hourly in panel[sites].groupby(panel.index.year):
            enough = hourly.notna().sum(axis=1) >= max(3, math.ceil(len(sites) / 2))
            # pilot.episodes uses ceil(n/2); this preprocessing also enforces min 3.
            labeled = hourly.copy()
            labeled.loc[~enough] = np.nan
            found = episodes(labeled, thresholds[sites], excess=5, duration=2)
            active = np.zeros(len(hourly), dtype=bool)
            scored_count = boundary_count = gap_count = 0
            for event_number, e in enumerate(found.itertuples()):
                start, end = pd.Timestamp(e.start_utc), pd.Timestamp(e.end_utc)
                active |= (hourly.index >= start) & (hourly.index <= end)
                confirmation = start + pd.Timedelta(hours=min(map(int, e.confirmation_offsets_h.split(";"))))
                boundary = start == hourly.index[0] or end == hourly.index[-1]
                start_i, end_i = hourly.index.get_loc(start), hourly.index.get_loc(end)
                gap = (start_i > 0 and not enough.iloc[start_i - 1]) or (end_i + 1 < len(hourly) and not enough.iloc[end_i + 1])
                scored = not boundary and not gap
                scored_count += int(scored)
                boundary_count += int(boundary)
                gap_count += int(gap)
                records.append(dict(event_id=f"{region}_{year}_{event_number:05d}", region=region,
                                    year=int(year), start_utc=start, end_utc=end,
                                    confirmation_utc=confirmation, hours=e.hours, n_sites=e.n_sites,
                                    weight=e.weight, detectors=e.detectors,
                                    confirmation_offsets_h=e.confirmation_offsets_h,
                                    scored=scored, censor_reason=";".join(reason for flag, reason in [(boundary, "block_boundary"), (gap, "reference_gap")] if flag),
                                    season=season(start)))
            hour_records.append(dict(region=region, year=int(year), calendar_hours=len(hourly),
                                     reference_sites=len(sites), minimum_reporting=max(3, math.ceil(len(sites) / 2)),
                                     reference_reporting_hours=int(enough.sum()),
                                     reference_reporting_fraction=float(enough.mean()),
                                     episode_hours=int(active.sum()), scored_episodes=scored_count,
                                     boundary_episodes_excluded=boundary_count,
                                     gap_episodes_excluded=gap_count,
                                     censored_episodes_excluded=len(found) - scored_count))
    return pd.DataFrame(records, columns=EVENT_COLUMNS), pd.DataFrame(hour_records)


def support_audit(events, hours):
    rows = []
    for h in hours.itertuples():
        use = events.loc[(events.region == h.region) & (events.year == h.year) & events.scored]
        detectors = sorted({s for d in use.detectors for s in d.split(";")})
        total = float(use.weight.sum())
        singleton = use.loc[use.n_sites == 1].groupby("detectors").weight.sum()
        worst = singleton.idxmax() if len(singleton) else None
        full_outage = 1 - float(singleton.max()) / total if total and len(singleton) else (1. if total else None)
        rows.append(dict(region=h.region, year=h.year, reference_sites=h.reference_sites,
                         episodes=len(use), total_weight=total, detecting_sites=len(detectors),
                         detector_ids=";".join(detectors),
                         singleton_fraction=float((use.n_sites == 1).mean()) if len(use) else None,
                         full_network_worst_outage_coverage=full_outage, worst_lost_site=worst,
                         sufficient_episodes=len(use) >= 20,
                         redundant_detection=len(detectors) >= 2,
                         reporting_supported=h.reference_reporting_fraction >= .75,
                         supported=len(use) >= 20 and len(detectors) >= 2 and h.reference_reporting_fraction >= .75))
    return pd.DataFrame(rows)


def audit_window(training):
    coverage = training.notna().groupby(training.index.year).mean()
    sites = sorted(coverage.columns[(coverage >= .75).all()])
    assignments = site_regions(sites)
    thresholds = training[sites].quantile(.95)
    events, hours = extract_reference(training[sites], thresholds, assignments)
    support = support_audit(events, hours)
    assignments = assignments.join(thresholds.rename("threshold_95"))
    for year in coverage.index:
        assignments[f"coverage_{year}"] = coverage.loc[year, sites]
    return assignments, events, hours, support


def run(panel_path, output):
    panel = load_training(panel_path)
    if output.exists() and any(output.iterdir()):
        raise ValueError("Use a new output directory")
    output.mkdir(parents=True, exist_ok=True)
    all_support, all_seasons, counts = [], [], []
    for name, start, end in WINDOWS:
        block = panel.loc[(panel.index >= pd.Timestamp(start, tz="UTC")) & (panel.index < pd.Timestamp(end, tz="UTC"))]
        sites, events, hours, support = audit_window(block)
        target = output / name
        target.mkdir()
        for filename, frame, index in [("sites.csv", sites, True), ("episodes.csv", events, False),
                                       ("reference_hours.csv", hours, False), ("support.csv", support, False)]:
            frame.to_csv(target / filename, index=index)
        all_support.append(support.assign(window=name))
        scored = events.loc[events.scored]
        seasonal = scored.groupby(["region", "year", "season"]).agg(episodes=("event_id", "size"), total_weight=("weight", "sum"))
        # Emit zero-count seasons too, to expose lack of support.
        index = pd.MultiIndex.from_product([("West", "Central", "East"), sorted(set(block.index.year)), ("DJF", "MAM", "JJA", "SON")], names=seasonal.index.names)
        all_seasons.append(seasonal.reindex(index, fill_value=0).reset_index().assign(window=name))
        for region, n in sites.groupby("dep_region").size().items():
            counts.append(dict(window=name, dep_region=region, reference_sites=int(n)))
        print(name, "sites", len(sites), "region sizes", sites.groupby("region").size().to_dict(),
              "all supported", bool(support.supported.all()), flush=True)
    combined = pd.concat(all_support, ignore_index=True)
    combined.to_csv(output / "support_all_windows.csv", index=False)
    pd.concat(all_seasons, ignore_index=True).to_csv(output / "seasonal_counts.csv", index=False)
    pd.DataFrame(counts).to_csv(output / "dep_region_counts.csv", index=False)
    provenance = dict(panel_sha256=hashlib.sha256(panel_path.read_bytes()).hexdigest(),
                      code_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
                      source="Archived EPA AirNow via USFS AirFire", years=[2023, 2024],
                      region_source=REGION_SOURCE, study_region_pairing=STUDY_REGION,
                      quantile=.95, excess=5, duration=2, minimum_scored_episodes=20,
                      minimum_detecting_sites=2, minimum_reference_reporting_fraction=.75,
                      supported=bool(combined.supported.all()), used_2025=False,
                      performed_monitor_optimization=False)
    (output / "provenance.json").write_text(json.dumps(provenance, indent=2) + "\n")
    print(combined.to_string(index=False))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--panel", type=Path, default=Path("runs/statewide_feasibility/statewide_training_hourly.csv.gz"))
    parser.add_argument("--output", type=Path, default=Path("runs/statewide_labels"))
    args = parser.parse_args()
    run(args.panel, args.output)
