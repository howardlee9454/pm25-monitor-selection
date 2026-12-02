# Pennsylvania monitor selection | Report findings

## Greedy matched the statewide MILP at nine monitors

On the common 20-site panel, both algorithms selected the same sites for the fixed schedule and for each seasonal roster. Fixed training coverage was 71.71% for both methods. Seasonal training coverage was 75.45%. Their 2025 scores also matched. This evidence supports greedy for the tested statewide coverage objective. The MILP provides an optimality certificate and can enforce regional outage protection and deployment constraints.

The original seasonal validation showed better worst-outage coverage with rotation in five of six paired comparisons across 2023–2025 and both objectives. The exception was the outage-aware 2023 fit, where rotation reduced coverage from 29.08% to 27.44%. The archived industrial experiment increased statewide-model priority detections from 28 to 32 of 33. The report figures and consolidated table reproduce those results.

## Four seasonal choices at nine sites

All rows use the same 259 scored episodes in 2025. Percentages are weighted and the priority count is unweighted. The industrial multiplier is one.

| Objective | Training priority | Statewide online | Worst regional outage | Priority episodes caught |
|---|---|---:|---:|---:|
| Statewide | Standard | 56.47% | 11.85% | 28/33 |
| Statewide | Industrial | 56.47% | 9.83% | 32/33 |
| Outage-aware | Standard | 48.80% | 17.55% | 33/33 |
| Outage-aware | Industrial | 51.34% | 28.96% | 33/33 |

Industrial weighting had different effects under the two objectives. Under outage-aware selection it gained 11.41 percentage points of worst-outage coverage and 2.54 points of statewide coverage, with both schedules already covering every priority episode. Relative to statewide industrial selection, the combined model gave up 5.13 points of statewide coverage and gained 19.13 points of worst-outage coverage. Industrial proximity measures reported emissions near monitors. Facility attribution would require other evidence.

## Budget, switching, and sensitivity

- For seasonal statewide selection, moving from six to nine sites raised online coverage from 39.43% to 56.47%. Moving to twelve raised it to 70.16%, and fifteen reached 87.28%. These data supply no clear reason to call nine economically optimal.
- Capping annual replacements at four gave 62.52% statewide and 6.14% worst-outage coverage, versus 56.47% and 11.85% at twelve. The less flexible schedule happened to do better online in 2025, while the more flexible schedule fit training better and protected the weakest region more in evaluation.
- Increasing the statewide industrial multiplier from one to two raised priority detections from 32 to 33 with 13.97% worst-outage coverage. Performance varied across settings. This is an exploratory comparison on a previously inspected year.
- At the 90th, 95th, and 97.5th percentile definitions there were respectively 450, 259, and 156 scored evaluation episodes. Under both selection objectives, the seasonal schedule improved worst-outage coverage over its fixed counterpart at each of these three thresholds in 2025. The size of that gain varied.

The practical choice depends on the operating budget, the value assigned to regional reliability, and the cost of switching. These experiments establish retrospective trade-offs. An evaluation period untouched by model development is needed to estimate prospective performance.
