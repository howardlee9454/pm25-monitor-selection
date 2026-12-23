"""Behavioral and independent exact-search checks; run with unittest."""
import itertools
from pathlib import Path
import unittest

import numpy as np
import pandas as pd

from monitor_selection.pilot import alerts
from monitor_selection.pilot.pilot import episodes


def panel(values, start="2023-06-01"):
    values = np.asarray(values, dtype=float)
    return pd.DataFrame(dict(a=values, b=np.zeros(len(values)), c=np.zeros(len(values))),
                        index=pd.date_range(start, periods=len(values), freq="h", tz="UTC"))


def policy(sites=("a", "b", "c"), excess=5.):
    return alerts.Policy(sites, tuple(0 if s == "a" else 4 for s in sites),
                         tuple(5. if s == "a" else None for s in sites), excess)


def reference(hourly, start=2, end=8, confirmation=3, deadline=5):
    idx = hourly.index
    events = pd.DataFrame([dict(start=idx[start], end=idx[end], confirmation=idx[confirmation],
                                deadline=idx[deadline], n_sites=1, weight=1., detectors="a", scored=True)])
    evaluable = np.ones(len(idx), dtype=bool)
    evaluable[0] = False
    return alerts.Reference(idx, events, evaluable, (idx >= idx[start]) & (idx <= idx[end]))


class AlertBehaviorTests(unittest.TestCase):
    def test_persistence_missing_and_background_only_sites(self):
        p = panel([20, 20, np.nan, 20, 20, 0])
        active, available = alerts.alert_trace(p, policy())
        np.testing.assert_array_equal(active, [False, True, False, False, True, False])
        self.assertTrue(available.all())  # Two background-only sites still report.
        p.loc[p.index[4], "b"] = np.nan
        p.loc[p.index[4], "c"] = np.nan
        self.assertFalse(alerts.alert_trace(p, policy())[0][4])

    def test_same_site_must_qualify_twice(self):
        p = panel([20, 0, 20, 0])
        p["b"] = [0, 20, 0, 20]
        fitted = alerts.Policy(("a", "b", "c"), (0, 0, 4), (5., 5., None), 5.)
        self.assertFalse(alerts.alert_trace(p, fitted)[0].any())

    def test_gaps_years_and_blocks_reset_persistence(self):
        idx = pd.DatetimeIndex(["2023-12-31T23:00Z", "2024-01-01T00:00Z", "2024-01-01T02:00Z", "2024-01-01T03:00Z"])
        np.testing.assert_array_equal(alerts.consecutive(np.ones(4, dtype=bool), idx), [False, False, False, True])
        p = panel([20, 20, 20])
        self.assertFalse(alerts.alert_trace(p.iloc[1:], policy())[0][0])

    def test_unselected_readings_cannot_change_alerts(self):
        p = panel([20, 20, 0, 20, 20])
        p["unselected"] = 0.
        expected = alerts.alert_trace(p, policy())[0]
        p["unselected"] = [np.nan, 10000., -100., 1., 900.]
        np.testing.assert_array_equal(expected, alerts.alert_trace(p, policy())[0])

    def test_outage_recomputes_background_without_retuning(self):
        p = panel([20, 20, 20])
        p["b"] = 20.
        # Normal median is 20; after losing b the median of [20, 0] is 10.
        self.assertFalse(alerts.alert_trace(p, policy())[0].any())
        self.assertTrue(alerts.alert_trace(p, policy(), "b")[0][1])
        self.assertFalse(alerts.alert_trace(p, policy(), "a")[0].any())
        self.assertFalse(alerts.alert_trace(p, policy(("a", "c")), "c")[0].any())

    def test_deadline_inclusive_and_late_alert_separate(self):
        for high_hours, timely, delay in [([4, 5], True, 2.), ([5, 6], False, 3.), ([2, 3], True, 0.)]:
            p = panel(np.zeros(12))
            p.loc[p.index[high_hours], "a"] = 20.
            metrics, events, _ = alerts.evaluate(p, policy(), reference(p))
            self.assertEqual(metrics["weighted_timely_detection"], float(timely))
            self.assertEqual(metrics["weighted_eventual_detection"], 1.)
            self.assertEqual(events.delay_hours.iloc[0], delay)

    def test_false_hours_starts_unknowns_and_budget(self):
        p = panel([20, 20, 0, 20, 20, 20, 20, 20, 20, 20, 20, 20])
        labels = reference(p)
        metrics, _, trace = alerts.evaluate(p, policy(), labels, false_budget=.01)
        self.assertEqual(metrics["false_alert_hours"], 4)
        self.assertEqual(metrics["negative_hours"], 4)
        self.assertEqual(metrics["false_alert_starts"], 1)
        self.assertEqual(metrics["alert_hours"], 9)
        self.assertTrue(metrics["budget_violated"])
        self.assertTrue(trace.loc[p.index[1], "false_alert"])
        labels.evaluable[1] = False
        metrics, _, _ = alerts.evaluate(p, policy(), labels)
        self.assertEqual(metrics["false_alert_hours"], 3)
        self.assertEqual(metrics["alert_hours_label_unknown"], 1)

    def test_boundary_episodes_mask_negatives_but_are_unscored(self):
        p = panel([20, 20, 0, 0, 0, 20, 20, 20])
        labels = alerts.make_reference(p, pd.Series(dict(a=5., b=5., c=5.)))
        self.assertEqual(len(labels.events), 2)
        self.assertFalse(labels.events.scored.any())
        self.assertTrue(labels.in_episode[0])
        metrics, _, _ = alerts.evaluate(p, policy(), labels)
        self.assertEqual(metrics["episodes"], 0)
        self.assertIsNone(metrics["weighted_timely_detection"])
        self.assertEqual(metrics["false_alert_hours"], 0)

    def test_unavailable_selected_sites_do_not_remove_reference_episodes(self):
        p = panel(np.zeros(12))
        labels = reference(p)
        p.loc[:, :] = np.nan
        metrics, _, _ = alerts.evaluate(p, policy(), labels)
        self.assertEqual(metrics["episodes"], 1)
        self.assertEqual(metrics["weighted_timely_detection"], 0.)


class OptimizationTests(unittest.TestCase):
    def test_search_matches_independent_cartesian_enumeration(self):
        rng = np.random.default_rng(37)
        for _ in range(20):
            options = [[alerts.Option(tuple(int(rng.integers(0, 64)) for _ in range(2)), int(rng.integers(0, 16)))
                        for _ in range(4)] + [alerts.Option((0, 0), 0)] for _ in range(3)]
            weights, caps = [12, 6, 4, 3], [3, 2]
            candidates = []
            for choices in itertools.product(range(5), repeat=3):
                hits, false = 0, [0, 0]
                for i, qi in enumerate(choices):
                    opt = options[i][qi]
                    hits |= opt.hits
                    false = [a | b for a, b in zip(false, opt.false_bits)]
                counts = [m.bit_count() for m in false]
                if all(n <= cap for n, cap in zip(counts, caps)):
                    score = sum(w for i, w in enumerate(weights) if hits & (1 << i))
                    candidates.append((score, sum(counts), choices))
            expected = min(candidates, key=lambda x: (-x[0], x[1], x[2]))
            actual, stats = alerts.search_policies(options, weights, caps)
            self.assertEqual(actual, expected)
            self.assertEqual(stats["possible_leaves"], 125)

    def test_zero_budget_silent_fallback_and_deterministic_ties(self):
        options = [[alerts.Option((1,), 1)] * 4 + [alerts.Option((0,), 0)]] * 3
        result, _ = alerts.search_policies(options, [1], [0])
        self.assertEqual(result, (0, 0, (4, 4, 4)))
        options = [[alerts.Option((0,), 0)] * 5] * 3
        self.assertEqual(alerts.search_policies(options, [1], [0])[0], (0, 0, (0, 0, 0)))

    def test_cached_masks_match_live_rule_and_year_caps(self):
        rng = np.random.default_rng(3)
        p = pd.DataFrame(rng.uniform(0, 40, (96, 3)), columns=["a", "b", "c"],
                         index=pd.date_range("2023-12-30", periods=96, freq="h", tz="UTC"))
        labels = alerts.make_reference(p, p.quantile(.5))
        table = p.quantile(list(alerts.QUANTILES[:-1])).reset_index(drop=True)
        options = alerts.policy_options(p, ("a", "b", "c"), 2., table, labels)
        for choices in itertools.product([0, 3, 4], repeat=3):
            fitted = alerts.Policy(("a", "b", "c"), choices,
                                    tuple(None if qi == 4 else float(table.loc[qi, s]) for qi, s in zip(choices, p)), 2.)
            active = alerts.bits(alerts.alert_trace(p, fitted)[0])
            expected_hits = sum(1 << i for i, mask in enumerate(labels.event_masks()) if active & mask)
            hits, false = 0, [0, 0]
            for i, qi in enumerate(choices):
                hits |= options[i][qi].hits
                false = [a | b for a, b in zip(false, options[i][qi].false_bits)]
            self.assertEqual(hits, expected_hits)
            for j, year in enumerate([2023, 2024]):
                self.assertEqual(false[j], active & alerts.bits(labels.negatives & (p.index.year == year)))

    def test_future_rows_cannot_enter_fit(self):
        p = panel([20, 20, 0], start="2025-01-01")
        with self.assertRaisesRegex(ValueError, "before 2025"):
            alerts.fit(p, 2)


class BundledDataTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.panel = alerts.load_panel(Path("data/regional_hourly.csv.gz"))

    def test_reference_extraction_retains_pilot_events(self):
        training = self.panel.loc[self.panel.index.year < 2025]
        sites = alerts.eligible_sites(training)
        thresholds = training[sites].quantile(.95)
        year = training.loc[training.index.year == 2023, sites]
        reference = alerts.make_reference(year, thresholds)
        expected = episodes(year, thresholds)
        self.assertEqual(len(reference.events), 193)
        np.testing.assert_array_equal(reference.events.n_sites, expected.n_sites)
        np.testing.assert_allclose(reference.events.weight, expected.weight)

    def test_2025_perturbation_cannot_change_fitted_configurations(self):
        p = self.panel.copy()
        cutoff = pd.Timestamp("2023-07-01", tz="UTC")
        original, info = alerts.fit(p.loc[p.index < cutoff], 3)
        p.loc[p.index.year == 2025, :] = 1e9
        changed, other = alerts.fit(p.loc[p.index < cutoff], 3)
        self.assertEqual(original, changed)
        self.assertEqual(info["reference_thresholds"], other["reference_thresholds"])
        self.assertEqual(set(original), {"joint", "sequential_pooled", "sequential_robust"})
        labels = alerts.make_reference(p.loc[p.index < cutoff, info["eligible_sites"]], pd.Series(info["reference_thresholds"]))
        for name, fitted in original.items():
            metrics, _, _ = alerts.evaluate(p.loc[p.index < cutoff], fitted, labels)
            self.assertFalse(metrics["budget_violated"])
            self.assertAlmostEqual(metrics["weighted_timely_detection"], info["methods"][name]["weighted_timely_detection"])


if __name__ == "__main__":
    unittest.main()
