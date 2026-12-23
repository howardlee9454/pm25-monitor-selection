"""Regression check for statewide aggregation and the pilot county filter."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import pandas as pd

from monitor_selection.data.fetch_airnow import prepare_period
from monitor_selection.statewide.statewide_labels import load_training


class ArchiveTests(unittest.TestCase):
    def test_statewide_mode_keeps_other_regions_and_uses_physical_site_median(self):
        with TemporaryDirectory() as directory:
            data = Path(directory) / "data.csv"
            meta = Path(directory) / "meta.csv"
            rows = [
                ("420030064", "003", "Permanent", "PA", "west_a"),
                ("420030064", "003", "Permanent", "PA", "west_b"),
                ("421010055", "101", "Permanent", "PA", "east"),
                ("420010001", "001", "Permanent", "PA", "central"),
                ("420110011", "011", "Temporary", "PA", "temporary"),
                ("390010001", "001", "Permanent", "OH", "ohio"),
            ]
            col = ["AQSID", "airnow_countyAQSCode", "airnow_monitorType", "stateCode", "deviceDeploymentID"]
            pd.DataFrame(rows, columns=col).assign(latitude=40., longitude=-78.,
                                                   locationName="test").to_csv(meta, index=False)
            data.write_text(
                "datetime,west_a,west_b,east,central,temporary,ohio\n"
                "2024-12-31T23:00:00Z,4,8,10,11,12,13\n"
                "2025-01-01T00:00:00Z,4,8,10,11,12,13\n"
                "2025-01-01T01:00:00Z,-1,8,,11,12,13\n"
            )
            files = {"data": data, "meta": meta}
            southwest, _ = prepare_period(files, 2025, 1)
            statewide, _ = prepare_period(files, 2025, 1, counties=None)
            self.assertEqual(list(southwest.columns), ["42-003-0064"])
            self.assertEqual(set(statewide.columns), {"42-003-0064", "42-101-0055", "42-001-0001"})
            self.assertEqual(list(statewide["42-003-0064"]), [6., 8.])
            self.assertTrue(pd.isna(statewide["42-101-0055"].iloc[1]))
            self.assertTrue((statewide.index.year == 2025).all())
            panel = Path(directory) / "hourly.csv"
            statewide.to_csv(panel)
            with self.assertRaisesRegex(ValueError, "2025"):
                load_training(panel)
