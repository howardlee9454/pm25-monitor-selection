# Statewide research question and decision priorities

Status: step 1 finalized. This document fixes the research question and objective
priorities. Step 2 now defines and audits reference labels in
[STATEWIDE_LABELS.md](STATEWIDE_LABELS.md). The first k=9 full-fitting comparison
is implemented and documented in [README.md](README.md#first-statewide-fitting-comparison-k9).
The [chronological k=9 comparison](README.md#chronological-statewide-validation-k9)
evaluates both networks on three later blocks within 2023–2024. The
[2025 retrospective evaluation](README.md#statewide-2025-retrospective-evaluation-k9)
scores the full-fit networks with their archived sites and thresholds.

## Research question

**For a limited budget of existing Pennsylvania PM2.5 monitors, how much can we
improve the least-protected region's annual episode coverage after a single
monitor outage while retaining most of the best achievable statewide coverage?**

The study selects one fixed network. Pennsylvania is the main study area;
southwest Pennsylvania remains a detailed case study and comparison with the
completed pilot. The initial statewide audit found 30 sites meeting 75%
reporting completeness in each of 2023 and 2024. Eligibility must be recomputed
within each development fitting window. The budget counts monitors equally;
site-specific operating costs are not available and will not be invented.

## How the competing goals are balanced

| Goal | Role in the primary study |
| --- | --- |
| Statewide episode coverage | Require at least 90% of the optimal pooled fitting coverage at the same monitor budget. |
| Regional coverage | Maximize the minimum normalized regional coverage, giving each supported region equal protection in the worst-case objective. |
| Year-to-year stability | Include each fitting year as a separate scenario in that minimum. |
| Single-monitor resilience | Include removal of every candidate monitor as a scenario; removal of an unselected monitor has no effect. |
| Seasonal stability | Report seasonal performance on chronological validation blocks; keep seasonal minima outside the primary objective because two fitting years may yield sparse regional-seasonal episode groups. |

The 90% coverage-retention level is an explicit experimental preference: allow
up to a 10% relative reduction from optimal pooled fitting coverage to protect
regional/year/outage performance. It is not an EPA standard or a 10-percentage-
point allowance. For example, an optimal pooled coverage of 80% implies a 72%
floor. Prespecified sensitivity levels are 80%, 95%, and 100% retention, alongside
the 90% primary setting. These levels will not be selected using 2025 outcomes.

## Primary mathematical formulation

Let V be the eligible candidate monitors, S the selected subset, and k the
monitor budget. Let P(S) be statewide pooled, normalized weighted episode
coverage with no simulated outage. At a given fitting window and budget, define:

```text
P*_k = max P(S), subject to S contained in V and |S| <= k.
```

Let C_(g,y)(S) be normalized weighted episode coverage for a prespecified region
g and fitting year y. Episode membership, detector sets, and weights are fixed
before comparing selections and outage scenarios. The primary optimization is:

```text
maximize    t
subject to  C_(g,y)(S without f) >= t
                for every supported region/year and f in V union {no outage}
            P(S) >= alpha * P*_k
            |S| <= k

primary alpha = 0.90
```

Coverage within each regional/year group is normalized by that group's total
episode weight. A region with many episodes therefore cannot dominate the
worst-case objective solely through its event count. The statewide coverage
floor continues to use pooled episode weights. Ties in guaranteed coverage
prefer higher pooled coverage, then sorted site IDs.

This is an epsilon-constraint approach to two competing objectives: protect
worst-case coverage while requiring a stated fraction of the best pooled
coverage. Sweeping alpha measures the cost of resilience. If a later solver
cannot certify P*_k, report its bounds and the resulting uncertainty in the
retention guarantee rather than treating an incumbent as the exact optimum.

## Meaning of coverage and evaluation

The primary statewide study extends the pilot's **retrospective reference-
episode coverage** decision. It uses fixed episode-detector relationships and
reciprocal-detector episode weights. Local reference backgrounds and precise
episode/detection definitions are fixed in [STATEWIDE_LABELS.md](STATEWIDE_LABELS.md)
before optimization fitting. All methods must use the same labels and denominators, which
also remain fixed when simulating outages.

The existing standalone alert prototype is a separate benchmark. Its
selected-network median and false-alert-hour constraint are not part of the
primary statewide formulation. Coverage results will be labeled as
retrospective network coverage; operational alert performance will continue to
be measured through the selected-reading-only alert implementation. This keeps
the enlarged coverage study distinct from jointly tuning a live alert rule.

Use chronological blocked development within 2023-2024. Report pooled, regional,
annual, seasonal, and single-outage coverage, alongside optimization runtime and
optimality gaps. Southwest PA receives a separate results breakdown. Regional
coverage measures geographic representation; population-level equity requires
additional data and is not claimed here.

Reference groups without episodes have undefined normalized coverage. Too few
redundant detectors may also force the robust optimum to zero at small budgets.
Step 2 audits these issues and fixes supported groups and budget ranges in
[STATEWIDE_LABELS.md](STATEWIDE_LABELS.md). Such limitations must be reported; groups
must not be silently dropped or constraints relaxed to improve results.

## What would make the capstone contribution convincing

The central hypothesis is that optimizing pooled coverage alone can leave
regional/year groups vulnerable to monitor loss, and that protecting those
groups has a measurable statewide coverage cost. This is a hypothesis to test,
not a result already demonstrated by the statewide data.

The methodological study will compare greedy baselines with a mixed-integer
formulation, examining both solution quality and computational effort. A larger
candidate count alone does not establish difficulty. If standard methods remain
easy and offer equivalent solutions, the instructor's condition remains
unresolved; the study must report that outcome before proposing another method.

The source remains archived EPA AirNow via USFS AirFire; the pilot's intended
AQS downloads failed. Reference episodes are operational labels rather than
proof of source or exposure. 2025 has already been inspected in both the pilot
and alert extension and must be disclosed as a previously inspected
retrospective period in any later statewide evaluation.

Step 1 fixed research priorities only. Subsequent label auditing and the first
k=9 full-fitting comparison are documented separately; neither changes the
research objective defined here.
