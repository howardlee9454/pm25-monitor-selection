"""Prepare the public USFS AirFire mirror of EPA AirNow hourly PM2.5."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import argparse
import time
import urllib.request

import pandas as pd

BASE = "https://airfire-data-exports.s3.us-west-2.amazonaws.com/monitoring/v2/airnow"
COUNTIES = {"003", "005", "007", "051", "125", "129"}


def get_period(year, cache, month=None):
    stamp = str(year) if month is None else f"{year}{month:02d}"
    files = {}
    for kind in ("data", "meta"):
        name = f"airnow_PM2.5_{stamp}_{kind}.csv.gz"
        path = cache / name
        if not path.exists():
            url = f"{BASE}/{year}/data/{name}"
            for attempt in range(3):
                try:
                    with urllib.request.urlopen(url, timeout=30) as response:
                        blob = response.read()
                    if not blob.startswith(b"\x1f\x8b"):
                        raise ValueError(f"Not gzip: {name}")
                    path.with_suffix(".partial").write_bytes(blob)
                    path.with_suffix(".partial").replace(path)
                    break
                except (TimeoutError, OSError):
                    if attempt == 2:
                        raise
                    time.sleep(1 + attempt)
        files[kind] = path
    return files


def prepare_period(files, year, month=None, *, counties=COUNTIES):
    meta = pd.read_csv(files["meta"], dtype={"AQSID": str, "airnow_countyAQSCode": str},
                       usecols=["AQSID", "airnow_countyAQSCode", "airnow_monitorType", "stateCode",
                                "deviceDeploymentID", "latitude", "longitude", "locationName"])
    keep = ((meta.stateCode == "PA") & (meta.airnow_monitorType == "Permanent")
            & meta.AQSID.str.fullmatch(r"42[0-9]{7}", na=False))
    if counties is not None:
        keep &= meta.airnow_countyAQSCode.isin(counties)
    meta = meta.loc[keep].copy()
    meta = meta.set_index("deviceDeploymentID")
    if not meta.index.is_unique:
        raise ValueError(f"Duplicate deployment metadata: {files['meta']}")
    meta.index.name = "deployment"
    meta["site"] = meta.AQSID.str[:2] + "-" + meta.AQSID.str[2:5] + "-" + meta.AQSID.str[5:]
    raw = pd.read_csv(files["data"], usecols=lambda c: c == "datetime" or c in meta.index)
    raw["datetime"] = pd.to_datetime(raw["datetime"], utc=True)
    if raw.datetime.duplicated().any() or len(raw.columns) == 1:
        raise ValueError(f"Invalid timestamps or no matching sites: {files['data']}")
    raw = raw.set_index("datetime")
    start = pd.Timestamp(year=year, month=month or 1, day=1, tz="UTC")
    offset = pd.DateOffset(years=1) if month is None else pd.DateOffset(months=1)
    raw = raw.loc[(raw.index >= start) & (raw.index < start + offset)]
    raw.index.name = "utc"
    raw = raw.where(raw >= 0)
    sites = meta.loc[raw.columns, "site"]
    raw.columns = sites
    hourly = raw.T.groupby(level=0).median().T
    return hourly, meta.reset_index()


def combine(annual, directory):
    panel = pd.concat([x[0] for x in annual]).sort_index()
    if panel.index.duplicated().any():
        raise ValueError("Duplicate timestamps across annual files")
    expected = pd.date_range("2023-01-01", "2026-01-01", inclusive="left", freq="h", tz="UTC")
    if not panel.index.isin(expected).all():
        raise ValueError("Unexpected timestamps in annual files")
    missing_hours = len(expected.difference(panel.index))
    panel = panel.reindex(expected)
    print(f"Archive lacks {missing_hours} UTC hours; recorded as missing")
    meta = pd.concat([x[1] for x in annual], ignore_index=True)
    locations = meta.groupby("site").agg(lat=("latitude", "median"), lon=("longitude", "median"),
                                        name=("locationName", "first"))
    panel.to_csv(directory / "regional_hourly.csv.gz", index_label="utc")
    locations.to_csv(directory / "locations.csv")
    print(f"{len(panel)} hourly rows, {len(panel.columns)} sites")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, default=Path("data"))
    args = parser.parse_args()
    cache = args.data_dir / "airnow_cache"
    cache.mkdir(parents=True, exist_ok=True)
    with ThreadPoolExecutor(max_workers=6) as executor:
        periods = [(2023, None), (2024, None)] + [(2025, m) for m in range(1, 13)]
        jobs = {executor.submit(get_period, y, cache, m): (y, m) for y, m in periods}
        monthly_and_annual = [prepare_period(job.result(), *period) for job, period in jobs.items()]
    combine(monthly_and_annual, args.data_dir)
