# Selecting nine PM₂.₅ monitors in Pennsylvania

**[Read the project report (PDF)](report/pm25-monitor-selection.pdf)** · [Figures and tables](report/README.md) · [Reproduce the analysis](report_analysis/README.md)

If Pennsylvania could operate only nine of twenty existing monitors at a time, which sites would catch the most local fine-particle pollution episodes? This CMU 18-660 optimization project compares a statewide coverage objective with an outage-aware objective that protects the least-covered region when one monitor goes offline.

## What changed with nine active monitors?

Across 2023–2025, rotating the nine sites by season improved worst-outage coverage in five of six comparisons with a fixed roster. In the 2025 statewide model, rotation raised worst-outage coverage from 0% to 11.85%, while all-online statewide coverage moved from 55.95% to 56.47%.

![Change in worst-outage coverage from fixed to seasonal rosters for each objective in 2023, 2024, and 2025](report/figures/figure_1_rotation_by_year.png)

The four seasonal schedules below used the same 20 candidates, trained on 2020–2024, and scored the same 259 episodes in 2025. Both coverage columns use the original episode weights. The last column counts detections among 33 episodes prioritized by proximity to reported industrial emissions.

| Seasonal selection objective | Training weights | Statewide coverage, all sites online | Worst regional coverage, one site offline | Priority episodes caught |
| --- | --- | ---: | ---: | ---: |
| Statewide | Standard | 56.47% | 11.85% | 28/33 |
| Statewide | Industrial | 56.47% | 9.83% | 32/33 |
| Outage-aware | Standard | 48.80% | 17.55% | 33/33 |
| Outage-aware | Industrial | 51.34% | 28.96% | 33/33 |

With industrial weights, choosing outage protection gained 19.13 percentage points in the weakest regional outage scenario and cost 5.13 points of statewide coverage. The project had already examined 2025 during development, so these results describe a retrospective comparison. [Download the table](report/tables/table_1_seasonal_models.csv)

## Explore the project

| Start here | What you’ll find |
| --- | --- |
| [Analysis findings](report_analysis/Findings.md) | Matched greedy versus MILP results, monitor budgets, seasonal replacements, and sensitivity checks. Greedy matched the certified statewide MILP for the fixed roster and all four seasonal rosters on the final panel. |
| [Report exhibits](report/README.md) | Figures, captions, and machine-readable tables for the paper. |
| [Reproduction guide](report_analysis/README.md) | Python 3.12 setup and commands to regenerate results from the frozen inputs, with a [verification record](report_analysis/VERIFICATION.md). |
| [Earlier experiments](EXPERIMENTS.md) | The southwest Pennsylvania pilot, first statewide comparison, and standalone alert study, with their respective candidate panels and evaluation periods. |

## Python source

| Directory | Contents |
| --- | --- |
| [monitor_selection/data](monitor_selection/data/) | Download and prepare AirNow observations. |
| [monitor_selection/pilot](monitor_selection/pilot/) | Southwest Pennsylvania coverage pilot and standalone alerts. |
| [monitor_selection/statewide](monitor_selection/statewide/) | Regional episode labels, greedy selection, MILP models, and seasonal and industrial experiments. |
| [monitor_selection/verification](monitor_selection/verification/) | Independent checks for statewide runs. |
| [tests](tests/) | Unit and regression tests for the research code. |
| [report_analysis](report_analysis/) and [report](report/) | Reproduce the paper’s analysis and generate its figures and tables. |

Run research commands from the repository root with Python 3.12. For example:

```sh
python -m pip install -r requirements.txt
python -m monitor_selection.pilot.pilot --panel data/regional_hourly.csv.gz --output runs/pilot
python -m unittest discover -s tests -v
```
