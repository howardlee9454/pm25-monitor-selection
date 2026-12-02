# Archived inputs and source

The report runners use the frozen inputs in [inputs](../inputs) and seven
unmodified upstream Python modules in [archived_solver](archived_solver).
The modules, the historical hourly panel, and the long-window reference site
assignments were extracted from the package's `source/industrial_weighting.zip`.
The seven modules matched the local project files byte for byte at integration.
The report runs use the archived copy so a change to an earlier experiment
cannot change this reproduction.

The original [PA_PM25_Report_Package.zip](../../PA_PM25_Report_Package.zip)
has SHA-256 `4ec553d773cb09479d9d9796159f1cdb8c8c9315a3885703632b189b9a81a4ad`.
Its three complete upstream review archives remain available inside it.

| Archive member | SHA-256 | Earlier local run |
| --- | --- | --- |
| `source/industrial_weighting.zip` | `daf9ec2a0574f69e180435a03370e588d036a3022688a19c2ff6b3b5f957b1ed` | `runs/statewide_k9_industrial_weighting/` |
| `source/seasonal_validation.zip` | `2cd07186845d10a0453cd00e25cd0080a458cd8c90f6abaaf6f5d649fd8c537d` | `runs/statewide_k9_seasonal_yearly_validation/` |
| `source/PM25_Sensitivity_Review.zip` | `d809211ac004420ee9afda92d0f4f245be163a3a0cacec03107a909ada799737` | Earlier-panel sensitivity and greedy benchmarks |

Each upstream ZIP has its own review or reproduction guide. The first two
exactly match the review bundles in their respective local run directories.
The report's four commands use the extracted artifacts and do not require the
original ZIP or any earlier `runs/` directories.

The industrial training and evaluation episode CSVs, fit results, and site
scores match the archived industrial run. The yearly labels, fold metadata,
comparisons, and selections match the archived chronological seasonal run.
The 2025 hourly input comes from the earlier statewide retrospective run and
is restricted to the report's 20 sites for threshold sensitivity.
`inputs/earlier_greedy.csv` matches the earlier greedy comparison on its
different eligible panels. Use
[matched_algorithms.csv](../outputs/matched_algorithms.csv) for greedy versus
MILP on the final 20-site panel.
