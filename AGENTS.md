# PM₂.₅ monitor selection

This is a Python project for an optimization capstone. The pilot compares
historical episode coverage with and without simulated monitor outages in
southwest Pennsylvania. Read README.md for the formulation, source, and results.

## Run the baseline

Use Python 3.11 or 3.12. Install dependencies with
`python -m pip install -r requirements.txt`. Run both configurations from the
repository root without downloading any data:

```sh
python -m monitor_selection.pilot.pilot --panel data/regional_hourly.csv.gz --output runs/pilot
python -m monitor_selection.pilot.pilot --panel data/regional_hourly.csv.gz --output runs/sensitivity_2 --excess 2
```

Use `runs/` for new output. The checked-in `results/` and `sensitivity_2/`
are snapshots of the pilot. Report measured differences if behavior changes.

## Research constraints

- Use 2023–2024 for site eligibility, thresholds, and model selection. Keep
  2025 out of fitting and disclose that it was already inspected in the pilot.
- Distinguish archived AirNow readings from the intended EPA AQS data.
  Retrospective reference episodes are labels, not proof of source or exposure.
- For standalone alerts, use only the selected monitors' available readings at
  prediction time. Use the full reference network only for evaluation labels.
- The proposed next experiment is to compare selection and alert thresholds
  jointly under a false alert budget. Keep the coverage pilot as a baseline.
- Leave credentials, downloaded raw archives, and temporary outputs out of Git.
