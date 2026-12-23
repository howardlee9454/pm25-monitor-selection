"""Full-fitting pooled/robust MILP comparison on fixed audited reference labels.

Only site variables are integer. Every continuous episode coverage variable is
an exact logical OR of online binary site choices, enforced in both directions.
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass
import hashlib
import json
import math
from pathlib import Path
import platform
import re
import subprocess
from time import perf_counter
import warnings

import numpy as np
import pandas as pd
import scipy
from scipy.optimize import Bounds, LinearConstraint, milp
from scipy.sparse import coo_array

ATOL = 1e-7
FIX_TOL = 1e-9
INPUT_FILES = ("episodes.csv", "sites.csv", "support.csv", "reference_hours.csv")


@dataclass
class Data:
    sites: tuple[str, ...]
    groups: tuple[tuple[str, int], ...]
    detectors: tuple[tuple[int, ...], ...]
    weights: np.ndarray
    event_groups: tuple[tuple[str, int], ...]

    @property
    def denominators(self):
        return {g: math.fsum(w for w, group in zip(self.weights, self.event_groups) if group == g)
                for g in self.groups}


def parse_boolean(series):
    values = series.astype(str).str.lower()
    if not values.isin(["true", "false"]).all():
        raise ValueError(f"Invalid boolean column: {series.name}")
    return values.eq("true")


def load_data(directory, expected_sites=30, expected_episodes=786, *, years=(2023, 2024)):
    frames = {name: pd.read_csv(directory / name) for name in INPUT_FILES}
    sites = frames["sites.csv"]
    if sites.site.duplicated().any() or (expected_sites is not None and len(sites) != expected_sites):
        raise ValueError(f"Expected {expected_sites} unique eligible sites")
    if not sites.site.map(lambda s: bool(re.fullmatch(r"42-\d{3}-\d{4}", s))).all():
        raise ValueError("Invalid physical-site IDs")
    if not sites[[f"coverage_{year}" for year in years]].ge(.75).all().all():
        raise ValueError("Sites fail full-training eligibility")
    all_events = frames["episodes.csv"]
    if not all_events.year.isin(years).all():
        raise ValueError("Only 2023-2024 fitting episodes are allowed")
    events = all_events.loc[parse_boolean(all_events.scored)].copy()
    if (expected_episodes is not None and len(events) != expected_episodes) or events.event_id.duplicated().any():
        raise ValueError(f"Expected {expected_episodes} unique scored episodes")
    support = frames["support.csv"]
    hours = frames["reference_hours.csv"]
    expected_groups = {(r, y) for r in ["West", "Central", "East"] for y in years}
    for table in [support, hours]:
        if set(zip(table.region, table.year)) != expected_groups or len(table) != len(expected_groups):
            raise ValueError("Audited region-year groups disagree with the fitting window")
    if not parse_boolean(support.supported).all():
        raise ValueError("An audited group is unsupported; do not omit it")
    if not hours.reference_reporting_fraction.ge(.75).all() or not hours.reference_sites.ge(3).all():
        raise ValueError("Reference reporting support fails")
    data = data_from_episodes(sites, events, expected_groups)
    denominators = data.denominators
    for s in support.itertuples():
        group = (s.region, int(s.year))
        if s.episodes < 20 or s.detecting_sites < 2:
            raise ValueError(f"Insufficient support in {group}")
        if s.episodes != data.event_groups.count(group) or not math.isclose(s.total_weight, denominators[group], abs_tol=1e-10):
            raise ValueError("Support counts/denominators disagree with scored labels")
    return data


def data_from_episodes(sites, events, groups):
    """Encode the scored detector lists, retaining even empty expected groups."""
    if not set(zip(events.region, events.year)) <= set(groups):
        raise ValueError("Episode labels contain unexpected region-year groups")
    names = tuple(sorted(sites.site))
    codes = {s: i for i, s in enumerate(names)}
    regions = sites.set_index("site").region.to_dict()
    detectors = []
    for e in events.itertuples():
        ds = e.detectors.split(";")
        if not ds or len(ds) != len(set(ds)) or len(ds) != e.n_sites:
            raise ValueError("Malformed detector list")
        if any(s not in codes or regions[s] != e.region for s in ds):
            raise ValueError("Unknown detector or cross-region detector")
        if not math.isfinite(e.weight) or e.weight <= 0 or abs(e.weight - 1 / len(ds)) > 1e-12:
            raise ValueError("Invalid audited weight; weights will not be regenerated")
        detectors.append(tuple(sorted(codes[s] for s in ds)))
    return Data(names, tuple(sorted(groups)), tuple(detectors), events.weight.to_numpy(),
                tuple(zip(events.region, events.year.astype(int))))


class NoIncumbent(RuntimeError):
    def __init__(self, fields):
        super().__init__(f"No feasible incumbent: {fields}")
        self.fields = fields


class Model:
    def __init__(self, data, budget, robust=False, pooled_floor=0.):
        self.data = data
        n, m = len(data.sites), len(data.weights)
        self.size = n + m
        self.rows, self.cols, self.values, self.lower, self.upper = [], [], [], [], []
        self.pooled = {n + e: float(w / math.fsum(data.weights)) for e, w in enumerate(data.weights)}
        self.add({j: 1. for j in range(n)}, budget, budget)
        normal = []
        for e, ds in enumerate(data.detectors):
            z = n + e
            self.logical_or(z, ds)
            normal.append(z)
        self.t = None
        if robust:
            covers = {}
            for e, ds in enumerate(data.detectors):
                for failed in ds:
                    remaining = tuple(j for j in ds if j != failed)
                    if remaining:
                        variable = self.size
                        self.size += 1
                        self.logical_or(variable, remaining)
                        covers[e, failed] = variable
                    else:
                        covers[e, failed] = None  # Singleton lost: zero coverage.
            self.t = self.size
            self.size += 1
            denominators = data.denominators
            for group in data.groups:
                events = [e for e, g in enumerate(data.event_groups) if g == group]
                for failed in [None, *range(n)]:
                    row = {self.t: -1.}
                    for e in events:
                        z = covers.get((e, failed), normal[e])
                        if z is not None:
                            row[z] = row.get(z, 0.) + float(data.weights[e] / denominators[group])
                    self.add(row, 0., np.inf)
            self.add(self.pooled, pooled_floor, np.inf)

    def add(self, coefficients, lower=-np.inf, upper=np.inf):
        row = len(self.lower)
        for column, value in coefficients.items():
            if value:
                self.rows.append(row)
                self.cols.append(column)
                self.values.append(value)
        self.lower.append(lower)
        self.upper.append(upper)

    def logical_or(self, z, sites):
        self.add({z: 1., **{j: -1. for j in sites}}, upper=0.)
        for j in sites:
            self.add({z: 1., j: -1.}, lower=0.)

    def solve(self, objective, time_limit, *, presolve=True):
        c = np.zeros(self.size)
        for column, value in objective.items():
            c[column] = -value  # SciPy minimizes.
        a = coo_array((self.values, (self.rows, self.cols)), shape=(len(self.lower), self.size)).tocsc()
        integer = np.zeros(self.size)
        integer[:len(self.data.sites)] = 1
        start = perf_counter()
        # SciPy forwards backend options verbatim. Tight feasibility tolerances
        # prevent nearly integral choices from contaminating lexicographic fixes.
        with warnings.catch_warnings():
            warnings.filterwarnings("ignore", message="Unrecognized options detected.*", category=RuntimeWarning)
            result = milp(c, integrality=integer, bounds=Bounds(np.zeros(self.size), np.ones(self.size)),
                          constraints=LinearConstraint(a, self.lower, self.upper),
                          options={"mip_rel_gap": 0., "time_limit": time_limit, "presolve": presolve,
                                   "mip_feasibility_tolerance": 1e-9,
                                   "primal_feasibility_tolerance": 1e-9,
                                   "dual_feasibility_tolerance": 1e-9})
        elapsed = perf_counter() - start
        dual = getattr(result, "mip_dual_bound", None)
        gap = getattr(result, "mip_gap", None)
        fields = dict(status=int(result.status), message=result.message, runtime_seconds=elapsed,
                      objective=-float(result.fun) if result.fun is not None else None,
                      upper_bound=-float(dual) if dual is not None and math.isfinite(dual) else None,
                      gap=float(gap) if gap is not None and math.isfinite(gap) else None,
                      nodes=int(result.mip_node_count) if getattr(result, "mip_node_count", None) is not None else None,
                      variables=self.size, constraints=len(self.lower))
        if result.x is None:
            raise NoIncumbent(fields)
        if np.max(np.abs(result.x[:len(self.data.sites)] - np.rint(result.x[:len(self.data.sites)]))) > ATOL:
            raise RuntimeError("Nonintegral monitor choices returned")
        return result.x, fields


def optimize(data, budget, time_limit, robust=False, pooled_floor=0.):
    model = Model(data, budget, robust, pooled_floor)
    objective = {model.t: 1.} if robust else model.pooled
    x, first = model.solve(objective, time_limit)
    phases = [dict(phase="primary", **first)]
    print(f"{'robust' if robust else 'pooled'} primary: {first}", flush=True)

    def tiebreak(objective, name, incumbent):
        try:
            candidate, result = model.solve(objective, time_limit)
        except NoIncumbent as exc:
            if exc.fields["status"] == 2:
                # The prior incumbent satisfies this locked model. Retry the
                # same tie-break without HiGHS presolve's numerical reductions.
                candidate, result = model.solve(objective, time_limit, presolve=False)
                result["presolve_retry"] = exc.fields
                result["runtime_seconds"] += exc.fields["runtime_seconds"]
            elif exc.fields["status"] == 1:
                candidate, result = incumbent, exc.fields
            else:
                raise
        phases.append(dict(phase=name, **result))
        return candidate, result

    if first["status"] == 0:
        model.add(objective, first["objective"] - FIX_TOL, np.inf)
        if robust:
            x, second = tiebreak(model.pooled, "pooled_tiebreak", x)
            if second["status"] == 0:
                model.add(model.pooled, second["objective"] - FIX_TOL, np.inf)
        if not robust or phases[-1]["status"] == 0:
            # Prefer each earlier ID in turn, without large lexicographic costs.
            # Each decision is fixed before optimizing the next one.
            for j, site in enumerate(data.sites):
                x, last = tiebreak({j: 1.}, f"site_id_tiebreak:{site}", x)
                if last["status"] != 0:
                    break
                choice = float(round(x[j]))
                model.add({j: 1.}, choice, choice)
    selected = tuple(s for s, value in zip(data.sites, x) if value > .5)
    return selected, dict(primary=first, phases=phases,
                          runtime_seconds=sum(p["runtime_seconds"] for p in phases),
                          tiebreaks_certified=all(p["status"] == 0 for p in phases))


def score(data, selected):
    """Direct set intersections; does not use MILP coverage-variable values."""
    chosen = set(selected)
    detector_sets = [set(data.sites[j] for j in ds) for ds in data.detectors]
    total = math.fsum(data.weights)
    pooled = (math.fsum(w for w, ds in zip(data.weights, detector_sets) if chosen & ds) / total
              if total else None)
    rows = []
    denominators = data.denominators
    for group in data.groups:
        denominator = denominators[group]
        for failed in ["no_outage", *data.sites]:
            online = chosen - {failed}
            numerator = math.fsum(w for w, g, ds in zip(data.weights, data.event_groups, detector_sets) if g == group and online & ds)
            rows.append(dict(region=group[0], year=group[1], failed_site=failed,
                             numerator=numerator, denominator=denominator,
                             coverage=numerator / denominator if denominator else None))
    # Report an actual selected-monitor outage; full scenarios must agree.
    defined = [r for r in rows if r["coverage"] is not None]
    worst = min((r for r in defined if r["failed_site"] in chosen),
                key=lambda r: (r["coverage"], r["region"], r["year"], r["failed_site"]), default=None)
    if worst is not None:
        assert abs(worst["coverage"] - min(r["coverage"] for r in defined)) <= ATOL
    return pooled, worst, rows


def dump(path, value):
    path.write_text(json.dumps(value, indent=2, allow_nan=False) + "\n")


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def source_hashes(*paths):
    """Hash package sources while preserving the filenames used in run manifests."""
    package_dir = Path(__file__).resolve().parents[1]
    sources = [package_dir / name for name in paths]
    return {path.name: sha(path) for path in sources}


def run(directory, output, budget=9, retention=.9, time_limit=300.):
    if budget != 9 or retention != .9:
        raise ValueError("This focused experiment requires k=9 and retention=0.90")
    if not math.isfinite(time_limit) or time_limit <= 0:
        raise ValueError("Time limit must be positive")
    if output.exists() and any(output.iterdir()):
        raise ValueError("Use a new output directory; existing results will not be overwritten")
    data = load_data(directory)
    output.mkdir(parents=True, exist_ok=True)
    pooled_sites, pooled_solve = optimize(data, budget, time_limit)
    pooled_value, _, _ = score(data, pooled_sites)
    if not math.isclose(pooled_value, pooled_solve["primary"]["objective"], abs_tol=ATOL):
        raise RuntimeError("Direct pooled score disagrees with solver objective")
    proven = pooled_solve["primary"]["status"] == 0
    upper = pooled_solve["primary"]["upper_bound"]
    if upper is None or not math.isfinite(upper):
        raise RuntimeError("No finite pooled bound: cannot report a retention guarantee")
    floor = retention * pooled_value
    guarantee = dict(pooled_optimum_certified=proven,
                     pooled_optimum=pooled_value if proven else None,
                     pooled_incumbent=pooled_value, pooled_upper_bound=upper,
                     coverage_floor=floor, coverage_floor_pct=100 * floor,
                     floor_basis="proven pooled optimum" if proven else "pooled incumbent, not P*",
                     conservative_retention_at_floor=floor / upper if upper > 0 else 1.,
                     interpretation="90% of certified P*" if proven else "Only incumbent-relative floor; cannot claim intended robust optimum or 90% of P*")
    dump(output / "pooled_certificate.json", dict(guarantee=guarantee, solver=pooled_solve, selected_sites=pooled_sites))
    robust_sites, robust_solve = optimize(data, budget, time_limit, robust=True, pooled_floor=floor)
    results, scenarios = [], []
    for name, selected, solved in [("pooled", pooled_sites, pooled_solve), ("outage_robust", robust_sites, robust_solve)]:
        p, worst, rows = score(data, selected)
        if len(selected) != budget or len(set(selected)) != budget:
            raise RuntimeError("Monitor budget fails")
        if p < floor - ATOL:
            raise RuntimeError("Coverage floor fails")
        objective = p if name == "pooled" else worst["coverage"]
        if not math.isclose(objective, solved["primary"]["objective"], abs_tol=ATOL):
            raise RuntimeError("Direct score disagrees with primary solver objective")
        results.append(dict(method=name, k=budget, selected_sites=";".join(selected),
                            pooled_coverage=p, worst_outage_coverage=worst["coverage"],
                            worst_region=worst["region"], worst_year=worst["year"], failed_site=worst["failed_site"],
                            runtime_seconds=solved["runtime_seconds"], solver_status=solved["primary"]["status"],
                            solver_message=solved["primary"]["message"], optimality_gap=solved["primary"]["gap"],
                            objective=objective, objective_upper_bound=solved["primary"]["upper_bound"],
                            coverage_floor_pct=100 * floor,
                            guaranteed_retention_lower_bound=p / upper if upper > 0 else 1.,
                            tiebreaks_certified=solved["tiebreaks_certified"]))
        scenarios.extend(dict(method=name, **row) for row in rows)
    pd.DataFrame(results).to_csv(output / "results.csv", index=False)
    pd.DataFrame(scenarios).to_csv(output / "scenario_coverage.csv", index=False)
    dump(output / "solver.json", dict(pooled=pooled_solve, outage_robust=robust_solve, guarantee=guarantee))
    commit = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    status = subprocess.check_output(["git", "status", "--porcelain"], text=True)
    dump(output / "provenance.json", dict(input_directory=str(directory.resolve()),
         input_sha256={name: sha(directory / name) for name in INPUT_FILES},
         code_sha256=source_hashes(
             "statewide/statewide_compare.py",
             "verification/verify_statewide_comparison.py",
         ),
         python=platform.python_version(), numpy=np.__version__, pandas=pd.__version__, scipy=scipy.__version__,
         solver="HiGHS via scipy.optimize.milp", mip_rel_gap=0.,
         feasibility_tolerances=dict(mip=1e-9, primal=1e-9, dual=1e-9), time_limit_per_phase_seconds=time_limit,
         budget=budget, retention=retention, site_count=len(data.sites), scored_episode_count=len(data.weights),
         group_denominators={f"{g[0]}_{g[1]}": v for g, v in data.denominators.items()},
         git_commit=commit, git_status=status, used_2025=False,
         scope="Full 2023-2024 fitting reference coverage only; archived AirNow, not validated AQS"))
    # This module is deliberately independent of the MILP implementation.
    from monitor_selection.verification.verify_statewide_comparison import verify
    verify(directory, output)
    print(pd.DataFrame(results).to_string(index=False), flush=True)
    print(json.dumps(guarantee, indent=2), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input-dir", type=Path, default=Path("runs/statewide_reference_audit/full_training"))
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--budget", type=int, default=9)
    parser.add_argument("--retention", type=float, default=.9)
    parser.add_argument("--time-limit", type=float, default=300., help="Seconds per solve phase")
    args = parser.parse_args()
    run(args.input_dir, args.output, args.budget, args.retention, args.time_limit)
