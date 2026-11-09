# PM₂.₅ monitor selection: feasibility pilot

**Result:** Year and outage robustness changed the useful monitor choices, but a
simple greedy algorithm for the robust objective matched the exact optimum at
every tested budget. Keep this analysis as a benchmark and give the final
project a harder operational decision.

The standalone alert prototype is on `research/standalone-alerts`. See
[ALERTS.md](ALERTS.md) for its selected-only rule, joint-versus-sequential
optimization, blocked validation, outage evaluation, and reproduction commands.
The pilot code and saved results below are preserved.
The extension finds no joint-selection gain at three monitors and mixed blocked
validation at four. Its previously inspected 2025 evaluation improves timely
detection from 63.5% to 65.8% at four monitors, within a 1% false-hour budget;
exact optimization still takes only seconds. Full results and limitations are
in [ALERTS.md](ALERTS.md#measured-results-november-9-2026).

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

## Recommended extension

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
