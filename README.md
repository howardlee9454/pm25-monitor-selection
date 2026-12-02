# Pennsylvania PM₂.₅ monitor selection

## Final report analysis

The [report exhibits](report/README.md) are ready for drafting, with two print-size
figures, CSV and LaTeX tables, captions, and a single generation command. The
[folder audit](report/CLEANUP.md) identifies earlier datasets and lists optional
deletions for review.

The completed CMU 18-660 experiments are in [report_analysis](report_analysis/README.md).
The final comparison uses the same 20 candidate monitors and frozen 2020–2024
training labels. With standard weights and nine active monitors, greedy
selected exactly the same sites as the certified statewide MILP for the fixed
roster and each of the four seasonal rosters. That result applies to the
statewide coverage objective on this dataset.

| Seasonal objective | Training weights | Statewide online | Worst regional outage | Priority episodes caught |
| --- | --- | ---: | ---: | ---: |
| Statewide | Standard | 56.47% | 11.85% | 28/33 |
| Statewide | Industrial | 56.47% | 9.83% | 32/33 |
| Outage-aware | Standard | 48.80% | 17.55% | 33/33 |
| Outage-aware | Industrial | 51.34% | 28.96% | 33/33 |

All four rows score the same 259 episodes with the original reciprocal detector
weights. Priority detections are raw counts. Industrial weighting uses a
multiplier of one in fitting. The original HiGHS MILP certified all four
seasonal rosters for the combined outage-aware industrial arm. The project
had already inspected 2025, so these scores are retrospective.

The package also contains the monitor-budget and industrial-multiplier sweeps,
cyclic seasonal replacement caps, and sensitivity to the episode-definition
percentile. The separate chronology showed improved worst-outage coverage with
rotation in five of six year-by-objective comparisons across 2023–2025. The
historical folds used 22, 20, and 20 eligible sites, respectively.

### Reproduce the report analysis

From the repository root with Python 3.12, use these commands to write regenerated
outputs to a fresh directory under `runs/`.

```sh
mkdir -p runs
cd report_analysis
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
export PM25_REPORT_OUTPUT_DIR="$(mktemp -d ../runs/report_analysis_reproduction.XXXXXX)"
.venv/bin/python report.py
.venv/bin/python experiments.py
.venv/bin/python verify_combined.py
.venv/bin/python sensitivity.py
```

Use [Findings.md](report_analysis/Findings.md) for the summary,
[matched_algorithms.csv](report_analysis/outputs/matched_algorithms.csv) for
the matched baseline, and [experiments.csv](report_analysis/outputs/experiments.csv)
for the four-way table and both sweeps. In that table, select `k=9`,
`schedule=seasonal`, and multipliers `0` and `1`. Use
[rotation_by_year.pdf](report_analysis/outputs/rotation_by_year.pdf),
[budget_sweep.pdf](report_analysis/outputs/budget_sweep.pdf), and
[industrial_rosters.pdf](report_analysis/outputs/industrial_rosters.pdf) for
report figures. The supplied [coverage_2025.pdf](report_analysis/outputs/coverage_2025.pdf)
covers the original comparisons and omits the combined model. See the
[report package guide](report_analysis/README.md) for the remaining tables,
data provenance, and reproduction checks.

The next milestone is the written report and related-work review.

## Earlier pilot and statewide experiments

Year and outage robustness changed the useful monitor choices in the
Southwest Pennsylvania pilot. Robust greedy matched the exact optimum at
every tested budget.

The standalone alert prototype is on `research/standalone-alerts`. See
[ALERTS.md](ALERTS.md) for its selected-only rule, joint-versus-sequential
optimization, blocked validation, outage evaluation, and reproduction commands.
The pilot code and saved results below are preserved.
The extension finds no joint-selection gain at three monitors and mixed blocked
validation at four. Its previously inspected 2025 evaluation improves timely
detection from 63.5% to 65.8% at four monitors, within a 1% false-hour budget;
exact optimization still takes only seconds. Full results and limitations are
in [ALERTS.md](ALERTS.md#measured-results-november-9-2026).

The statewide research question and decision priorities are finalized in
[STATEWIDE_RESEARCH.md](STATEWIDE_RESEARCH.md). The original statewide study
maximized regional/year coverage under single-monitor outages while retaining
at least 90% of optimal pooled training coverage. [STATEWIDE_LABELS.md](STATEWIDE_LABELS.md)
defines the West, Central, and East reference areas, episode rules, support
checks, and the 2023–2024 label audit. The first statewide fitting and 2025
evaluations below used a 30-site panel.

## First statewide fitting comparison (k=9)

This experiment reads the existing audited `episodes.csv`, `sites.csv`,
`support.csv`, and `reference_hours.csv` under
`runs/statewide_reference_audit/full_training/`. It checks for 30 eligible
monitors, 786 scored episodes, and all six supported region-year groups. It
uses the recorded weights and fixed denominators without regenerating labels.
It performs no greedy benchmark, later-block evaluation, or 2025 evaluation.

Both models use exactly nine binary site choices. Continuous episode variables
are constrained to equal the logical OR of their selected, online detectors.
The pooled model maximizes total normalized weighted coverage. The robust model
maximizes minimum normalized regional/year coverage over every candidate-site
outage and no outage, with pooled online coverage at least 90% of the certified
pooled optimum. Removing an unselected site leaves coverage unchanged.

SciPy 1.16.3's HiGHS backend solves the MILPs with zero relative gap requested
and 1e-9 MIP/primal/dual feasibility tolerances. Exactness is numerical, under
those tolerances. Secondary solves maximize pooled coverage at the optimal
robust value, then prefer the lexicographically smallest sorted site list via
sequential binary objectives. Pooled ties use the same site-ID rule. The time
limit is per solve phase; reported total solver runtime includes tie-breaking.

The November 26, 2026 run produced:

| Network | Pooled coverage | Worst region/year single-outage coverage | Worst region/year | Failed site | Total solver time | Status / gap |
| --- | ---: | ---: | --- | --- | ---: | --- |
| Pooled optimum | 60.6734% | 16.7331% | West / 2024 | 42-003-0064 | 0.259 s | Optimal / 0% |
| Outage-robust optimum | 56.4797% | 21.8016% | West / 2023 | 42-003-0064 | 26.775 s | Optimal / 0% |

The certified pooled optimum P* is 60.67335942095342%, so its 90% floor is
54.60602347885808%. The robust network retains 93.0881% of P*. Its worst outage
coverage increases by 5.0685 percentage points while pooled coverage decreases
by 4.1937 points. Primary optimization took 0.019 s for pooled and 6.324 s for
robust; the remaining time is tie-breaking. This is a fitting comparison, with
no claim about performance on future data or a need for a new algorithm.

From the repository root, create an environment, install pinned dependencies,
and reproduce into a new output directory:

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python statewide_compare.py --input-dir runs/statewide_reference_audit/full_training --output runs/statewide_k9_reproduction --budget 9 --retention 0.90 --time-limit 300
.venv/bin/python verify_statewide_comparison.py --input-dir runs/statewide_reference_audit/full_training --output runs/statewide_k9_reproduction
.venv/bin/python -m unittest -v test_statewide_compare test_statewide_labels test_alerts
```

Measured artifacts are in `runs/statewide_k9_20261126/`: the two-row
`results.csv` includes complete selected IDs, scores, worst-case identity,
runtime, status, bounds, and gap; `scenario_coverage.csv` contains 372 scenario
rows; solver certificates and provenance are JSON. The standalone verifier
uses only standard-library CSV parsing, set intersections, and `math.fsum`,
independently reloading the audited labels. All reported coverage metrics,
budgets, the floor, and solver objectives agree within 2.3e-16. All 24 existing
tests and eight new tests pass; small-network MILPs are also checked against
exhaustive enumeration, and altered results are rejected by the verifier.

If a later run times out before certifying P*, its floor is explicitly labeled
incumbent-relative, with the pooled bound and a conservative retention guarantee.
It must not be presented as the intended robust optimum under 90% of true P*.
The input audit files are local ignored artifacts, so independent reviewers
need the supplied review bundle or those exact CSVs, not just a source checkout.

## Chronological statewide validation (k=9)

Three expanding windows fit both nine-monitor networks with a separate certified
90%-of-optimum pooled floor for each fitting window. Eligibility and the 95th
percentile thresholds come from fitting data. The subsequent six-month block
uses the frozen reference sites and thresholds for both networks and all outages.

| Evaluation block | Pooled network worst outage | Robust network worst outage | Robust minus pooled | Evaluation pooled retention |
| --- | ---: | ---: | ---: | ---: |
| Jul–Dec 2023 | 0.00% | 2.64% | +2.64 pp | 91.50% |
| Jan–Jun 2024 | 8.28% | 7.77% | −0.51 pp | 108.70% |
| Jul–Dec 2024 | 8.08% | 14.59% | +6.50 pp | 114.04% |

All six fitting optima were certified with zero reported gap. The robust network
improved later-block worst-outage coverage in two of three folds. Evaluation
retention is robust-network pooled coverage divided by the pooled network's
coverage on the same later block. The 90% constraint applies during fitting.
The evaluation region-year groups contained 23–53 scored episodes. The report
retains all groups. An empty group has undefined coverage and the worst-case
score is taken over nonempty groups, or left undefined if every group is empty.

After installing the pinned requirements, run from the repository root:

```sh
.venv/bin/python statewide_validate.py --panel runs/statewide_feasibility/statewide_training_hourly.csv.gz --output runs/statewide_k9_blocked_reproduction --time-limit 300
python3 verify_statewide_validation.py --output runs/statewide_k9_blocked_reproduction --panel runs/statewide_feasibility/statewide_training_hourly.csv.gz
.venv/bin/python -m unittest -v test_statewide_compare test_statewide_labels test_alerts
```

Measured outputs are under `runs/statewide_k9_blocked_validation/`. The review
bundle provides the exact hourly panel, fold labels, selected sites, solver
bounds, scenario scores, verification reports, and source diff. The original
fitting comparison was reverified with the corrected finite-value checks.

## Statewide 2025 retrospective evaluation (k=9)

The 2025 evaluation uses the two full-fit nine-monitor selections and the 30
reference sites, region assignments, and 95th-percentile thresholds archived
from 2023–2024. Both selections use one set of regional episode labels and
denominators. We evaluate each selection online and after each selected site
fails in turn. 2025 readings were previously inspected in the southwest
Pennsylvania pilot.

| Selection | Statewide pooled coverage | Worst regional coverage after one outage | Limiting outage |
| --- | ---: | ---: | --- |
| Pooled | 42.25% | 15.21% | Central, 42-013-0801 |
| Outage robust | 34.83% | 15.21% | Central, 42-013-0801 |

The robust selection's pooled coverage was 7.42 percentage points lower. Its
observed coverage ratio relative to the pooled selection was 82.44%. The 90%
floor belonged to the 2023–2024 fitting problem. The regional minimum tied in
Central. The robust selection's West outage score was 12.44 points lower.

The statewide panel contains 8,760 UTC hours and 42 Pennsylvania permanent
site columns from the twelve monthly AirNow files and their metadata. All 30
frozen sites had some readings. Each region met its reference reporting
requirement every hour. There were 294 scored episodes and zero censored
episodes. Coverage was defined in all three regions.

With the pinned dependencies installed, reproduce from the repository or
extracted review bundle root, using a fresh output directory:

```sh
.venv/bin/python statewide_retrospective.py --cache data/airnow_cache --output runs/statewide_k9_retrospective_2025_reproduction
python3 verify_statewide_retrospective.py --cache data/airnow_cache --output runs/statewide_k9_retrospective_2025_reproduction
.venv/bin/python -m unittest -v test_statewide_retrospective test_statewide_compare test_statewide_labels test_alerts
```

The measured output is in `runs/statewide_k9_retrospective_2025/`. The review
bundle contains the exact monthly files, frozen inputs, saved panel and labels,
regional and outage scenario scores, verification, and source diff.

## Reproduce the pilot

From the repository root, with Python 3.11 or 3.12:

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python pilot.py --panel data/regional_hourly.csv.gz --output runs/pilot
python pilot.py --panel data/regional_hourly.csv.gz --output runs/sensitivity_2 --excess 2
```

The regional hourly panel and coordinates are included; the commands above do
not download data. `fetch_airnow.py` rebuilds the panel from the US Forest Service
AirFire archive of EPA AirNow data: annual files for 2023–2024 and monthly
files for 2025, cropped to the nominal periods in UTC. It keeps permanent PM₂.₅
sites in six southwest Pennsylvania counties (FIPS 003, 005, 007, 051, 125,
129), treats negative measurements as missing, and takes the hourly median
when multiple archive columns map to one site. Twenty-three missing UTC hours
are retained as missing. The pilot finds 10 physical sites before eligibility
screening and 7 after.

The planned AQS 88101 archives returned HTTP 503 during this run. AirNow data
do not undergo the same validation as AQS. To run the same method on AQS
instead, put EPA's original `hourly_88101_2023.zip`, `hourly_88101_2024.zip`,
and `hourly_88101_2025.zip` in a separate directory, then run:

```bash
python pilot.py --data-dir aqs_data --output aqs_results
```

The AQS reader was checked on a small fixture for county and method filters,
UTC timestamps, and collocated instruments. It has not been run on all three
real AQS ZIP files in this pilot.

## Method

- Eligibility: at least 75% of calendar hours reported in **each** of 2023 and
  2024. There is no 2025 screening. Site 95th percentiles use pooled training hours.
- Episode rule: at least two consecutive hours above the site's training
  percentile and at least 5 µg/m³ above the simultaneous median of eligible
  reporting sites. At least half of eligible sites must be reporting.
  Consecutive hours with qualifying runs form an episode. There is no maximum
  duration in this pilot. Calendar years are processed separately.
- A selected site detects an episode if it is among the sites with a qualifying
  run. Weight an episode by the reciprocal of the number of detecting sites,
  and normalize by total episode weight for the scored period.
- Compare pooled greedy, exact pooled coverage, exact worst-year coverage,
  exact worst-year and worst-single-outage coverage, greedy for that same
  robust objective, top individual sites, highest training mean, and the
  exact mean over uniform random subsets.
- The robust objective maximizes the minimum annual coverage across 2023 and
  2024 and all choices of one selected site to remove. All decisions use
  training scores. For a one-site budget the outage score is always zero;
  ties in the robust objective are broken by pooled coverage.
- Episode labels are fixed across all choices and outages. The full-network
  median and full-network labels are available retrospectively. Thus this
  measures historical coverage, not the performance of a standalone live
  alert system operating with only the selected sites.

## Findings

| Budget | Selection | 2025 weighted coverage | 2025 worst single outage |
| ---: | --- | ---: | ---: |
| 3 | Pooled greedy | 64.1% | 26.6% |
| 3 | Exact year and outage robust | 71.6% | 35.1% |
| 4 | Pooled greedy | 68.1% | 32.0% |
| 4 | Exact year and outage robust | 75.1% | 39.5% |

For three monitors, the robust solution replaces Charleroi with Parkway East
while keeping Liberty and Beaver Falls. Pooled training coverage falls from
80.8% to 74.6%, while the worst training year and outage score improves from
24.4% to 28.2%. The direction of the three-monitor result persists when the
median excess threshold is lowered from 5 to 2 µg/m³. The test-year estimates
are descriptive and depend on the operational episode definition and this
archive.

There are 193, 90, and 102 episodes in 2023, 2024, and 2025, respectively.
In 2025, 74 of 102 were observed by one site only, and 27 had different
confirmation times at different sites. Confirmation is credited from the
second qualifying hour, with no assumption about data reporting latency.
The exact search checks 127 nonempty subsets. Scoring and comparison after
episode extraction took roughly 0.02 seconds in this run. Robust greedy
matches the exact robust score for all budgets at both thresholds. An
independent set-based enumeration verified the exact robust scores and
held-out coverage for both runs.

## Pilot-era alert proposal

Use the full network to label retrospective episodes. Give a standalone
alert rule only the selected monitors' readings and train it jointly with
site selection. Optimize timely detection subject to a budget on false
alerts relative to those labels, and test outage performance. This adds a
decision the fixed coverage matrix cannot represent: changing alert
thresholds or which monitors supply a background estimate changes the
alerts themselves. The pilot supports including timing, but simply
reweighting fixed episode coverage by delay still leaves a very small
subset problem. Use blocked training and validation when developing the
extension; 2025 has already been inspected for this pilot, so describe it
as the pilot's out-of-sample period rather than a previously unseen
confirmation dataset for a redesigned model.

## Sources

- EPA AirData: https://aqs.epa.gov/aqsweb/airdata/download_files.html
- EPA AirNow validation and data notes: https://www.airnow.gov/about-the-data/
- USFS AirFire archive: https://airfire-data-exports.s3.us-west-2.amazonaws.com/monitoring/v2/airnow/
- Archive format: https://mazamascience.github.io/AirMonitor/reference/airnow_loadMonthly.html
