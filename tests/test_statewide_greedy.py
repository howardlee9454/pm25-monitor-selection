"""Focused tests of marginal episode weights and deterministic site ordering."""
import unittest

import numpy as np

from monitor_selection.statewide.statewide_compare import Data
from monitor_selection.statewide.statewide_greedy import greedy_select


class GreedyTests(unittest.TestCase):
    def test_overlap_is_removed_from_weighted_marginal_gain(self):
        group = ("West", 2023)
        data = Data(("a", "b", "c"), (group,), ((0,), (0, 1), (1,), (2,)),
                    np.array([1., .5, .5, .75]), (group,) * 4)
        chosen, trace = greedy_select(data, 3)
        self.assertEqual(chosen, ("a", "c", "b"))
        self.assertEqual([pick["marginal_weight"] for pick in trace], [1.5, .75, .5])
        self.assertEqual([pick["newly_covered_episodes"] for pick in trace], [2, 1, 1])
        self.assertEqual(trace[-1]["pooled_coverage"], 1.)

    def test_ties_use_site_id_at_each_step_even_with_unsorted_input(self):
        group = ("West", 2024)
        data = Data(("c", "b", "a"), (group,), ((2,), (0, 1)),
                    np.array([.5, .5]), (group,) * 2)
        chosen, trace = greedy_select(data, 3)
        self.assertEqual(chosen, ("a", "b", "c"))
        self.assertEqual([pick["marginal_weight"] for pick in trace], [.5, .5, 0.])

    def test_2025_labels_cannot_enter_selection(self):
        group = ("West", 2025)
        data = Data(("site",), (group,), ((0,),), np.array([1.]), (group,))
        with self.assertRaisesRegex(ValueError, "fitting episodes"):
            greedy_select(data, 1)
