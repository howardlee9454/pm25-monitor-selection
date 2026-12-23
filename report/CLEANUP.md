# Project folder audit

The publication exports and their generator are in [report](README.md).
The verified data and scores consumed by the generator live in
[report_analysis/inputs](../report_analysis/inputs) and
[report_analysis/outputs](../report_analysis/outputs). The report links to
supporting material at its original path. The earlier ZIP and run artifacts
retain their original provenance.

## Inventory

| Material | Location and scope |
| --- | --- |
| Research and verification code | Research code is in [monitor_selection](../monitor_selection), and its tests are in [tests](../tests). The standalone report-analysis reproduction has its own pinned requirements and archived solver source under [report_analysis](../report_analysis/README.md). |
| Frozen inputs and verified outputs | [report_analysis/inputs](../report_analysis/inputs) and [report_analysis/outputs](../report_analysis/outputs). The main four-way comparison uses 20 candidates fit on 2020–2024 and 259 scored 2025 episodes. |
| Southwest Pennsylvania pilot | [Pilot results](../results) and [2 µg/m³ sensitivity](../sensitivity_2). Seven eligible sites fit on 2023–2024, with a retrospective 2025 evaluation. |
| First statewide MILP and retrospective evaluation | [Full fit](../runs/statewide_k9_20261126) and [2025 evaluation](../runs/statewide_k9_retrospective_2025). The 2023–2024 fit used 30 candidates and the 2025 evaluation scored 294 episodes. |
| Earlier chronological and greedy comparisons | [Blocked validation](../runs/statewide_k9_blocked_validation) and [greedy benchmark](../runs/statewide_k9_greedy_benchmark). The expanding 2023–2024 fitting windows had 31, 30, and 30 eligible sites. The full-fit greedy comparison used the earlier 30-site panel. |
| Seasonal deployments and later industrial weighting | [Seasonal experiment](../runs/statewide_k9_seasonal) used a common 20-site panel for the 2023–2024 and 2020–2024 fits. [Yearly validation](../runs/statewide_k9_seasonal_yearly_validation) used 22, 20, and 20 candidates for the 2020–2022, 2020–2023, and 2020–2024 fits. [Industrial weighting](../runs/statewide_k9_industrial_weighting) used the 20-site 2020–2024 fit. |
| Temporary artifacts and caches | Virtual environments, bytecode, and local verification runs are Git-ignored. Downloaded AirNow and EPA inventories are inputs to earlier experiments. |

Scripts and guides still reference the integrated package paths and the
original run paths. The file audit organized the report exports and index while
keeping those paths in place. The source ZIP is listed in the archived source
guide, and the previous reproduction directory is cited in
[its verification record](../report_analysis/VERIFICATION.md).

## Proposed deletions for review

These items are still present. No files were moved or deleted.

| Candidate | Reason |
| --- | --- |
| Root `__pycache__/`, `report/__pycache__/`, `report_analysis/__pycache__/`, and `report_analysis/source/archived_solver/__pycache__/` | Regenerable Python bytecode. |
| `runs/nei_cache/initial_proximity_check/` and `runs/nei_cache/industrial_provisional_run/` | Intermediate attempts superseded by the verified industrial run. The EPA source ZIP and its headers are separate files in the same cache. |
| `runs/statewide_k9_chronological/` | Contains one verification JSON that is byte-identical to `runs/original_run_recheck.json`. This is separate from both chronological validation result directories. |
