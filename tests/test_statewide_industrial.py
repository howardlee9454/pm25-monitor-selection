"""Targeted regression tests for industrial seasonal selection."""
import unittest

import pandas as pd

from monitor_selection.statewide.statewide_industrial import episode_priority, normalize, proximity, sector, weighted_fit


def facility(facility_id, state, longitude, tons, naics="331110"):
    return dict(facility=facility_id, state=state, lat=39.831,
                lon=longitude, naics=naics, sector=sector(naics), reported_tons=tons)


class IndustrialWeightingTests(unittest.TestCase):
    def test_buffer_crosses_border_and_excludes_nonindustrial_and_outside_facilities(self):
        monitors = pd.DataFrame([dict(site="42-045-0002", lat=39.831, lon=-75.350)])
        candidates = [
            facility("pa", "PA", -75.350, 3.0),
            facility("nj", "NJ", -75.300, 5.0),
            facility("outside", "NJ", -75.200, 100.0),
            facility("nonindustrial", "NJ", -75.300, 100.0, "562212"),
            facility("missing", "NJ", -75.310, None),
        ]
        scores, linked = proximity(monitors, candidates)
        self.assertEqual({r["facility"] for r in linked}, {"pa", "nj", "missing"})
        self.assertEqual(scores[0]["reported_tons"], 8)
        self.assertEqual(scores[0]["cross_border_reported_facilities"], 1)
        self.assertEqual(scores[0]["unreported_industrial_facilities"], 1)
        self.assertEqual(scores[0]["status"], "partial")

    def test_missing_report_and_reported_zero_are_distinguished(self):
        monitors = pd.DataFrame([dict(site="fixture", lat=39.831, lon=-75.350)])
        missing, _ = proximity(monitors, [facility("unknown", "NJ", -75.310, None)])
        zero, _ = proximity(monitors, [facility("zero", "NJ", -75.310, 0)])
        self.assertEqual(missing[0]["status"], "no_reported_primary_pm25")
        self.assertEqual(zero[0]["status"], "zero_in_inventory")
        self.assertEqual(missing[0]["reported_facilities"], 0)
        self.assertEqual(zero[0]["reported_facilities"], 1)
        with self.assertRaisesRegex(ValueError, "no variation"):
            normalize(missing + zero)

    def test_multi_site_episode_uses_full_detector_mean(self):
        scores = {"low": .2, "high": .8, "non_detector": 1.0}
        detectors = ["low", "high"]
        self.assertEqual(episode_priority(detectors, scores), .5)

    def test_zero_multiplier_uses_original_weights_and_site_id_tie_break(self):
        ids = [f"42-003-{number:04d}" for number in range(1, 11)]
        sites = pd.DataFrame(dict(site=ids, region="West"))
        labels = pd.DataFrame([dict(region="West", year=2022, season="MAM",
                                    detectors=site, n_sites=1, weight=1.0,
                                    industrial_score=float(site == ids[-1]))
                               for site in ids])
        baseline, _ = weighted_fit(sites, labels, "MAM", 0., 30)
        industrial, _ = weighted_fit(sites, labels, "MAM", 1., 30)
        self.assertEqual(baseline, tuple(ids[:9]))
        self.assertEqual(industrial, (*ids[:8], ids[-1]))
        with self.assertRaisesRegex(ValueError, "Evaluation-year"):
            weighted_fit(sites, labels.assign(year=2025), "MAM", 0., 30)


if __name__ == "__main__":
    unittest.main()
