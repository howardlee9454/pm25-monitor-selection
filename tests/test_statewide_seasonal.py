"""Targeted checks on seasonal activation and fixed-identity outage scoring."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import pandas as pd

from monitor_selection.statewide.statewide_compare import data_from_episodes, score
from monitor_selection.statewide.statewide_seasonal import fit_networks, label_table, score_schedule
from monitor_selection.statewide.statewide_seasonal_inputs import SEASONS, with_season_year
from monitor_selection.verification.verify_statewide_seasonal import direct_schedule


def label_rows(starts, detectors):
    result = pd.DataFrame(dict(start_utc=pd.to_datetime(starts, utc=True), detectors=detectors))
    result["year"] = result.start_utc.dt.year
    result["end_utc"] = result.start_utc + pd.Timedelta(hours=2)
    result["region"] = "West"
    result["n_sites"] = result.detectors.str.split(";").str.len()
    result["weight"] = 1 / result.n_sites
    result["scored"] = True
    result["event_id"] = range(len(result))
    return with_season_year(result)


class SeasonalTests(unittest.TestCase):
    def test_december_and_january_share_winter_year(self):
        rows = label_rows(["2023-12-15", "2024-01-15", "2024-02-29", "2024-12-15"], ["a"] * 4)
        self.assertEqual(list(rows.season), ["DJF"] * 4)
        self.assertEqual(list(rows.season_year), [2024, 2024, 2024, 2025])
        self.assertEqual(list(rows.year), [2023, 2024, 2024, 2024])

    def test_episode_across_season_boundary_only_scores_in_start_season(self):
        rows = label_rows(["2025-05-31 23:00"], ["a"])
        active = dict.fromkeys(SEASONS, ("b",))
        active["MAM"] = ("a",)
        groups = [("West", 2025)]
        annual = score_schedule(rows, active, ["a", "b"], groups)[0]
        spring = score_schedule(rows[rows.season == "MAM"], active, ["a", "b"], groups)[0]
        summer = score_schedule(rows[rows.season == "JJA"], active, ["a", "b"], groups)[0]
        self.assertEqual((annual, spring, summer), (1., 1., None))

    def test_failed_site_stays_fixed_even_when_inactive_in_other_seasons(self):
        rows = label_rows(["2025-01-10", "2025-07-10"], ["a", "b"])
        active = {"DJF": ("a",), "JJA": ("b",), "MAM": ("a",), "SON": ("b",)}
        annual, worst, cases = score_schedule(rows, active, ["a", "b"], [("West", 2025)])
        self.assertEqual(annual, 1.)
        self.assertEqual(worst["coverage"], .5)
        self.assertEqual({r["failed_site"]: r["coverage"] for r in cases}, {"no_outage": 1., "a": .5, "b": .5})
        winter = score_schedule(rows[rows.season == "DJF"], active, ["a", "b"], [("West", 2025)])[2]
        self.assertEqual(next(row["coverage"] for row in winter if row["failed_site"] == "b"), 1.)
        independent = [dict(row._asdict(), detectors=frozenset(row.detectors.split(";")))
                       for row in rows.itertuples(index=False)]
        self.assertEqual(direct_schedule(independent, [2025], "evaluation", "annual", ["a", "b"], active)[:2],
                         (1., (.5, "West", 2025, "a")))

    def test_identical_nine_sites_match_legacy_fixed_scores(self):
        selected = tuple(str(i) for i in range(9))
        known = tuple(str(i) for i in range(10))
        rows = label_rows(["2025-01-01", "2025-04-01", "2025-07-01", "2025-10-01"],
                          ["0;1", "0", "8", "9"])
        groups = [("West", 2025)]
        old = score(data_from_episodes(pd.DataFrame({"site": known, "region": "West"}), rows, groups), selected)
        new = score_schedule(rows, dict.fromkeys(SEASONS, selected), known, groups)
        self.assertEqual(old[0], new[0])
        self.assertEqual(old[1]["coverage"], new[1]["coverage"])
        self.assertEqual([row["coverage"] for row in old[2]], [row["coverage"] for row in new[2]])

    def test_evaluation_episodes_rejected_by_both_fitting_entry_points(self):
        rows = label_rows(["2024-12-01", "2025-01-01"], ["a", "a"])
        with TemporaryDirectory() as directory:
            output = Path(directory) / "episodes.csv"
            rows.to_csv(output, index=False)
            with self.assertRaisesRegex(ValueError, "calendar year"):
                label_table(output, (2023, 2024))
        with self.assertRaisesRegex(ValueError, "cannot enter optimization"):
            fit_networks(None, rows, (2023, 2024), "DJF", 1.)
