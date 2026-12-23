# Statewide regions, reference episodes, and support audit

Step 2 is complete. These definitions apply to the retrospective coverage study
in [STATEWIDE_RESEARCH.md](STATEWIDE_RESEARCH.md). The audit uses only 2023-2024;
it does not select monitors, benchmark algorithms, or evaluate 2025.

## Geographic units

Use three fixed, disjoint county-based study areas:

| Study area | Constituent PA DEP regions | Eligible sites, full training |
| --- | --- | ---: |
| West | Northwest + Southwest | 11 |
| Central | Northcentral + Southcentral | 9 |
| East | Northeast + Southeast | 10 |

County membership follows the [PA DEP regional county lists](https://www.pa.gov/agencies/dep/programs-and-services/waste-programs/solid-waste-programs/residual-waste-program/residual-waste-program-contacts),
accessed November 9, 2026, and is encoded for all 67 counties in
`monitor_selection/statewide/statewide_labels.py`. The paired areas are our analytical aggregations, not
official DEP designations or inferred airsheds. Their pairing was chosen from
geographic adjacency and site counts before computing coverage or optimizing.

The six unmerged regions have 2, 9, 1, 8, 2, and 8 eligible sites for Northwest,
Southwest, Northcentral, Southcentral, Northeast, and Southeast, respectively.
Northcentral alone cannot provide a median-excess reference or single-outage
protection with one site. Pairing retains all 30 eligible sites. Protection for
a paired area does not guarantee protection for its northern component; retain
the six-region/site breakdown as a diagnostic. These coarse backgrounds measure
regional-relative excesses, with no claim of neighborhood-scale source
attribution or homogeneous atmospheric conditions within each area.

The southwest case keeps the original six counties (FIPS 003, 005, 007, 051,
125, 129), with seven eligible case-study sites, all in West. For a future case
breakdown, report West episodes involving at least one of those detectors,
retaining West labels and weights. Keep the original pilot's seven-site
reference results separately identified: changing the background changes labels.

## Fixed episode rule

1. Recompute eligibility within each fitting window: at least 75% of calendar
   hours reported in each included year segment, including partial years.
   Reindex UTC hours and treat negative readings as missing; do not interpolate.
2. Fit each site's 95th percentile from observed fitting readings, pooling the
   included years. Keep it fixed for that window's later evaluation block.
3. The hourly reference background is the median of reporting eligible sites
   in the same paired area, including the focal site. Require at least
   `max(3, ceil(regional eligible sites / 2))` readings; otherwise that area's
   reference state is unknown.
4. A site qualifies when its reading is strictly above its fitted percentile
   and at least 5 micrograms/m3 above the regional median. Require two
   consecutive qualifying hours at the same site. Missing/unknown hours break
   persistence. Confirmation begins at the second hour; latency is not modeled.
5. The entire qualifying run forms retrospective activity, including its first
   hour. Adjacent/overlapping activity in the same area forms one episode.
   Discard lone spikes; allow no gaps and impose no maximum duration.
6. Process each area, calendar year, and fit/evaluation block separately.
   Exclude episodes touching block edges or immediately adjoining unknown-
   reference hours from scored coverage. Preserve them with censoring reasons.
7. Store fixed detector sets and confirmation offsets. A selected site covers
   an episode if it belongs to the detector set, with confirmation anywhere in
   the episode. This coverage study has no early deadline; the separate alert
   experiment retains its two-hour timeliness rule.

Weight each episode by the reciprocal of its distinct detector count. Assign
year and season by onset. Simultaneous episodes in different areas remain
separate regional episodes; do not deduplicate statewide. DJF pools January,
February, and December within the labeled calendar year; MAM/JJA/SON follow
their usual month sets. Do not split episodes crossing season boundaries.

Keep labels, weights, reference backgrounds, membership, and denominators fixed
across selections and outages. An outage removes a detector only. Unknown
reference hours provide no evidence of absence. These are retrospective
regional-relative labels, rather than operational selected-only alerts or
evidence of pollution sources and exposure.

## Support checks and measured results

Before optimization, every fitting region/year must have at least 20 scored
episodes, at least two distinct detecting sites, and reference reporting in at
least 75% of calendar hours. Every reference area needs at least three eligible
physical sites. These are study-design screening rules, not statistical
confidence guarantees. Flag unsupported groups and stop fitting that window;
do not silently remove groups. Report sparse evaluation groups and undefined
coverage explicitly.

For full 2023-2024 fitting thresholds and eligibility:

| Area | 2023 scored episodes | 2024 scored episodes | Detecting sites in each year | Full-network worst outage, 2023 / 2024 |
| --- | ---: | ---: | ---: | ---: |
| West | 208 | 125 | 11 | 75.1% / 68.7% |
| Central | 164 | 64 | 9 | 76.8% / 82.5% |
| East | 134 | 91 | 10 | 81.0% / 84.4% |

Of 789 extracted episodes, 786 are scored and three touch year/block boundaries.
No full-training event was additionally excluded for touching a reference gap.
All 18 region/year groups across prefixes ending June 2023, December 2023,
June 2024, and December 2024 pass support checks. The smallest fitting group has
30 scored episodes. There are 31 eligible sites in the first prefix and 30 in
the others, demonstrating why eligibility must be recomputed within each fold.

Reference reporting is 100% in 2023 and 94.3% in 2024. All Pennsylvania readings
are unavailable for 503 hours in 2024: May 27 00:00-June 15 23:00 UTC (480 hours)
and December 31 01:00-23:00 UTC (23 hours). This includes unavailable readings in
existing archive rows, not merely absent timestamps. Common southwest sites
match the bundled pilot's values and missingness in both years.

Central JJA 2024 has only six episodes, supporting descriptive seasonal
evaluation rather than primary seasonal worst-case constraints. Counts depend
on fitting thresholds, so prefixes require their own audited labels.

The full-network outage diagnostic has a direct calculation: removing one site
loses only episodes with that site as sole detector. Its regional/year score
is an upper bound on any subset's matching outage-robust score, not an optimized
subset result. Nine tests verify the geography, persistence, merging, missing
references, boundaries, censoring, regional separation, and outage calculation.

## Budget range and next-step boundary

Use k=9 as the primary initial benchmark; sweep k in {6, 9, 12, 15}. Use k=3
as a degeneracy control and the full eligible network as an analytical upper
benchmark. Three disjoint detector groups require at least two selected
detecting sites per group for positive coverage after any outage. Thus k<6
necessarily yields zero worst-group coverage. All eligible sites detect events
in each full-training year, providing potential redundancy above that bound.
This does not certify positive robust coverage under the 90% pooled-coverage
floor at any particular budget; later optimization must establish that tradeoff.

The audit entry point consumes the existing exploratory panel. The reusable
statewide download/preparation pipeline remains step 3. With existing dependencies:

```sh
python -m unittest -v tests.test_statewide_labels
python -m monitor_selection.statewide.statewide_labels --output runs/statewide_reference_audit_reproduction
```

The final audit is `runs/statewide_reference_audit/`; exploratory
`runs/statewide_labels*` outputs preceded the final censoring/identifier checks. Each window saves site
assignments, availability, thresholds, episodes/detectors, and support checks.
Combined files contain seasonal counts and six-region site counts. Provenance
records source/code hashes, geographic sources, and that 2025 and monitor
optimization were not used. The panel path defaults to the step-1 exploratory
audit at `runs/statewide_feasibility/statewide_training_hourly.csv.gz`.

Archived AirNow via USFS AirFire remains the source; the pilot's intended AQS
downloads failed. 2025 remains previously inspected and was not accessed here.
