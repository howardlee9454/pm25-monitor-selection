"""Retrospective selection of PM2.5 sites under year and outage scenarios."""
from __future__ import annotations

import argparse
from collections import Counter
import itertools
import json
from pathlib import Path
from time import perf_counter

import numpy as np
import pandas as pd

YEARS = (2023, 2024, 2025)
COUNTIES = {"003", "005", "007", "051", "125", "129"}


def load_regional(data: Path):
    """Read local EPA AirData hourly 88101 ZIPs into a regional site panel."""
    columns = ["State Code", "County Code", "Site Num", "Date GMT", "Time GMT",
               "Sample Measurement", "Method Code", "Latitude", "Longitude"]
    frames = []
    for y in YEARS:
        path = data / f"hourly_88101_{y}.zip"
        for raw in pd.read_csv(path, usecols=columns, chunksize=250_000,
                               dtype={"State Code": str, "County Code": str, "Site Num": str}):
            use = (raw["State Code"].str.zfill(2).eq("42") &
                   raw["County Code"].str.zfill(3).isin(COUNTIES) &
                   ~raw["Method Code"].isin((236, 238)) &
                   raw["Sample Measurement"].ge(0))
            if use.any():
                frames.append(raw.loc[use].copy())
    raw = pd.concat(frames, ignore_index=True)
    raw["site"] = ("42-" + raw["County Code"].str.zfill(3) + "-" + raw["Site Num"].str.zfill(4))
    raw["utc"] = pd.to_datetime(raw["Date GMT"] + " " + raw["Time GMT"], utc=True)
    locations = raw.groupby("site")[["Latitude", "Longitude"]].median().rename(
        columns={"Latitude": "lat", "Longitude": "lon"})
    return raw.groupby(["utc", "site"])["Sample Measurement"].median().unstack(), locations


def calendar(panel, year):
    start = pd.Timestamp(f"{year}-01-01", tz="UTC")
    end = pd.Timestamp(f"{year + 1}-01-01", tz="UTC")
    return panel.reindex(pd.date_range(start, end, freq="h", inclusive="left"))


def episodes(hourly, quantile, excess=5, duration=2):
    """Keep event labels fixed for all subsets and outage scenarios."""
    reference = hourly.median(axis=1)
    enough = hourly.notna().sum(axis=1) >= (hourly.shape[1] + 1) // 2
    high = hourly.gt(quantile) & hourly.sub(reference, axis=0).ge(excess)
    high.loc[~enough] = False
    confirmed = high.copy()
    persistent = high.copy()
    for s in hourly:
        a = high[s]
        run = a.ne(a.shift(fill_value=False)).cumsum()
        confirmed[s] = a & (a.groupby(run).cumsum() >= duration)
        persistent[s] = a & (a.groupby(run).transform("sum") >= duration)
    active = persistent.any(axis=1)
    group = active.ne(active.shift(fill_value=False)).cumsum()
    records = []
    for _, alarm in confirmed.loc[active].groupby(group[active]):
        times = {s: alarm.index[alarm[s]][0] for s in hourly if alarm[s].any()}
        if not times:
            raise AssertionError("Episode without a confirmed alarm")
        records.append(dict(start_utc=alarm.index[0].isoformat(), end_utc=alarm.index[-1].isoformat(),
                            hours=len(alarm), n_sites=len(times), weight=1 / len(times),
                            detectors=";".join(times),
                            confirmation_offsets_h=";".join(str(int((t - alarm.index[0]) / pd.Timedelta(hours=1)))
                                                            for t in times.values())))
    return pd.DataFrame(records)


def subset_tables(events, sites, max_budget):
    """Precompute coverage on every subset up to max_budget."""
    codes = {s: 1 << i for i, s in enumerate(sites)}
    items = [(sum(codes[s] for s in d.split(";")), w) for d, w in
             zip(events.detectors, events.weight)]
    hits = np.array([m for m, _ in items], dtype=np.int64)
    weights = np.array([w for _, w in items])
    subsets = [sum(codes[s] for s in subset) for k in range(max_budget + 1)
               for subset in itertools.combinations(sites, k)]
    return {m: (float(weights[(hits & m) != 0].sum() / weights.sum()),
                float(np.mean((hits & m) != 0))) for m in subsets}


def analyze(panel, coords, output, excess=5, q=.95, duration=2, max_budget=7):
    hourly = {y: calendar(panel, y) for y in YEARS}
    coverage = pd.DataFrame({y: x.notna().mean() for y, x in hourly.items()})
    sites = sorted(coverage.index[(coverage[[2023, 2024]] >= .75).all(axis=1)])
    if len(sites) < 3:
        raise ValueError(f"Only {len(sites)} sites have 75% coverage in both training years")
    training = pd.concat([hourly[y][sites] for y in YEARS[:2]])
    threshold = training.quantile(q)
    yearly = {y: episodes(x[sites], threshold, excess, duration) for y, x in hourly.items()}
    if any(e.empty for e in yearly.values()):
        raise ValueError("An annual scenario has no episodes")
    pooled = pd.concat([yearly[y] for y in YEARS[:2]], ignore_index=True)
    k_max = min(max_budget, len(sites))
    if len(sites) > 20:
        raise ValueError("Exact pilot is intended for at most 20 sites")
    start = perf_counter()
    scores = {y: subset_tables(e, sites, k_max) for y, e in
              {**yearly, "pooled": pooled}.items()}
    weights = lambda y, m: scores[y][m][0]
    bits = [1 << i for i in range(len(sites))]
    parts = lambda m: [b for b in bits if m & b]
    decode = lambda m: ";".join(s for s, b in zip(sites, bits) if m & b)
    survivors = lambda m: [m ^ b for b in parts(m)] if m else [0]
    worst_year = lambda m: min(weights(y, m) for y in YEARS[:2])
    train_robust = lambda m: min(worst_year(s) for s in survivors(m))
    test_robust = lambda m: min(weights(2025, s) for s in survivors(m))
    groups = {k: [m for m in scores["pooled"] if m.bit_count() == k] for k in range(1, k_max+1)}
    precompute_seconds = perf_counter() - start
    records = []
    greedy = robust_greedy = 0
    best = lambda ms, key: max(ms, key=key)
    individual = sorted(bits, key=lambda b: weights("pooled", b), reverse=True)
    mean_rank = [bits[sites.index(s)] for s in training.mean().sort_values(ascending=False, kind="stable").index]
    for k, ms in groups.items():
        greedy |= best([b for b in bits if not b & greedy], lambda b: weights("pooled", greedy | b))
        robust_greedy |= best([b for b in bits if not b & robust_greedy],
                              lambda b: (train_robust(robust_greedy | b),
                                         weights("pooled", robust_greedy | b)))
        pooled_best = best(ms, lambda m: (weights("pooled", m), train_robust(m)))
        year_best = best(ms, lambda m: (worst_year(m), weights("pooled", m)))
        robust_best = best(ms, lambda m: (train_robust(m), weights("pooled", m)))
        choices = {"greedy": greedy, "pooled_exact": pooled_best, "year_exact": year_best,
                   "year_outage_exact": robust_best, "year_outage_greedy": robust_greedy, "top_individual": sum(individual[:k]),
                   "high_mean": sum(mean_rank[:k])}
        for name, m in choices.items():
            records.append(dict(k=k, method=name, sites=decode(m),
                                train_pooled=weights("pooled", m), train_2023=weights(2023, m),
                                train_2024=weights(2024, m), train_worst_year=worst_year(m),
                                train_worst_year_outage=train_robust(m), test_coverage=weights(2025, m),
                                test_unweighted=scores[2025][m][1], test_worst_outage=test_robust(m),
                                test_worst_lost_site=(decode(m ^ min(survivors(m), key=lambda s: weights(2025, s))))))
        records.append(dict(k=k, method="uniform_random_mean", sites="",
                            train_pooled=np.mean([weights("pooled", m) for m in ms]),
                            train_2023=np.mean([weights(2023, m) for m in ms]),
                            train_2024=np.mean([weights(2024, m) for m in ms]),
                            train_worst_year=np.mean([worst_year(m) for m in ms]),
                            train_worst_year_outage=np.mean([train_robust(m) for m in ms]),
                            test_coverage=np.mean([weights(2025, m) for m in ms]),
                            test_unweighted=np.mean([scores[2025][m][1] for m in ms]),
                            test_worst_outage=np.mean([test_robust(m) for m in ms])))
    output.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(records).to_csv(output / "comparison.csv", index=False)
    for y, e in yearly.items():
        e.to_csv(output / f"episodes_{y}.csv", index=False)
    coverage.join(coords).assign(selected_candidate=coverage.index.isin(sites),
                                 training_quantile=threshold).to_csv(output / "sites.csv")
    summary = dict(excess=excess, quantile=q, duration=duration, sites=sites,
                   episodes={y: len(e) for y, e in yearly.items()},
                   overlap={y: dict(sorted(Counter(e.n_sites).items())) for y, e in yearly.items()},
                   staggered_confirmations={y: sum(len(set(x.split(";"))) > 1 for x in e.confirmation_offsets_h)
                                            for y, e in yearly.items()},
                   median_episode_hours={y: float(e.hours.median()) for y, e in yearly.items()},
                   subsets_per_budget={k: len(ms) for k, ms in groups.items()},
                   coverage_table_seconds=precompute_seconds, analysis_seconds=perf_counter() - start)
    (output / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, default=Path("data"))
    parser.add_argument("--panel", type=Path, help="Use a bundled regional panel instead of EPA AirData ZIP files")
    parser.add_argument("--output", type=Path, default=Path("results"))
    parser.add_argument("--excess", type=float, default=5)
    parser.add_argument("--quantile", type=float, default=.95)
    parser.add_argument("--duration", type=int, default=2)
    parser.add_argument("--max-budget", type=int, default=7)
    args = parser.parse_args()
    if args.panel:
        panel = pd.read_csv(args.panel, index_col="utc", parse_dates=["utc"])
        coords = pd.read_csv(args.panel.with_name("locations.csv"), index_col="site")
    else:
        panel, coords = load_regional(args.data_dir)
        panel.to_csv(args.data_dir / "regional_hourly.csv.gz")
        coords.to_csv(args.data_dir / "locations.csv")
    analyze(panel, coords, args.output, args.excess, args.quantile, args.duration, args.max_budget)
