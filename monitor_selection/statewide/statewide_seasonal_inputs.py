"""Audit AirNow availability and prepare shared seasonal experiment labels."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import math
from pathlib import Path
import shutil
from urllib.error import HTTPError

import numpy as np
import pandas as pd

from monitor_selection.data.fetch_airnow import BASE, get_period, prepare_period
from .statewide_compare import dump, sha
from .statewide_labels import extract_reference, load_training, season, site_regions

LAST_FIT_YEAR = 2024
YEARS = tuple(range(2020, LAST_FIT_YEAR + 1))
SEASONS = ("DJF", "MAM", "JJA", "SON")
REGIONS = ("Central", "East", "West")


def season_year(timestamp):
    """December belongs to the winter ending the following February."""
    return int(timestamp.year) + (timestamp.month == 12)


def calendar(first, last):
    return pd.date_range(f"{first}-01-01", f"{last + 1}-01-01", freq="h",
                         inclusive="left", tz="UTC", name="utc")


def prepare_year(year, cache):
    """Prefer annual AirFire inputs, with monthly fallback for absent files."""
    try:
        periods = [(None, get_period(year, cache))]
    except HTTPError as exc:
        if exc.code not in (403, 404):
            raise
        periods = [(month, get_period(year, cache, month)) for month in range(1, 13)]
    parts, sources = [], []
    for month, files in periods:
        panel, _ = prepare_period(files, year, month, counties=None)
        parts.append(panel)
        sources.extend(dict(year=year, month=month, file=path.name,
                            url=f"{BASE}/{year}/data/{path.name}", sha256=sha(path))
                       for path in files.values())
    raw = pd.concat(parts).sort_index()
    hours = calendar(year, year)
    if raw.empty or raw.index.has_duplicates or not raw.index.isin(hours).all():
        raise ValueError(f"Invalid archived UTC calendar for {year}")
    if np.isinf(raw.to_numpy()).any():
        raise ValueError(f"Infinite concentrations in archive for {year}")
    return raw.reindex(hours), sources, len(hours.difference(raw.index))


def availability(panel, common, attempted_years):
    records = []
    timestamp = panel.index
    calendar_year = timestamp.year
    terms = timestamp.map(season)
    winter_year = timestamp.map(season_year)
    for year in attempted_years:
        indexes = [("annual", year, calendar_year == year, len(calendar(year, year)))]
        for term in SEASONS:
            count = 24 * sum(pd.Period(f"{year}-{month:02}", "M").days_in_month
                             for month in {"DJF": (1, 2, 12), "MAM": (3, 4, 5),
                                           "JJA": (6, 7, 8), "SON": (9, 10, 11)}[term])
            indexes.append((f"calendar_{term}", year, (calendar_year == year) & (terms == term), count))
        for period, label, mask, expected in indexes:
            for site, reported in panel.loc[mask].count().items():
                records.append(dict(site=site, period=period, year=label, calendar_hours=expected,
                                    reported_hours=int(reported), availability=reported / expected, common=site in common))
    for year in range(min(attempted_years), LAST_FIT_YEAR + 2):
        expected = 24 * (31 + 31 + pd.Period(f"{year}-02", "M").days_in_month)
        mask = (winter_year == year) & (terms == "DJF")
        if mask.any():
            for site, reported in panel.loc[mask].count().items():
                records.append(dict(site=site, period="winter_DJF", year=year, calendar_hours=int(mask.sum()),
                                    reported_hours=int(reported), availability=reported / mask.sum(), common=site in common,
                                    complete_winter=int(mask.sum()) == expected))
    return pd.DataFrame(records)


def with_season_year(labels):
    result = labels.copy()
    start = pd.to_datetime(result.start_utc, utc=True)
    result["season"] = start.map(season)
    result["season_year"] = start.map(season_year).astype(int)
    return result


def frozen_labels(panel, assignments, thresholds, destination):
    events, hours = extract_reference(panel[list(assignments.index)], thresholds, assignments)
    with_season_year(events).to_csv(destination / "episodes.csv", index=False)
    hours.to_csv(destination / "reference_hours.csv", index=False)
    assignments.assign(threshold_95=thresholds).to_csv(destination / "sites.csv")


def prepare(runs, cache, output):
    short_path = runs / "statewide_feasibility/statewide_training_hourly.csv.gz"
    archive_audit = runs / "statewide_reference_audit"
    archive_sites = archive_audit / "full_training/sites.csv"
    archive_fit = runs / "statewide_k9_20261126"
    archive_eval = runs / "statewide_k9_retrospective_2025"
    old_provenance = json.loads((archive_fit / "provenance.json").read_text())
    require_sha = json.loads((archive_audit / "provenance.json").read_text())["panel_sha256"]
    if sha(short_path) != require_sha or sha(archive_sites) != old_provenance["input_sha256"]["sites.csv"]:
        raise ValueError("The archived short panel or site assignments differ from the verified fit")
    short = load_training(short_path)
    output.mkdir(parents=True, exist_ok=False)
    cache.mkdir(parents=True, exist_ok=True)
    historical = {year: short.loc[short.index.year == year] for year in (2023, 2024)}
    sources, limits, raw_gaps = [], {}, {}
    with ThreadPoolExecutor(max_workers=3) as pool:
        pending = {year: pool.submit(prepare_year, year, cache) for year in (2020, 2021, 2022)}
        for year, task in pending.items():
            try:
                historical[year], files, missing_hours = task.result()
                sources.extend(files)
                raw_gaps[year] = missing_hours
            except (OSError, ValueError) as exc:
                limits[year] = str(exc)
    panel = pd.concat([historical[y] for y in sorted(historical)]).sort_index(axis=1)
    if (panel.index.year > LAST_FIT_YEAR).any():
        raise ValueError("Evaluation data cannot enter eligibility or threshold fitting")
    annual = panel.notna().groupby(panel.index.year).mean()
    for first in range(2020, 2024):
        years = tuple(range(first, LAST_FIT_YEAR + 1))
        if not set(years) <= historical.keys():
            continue
        eligible = sorted(annual.columns[annual.loc[list(years)].ge(.75).all()])
        if len(eligible) < 9:
            limits[f"{first}_panel"] = f"Only {len(eligible)} sites pass 75% in every year"
            continue
        assignments = site_regions(eligible)
        if any((assignments.region == r).sum() < 3 for r in REGIONS):
            limits[f"{first}_panel"] = "A region has fewer than three eligible sites"
            continue
        reference_reporting = []
        fitting_years = panel.loc[panel.index.year.isin(years)]
        for region in REGIONS:
            ids = assignments.index[assignments.region == region]
            meets_minimum = fitting_years[ids].notna().sum(axis=1) >= max(3, math.ceil(len(ids) / 2))
            reference_reporting.extend(meets_minimum.groupby(fitting_years.index.year).mean())
        if min(reference_reporting) < .75:
            limits[f"{first}_panel"] = "A region-year fails the 75% reference reporting requirement"
            continue
        break
    else:
        raise ValueError(f"No comparable fitting panel: {limits}")
    archived = pd.read_csv(archive_sites, index_col="site")
    window_years = {"short": (2023, 2024)}
    if years != (2023, 2024):
        window_years["long"] = years
    for label, use in window_years.items():
        target = output / label
        target.mkdir()
        fitting = panel.loc[panel.index.year.isin(use), eligible]
        thresholds = fitting.quantile(.95)
        frozen_labels(fitting, assignments, thresholds, target)
    availability(panel, eligible, YEARS).to_csv(output / "availability.csv", index=False)
    panel.to_csv(output / "historical_hourly.csv.gz", compression={"method": "gzip", "mtime": 0})
    assignments.to_csv(output / "common_sites.csv")

    retro_prov = json.loads((archive_eval / "provenance.json").read_text())
    retro_panel_path = archive_eval / "statewide_hourly_2025.csv.gz"
    retro_set = archive_eval / "episodes.csv"
    expected = json.loads((archive_eval / "review_manifest.json").read_text())["files"]
    if sha(retro_panel_path) != retro_prov["panel_sha256"] or sha(retro_set) != expected[f"runs/{retro_set.relative_to(runs)}"]:
        raise ValueError("2025 panel or labels differ from the verified archive")
    evaluation = output / "evaluation"
    evaluation.mkdir()
    if set(eligible) == set(archived.index):
        with_season_year(pd.read_csv(retro_set, float_precision="round_trip")).to_csv(evaluation / "episodes.csv", index=False)
        shutil.copyfile(archive_eval / "reference_hours.csv", evaluation / "reference_hours.csv")
        shutil.copyfile(archive_sites, evaluation / "sites.csv")
        evaluation_rule = "Archived 2025 labels on the identical full-fit reference network"
    else:
        retro_panel = pd.read_csv(retro_panel_path, index_col="utc", parse_dates=["utc"], float_precision="round_trip")
        if not retro_panel.index.equals(calendar(2025, 2025)):
            raise ValueError("Expected one complete calendar of retrospective UTC hours")
        frozen = pd.read_csv(output / "short/sites.csv", index_col="site", float_precision="round_trip")
        frozen_labels(retro_panel.reindex(columns=eligible), assignments, frozen.threshold_95, evaluation)
        evaluation_rule = "Common reference panel with thresholds frozen from 2023–2024 for both training windows"
    deltas = {"archived_sites.csv": archive_sites, "archived_fit_results.csv": archive_fit / "results.csv",
              "archived_2025_results.csv": archive_eval / "results.csv"}
    for name, source in deltas.items():
        (output / name).write_bytes(source.read_bytes())
    audit = dict(windows=window_years, common_sites=eligible, archived_site_count=len(archived),
                 removed_from_archive=sorted(set(archived.index) - set(eligible)),
                 added_to_archive=sorted(set(eligible) - set(archived.index)),
                 eligibility="75% of UTC calendar hours in every year of the longest usable window",
                 archive="EPA AirNow via USFS AirFire", historical_sources=sources,
                 historical_archive_missing_timestamps=raw_gaps, historical_limitations=limits,
                 historical_hourly_sha256=sha(output / "historical_hourly.csv.gz"),
                 verified_short_panel_sha256=sha(short_path), archived_2025_panel_sha256=sha(retro_panel_path),
                 archived_2025_labels_sha256=sha(retro_set), evaluation_rule=evaluation_rule,
                 used_2025_for_fitting=False, winter_year="Year containing January/February, December counts toward next year",
                 partial_winters="Retain Jan–Feb of the first year and Dec of the last year as partial winter groups")
    dump(output / "audit.json", audit)
    print(f"Training windows: {window_years}. Common sites: {len(eligible)}. {evaluation_rule}", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runs-dir", type=Path, default=Path("runs"))
    parser.add_argument("--cache", type=Path, default=Path("data/airnow_cache"))
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    prepare(args.runs_dir, args.cache, args.output)
