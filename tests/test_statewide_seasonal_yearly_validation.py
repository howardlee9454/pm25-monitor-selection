"""Regression checks for the chronological split and rotation diagnostic."""
import unittest
from unittest.mock import patch

import numpy as np
import pandas as pd

from monitor_selection.statewide.statewide_compare import Data, Model, NoIncumbent, optimize
from monitor_selection.statewide.statewide_seasonal_inputs import SEASONS, calendar
from monitor_selection.statewide.statewide_seasonal_yearly_validation import INTENDED, fitting_reference, make_schedule, rotation_summary


class YearlyValidationTests(unittest.TestCase):
    def test_eval_values_and_sites_cannot_change_fitting_reference(self):
        known = [f"42-{county}-{i:04d}" for county in ("003", "001", "101") for i in range(1, 4)]
        panel = pd.DataFrame(5., index=calendar(2020, 2024), columns=known)
        panel["42-101-0004"] = np.nan
        panel.loc[panel.index.year >= 2023, known + ["42-101-0004"]] = 50_000.
        years, training, roster, threshold = fitting_reference(panel, 2023)
        self.assertEqual(years, (2020, 2021, 2022))
        self.assertEqual(training.index.max().year, 2022)
        self.assertEqual(set(roster.index), set(known))
        self.assertTrue(threshold.eq(5.).all())
        self.assertNotIn("coverage_2023", roster)

    def test_order_changes_only_the_seasons_and_summary_counts_ties(self):
        learned = {s: (s,) for s in SEASONS}
        swapped = make_schedule(learned, ("MAM", "DJF", "JJA", "SON"))
        self.assertEqual(swapped["DJF"], learned["MAM"])
        self.assertCountEqual(swapped.values(), learned.values())
        correct = dict(assignment=INTENDED, pooled_coverage=.5, worst_outage_coverage=.25)
        fixed = dict(pooled_coverage=.6, worst_outage_coverage=.20)
        other = [dict(assignment="b", pooled_coverage=.55, worst_outage_coverage=.25),
                 dict(assignment="c", pooled_coverage=.40, worst_outage_coverage=.28)]
        counts = rotation_summary(fixed, correct, [correct, *other])
        self.assertAlmostEqual(counts["online_median_other"], .475)
        self.assertEqual(counts["online_other_beat"], 1)
        self.assertEqual(counts["outage_other_beat_or_tied"], 2)
        self.assertEqual(counts["outage_of_24_beat_fixed"], 3)

    def test_locked_tie_break_retries_same_model_without_presolve(self):
        group = ("West", 2022)
        data = Data(("a", "b", "c"), (group,), ((0,), (1,), (2,)),
                    np.ones(3), (group,) * 3)
        real_solve = Model.solve
        calls = []

        def inject(model, objective, limit, *, presolve=True):
            calls.append((objective.copy(), len(model.lower), presolve))
            if len(calls) == 2:
                raise NoIncumbent(dict(status=2, runtime_seconds=.01))
            return real_solve(model, objective, limit, presolve=presolve)

        with patch.object(Model, "solve", inject):
            selected, solver = optimize(data, 2, 30.)
        self.assertEqual(selected, ("a", "b"))
        self.assertEqual(calls[1][:2], calls[2][:2])
        self.assertEqual((calls[1][2], calls[2][2]), (True, False))
        self.assertEqual(solver["phases"][1]["presolve_retry"]["status"], 2)
        self.assertTrue(solver["tiebreaks_certified"])
