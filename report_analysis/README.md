# Pennsylvania PM₂.₅ monitor selection

Reproduce the report tables and graphics from the frozen labels and selections. From this directory in Python 3.12, run:

```sh
python -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
export PM25_REPORT_OUTPUT_DIR="$(mktemp -d "${TMPDIR:-/tmp}/pa_pm25_report_outputs.XXXXXX")"
python report.py
python experiments.py
python verify_combined.py
python sensitivity.py
```

The output directory keeps the supplied CSVs and figures in [outputs](outputs)
available for direct comparison. With the environment variable unset, the
scripts write to `outputs/`. See [VERIFICATION.md](VERIFICATION.md) for the
reproduction checks.

The script checks the seasonal comparisons against the six archived year/objective rows, checks the industrial results against their original evaluation, rebuilds the greedy selections, and checks the attained MILP training scores against their certified upper bounds. See outputs/consolidated_results.csv, matched_algorithms.csv and rosters.csv. Each figure is provided as a vector PDF and a PNG. Percent columns use a 0–100 scale. Blank industrial metrics in early years indicate that this definition was evaluated only in 2025.

The historical inputs came from archived AirNow readings and the industrial scores from EPA's 2020 National Emissions Inventory. The [archived source guide](source/README.md) identifies the packaged inputs, the original review archives, and their hashes. Historical folds used preceding years. The archived 2025 fold reused the 2023–2024 common-panel thresholds. Earlier work had already inspected 2025, so the evaluation is retrospective. Candidate counts were 22, 20 and 20 across the three years. Priority coverage is weighted among 33 high-proximity episodes and the caught column is an unweighted count.

The earlier benchmark in inputs/earlier_greedy.csv used a different eligible panel. For the comparable final-panel baseline use outputs/matched_algorithms.csv. Both methods use the same 20 candidates, training labels from 2020–2024, k=9, reciprocal-detector weights, statewide objective and frozen 2025 test. Greedy breaks equal gains by ascending site ID. Separate seasonal optima are combined using episode weights. The industrial comparison changes only training priorities. Full-year outage scoring removes the same physical monitor from all active seasons and takes the lowest regional coverage over failures. The files contain report evidence and code; the [finished report](../report/pm25-monitor-selection.pdf) presents the results.

## Additional experiments

The additional experiments fit only on 2020–2024. For the budget and industrial comparisons, exact enumeration scores all candidate subsets of the specified size and uses regional detector patterns to reduce repeated work. Ties at the training optimum favor earlier site IDs. For the outage-aware model the objective is minimum weighted region/year coverage across one-site failures, with a floor of 90% of the corresponding weighted statewide training optimum. Among tied outage solutions, maximize pooled coverage before the site-ID tie-break. The industrial multiplier modifies the training weight by a factor of 1 + multiplier × proximity score. Evaluation always uses original weights. verify_combined.py checks the four multiplier-one outage-aware rosters against the original HiGHS implementation. experiments.csv includes the multiplier sweep (0, 0.5, 1, 2) and both deployment policies and objectives for the budget sweep.

The rotation-cap MILP maximizes total annual weighted training coverage. It counts entries across all four season transitions, including fall to winter. The cap measures how many assignments change, without estimating monetary cost. It returns one certified optimum at each cap. Other ties may score differently on 2025. For the threshold study, the reference definition retains the original excess and persistence rules, reporting filters and censoring. Training quantiles use 2020–2024. Evaluation quantiles use the archived 2023–2024 reference window across all three cutoffs. The 95th-percentile control checks both original counts and all four online/outage scores. Compare schedules within each threshold because changing the definition changes which episodes are evaluated.

## Files for report drafting

| Evidence | Files |
| --- | --- |
| Findings and four-way seasonal comparison | [Findings.md](Findings.md), [experiments.csv](outputs/experiments.csv). Filter to nine monitors, seasonal deployment, and multipliers zero and one. |
| Matched greedy and statewide MILP | [matched_algorithms.csv](outputs/matched_algorithms.csv), [rosters.csv](outputs/rosters.csv) |
| Chronological seasonal comparison | [yearly_comparison.csv](inputs/yearly_comparison.csv), [yearly_folds.csv](inputs/yearly_folds.csv), [rotation_by_year.pdf](outputs/rotation_by_year.pdf) |
| Budget and industrial multiplier | [experiments.csv](outputs/experiments.csv), [budget_sweep.pdf](outputs/budget_sweep.pdf) |
| Replacement caps and episode definition | [replacement_caps.csv](outputs/replacement_caps.csv), [threshold_sensitivity.csv](outputs/threshold_sensitivity.csv) |
| Original 2025 figures | [coverage_2025.pdf](outputs/coverage_2025.pdf), [industrial_rosters.pdf](outputs/industrial_rosters.pdf). The coverage figure omits the combined outage-aware industrial model. |
