"""Standalone selected-monitor alerts; development never fits on 2025.

All dates and persistence calculations use an unbroken hourly UTC calendar.
The fixed reference labels are retrospective; alert_trace has no reference input.
"""
from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass
from functools import lru_cache
import hashlib
import itertools
import json
import math
from pathlib import Path
import platform
import subprocess
from time import perf_counter

import numpy as np
import pandas as pd

from .pilot import episodes

QUANTILES = (.90, .95, .975, .99, None)
EXCESSES = (0., 2., 5., 10.)
EVENT_COLUMNS = ["start", "end", "confirmation", "deadline", "n_sites",
                 "weight", "detectors", "scored"]


def bits(values):
    return int.from_bytes(np.packbits(np.asarray(values, dtype=bool), bitorder="little").tobytes(), "little")


def consecutive(values, index):
    """Require the same site at both hours; reset on gaps and UTC year boundaries."""
    values = np.asarray(values, dtype=bool)
    previous = np.zeros_like(values)
    if len(index) > 1:
        adjacent = ((index[1:] - index[:-1]) == pd.Timedelta(hours=1)) & (index.year[1:] == index.year[:-1])
        previous[1:] = values[:-1] & adjacent.reshape((-1,) + (1,) * (values.ndim - 1))
    return values & previous


def load_panel(path):
    panel = pd.read_csv(path, index_col="utc", parse_dates=["utc"])
    panel.index = pd.to_datetime(panel.index, utc=True)
    if panel.index.has_duplicates or not panel.index.is_monotonic_increasing:
        raise ValueError("Panel timestamps must be unique and increasing")
    if not panel.index.equals(panel.index.floor("h")):
        raise ValueError("Panel timestamps must be hourly UTC observations")
    panel = panel.apply(pd.to_numeric, errors="raise")
    if np.isinf(panel.to_numpy()).any():
        raise ValueError("Infinite concentrations are invalid")
    calendar = pd.date_range("2023-01-01", "2026-01-01", freq="h", inclusive="left", tz="UTC")
    return panel.where(panel >= 0).reindex(calendar)


def eligible_sites(training):
    coverage = training.notna().groupby(training.index.year).mean()
    return sorted(coverage.columns[(coverage >= .75).all(axis=0)])


@dataclass
class Reference:
    index: pd.DatetimeIndex
    events: pd.DataFrame
    evaluable: np.ndarray
    in_episode: np.ndarray

    @property
    def negatives(self):
        return self.evaluable & ~self.in_episode

    def event_masks(self, timely=True):
        return [bits((self.index >= e.confirmation) &
                     (self.index <= (e.deadline if timely else e.end)))
                for e in self.events.itertuples() if e.scored]


def make_reference(hourly, reference_thresholds):
    """Use the pilot's event extraction, independently in each calendar-year block.

    Boundary events still mask negative hours but are excluded from episode scores.
    The first hour of each block is not label-evaluable for a two-hour rule.
    """
    records = []
    enough = hourly.notna().sum(axis=1).to_numpy() >= math.ceil(hourly.shape[1] / 2)
    evaluable = consecutive(enough, hourly.index)
    in_episode = np.zeros(len(hourly), dtype=bool)
    for _, block in hourly.groupby(hourly.index.year):
        found = episodes(block, reference_thresholds, excess=5, duration=2)
        for e in found.itertuples():
            start, end = pd.Timestamp(e.start_utc), pd.Timestamp(e.end_utc)
            confirmation = start + pd.Timedelta(hours=min(map(int, e.confirmation_offsets_h.split(";"))))
            in_episode |= (hourly.index >= start) & (hourly.index <= end)
            records.append(dict(start=start, end=end, confirmation=confirmation,
                                deadline=min(end, confirmation + pd.Timedelta(hours=2)),
                                n_sites=e.n_sites, weight=e.weight, detectors=e.detectors,
                                scored=start > block.index[0] and end < block.index[-1]))
    return Reference(hourly.index, pd.DataFrame(records, columns=EVENT_COLUMNS), evaluable, in_episode)


@dataclass(frozen=True)
class Policy:
    sites: tuple[str, ...]
    quantile_indices: tuple[int, ...]
    thresholds: tuple[float | None, ...]
    excess: float

    def ordering(self):
        return self.sites, self.excess, self.quantile_indices


def qualifying_masks(selected, thresholds, excess):
    """Only selected readings enter the background; disabled sites still contribute."""
    background = selected.median(axis=1)
    available = selected.notna().sum(axis=1).to_numpy() >= 2
    high = selected.gt(np.asarray([np.inf if q is None else q for q in thresholds]))
    high &= selected.sub(background, axis=0).ge(excess)
    high.loc[~available, :] = False
    return consecutive(high.to_numpy(), selected.index), available


def alert_trace(hourly, policy, lost_site=None):
    sites = [s for s in policy.sites if s != lost_site]
    selected = hourly.loc[:, sites]
    thresholds = [t for s, t in zip(policy.sites, policy.thresholds) if s != lost_site]
    confirmed, available = qualifying_masks(selected, thresholds, policy.excess)
    return confirmed.any(axis=1), available


@dataclass(frozen=True)
class Option:
    false_bits: tuple[int, ...]
    hits: int


def policy_options(training, sites, excess, threshold_table, reference):
    negative_masks = [bits(reference.negatives & (training.index.year == year))
                      for year in sorted(set(training.index.year))]
    event_masks = reference.event_masks()
    by_site = []
    selected = training.loc[:, list(sites)]
    available = selected.notna().sum(axis=1).to_numpy() >= 2
    contrast = selected.sub(selected.median(axis=1), axis=0).ge(excess).to_numpy()
    values = selected.to_numpy()
    for j, site in enumerate(sites):
        choices = []
        for qi in range(len(QUANTILES)):
            threshold = threshold_table.loc[qi, site] if qi < 4 else np.inf
            high = (values[:, j] > threshold) & contrast[:, j] & available
            mask = bits(consecutive(high, training.index))
            choices.append(Option(tuple(mask & neg for neg in negative_masks),
                                  sum(1 << i for i, event in enumerate(event_masks) if mask & event)))
        by_site.append(choices)
    return by_site


def search_policies(options, weights, caps, exhaustive=False):
    """Exact categorical search; returns score, false hours, choices and work counts.

    For a fixed set/background/excess, selecting more trigger masks can only add
    false hours. The union of all remaining masks bounds achievable event hits.
    Integer event weights preserve exact objective ties.
    """
    stats = dict(nodes=0, leaves=0, false_prunes=0, bound_prunes=0,
                 possible_leaves=math.prod(map(len, options)))

    @lru_cache(maxsize=None)
    def score(hits):
        return sum(w for i, w in enumerate(weights) if hits & (1 << i))

    suffix = [0] * (len(options) + 1)
    for i in range(len(options) - 1, -1, -1):
        suffix[i] = suffix[i + 1]
        for opt in options[i]:
            suffix[i] |= opt.hits
    best = None

    def visit(depth, hits, false, choices):
        nonlocal best
        stats["nodes"] += 1
        counts = tuple(mask.bit_count() for mask in false)
        if any(n > cap for n, cap in zip(counts, caps)):
            stats["false_prunes"] += 1
            return
        if not exhaustive and best is not None and score(hits | suffix[depth]) < best[0]:
            stats["bound_prunes"] += 1
            return
        if depth == len(options):
            stats["leaves"] += 1
            candidate = (score(hits), sum(counts), choices)
            if best is None or (-candidate[0], candidate[1], candidate[2]) < (-best[0], best[1], best[2]):
                best = candidate
            return
        for qi, opt in enumerate(options[depth]):
            visit(depth + 1, hits | opt.hits,
                  tuple(a | b for a, b in zip(false, opt.false_bits)), choices + (qi,))

    visit(0, 0, (0,) * len(caps), ())
    return best, stats


def pilot_selections(reference, sites, k):
    """Reproduce pooled greedy and exact year/outage pilot objectives on fit labels."""
    events = reference.events.loc[reference.events.scored]
    years = sorted(set(reference.index.year))

    def coverage(selected, year=None):
        use = events if year is None else events.loc[events.start.dt.year == year]
        if use.empty:
            return 0.
        return sum(e.weight for e in use.itertuples() if set(e.detectors.split(";")) & selected) / use.weight.sum()

    def robust(selected):
        return min(coverage(selected - {s}, year) for s in selected for year in years)

    greedy = set()
    for _ in range(k):
        greedy.add(max((s for s in sites if s not in greedy), key=lambda s: coverage(greedy | {s})))
    robust_set = max(itertools.combinations(sites, k),
                     key=lambda ss: (robust(set(ss)), coverage(set(ss))))
    return {"sequential_pooled": tuple(sorted(greedy)), "sequential_robust": robust_set}


def fit(training, k, false_budget=.01):
    """Fit solely on the supplied development prefix; no access to future rows."""
    if training.empty or training.index.max() >= pd.Timestamp("2025-01-01", tz="UTC"):
        raise ValueError("Fitting requires nonempty data strictly before 2025")
    sites = eligible_sites(training)
    if len(sites) < k:
        raise ValueError(f"Budget {k} exceeds {len(sites)} eligible monitors")
    training = training[sites]
    reference = make_reference(training, training.quantile(.95))
    if not reference.events.scored.any():
        raise ValueError("No scored fitting episodes")
    table = training.quantile(list(QUANTILES[:-1])).reset_index(drop=True)
    caps = [math.floor(false_budget * np.sum(reference.negatives & (training.index.year == year)) + 1e-12)
            for year in sorted(set(training.index.year))]
    # LCM scales reciprocal detector weights exactly, including changes in network size.
    scale = math.lcm(*range(1, len(sites) + 1))
    weights = [scale // int(n) for n in reference.events.loc[reference.events.scored, "n_sites"]]
    sequential = pilot_selections(reference, sites, k)
    fixed_results = {}
    joint = None
    total = dict(nodes=0, leaves=0, false_prunes=0, bound_prunes=0, possible_leaves=0)
    started = perf_counter()
    for subset in itertools.combinations(sites, k):
        best_subset = None
        subset_started = perf_counter()
        subset_stats = dict.fromkeys(total, 0)
        for excess in EXCESSES:
            options = policy_options(training, subset, excess, table, reference)
            optimum, stats = search_policies(options, weights, caps)
            for name, value in stats.items():
                total[name] += value
                subset_stats[name] += value
            score, false_hours, choices = optimum
            thresholds = tuple(None if qi == 4 else float(table.loc[qi, s]) for s, qi in zip(subset, choices))
            policy = Policy(subset, choices, thresholds, excess)
            candidate = (policy, score, false_hours)
            key = lambda item: (-item[1], item[2], item[0].ordering())
            if best_subset is None or key(candidate) < key(best_subset):
                best_subset = candidate
        if joint is None or key(best_subset) < key(joint):
            joint = best_subset
        for name, selected in sequential.items():
            if subset == selected:
                fixed_results[name] = (best_subset, dict(subset_stats, seconds=perf_counter() - subset_started))
    fixed_results["joint"] = (joint, dict(total, seconds=perf_counter() - started))
    policies, metadata = {}, {}
    for name, ((policy, score, false_hours), stats) in fixed_results.items():
        policies[name] = policy
        metadata[name] = dict(weighted_timely_detection=score / sum(weights),
                              false_alert_hours=false_hours, search=stats)
    assert all(joint[1] >= result[0][1] for result in fixed_results.values())
    return policies, dict(eligible_sites=sites, fit_start=training.index.min().isoformat(),
                          fit_end=training.index.max().isoformat(), false_hour_caps=caps,
                          reference_thresholds=training.quantile(.95).to_dict(), methods=metadata)


def evaluate(hourly, policy, reference, false_budget=.01, lost_site=None):
    active, available = alert_trace(hourly, policy, lost_site)
    false = active & reference.negatives
    starts = active & ~np.r_[False, active[:-1]]
    # An active trace at a new UTC-year block starts a separate alert.
    starts |= active & np.r_[True, hourly.index.year[1:] != hourly.index.year[:-1]]
    rows = []
    for event_id, e in enumerate(reference.events.itertuples()):
        if not e.scored:
            continue
        window = (hourly.index >= e.confirmation) & (hourly.index <= e.end)
        detections = hourly.index[active & window]
        detected = len(detections) > 0
        first = detections[0] if detected else pd.NaT
        rows.append(dict(event_id=event_id, start=e.start, end=e.end, confirmation=e.confirmation,
                         deadline=e.deadline, weight=e.weight, detected=detected,
                         timely=detected and first <= e.deadline, first_detection=first,
                         delay_hours=float((first - e.confirmation) / pd.Timedelta(hours=1)) if detected else None))
    detail = pd.DataFrame(rows, columns=["event_id", "start", "end", "confirmation", "deadline", "weight",
                                       "detected", "timely", "first_detection", "delay_hours"])
    total_weight = detail.weight.sum()
    negative_hours = int(reference.negatives.sum())
    per_year = []
    for year in sorted(set(hourly.index.year)):
        use = hourly.index.year == year
        n, count = int(np.sum(reference.negatives & use)), int(np.sum(false & use))
        per_year.append(dict(year=int(year), negative_hours=n, false_alert_hours=count,
                             false_alert_rate=count / n if n else None,
                             budget_violated=count > math.floor(false_budget * n + 1e-12)))
    metrics = dict(episodes=len(detail), weighted_timely_detection=float(detail.loc[detail.timely, "weight"].sum() / total_weight) if total_weight else None,
                   weighted_eventual_detection=float(detail.loc[detail.detected, "weight"].sum() / total_weight) if total_weight else None,
                   unweighted_timely_detection=float(detail.timely.mean()) if len(detail) else None,
                   median_detection_delay_hours=float(detail.delay_hours.median()) if detail.detected.any() else None,
                   false_alert_hours=int(false.sum()), negative_hours=negative_hours,
                   false_alert_rate=float(false.sum() / negative_hours) if negative_hours else None,
                   false_alert_starts=int(np.sum(starts & reference.negatives)),
                   alert_hours=int(active.sum()), alert_hours_label_unknown=int(np.sum(active & ~reference.evaluable)),
                   unavailable_hours=int(np.sum(~available)), reference_unavailable_hours=int(np.sum(~reference.evaluable)),
                   boundary_episodes_excluded=int(np.sum(~reference.events.scored)),
                   budget_violated=any(x["budget_violated"] for x in per_year), per_year=per_year)
    trace = pd.DataFrame(dict(alert=active, selected_available=available, reference_evaluable=reference.evaluable,
                              reference_episode=reference.in_episode, false_alert=false, alert_start=starts), index=hourly.index)
    trace.index.name = "utc"
    return metrics, detail, trace


def serialize_policy(policy):
    data = asdict(policy)
    data["percentiles"] = [None if QUANTILES[i] is None else 100 * QUANTILES[i] for i in policy.quantile_indices]
    return data


def write_json(path, value):
    path.write_text(json.dumps(value, indent=2, allow_nan=False) + "\n")


FOLDS = (("fold_1", "2023-07-01", "2024-01-01"),
         ("fold_2", "2024-01-01", "2024-07-01"),
         ("fold_3", "2024-07-01", "2025-01-01"))


def run_stage(panel, output, stage, cutoff, end, budgets, false_budget):
    cutoff, end = pd.Timestamp(cutoff, tz="UTC"), pd.Timestamp(end, tz="UTC")
    training = panel.loc[panel.index < cutoff]
    evaluation = panel.loc[(panel.index >= cutoff) & (panel.index < end)]
    records, saved = [], {}
    for k in budgets:
        policies, fit_info = fit(training, k, false_budget)
        target = output / stage / f"k{k}"
        target.mkdir(parents=True, exist_ok=True)
        write_json(target / "policies.json", dict(fitting=fit_info, policies={m: serialize_policy(p) for m, p in policies.items()}))
        saved[str(k)] = dict(fitting=fit_info, policies={m: serialize_policy(p) for m, p in policies.items()})
        reference = make_reference(evaluation[fit_info["eligible_sites"]], pd.Series(fit_info["reference_thresholds"]))
        reference.events.to_csv(target / "reference_episodes.csv", index=False)
        for method, policy in policies.items():
            scenarios = [("none", None)] + [(site, site) for site in policy.sites]
            method_dir = target / method
            method_dir.mkdir(exist_ok=True)
            for scenario, lost in scenarios:
                metrics, detail, trace = evaluate(evaluation, policy, reference, false_budget, lost)
                record = dict(stage=stage, k=k, method=method, outage=scenario, **metrics)
                records.append(record)
                detail.to_csv(method_dir / f"episodes_{scenario}.csv", index=False)
                trace.to_csv(method_dir / f"hourly_{scenario}.csv.gz", compression="gzip")
    return records, saved


def summary_table(records):
    rows = []
    for (stage, k, method), group in pd.DataFrame(records).groupby(["stage", "k", "method"], sort=False):
        normal = group.loc[group.outage == "none"].iloc[0]
        outages = group.loc[group.outage != "none"]
        rows.append(dict(stage=stage, k=int(k), method=method,
                         timely=normal.weighted_timely_detection, false_rate=normal.false_alert_rate,
                         budget_violated=bool(normal.budget_violated),
                         worst_outage_timely=outages.weighted_timely_detection.min(),
                         worst_outage_false_rate=outages.false_alert_rate.max()))
    return pd.DataFrame(rows)


def run(panel_path, output, budgets=(3, 4), false_budget=.01, include_2025=False):
    """Default is development only; --include-2025 explicitly runs the frozen protocol."""
    if not 0 <= false_budget <= 1 or not budgets or any(k < 2 for k in budgets):
        raise ValueError("False budget must be in [0,1], and monitor budgets must be >= 2")
    if output.exists() and any(output.iterdir()):
        raise ValueError("Use a new output directory to preserve previous experiments")
    panel = load_panel(panel_path)
    output.mkdir(parents=True, exist_ok=True)
    try:
        commit = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
        dirty = bool(subprocess.check_output(["git", "status", "--porcelain"], text=True).strip())
    except (OSError, subprocess.CalledProcessError):
        commit, dirty = None, None
    provenance = dict(panel_sha256=hashlib.sha256(panel_path.read_bytes()).hexdigest(),
                      code_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
                      git_commit=commit, git_dirty=dirty, python=platform.python_version(),
                      numpy=np.__version__, pandas=pd.__version__, monitor_budgets=list(budgets),
                      false_alert_budget=false_budget, quantiles=QUANTILES, excesses=EXCESSES,
                      source="Archived EPA AirNow via USFS AirFire; intended AQS downloads failed during pilot",
                      disclosure="2025 was inspected in the pilot; it is not an untouched confirmation dataset for this extension",
                      reference="Operational retrospective full-network labels, not proof of source or exposure",
                      protocol="Three expanding-window folds; frozen grid and scoring; no threshold recalibration on evaluation",
                      include_2025=include_2025)
    write_json(output / "provenance.json", provenance)
    records, fitted = [], {}
    for stage, cutoff, end in FOLDS:
        started = perf_counter()
        rows, policies = run_stage(panel, output, stage, cutoff, end, budgets, false_budget)
        records.extend(rows)
        fitted[stage] = policies
        print(f"{stage} completed in {perf_counter() - started:.2f}s", flush=True)
    # Write development results before any final evaluation is computed.
    write_json(output / "development_metrics.json", records)
    summary_table(records).to_csv(output / "development_summary.csv", index=False)
    if include_2025:
        rows, policies = run_stage(panel, output, "retrospective_2025", "2025-01-01", "2026-01-01", budgets, false_budget)
        records.extend(rows)
        fitted["retrospective_2025"] = policies
    write_json(output / "metrics.json", records)
    write_json(output / "fitted_policies.json", fitted)
    summary = summary_table(records)
    summary.to_csv(output / "summary.csv", index=False)
    comparisons, searches = [], []
    for stage, stage_policies in fitted.items():
        for k, saved in stage_policies.items():
            values = summary.loc[(summary.stage == stage) & (summary.k == int(k))].set_index("method")
            for baseline in ("sequential_pooled", "sequential_robust"):
                comparisons.append(dict(stage=stage, k=int(k), baseline=baseline,
                                         fitting_timely_gain=saved["fitting"]["methods"]["joint"]["weighted_timely_detection"] - saved["fitting"]["methods"][baseline]["weighted_timely_detection"],
                                         evaluation_timely_gain=values.loc["joint", "timely"] - values.loc[baseline, "timely"],
                                         evaluation_false_rate_change=values.loc["joint", "false_rate"] - values.loc[baseline, "false_rate"],
                                         worst_outage_timely_gain=values.loc["joint", "worst_outage_timely"] - values.loc[baseline, "worst_outage_timely"]))
            for method, info in saved["fitting"]["methods"].items():
                searches.append(dict(stage=stage, k=int(k), method=method, **info["search"]))
    pd.DataFrame(comparisons).to_csv(output / "comparisons.csv", index=False)
    pd.DataFrame(searches).to_csv(output / "search.csv", index=False)
    print(summary.to_string(index=False))
    return records


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--panel", type=Path, default=Path("data/regional_hourly.csv.gz"))
    parser.add_argument("--output", type=Path, default=Path("runs/alerts_development"))
    parser.add_argument("--budgets", type=int, nargs="+", default=[3, 4])
    parser.add_argument("--false-alert-budget", type=float, default=.01)
    parser.add_argument("--include-2025", action="store_true", help="Evaluate the frozen protocol on previously inspected 2025 after development")
    args = parser.parse_args()
    run(args.panel, args.output, tuple(args.budgets), args.false_alert_budget, args.include_2025)
