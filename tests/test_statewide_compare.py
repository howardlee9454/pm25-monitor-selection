"""MILP checks against independent exhaustive set scoring on small networks."""
import csv
import itertools
import json
from pathlib import Path
import tempfile
import unittest

import numpy as np

from monitor_selection.statewide import statewide_compare as compare
from monitor_selection.verification.verify_statewide_comparison import direct_scores, verify


def fixture(seed=42):
    rng = np.random.default_rng(seed)
    names = tuple("abcdefgh")
    detectors, groups = [], []
    for group, possible in [(('West', 2023), range(4)), (('East', 2024), range(4, 8))]:
        for _ in range(14):
            n = int(rng.integers(1, 4))
            detectors.append(tuple(sorted(int(i) for i in rng.choice(list(possible), n, replace=False))))
            groups.append(group)
    weights = np.asarray([1 / len(ds) for ds in detectors])
    data = compare.Data(names, tuple(sorted(set(groups))), tuple(detectors), weights, tuple(groups))
    raw = [dict(group=group, weight=float(w), detectors=frozenset(names[j] for j in ds))
           for ds, w, group in zip(detectors, weights, groups)]
    return data, raw


class ExactModelTests(unittest.TestCase):
    def test_empty_group_has_undefined_coverage_and_does_not_set_minimum(self):
        data, raw = fixture()
        empty = ("Central", 2024)
        data.groups = (*data.groups, empty)
        selected = ("a", "b", "e", "f")
        expected = direct_scores(raw, data.sites, selected, data.groups)
        pooled, worst, scenarios = compare.score(data, selected)
        self.assertAlmostEqual(pooled, expected[0])
        self.assertEqual(worst, expected[1])
        self.assertNotEqual((worst["region"], worst["year"]), empty)
        empty_cases = [r for r in scenarios if (r["region"], r["year"]) == empty]
        self.assertEqual(len(empty_cases), len(data.sites) + 1)
        self.assertTrue(all(r["coverage"] is None and r["denominator"] == 0 for r in empty_cases))
        no_events = compare.Data(data.sites, (empty,), (), np.array([]), ())
        self.assertEqual(compare.score(no_events, selected)[:2], (None, None))
        self.assertEqual(direct_scores([], data.sites, selected, (empty,))[:2], (None, None))

    def test_pooled_optimum_and_lexicographic_ties_match_enumeration(self):
        data, raw = fixture()
        subsets = list(itertools.combinations(data.sites, 4))
        values = {s: direct_scores(raw, data.sites, s)[0] for s in subsets}
        optimum = max(values.values())
        expected = min(s for s in subsets if abs(values[s] - optimum) < 1e-10)
        chosen, result = compare.optimize(data, 4, 30.)
        self.assertEqual(chosen, expected)
        self.assertAlmostEqual(result["primary"]["objective"], optimum)
        self.assertAlmostEqual(result["primary"]["upper_bound"], optimum)
        self.assertEqual(result["primary"]["status"], 0)
        self.assertEqual(result["primary"]["gap"], 0.)

    def test_robust_optimum_floor_and_tiebreaks_match_enumeration(self):
        for seed in [3, 42]:
            data, raw = fixture(seed)
            values = {s: direct_scores(raw, data.sites, s)[:2] for s in itertools.combinations(data.sites, 4)}
            floor = .9 * max(value[0] for value in values.values())
            feasible = {s: (p, worst["coverage"]) for s, (p, worst) in values.items() if p >= floor - 1e-10}
            # Exact priorities: robust objective, pooled coverage, sorted IDs.
            expected = min(feasible, key=lambda s: (-feasible[s][1], -feasible[s][0], s))
            selected, solved = compare.optimize(data, 4, 30., robust=True, pooled_floor=floor)
            self.assertEqual(selected, expected)
            self.assertAlmostEqual(solved["primary"]["objective"], feasible[expected][1])
            self.assertEqual(solved["primary"]["status"], 0)
            self.assertEqual(solved["primary"]["gap"], 0.)

    def test_exact_or_including_failed_singleton(self):
        data, raw = fixture()
        selected = ("a", "b", "e", "f")
        model = compare.Model(data, 4, robust=True)
        for j, site in enumerate(data.sites):
            value = float(site in selected)
            model.add({j: 1.}, value, value)
        solution, result = model.solve({model.t: 1.}, 30.)
        pooled, worst, _ = direct_scores(raw, data.sites, selected)
        self.assertAlmostEqual(result["objective"], worst["coverage"])
        expected = [float(bool(set(selected) & e["detectors"])) for e in raw]
        np.testing.assert_allclose(solution[len(data.sites):len(data.sites) + len(raw)], expected, atol=compare.ATOL)
        self.assertAlmostEqual(sum(solution[j] * value for j, value in model.pooled.items()), pooled)

    def test_pooled_floor_can_make_model_infeasible(self):
        data, _ = fixture()
        with self.assertRaisesRegex(RuntimeError, "No feasible incumbent"):
            compare.optimize(data, 4, 30., robust=True, pooled_floor=1.1)


AUDIT = Path("runs/statewide_reference_audit/full_training")
RESULTS = Path("runs/statewide_k9_20261126")


@unittest.skipUnless(AUDIT.exists(), "Audited inputs are local artifacts")
class AuditInputTests(unittest.TestCase):
    def test_expected_counts_and_fixed_denominators(self):
        data = compare.load_data(AUDIT)
        self.assertEqual(len(data.sites), 30)
        self.assertEqual(len(data.weights), 786)
        self.assertEqual(len(data.groups), 6)
        self.assertEqual(sum(len(d) == 1 for d in data.detectors), 442)

    def test_unsupported_group_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory)
            for name in compare.INPUT_FILES:
                (target / name).write_bytes((AUDIT / name).read_bytes())
            with (target / "support.csv").open(newline="") as stream:
                reader = csv.DictReader(stream)
                rows, fields = list(reader), reader.fieldnames
            rows[0]["supported"] = "False"
            with (target / "support.csv").open("w", newline="") as stream:
                writer = csv.DictWriter(stream, fieldnames=fields)
                writer.writeheader()
                writer.writerows(rows)
            with self.assertRaisesRegex(ValueError, "unsupported"):
                compare.load_data(target)

    def test_2025_and_changed_weights_rejected(self):
        for field, value, message in [("year", "2025", "2023-2024"), ("weight", "0.123", "weight")]:
            with tempfile.TemporaryDirectory() as directory:
                target = Path(directory)
                for name in compare.INPUT_FILES:
                    (target / name).write_bytes((AUDIT / name).read_bytes())
                path = target / "episodes.csv"
                with path.open(newline="") as stream:
                    reader = csv.DictReader(stream)
                    rows, fields = list(reader), reader.fieldnames
                next(r for r in rows if r["scored"].lower() == "true")[field] = value
                with path.open("w", newline="") as stream:
                    writer = csv.DictWriter(stream, fieldnames=fields)
                    writer.writeheader()
                    writer.writerows(rows)
                with self.assertRaisesRegex(ValueError, message):
                    compare.load_data(target)


@unittest.skipUnless((RESULTS / "results.csv").exists(), "Comparison has not run yet")
class IndependentVerificationTests(unittest.TestCase):
    def test_nonfinite_scenario_coverage_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory)
            for name in ("results.csv", "solver.json", "provenance.json"):
                (target / name).write_bytes((RESULTS / name).read_bytes())
            with (RESULTS / "scenario_coverage.csv").open(newline="") as stream:
                reader = csv.DictReader(stream)
                rows, fields = list(reader), reader.fieldnames
            for value in ("NaN", "inf", "-inf"):
                with self.subTest(value=value):
                    rows[-1]["coverage"] = value
                    with (target / "scenario_coverage.csv").open("w", newline="") as stream:
                        writer = csv.DictWriter(stream, fieldnames=fields)
                        writer.writeheader()
                        writer.writerows(rows)
                    with self.assertRaisesRegex(ValueError, r"Non-finite value in scenario_coverage.coverage"):
                        verify(AUDIT, target)

    def test_saved_run_verifies_and_tampering_is_detected(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory)
            for source in RESULTS.iterdir():
                if source.is_file():
                    (target / source.name).write_bytes(source.read_bytes())
            verified = verify(AUDIT, target)
            self.assertTrue(verified["passed"])
            results = target / "results.csv"
            with results.open(newline="") as stream:
                reader = csv.DictReader(stream)
                rows, fields = list(reader), reader.fieldnames
            rows[0]["pooled_coverage"] = str(float(rows[0]["pooled_coverage"]) - .01)
            with results.open("w", newline="") as stream:
                writer = csv.DictWriter(stream, fieldnames=fields)
                writer.writeheader()
                writer.writerows(rows)
            with self.assertRaises(ValueError):
                verify(AUDIT, target)


if __name__ == "__main__":
    unittest.main()
