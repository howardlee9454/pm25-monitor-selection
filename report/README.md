# Pennsylvania PM₂.₅ report exhibits

The three main exhibits fit a two-column layout. Figure 1 is 3.35 inches
wide and Figure 2 spans both columns at 7 inches. Use the vector PDFs in the
report. The PNGs are 600 dpi. Each LaTeX table fragment fits a 3.35-inch
column and can be included with `\input{...}` inside a `table` float.

Generate all exhibits from the repository root using the environment pinned
by [report_analysis](../report_analysis/requirements.txt).

```sh
report_analysis/.venv/bin/python report/generate_exhibits.py
```

On a fresh checkout, first install the report dependencies with
`python3 -m venv report_analysis/.venv` and
`report_analysis/.venv/bin/python -m pip install -r report_analysis/requirements.txt`.
Add `--output /path/to/empty-directory` to the generation command to reproduce
into a separate location. The generator reads the existing results directly.

## Main exhibits

### Figure 1 — Does seasonal rotation help across years?

[PDF](figures/figure_1_rotation_by_year.pdf) · [PNG](figures/figure_1_rotation_by_year.png) · [Source CSV](../report_analysis/inputs/yearly_comparison.csv) · [Fitting windows](../report_analysis/inputs/yearly_folds.csv)

**Caption.** Change in worst-region weighted coverage under a year-long outage
of one physical monitor when switching from a fixed to a seasonal nine-site
schedule. Seasonal-minus-fixed differences are in percentage points (pp).
Positive values favor rotation. Each year uses its preceding training window
and a common evaluation episode set for the paired comparison. The 2025
evaluation is retrospective.

**Finding.** Rotation improved five of six comparisons. In the 2023 outage-aware
comparison it reduced worst-outage coverage by 1.63 pp.

### Table 1 — Which objective and weighting scheme should we choose?

[LaTeX](tables/table_1_seasonal_models.tex) · [CSV](tables/table_1_seasonal_models.csv) · [Source CSV](../report_analysis/outputs/experiments.csv)

**Caption.** Four seasonal models fit on 2020–2024 data with nine active monitors
per season, scored on the same 259 episodes in retrospective 2025. Online and
worst-outage coverage are percentages using the original reciprocal-detector
weights. Priority caught is a raw count out of 33 high-proximity episodes.
Industrial weighting uses multiplier 1 during fitting.

**Finding.** Outage-aware selection with industrial weights had the highest
worst-outage coverage, 28.96%. Both outage-aware models caught all 33 priority
episodes.

### Figure 2 — What does the nine-monitor limit cost in coverage?

[PDF](figures/figure_2_budget_sweep.pdf) · [PNG](figures/figure_2_budget_sweep.png) · [Source CSV](../report_analysis/outputs/experiments.csv)

**Caption.** Retrospective 2025 weighted coverage at each tested monitor budget
on the common 20-site candidate panel. Fixed and seasonal schedules for both
objectives were fit on 2020–2024 using standard weights. The left panel shows
statewide coverage with all selected monitors online. The right shows the
minimum regional coverage across single-monitor outages. The dotted line
marks nine active monitors, the assumed operating limit.

**Finding.** For the seasonal statewide objective, all-online coverage was
39.43%, 56.47%, and 70.16% at six, nine, and twelve active monitors.

## Supporting exhibits

### Table S1 — Matched greedy and statewide MILP

[LaTeX](tables/table_s1_matched_greedy.tex) · [CSV](tables/table_s1_matched_greedy.csv) · [Source scores](../report_analysis/outputs/matched_algorithms.csv) · [Roster IDs](../report_analysis/outputs/rosters.csv) · [Certified selections](../report_analysis/inputs/seasonal_fits.csv)

**Caption.** Weighted statewide coverage for greedy and the certified statewide
MILP with nine sites selected from the same 20 candidates using standard
weights. Training covers 2020–2024, and the 2025 scores are retrospective.
Both methods have the displayed coverage. Site-ID agreement compares the fixed
roster and each of the four seasonal rosters directly.

**Finding.** Greedy matched the statewide MILP site for site for both deployment
schedules on this dataset.

| Supporting evidence | Existing artifact |
| --- | --- |
| Industrial-weight strength | [Experiment CSV](../report_analysis/outputs/experiments.csv), seasonal `k=9` at multipliers 0, 0.5, 1, and 2 |
| Seasonal replacement caps | [Replacement caps CSV](../report_analysis/outputs/replacement_caps.csv) |
| Episode-definition percentile | [Threshold sensitivity CSV](../report_analysis/outputs/threshold_sensitivity.csv) |
| Alternative roster-to-season assignments | [Assignment permutations](../runs/statewide_k9_seasonal_yearly_validation/permutations.csv) and [rotation summary](../runs/statewide_k9_seasonal_yearly_validation/rotation_summary.csv) in the archived yearly validation |
| Selected sites by season | [Historical and standard rosters](../report_analysis/outputs/rosters.csv), [combined and sweep rosters](../report_analysis/outputs/experiments.csv) in `selected_by_season`, and [industrial roster figure](../report_analysis/outputs/industrial_rosters.pdf) |

Use the three main exhibits in the report body. Table S1 fits the methods
section if space permits. The project previously inspected 2025, including
in the Southwest Pennsylvania pilot. Regional reference episodes are
operational labels, and industrial proximity measures a monitoring priority.

A clean generation reproduced all eight exports byte for byte. All six rotation
labels and 48 budget points matched the source CSVs. The table scores were
recomputed from detector lists and roster IDs. Both LaTeX fragments compiled
in a 3.35-inch column, and the figures were checked at their intended widths
in color and grayscale.

See the [folder audit and deletion candidates](CLEANUP.md) and the
[analysis verification record](../report_analysis/VERIFICATION.md).
