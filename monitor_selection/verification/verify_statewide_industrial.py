"""Verify industrial proximity and seasonal scoring independently with standard-library math."""
import argparse
from collections import Counter
import csv
import hashlib
import io
import json
import math
from pathlib import Path
from zipfile import ZipFile

from .verify_statewide_comparison import finite, read_csv, require
from .verify_statewide_seasonal import SEASONS, direct_schedule, keyed, load_labels

TOL = 1e-7
EARTH_KM = 6371.0088
NEI_SHA = "763fcbad4226211c2b7b3f3da9e509be6be13b54e0e3e9f20e3d16d6943144dd"
OUTPUT = Path("runs/statewide_k9_industrial_weighting")
ARCHIVE = Path("runs/statewide_k9_seasonal")
LOCATIONS = Path("runs/statewide_feasibility/statewide_locations.csv")
INVENTORY = Path("runs/nei_cache/2020_nei_facility_summary.zip")
MULTIPLIERS = {"baseline": 0, "industrial": 1}


def close(value, expected, field, *, tolerance=TOL):
    if expected is None:
        require(value is None or value == "", f"Expected undefined value: {field}")
    else:
        require(math.isclose(finite(value, field), expected, rel_tol=0, abs_tol=tolerance),
                f"{field}: saved {value}, computed {expected}")


def vector(lat, lon):
    a, b = (math.radians(float(x)) for x in (lat, lon))
    return math.cos(a) * math.cos(b), math.cos(a) * math.sin(b), math.sin(a)


def verify_facility_extract(output, inventory, coordinates):
    """Audit the full EPA ZIP with the standard-library CSV reader."""
    south, north = min(a for a, _ in coordinates) - 1, max(a for a, _ in coordinates) + 1
    west, east = min(b for _, b in coordinates) - 1, max(b for _, b in coordinates) + 1
    extracted = keyed(output / "facility_inventory.csv", ("facility",))
    primary, metadata, counts = {}, {}, Counter()
    with ZipFile(inventory) as archive:
        for member in archive.namelist():
            if member.endswith(".csv"):
                break
        else:
            raise ValueError("Missing official facility summary")
        with archive.open(member) as raw, io.TextIOWrapper(raw, encoding="latin1", newline="") as stream:
            rows = csv.reader(stream)
            header = next(rows)
            fields = ["eis facility id", "state", "primary naics code", "site latitude", "site longitude",
                      "pollutant code", "total emissions", "emissions uom", "reporting period",
                      "emissions operating type", "data set"]
            columns = [header.index(field) for field in fields]
            for row in rows:
                facility, state, naics, lat, lon, pollutant = (row[i] for i in columns[:6])
                if pollutant in {"PM25-PRI", "PM25-FIL", "PM25-CON"}:
                    counts[pollutant] += 1
                if pollutant == "PM25-PRI":
                    value, units, period, operation, dataset = (row[i] for i in columns[6:])
                    require(facility and facility not in primary
                            and (units, period, operation, dataset) == ("TON", "A", "R", "2020NEI"),
                            f"Unexpected annual PM25-PRI source row at facility {facility}")
                    primary[facility] = finite(value, facility)
                    require(primary[facility] >= 0, f"Negative source total at facility {facility}")
                if lat and lon:
                    a, b = float(lat), float(lon)
                    if south <= a <= north and west <= b <= east:
                        item = state, naics.strip(), a, b
                        require(facility and metadata.setdefault(facility, item) == item,
                                f"Conflicting metadata at facility {facility}")
    require(set(extracted) == {(facility,) for facility in metadata}, "Facility extract coverage differs from EPA ZIP")
    for (facility,), row in extracted.items():
        state, naics, lat, lon = metadata[facility]
        require((row["state"], row["naics"]) == (state, naics), f"Changed metadata at facility {facility}")
        for field, value in dict(lat=lat, lon=lon, reported_tons=primary.get(facility)).items():
            close(row[field], value, f"{facility}.{field}", tolerance=1e-12)
    audit = json.loads((output / "inventory_audit.json").read_text())
    for code in ("PM25-PRI", "PM25-FIL", "PM25-CON"):
        require(audit.get(code, 0) == counts[code], f"Incorrect source count for {code}")
    return len(extracted)


def verify_proximity(output, locations, sites, radius):
    """Use Earth-centered vectors and atan2 of cross/dot for an independent distance."""
    coords = {r["AQSID"].replace("-", ""): (r["lat"], r["lon"]) for r in read_csv(locations)}
    stations = {site: vector(*coords[site.replace("-", "")]) for site in sites}
    source = keyed(output / "facility_inventory.csv", ("facility",))
    links = keyed(output / "facility_links.csv", ("site", "facility"))
    table = {r["site"]: r for r in read_csv(output / "site_scores.csv")}
    totals, seen, border_facilities = {}, set(), set()
    require(set(table) == sites and len(table) == len(read_csv(output / "site_scores.csv")),
            "Missing or repeated site score")
    for site, (x, y, z) in stations.items():
        station = table[site]
        for key, expected in zip(("lat", "lon"), coords[site.replace("-", "")]):
            close(station[key], float(expected), f"{site}.{key}")
        amounts, off_state, unreported, unclassified = [], 0, 0, 0
        for (facility_id,), facility in source.items():
            code = facility["naics"]
            industrial = code[:2] in ("21", "31", "32", "33") or code[:5] == "22111"
            require(bool(facility["sector"]) == industrial, f"Wrong sector classification at {facility_id}")
            if code and not industrial:
                continue
            i, j, k = vector(facility["lat"], facility["lon"])
            distance = EARTH_KM * math.atan2(math.hypot(y*k - z*j, z*i - x*k, x*j - y*i), x*i + y*j + z*k)
            if distance > radius:
                continue
            key = site, facility_id
            seen.add(key)
            close(links[key]["distance_km"], distance, key)
            require(all(links[key][name] == field for name, field in facility.items()), f"Wrong facility at {key}")
            if not code:
                unclassified += 1
            elif not facility["reported_tons"]:
                unreported += 1
            else:
                amount = finite(facility["reported_tons"], key)
                require(amount >= 0, f"Negative emissions at {key}")
                amounts.append(amount)
                if facility["state"] != "PA":
                    off_state += 1
                    border_facilities.add(facility_id)
        totals[site] = math.fsum(amounts)
        status = "reported" if totals[site] > 0 else "zero_in_inventory"
        if unreported or unclassified:
            status = "partial" if amounts else "no_reported_primary_pm25"
        require(station["status"] == status, f"Wrong reporting status at {site}")
        for key, expected in dict(reported_facilities=len(amounts), positive_facilities=sum(t > 0 for t in amounts),
                                  cross_border_reported_facilities=off_state,
                                  unreported_industrial_facilities=unreported,
                                  unclassified_facilities=unclassified, reported_tons=totals[site]).items():
            close(station[key], expected, f"{site}.{key}")
    require(seen == set(links), "Wrong combined set of facility links")
    low, high = min(totals.values()), max(totals.values())
    require(high > low, "No variation in proximity")
    scores = {site: (total - low) / (high - low) for site, total in totals.items()}
    for site, score in scores.items():
        close(table[site]["normalized_score"], score, f"{site}.normalized_score", tolerance=1e-12)
    return scores, len(seen), len(border_facilities)


def verify_labels(archive, output, site_regions, priorities, provenance):
    phases = {}
    strata = keyed(output / "strata.csv", ("phase", "period"))
    require(len(strata) == 2 * (1 + len(SEASONS)), "Unexpected stratum counts")
    for phase, folder, years in (("training", "long", range(2020, 2025)), ("evaluation", "evaluation", (2025,))):
        source = archive / f"inputs/{folder}/episodes.csv"
        direct = load_labels(source, years, site_regions)
        original = [row for row in read_csv(source) if row["scored"] == "True"]
        saved = keyed(output / f"{phase}_episodes.csv", ("event_id",))
        require(len(saved) == len(original), "Mismatch in scored episode counts")
        for row, event in zip(original, direct):
            audit = saved[(row["event_id"],)]
            require(all(audit[key] == row[key] for key in row.keys() - {"weight", "censor_reason"}),
                    f"Archived label fields changed for {row['event_id']}")
            priority = math.fsum(priorities[site] for site in event["detectors"]) / len(event["detectors"])
            event["priority"] = priority
            close(audit["weight"], event["weight"], row["event_id"], tolerance=1e-12)
            close(audit["industrial_score"], priority, row["event_id"], tolerance=1e-12)
            if phase == "training":
                close(audit["industrial_fit_weight"], event["weight"] * (1 + priority), row["event_id"], tolerance=1e-12)
        if phase == "training":
            ordered = sorted(event["priority"] for event in direct)
            q = (len(ordered) - 1) * .75
            i = math.floor(q)
            threshold = ordered[i] + (q - i) * (ordered[math.ceil(q)] - ordered[i])
            close(provenance["training_threshold"], threshold, "training threshold", tolerance=1e-12)
        for row, event in zip(original, direct):
            event["high"] = event["priority"] >= threshold
            audit = saved[(row["event_id"],)]
            require(audit["high_proximity"] == str(event["high"])
                    and audit["threshold_tie"] == str(event["priority"] == threshold),
                    f"Wrong frozen threshold applied for {row['event_id']}")
        for term in ("annual", *SEASONS):
            subset = [e for e in direct if term == "annual" or e["season"] == term]
            audit = strata[phase, term]
            for key, expected in dict(scored_episodes=len(subset), high_episodes=sum(e["high"] for e in subset),
                                      threshold_ties=sum(e["priority"] == threshold for e in subset)).items():
                require(int(audit[key]) == expected, f"Incorrect {phase} {term} {key}")
            close(audit["threshold"], threshold, f"{phase} {term} threshold", tolerance=1e-12)
        phases[phase] = direct
    require(len(phases["evaluation"]) == 259, "Wrong evaluation episode count")
    return phases


def verify_scores(output, archive, sites, phases):
    fits = keyed(output / "fits.csv", ("arm", "season"))
    solvers = json.loads((output / "solver.json").read_text())
    archive_fits = keyed(archive / "results/fits.csv", ("window", "period", "objective"))
    archived = keyed(archive / "results/annual_2025.csv", ("window", "schedule", "objective"))
    reference = archived["long", "seasonal", "pooled"]
    saved_scores = keyed(output / "results.csv", ("arm",))
    scenarios = keyed(output / "scenario_scores.csv", ("arm", "region", "group_year", "failed_site"))
    transitions = keyed(output / "transitions.csv", ("arm", "season"))
    changes = keyed(output / "roster_changes.csv", ("season",))
    schedule, metrics, seen = {}, {}, set()
    require(len(fits) == 8 and set(saved_scores) == {(a,) for a in MULTIPLIERS} and len(transitions) == 8
            and len(changes) == 4, "Unexpected number of fit, results or change rows")
    for arm, multiplier in MULTIPLIERS.items():
        schedule[arm] = {}
        for term in SEASONS:
            fit = fits[arm, term]
            ids = fit["selected_sites"].split(";")
            require(len(ids) == len(set(ids)) == 9 and set(ids) <= sites and ids == sorted(ids),
                    f"Invalid seasonal roster: {arm}, {term}")
            schedule[arm][term] = set(ids)
            if multiplier == 0:
                require(fit["selected_sites"] == archive_fits["long", term, "pooled"]["selected_sites"],
                        f"Zero multiplier changed archived {term} roster")
            terms = [e for e in phases["training"] if e["season"] == term]
            weighted = [(e["weight"] * (1 + multiplier * e["priority"]), e["detectors"]) for e in terms]
            objective = math.fsum(w for w, ds in weighted if ds.intersection(ids)) / math.fsum(w for w, _ in weighted)
            solver = solvers[arm][term]
            close(fit["multiplier"], multiplier, "fit multiplier")
            require(fit["status"] == "0" and fit["tiebreaks_certified"] == "True"
                    and solver["tiebreaks_certified"] is True and len(solver["phases"]) == len(sites) + 1
                    and all(p["status"] == 0 for p in solver["phases"]), "Uncertified seasonal fit")
            for field, expected in dict(objective=objective, upper_bound=objective, gap=0).items():
                close(fit[field], expected, field)
                close(solver["primary"][field], expected, field)

        evaluation = phases["evaluation"]
        active = schedule[arm]
        pooled, worst, cases, _, _ = direct_schedule(evaluation, (2025,), "evaluation", "annual", sites, active)
        high = [e for e in evaluation if e["high"]]
        high_numerator = math.fsum(e["weight"] for e in high if e["detectors"] & active[e["season"]])
        high_denominator = math.fsum(e["weight"] for e in high)
        metrics[arm] = dict(high_proximity_coverage=high_numerator / high_denominator,
                            pooled_coverage=pooled, worst_outage_coverage=worst[0])
        annual = saved_scores[(arm,)]
        for key, expected in dict(metrics[arm], high_numerator=high_numerator, high_denominator=high_denominator,
                                  high_episodes=len(high), scored_episodes=len(evaluation),
                                  distinct_sites=len(set.union(*active.values()))).items():
            close(annual[key], expected, key)
        require((annual["worst_region"], annual["failed_site"]) == (worst[1], worst[3]), "Wrong limiting outage")
        if arm == "baseline":
            for key in ("pooled_coverage", "worst_outage_coverage"):
                close(reference[key], metrics[arm][key], f"archived {key}")
        for (region, year, failed), expected in cases.items():
            case = arm, region, str(year), failed
            seen.add(case)
            for field, value in zip(("numerator", "denominator", "coverage"), expected):
                close(scenarios[case][field], value, f"{case} {field}")
        count = 0
        for term, after in zip(SEASONS, (*SEASONS[1:], SEASONS[0])):
            row = transitions[arm, term]
            count += check_change(row, active[term], active[after], "replacements")
            require(row["next_season"] == after, "Wrong season transition")
        require(int(annual["annual_replacements"]) == count, "Wrong replacement count")
    require(seen == set(scenarios), "Wrong set of outage scenarios")
    for term in SEASONS:
        check_change(changes[(term,)], schedule["baseline"][term], schedule["industrial"][term], "changed_slots")
    comparison = keyed(output / "comparison.csv", ("metric",))
    require(set(comparison) == {(metric,) for metric in metrics["baseline"]}, "Unexpected comparison metrics")
    for (metric,), row in comparison.items():
        baseline, industrial = (100 * metrics[arm][metric] for arm in MULTIPLIERS)
        for field, expected in dict(baseline_pct=baseline, industrial_pct=industrial,
                                    difference_pp=industrial - baseline).items():
            close(row[field], expected, f"{metric}.{field}")
    return len(seen)


def check_change(row, before, after, count_field):
    removed, added = sorted(before - after), sorted(after - before)
    require(row["removed"] == ";".join(removed) and row["added"] == ";".join(added)
            and int(row[count_field]) == len(added), "Incorrect roster changes")
    return len(added)


def verify(output, archive, locations, inventory):
    provenance = json.loads((output / "provenance.json").read_text())
    reference = json.loads((archive / "review_manifest.json").read_text())["files"]
    require(provenance["multipliers"] == MULTIPLIERS and provenance["budget"] == 9
            and provenance["training_years"] == list(range(2020, 2025)) and provenance["evaluation_year"] == 2025
            and provenance["quantile"] == .75 and provenance["radius_km"] == 10
            and provenance["inventory"]["sha256"] == NEI_SHA, "Experimental specification changed")
    with inventory.open("rb") as stream:
        require(hashlib.file_digest(stream, "sha256").hexdigest() == NEI_SHA, "Incorrect EPA facility archive")
    for path in ("inputs/audit.json", "inputs/common_sites.csv", "inputs/availability.csv",
                 "inputs/historical_hourly.csv.gz", "inputs/long/sites.csv", "inputs/long/episodes.csv",
                 "inputs/evaluation/sites.csv", "inputs/evaluation/episodes.csv",
                 "results/fits.csv", "results/annual_2025.csv"):
        digest = hashlib.sha256((archive / path).read_bytes()).hexdigest()
        require(digest == reference[f"runs/statewide_k9_seasonal/{path}"], f"Changed archived artifact: {path}")
    for name, digest in provenance["input_sha256"].items():
        with Path(name).open("rb") as stream:
            require(hashlib.file_digest(stream, "sha256").hexdigest() == digest, f"Changed input: {name}")
    regions = {row["site"]: row["region"] for row in read_csv(archive / "inputs/long/sites.csv")}
    require(len(regions) == 20 and regions == {row["site"]: row["region"]
            for row in read_csv(archive / "inputs/evaluation/sites.csv")}, "Eligibility mismatch")
    site_ids = {site.replace("-", "") for site in regions}
    coordinates = [(float(r["lat"]), float(r["lon"])) for r in read_csv(locations)
                   if r["AQSID"].replace("-", "") in site_ids]
    require(len(coordinates) == 20, "Wrong quantity of archived site locations")
    facilities = verify_facility_extract(output, inventory, coordinates)
    priorities, links, border = verify_proximity(output, locations, set(regions), provenance["radius_km"])
    phases = verify_labels(archive, output, regions, priorities, provenance)
    n_scenarios = verify_scores(output, archive, set(regions), phases)
    return dict(status="PASS", site_scores_checked=len(priorities), extracted_facilities_checked=facilities,
                facility_links_checked=links,
                unique_cross_border_facilities=border, fitting_weights_checked=len(phases["training"]),
                evaluation_episode_scores_checked=len(phases["evaluation"]),
                outage_scenarios_checked=n_scenarios, seasonal_fits_checked=8, zero_multiplier_matches_archive=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=OUTPUT)
    parser.add_argument("--archive", type=Path, default=ARCHIVE)
    parser.add_argument("--locations", type=Path, default=LOCATIONS)
    parser.add_argument("--inventory", type=Path, default=INVENTORY)
    args = parser.parse_args()
    report = verify(args.output, args.archive, args.locations, args.inventory)
    serialized = json.dumps(report, indent=2) + "\n"
    (args.output / "verification.json").write_text(serialized)
    print(serialized, end="")
