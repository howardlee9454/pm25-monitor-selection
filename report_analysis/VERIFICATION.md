# Integration verification

All four report commands completed with Python 3.12.10 and the versions pinned
in [requirements.txt](requirements.txt). All six regenerated CSVs matched the
supplied ZIP and the saved copies in [outputs](outputs) byte for byte.
A standalone copy of this directory reproduced the same six CSVs without any
earlier run directories. The 50 repository tests also passed.

| Regenerated CSV | Data rows |
| --- | ---: |
| `consolidated_results.csv` | 15 |
| `matched_algorithms.csv` | 4 |
| `rosters.csv` | 540 |
| `experiments.csv` | 30 |
| `replacement_caps.csv` | 4 |
| `threshold_sensitivity.csv` | 12 |

The greedy IDs matched the certified pooled MILP IDs for the fixed roster and
all four seasonal rosters. The original MILP solver certified and matched all
four combined outage-aware industrial rosters. The 95th-percentile sensitivity
control reproduced 1,921 scored fitting episodes, 259 evaluation episodes, and
the archived online and outage scores. All four headline rows and the separate
five-of-six rotation finding agree with the supplied summary.

All four regenerated PNGs matched the supplied images pixel for pixel.
Three PDFs differed only in creation timestamps. The industrial-roster PDF
also differed in its image compression, with identical decompressed image
data. The supplied images and PDFs are preserved in `outputs/`.

The headline table is in [Findings.md](Findings.md), with the underlying four
rows in [experiments.csv](outputs/experiments.csv). The original
`consolidated_results.csv` and `coverage_2025` figure omit the combined
outage-aware industrial model because `report.py` produces them before
`experiments.py` runs.

The local verification logs, environment, regenerated outputs, and CSV
comparison are under `runs/report_analysis_reproduction.7AGKO0/`.
