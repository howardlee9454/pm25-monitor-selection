"""Checks for fixed regional label definitions and analytical outage auditing."""
from pathlib import Path
import tempfile
import unittest

import numpy as np
import pandas as pd

from monitor_selection.statewide import statewide_labels as labels


def fixture():
    sites = [f"42-{county}-{i:04d}" for county in ("003", "001", "029") for i in (1, 2, 3)]
    panel = pd.DataFrame(0., index=pd.date_range("2023-06-01", periods=12, freq="h", tz="UTC"), columns=sites)
    return panel, labels.site_regions(sites), pd.Series(5., index=sites)


class StatewideLabelTests(unittest.TestCase):
    def test_county_partition_and_geographic_assignments(self):
        self.assertEqual(len(labels.COUNTY_NAMES), 67)
        self.assertEqual(set(labels.COUNTY_NAMES.values()), set(labels.COUNTY_DEP))
        self.assertEqual(sum(len(s.split()) for s in labels.DEP_COUNTIES.values()), 67)
        assignments = labels.site_regions(["420030064", "420490003", "420270100", "420110011", "420770004", "421010055"])
        self.assertEqual(assignments.region.tolist(), ["West", "West", "Central", "Central", "East", "East"])
        self.assertTrue(assignments.loc["42-003-0064", "southwest_case"])

    def test_adjacent_runs_merge_with_fixed_detector_weights(self):
        panel, assignments, thresholds = fixture()
        panel.loc[panel.index[[2, 3]], "42-003-0001"] = 20.
        panel.loc[panel.index[[4, 5]], "42-003-0002"] = 20.
        # A one-hour spike is not an episode.
        panel.loc[panel.index[9], "42-003-0003"] = 20.
        events, _ = labels.extract_reference(panel, thresholds, assignments)
        self.assertEqual(len(events), 1)
        e = events.iloc[0]
        self.assertEqual(e.start_utc, panel.index[2])
        self.assertEqual(e.end_utc, panel.index[5])
        self.assertEqual(e.confirmation_utc, panel.index[3])
        self.assertEqual(e.confirmation_offsets_h, "1;3")
        self.assertEqual(e.n_sites, 2)
        self.assertEqual(e.weight, .5)
        self.assertTrue(e.scored)

    def test_missing_reference_hours_break_persistence(self):
        panel, assignments, thresholds = fixture()
        panel.loc[panel.index[[2, 3]], "42-003-0001"] = 20.
        panel.loc[panel.index[3], "42-003-0003"] = np.nan
        events, hours = labels.extract_reference(panel, thresholds, assignments)
        self.assertTrue(events.empty)
        self.assertEqual(hours.loc[hours.region == "West", "reference_reporting_hours"].iloc[0], 11)

    def test_boundaries_and_regions_stay_separate(self):
        panel, assignments, thresholds = fixture()
        for site in ["42-003-0001", "42-029-0001"]:
            panel.loc[panel.index[[0, 1, 4, 5, 10, 11]], site] = 20.
        events, hours = labels.extract_reference(panel, thresholds, assignments)
        self.assertEqual(len(events), 6)
        self.assertEqual(int(events.scored.sum()), 2)
        self.assertEqual(int(hours.boundary_episodes_excluded.sum()), 4)
        expected_west = events.loc[events.region == "West"].reset_index(drop=True)
        expected_east = events.loc[events.region == "East"].reset_index(drop=True)
        original = panel.copy()
        panel.loc[:, assignments.index[assignments.region == "East"]] = 10000.
        changed, _ = labels.extract_reference(panel, thresholds, assignments)
        pd.testing.assert_frame_equal(expected_west, changed.loc[changed.region == "West"].reset_index(drop=True))
        original.loc[:, assignments.index[assignments.region == "West"]] = 10000.
        changed, _ = labels.extract_reference(original, thresholds, assignments)
        pd.testing.assert_frame_equal(expected_east, changed.loc[changed.region == "East"].reset_index(drop=True))

    def test_new_year_resets_confirmation(self):
        panel, assignments, thresholds = fixture()
        panel.index = pd.date_range("2023-12-31T20:00Z", periods=12, freq="h")
        panel.loc[panel.index[[3, 4]], "42-003-0001"] = 20.
        events, _ = labels.extract_reference(panel, thresholds, assignments)
        self.assertTrue(events.empty)

    def test_reference_gap_censors_adjacent_episode(self):
        panel, assignments, thresholds = fixture()
        panel.loc[panel.index[[2, 3]], "42-003-0001"] = 20.
        panel.loc[panel.index[4], "42-003-0003"] = np.nan
        events, hours = labels.extract_reference(panel, thresholds, assignments)
        self.assertEqual(len(events), 1)
        self.assertFalse(events.scored.iloc[0])
        self.assertEqual(events.censor_reason.iloc[0], "reference_gap")
        self.assertEqual(hours.gap_episodes_excluded.sum(), 1)

    def test_analytical_outage_bound_matches_direct_removal(self):
        rows = [dict(region="West", year=2023, detectors="a", n_sites=1, weight=1., scored=True)] * 18
        rows += [dict(region="West", year=2023, detectors="a;b", n_sites=2, weight=.5, scored=True)] * 2
        events = pd.DataFrame(rows)
        hours = pd.DataFrame([dict(region="West", year=2023, reference_sites=3, reference_reporting_fraction=1.)])
        result = labels.support_audit(events, hours).iloc[0]
        direct = min(sum(e.weight for e in events.itertuples() if set(e.detectors.split(";")) - {f}) / events.weight.sum()
                     for f in ["a", "b", "c"])
        self.assertAlmostEqual(result.full_network_worst_outage_coverage, direct)
        self.assertTrue(result.supported)
        self.assertEqual(result.worst_lost_site, "a")
        events.loc[:, "detectors"] = "a"
        events.loc[:, "n_sites"] = 1
        events.loc[:, "weight"] = 1.
        unsupported = labels.support_audit(events, hours).iloc[0]
        self.assertFalse(unsupported.supported)
        self.assertEqual(unsupported.full_network_worst_outage_coverage, 0.)

    def test_future_data_and_duplicate_physical_sites_rejected(self):
        panel, _, _ = fixture()
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "panel.csv"
            panel.index = pd.date_range("2025-01-01", periods=12, freq="h", tz="UTC")
            panel.to_csv(path, index_label="utc")
            with self.assertRaisesRegex(ValueError, "2025"):
                labels.load_training(path)
            panel.index = pd.date_range("2023-01-01", periods=12, freq="h", tz="UTC")
            panel["420030001"] = 0.
            panel.to_csv(path, index_label="utc")
            with self.assertRaisesRegex(ValueError, "physical sites"):
                labels.load_training(path)

    def test_empty_groups_and_season_assignment(self):
        panel, assignments, thresholds = fixture()
        events, hours = labels.extract_reference(panel, thresholds, assignments)
        support = labels.support_audit(events, hours)
        self.assertFalse(support.supported.any())
        self.assertTrue(support.full_network_worst_outage_coverage.isna().all())
        self.assertEqual([labels.season(pd.Timestamp(2024, m, 1)) for m in [1, 3, 6, 9, 12]], ["DJF", "MAM", "JJA", "SON", "DJF"])


if __name__ == "__main__":
    unittest.main()
