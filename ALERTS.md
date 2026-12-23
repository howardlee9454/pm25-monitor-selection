# Standalone alert experiment

`monitor_selection/pilot/alerts.py` implements a different operational decision from the coverage pilot:
choose existing monitors **and** thresholds for an alert that can run using only
the selected monitors. `monitor_selection/pilot/pilot.py`, `results/`, and `sensitivity_2/` remain the
baseline. The alert experiment retains their archived EPA AirNow source, not
validated EPA AQS data. The intended AQS downloads failed during the pilot.

## Reproduction

Use Python 3.11 or 3.12 and the existing `requirements.txt`; no extra packages or
downloads are needed after dependency installation.

```sh
python -m pip install -r requirements.txt
python -m unittest -v tests.test_alerts
python -m monitor_selection.pilot.alerts --panel data/regional_hourly.csv.gz --output runs/alerts_development
```

After freezing the development protocol, the explicit retrospective run is:

```sh
python -m monitor_selection.pilot.alerts --output runs/alerts_retrospective --include-2025
```

This runs development first, saves those results, refits on 2023–2024, and then
scores 2025. **2025 was already inspected in the pilot. It is not an untouched
confirmation dataset for the redesigned model.** Do not tune against its results.
Outputs require a new directory, preventing accidental replacement of a prior
experiment. `--budgets 3 4` and `--false-alert-budget 0.01` are the defaults.
Budgets of at least two are supported; three is primary and four is sensitivity.

## Measured results, November 9, 2026

The baseline was reproduced before implementation: every CSV in both pilot runs
matched its checked-in snapshot, and summaries matched apart from runtime.
The standalone protocol was frozen at commit `99a3dd2` before scoring 2025.
The retrospective run used Python 3.12.10, NumPy 2.3.5, and pandas 2.2.3;
its source and input hashes are in `runs/alerts_retrospective/provenance.json`.
Fifteen behavioral, search, and bundled-data tests passed.

Blocked-validation weighted timely detection was:

| Evaluation block | k=3 pooled then tune | k=3 joint | k=4 pooled then tune | k=4 joint |
| --- | ---: | ---: | ---: | ---: |
| July–December 2023 | 65.2% | 65.2% | 78.3% | 78.3% |
| January–June 2024 | 58.9% | 58.9% | 79.5% | 75.3% |
| July–December 2024 | 73.0% | 73.0% | 77.3% | 82.7% |

Joint selection has no measured advantage at the primary three-monitor budget.
At four monitors its development gain changes sign: −4.1 and +5.4 percentage
points in the latter two folds. No claim of consistent generalization follows.

The **previously inspected** 2025 retrospective period contains 102 reference
episodes. All methods use those same labels and 8,223 evaluable negative hours.
False rate below means false-alert *hours*, not a rate of distinct alerts.

| Budget | Method | Weighted timely detection | False rate | Worst single-outage detection | Maximum outage false rate |
| ---: | --- | ---: | ---: | ---: | ---: |
| 3 | Pooled then tune | 59.4% | 0.67% | 24.3% | 0.79% |
| 3 | Robust then tune | 57.3% | 0.83% | 21.6% | 0.98% |
| 3 | Joint | 59.4% | 0.67% | 24.3% | 0.79% |
| 4 | Pooled then tune | 63.5% | 0.69% | 30.9% | 0.67% |
| 4 | Robust then tune | 63.5% | 0.63% | 25.1% | 0.64% |
| 4 | Joint | 65.8% | 0.84% | 31.5% | 0.83% |

The three-monitor joint and pooled policies are identical: Liberty, Beaver
Falls, and Charleroi, each at its fitting 95th percentile, with a 2 µg/m³ excess.
The four-monitor joint policy adds Florence, again at its 95th percentile and
with a 2 µg/m³ excess. The pooled four-monitor baseline instead adds
Lawrenceville and assigns it the 97.5th percentile. Joint four-monitor timely
detection gains 2.3 percentage points while false hours increase from 57 to 69;
the worst-outage detection gain is 0.6 points. No nominal or outage evaluation
in this run violates the 1% false-hour budget. That empirical result does not
guarantee future feasibility, since only fitting periods are constrained.

The exact final joint searches took 4.48 seconds at k=3 and 5.10 seconds at k=4,
including candidate-mask construction. They visited 4,995 and 12,295 nodes,
respectively, reaching 382 and 787 feasible leaves. The possible threshold
configuration counts were 17,500 and 87,500. Tuning the pooled fixed sets took
0.12 and 0.14 seconds. Although the objective now couples selection and alert
thresholds, this seven-site instance remains easy to solve. These results do
**not** establish that a sophisticated optimization method is necessary for
the capstone; that concern remains unresolved. The original pilot's coverage
percentages measure a different, full-reference-network decision and should
not be treated as standalone alert detection rates.

## Fixed protocol

At each hour, take the median of the *available selected* readings, requiring at
least two selected monitors to report. A selected site qualifies when its
reading is strictly above its fitted percentile and at least the excess above
that median. The same site must qualify in two consecutive hours before its
trigger is active. The network alert is the union of those active triggers.
An alert stays active while qualifying readings continue; the first qualifying
hour is never credited in advance. Missing readings break persistence, and no
measurements are interpolated. Time is UTC; persistence resets at block and
calendar-year boundaries. Readings are assumed available in their nominal hour;
archive data do not support estimating reporting latency.

Each selected site independently chooses its 90th, 95th, 97.5th, or 99th fitting
percentile, or disables its trigger. Disabled sites still contribute background
readings. All sites share an excess from 0, 2, 5, or 10 µg/m³. Threshold values
remain fixed during evaluation and outages. An all-disabled policy is always
feasible. The alert function receives no reference labels or unselected readings.

Reference labels use every eligible reference site, the fitting-period 95th
percentiles, a 5 µg/m³ excess above the reference median, and two-hour persistence,
exactly as in the pilot. Reference membership and thresholds stay fixed across
all policies and outages within a fold. These are operational retrospective
labels, not proof of a pollution source, exposure, or health impact.

The objective is reciprocal-detector-weighted episode detection. A detection is
timely if an alert is active between the episode's earliest reference
confirmation and two hours afterward, inclusive and capped at episode end.
An alert already active at confirmation counts. Eventual detection uses the
same start but permits the rest of the episode. Each episode counts once;
reported delays are nonnegative hours after reference confirmation. Alert-active
hours can detect multiple reference episodes if activity spans them.

A false-alert hour is an active hour outside every reference episode when the
reference network is label-evaluable. Label evaluability requires at least half
the eligible reference sites reporting in both the current and previous hour.
Unknown reference hours are excluded from the false-rate denominator and
reported separately. The fitting constraint is at most the floor of 1% of
evaluable non-episode hours **in each fitting-year segment**. False-alert starts
are a diagnostic, not the optimization constraint. A start outside an episode
counts even if that alert later overlaps an episode. Selected-network outages
never shrink the reference denominator or remove scored episodes.

Blocks are processed independently. Episodes touching a block's first or last
hour are excluded from episode scores, but still mask non-episode hours. This
avoids rewarding artificially truncated boundary episodes and differs slightly
from the pilot's scoring sample. Blocks without scored evaluation episodes
have undefined detection metrics, represented as null; they retain false-hour
and availability metrics.

## Comparison and optimization

Three expanding-window folds fit January–June 2023, all 2023, and January
2023–June 2024, respectively. Their evaluation blocks are July–December 2023,
January–June 2024, and July–December 2024. Eligibility is recomputed from fitting
data: at least 75% reporting in each included calendar-year segment, including
partial years. All percentiles use fitting data only. The grid, objective,
budget, and tie rules are fixed before retrospective 2025 evaluation.

- **Joint:** optimize selected sites and their threshold policies together.
- **Sequential pooled:** freeze pooled pilot-greedy sites, then optimize the
  same threshold family with the same labels and false-hour budget.
- **Sequential robust:** freeze exact worst-year/single-outage pilot sites,
  then optimize the same alert policies. Both pilot selectors are refitted
  using only the fitting block and its scored reference episodes.

The joint search enumerates site sets. Each set changes the available-background
median, so its candidate trigger masks are recomputed. For each set and excess,
an exact branch-and-bound search chooses one threshold per site. Cached integer
bitsets represent timely event hits and false hours in each fitting-year segment.
The union of assigned triggers bounds false hours from below; the union of all
remaining triggers bounds achievable detection from above. Reciprocal weights
are scaled to exact integers. Ties prefer fewer false hours, then lexicographic
site IDs, excess, and percentile indices, with disabled last. No validation or
2025 outcome participates in fitting.

Sequential tuning results are reused from the same exact per-set search, so all
methods receive identical tuning effort for a given site set. Search times for
sequential methods measure tuning their fixed set; joint time includes all
sets. Search counts include internal nodes, feasible leaves, and pruning.
At k=3 there are 35 × 4 × 5³ = 17,500 possible threshold configurations; at k=4,
35 × 4 × 5⁴ = 87,500. These counts are small. Added decision coupling alone is
not evidence that a sophisticated method is needed.

For each evaluated policy, remove each selected monitor in turn for the entire
evaluation block. Recompute the surviving selected median and keep thresholds
unchanged. With fewer than two reporting survivors, no alert is emitted. Report
the minimum outage detection and maximum outage false rate separately; their
worst removed sites need not coincide. Outages are evaluated, not optimized.

## Artifacts and checks

Each run saves `provenance.json` with source/code hashes, Git state, environment,
and protocol; `fitted_policies.json`; development and full metrics; compact
`summary.csv`; explicit joint-minus-sequential `comparisons.csv`; and `search.csv`.
Each fold/budget also saves fixed reference episodes, policy parameters, episode
detections, and compressed hourly traces for normal operation and every outage.
These temporary artifacts live under ignored `runs/`.

Tests cover persistence, same-site confirmation, missing readings, block/year
boundaries, inclusive detection deadlines, unknown reference hours, false-hour
and start accounting, outage recomputation, and unavailable selected sites.
Independent Cartesian enumeration checks the exact search, including zero-budget
and tie cases. Cached masks are checked against actual alert traces. Perturbing
unselected readings leaves alerts unchanged; fitting rejects 2025 and changing
2025 data cannot change fitted policies. Bundled-data checks preserve pilot
reference extraction and verify fitting budget feasibility for all methods.
