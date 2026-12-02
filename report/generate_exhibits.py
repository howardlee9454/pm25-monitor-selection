"""Render the final report exhibits from the verified report-analysis CSVs."""
import argparse
import csv
import math
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

HERE = Path(__file__).resolve().parent
ANALYSIS = HERE.parent / "report_analysis"
OBJECTIVES = {"pooled": "Statewide", "outage_robust": "Outage-aware"}
COLORS = {"pooled": "#23587e", "outage_robust": "#984217"}
DEPLOYMENTS = ("fixed", "seasonal")
SEASONS = ("DJF", "MAM", "JJA", "SON")
BUDGETS = (3, 6, 9, 12, 15, 18)
LIMIT = 9


def read(name):
    with (ANALYSIS / name).open(newline="", encoding="utf-8") as stream:
        return list(csv.DictReader(stream))


def keyed(rows, *fields):
    lookup = {}
    for row in rows:
        key = tuple(row[field] for field in fields)
        if key in lookup:
            raise ValueError(f"Duplicate source row: {key}")
        lookup[key] = row
    return lookup


def save_figure(fig, directory, name):
    fig.savefig(directory / f"{name}.pdf", metadata={"CreationDate": None})
    fig.savefig(directory / f"{name}.png", dpi=600)
    plt.close(fig)


def rotation_figure(directory):
    years = ("2023", "2024", "2025")
    rows = keyed(read("inputs/yearly_comparison.csv"), "evaluation_year", "objective")
    if set(rows) != {(year, objective) for year in years for objective in OBJECTIVES}:
        raise ValueError("Expected both paired objectives for each evaluation year")

    fig, ax = plt.subplots(figsize=(3.35, 2.12))
    fig.subplots_adjust(left=.153, right=.972, top=.82, bottom=.226)
    positions = np.arange(len(years))
    ax.set_axisbelow(True)
    ax.grid(axis="x", color=".87", linewidth=.5)
    ax.axvline(0, color=".20", linewidth=.8)
    for objective, offset in zip(OBJECTIVES, (-.18, .18)):
        differences = []
        for year in years:
            row = rows[year, objective]
            delta = float(row["worst_outage_difference_pp"])
            original = float(row["seasonal_worst_outage_pct"]) - float(row["fixed_worst_outage_pct"])
            if not math.isclose(delta, original, abs_tol=1e-10):
                raise ValueError(f"Seasonal minus fixed difference disagrees for {year}, {objective}")
            differences.append(delta)
        bars = ax.barh(
            positions + offset, differences, .28, label=OBJECTIVES[objective],
            color=COLORS[objective], edgecolor=COLORS[objective], linewidth=.65,
            hatch="///" if objective == "outage_robust" else None,
        )
        if objective == "outage_robust":
            for bar in bars:
                bar.set_facecolor("white")
        ax.bar_label(bars, labels=[f"{value:+.2f}" for value in differences], padding=3, fontsize=7.4)
    ax.set(yticks=positions, yticklabels=years, xlim=(-6, 24.5), xticks=(-5, 0, 5, 10, 15, 20),
           xlabel="Seasonal minus fixed worst-outage coverage (pp)")
    ax.invert_yaxis()
    ax.tick_params(axis="y", length=0, pad=5)
    ax.spines["left"].set_visible(False)
    ax.legend(loc="lower center", bbox_to_anchor=(.5, 1.03), ncol=2, frameon=False)
    save_figure(fig, directory, "figure_1_rotation_by_year")


def budget_figure(sweep, directory):
    rows = {(int(r["k"]), r["objective"], r["schedule"]): r
            for (_, multiplier, _, _), r in sweep.items() if float(multiplier) == 0}
    required = {(k, objective, deployment) for k in BUDGETS for objective in OBJECTIVES
                for deployment in DEPLOYMENTS}
    if set(rows) != required:
        raise ValueError("Expected the complete standard-weight budget sweep")
    fig, axes = plt.subplots(1, 2, figsize=(7, 2.44), sharey=True)
    fig.subplots_adjust(left=.078, right=.987, bottom=.20, top=.755, wspace=.11)
    for ax, column, title in zip(
        axes, ("online_pct", "worst_outage_pct"), ("Statewide, all monitors online", "Worst region, one monitor offline")
    ):
        ax.set_axisbelow(True)
        ax.grid(axis="y", color=".87", linewidth=.5)
        ax.axvline(LIMIT, color=".32", linestyle=(0, (1, 2)), linewidth=1.15)
        ax.text(LIMIT + .23, 94, "Assumed limit (9)", color=".20", va="center", fontsize=7.5)
        for objective in OBJECTIVES:
            for deployment in DEPLOYMENTS:
                values = [float(rows[k, objective, deployment][column]) for k in BUDGETS]
                if not all(0 <= v <= 100 for v in values):
                    raise ValueError(f"Invalid percentage in {column}")
                ax.plot(BUDGETS, values, label=f"{OBJECTIVES[objective]} {deployment}",
                        color=COLORS[objective], marker="o" if objective == "pooled" else "s",
                        markerfacecolor="white" if deployment == "fixed" else COLORS[objective],
                        linestyle="--" if deployment == "fixed" else "-", linewidth=1.25, markersize=3.6)
        ax.set(title=title, xticks=BUDGETS, xlim=(2.4, 18.6), ylim=(-3, 102),
               yticks=(0, 25, 50, 75, 100), xlabel="Active monitors")
    axes[0].set_ylabel("Weighted coverage (%)")
    handles, labels = axes[0].get_legend_handles_labels()
    fig.legend(handles, labels, loc="upper center", bbox_to_anchor=(.5, .99), ncol=4,
               frameon=False, handlelength=2.6)
    save_figure(fig, directory, "figure_2_budget_sweep")


def seasonal_rows(sweep):
    labels = read("inputs/industrial_evaluation_episodes.csv")
    coverage = read("outputs/consolidated_results.csv")
    scored = sum(r["scored"] == "True" for r in labels)
    high_priority = sum(r["high_proximity"] == "True" for r in labels if r["scored"] == "True")
    if (scored, high_priority) != (259, 33):
        raise ValueError("Unexpected 2025 evaluation denominators")

    rows = []
    for objective in OBJECTIVES:
        for multiplier, weights in (("0.0", "Standard"), ("1.0", "Industrial")):
            row = sweep[str(LIMIT), multiplier, objective, "seasonal"]
            baseline = [r for r in coverage if (
                r["test_year"], r["objective"], r["schedule"], r["weights"], r["method"]
            ) == ("2025", objective, "seasonal", weights.lower(), "MILP")]
            if baseline:
                ref, = baseline
                for field in ("online_pct", "worst_outage_pct", "priority_caught"):
                    if not math.isclose(float(ref[field]), float(row[field]), abs_tol=1e-10):
                        raise ValueError(f"Verified outputs disagree on {field} for {objective}, {weights}")
            season_sets = row["selected_by_season"].split(" | ")
            caught, total = int(row["priority_caught"]), int(row["priority_total"])
            if (len(season_sets) != len(SEASONS)
                    or any(len(set(ids.split(";"))) != LIMIT for ids in season_sets)
                    or not 0 <= caught <= total == high_priority):
                raise ValueError("Seasonal row has inconsistent rosters or priority counts")
            rows.append((OBJECTIVES[objective], weights, f"{float(row['online_pct']):.2f}",
                         f"{float(row['worst_outage_pct']):.2f}", str(caught), str(total)))
    return rows


def matched_rows():
    scores = keyed(read("outputs/matched_algorithms.csv"), "schedule", "method")
    rosters = {}
    for row in read("outputs/rosters.csv"):
        if (row["test_year"], row["training"], row["objective"], row["weights"]) == (
            "2025", "2020–2024", "pooled", "standard"
        ):
            key = row["schedule"], row["method"], row["season"]
            rosters.setdefault(key, []).append(row["site"])
    certified = keyed((r for r in read("inputs/seasonal_fits.csv")
                       if (r["window"], r["objective"], r["certified"]) == ("long", "pooled", "True")), "period")

    rows = []
    for deployment in DEPLOYMENTS:
        greedy, milp = [scores[deployment, method] for method in ("Greedy", "MILP")]
        for season in SEASONS:
            period = "annual" if deployment == "fixed" else season
            certified_ids = set(certified[(period,)]["selected_sites"].split(";"))
            for method in ("Greedy", "MILP"):
                sites = rosters[deployment, method, season]
                if len(sites) != LIMIT or len(certified_ids) != LIMIT or set(sites) != certified_ids:
                    raise ValueError(f"{method} {deployment} {season} IDs differ from the certified roster")
        for field in ("train_pct", "online_pct"):
            if not math.isclose(float(greedy[field]), float(milp[field]), abs_tol=1e-10):
                raise ValueError(f"Greedy and MILP differ for {deployment} {field}")
        rows.append((deployment.capitalize(), f"{float(milp['train_pct']):.2f}",
                     f"{float(milp['online_pct']):.2f}", "Yes"))
    return rows


def save_table(directory, name, fields, rows, alignment, headers, display):
    with (directory / f"{name}.csv").open("w", newline="", encoding="utf-8") as stream:
        writer = csv.writer(stream)
        writer.writerow(fields)
        writer.writerows(rows)
    tex = [
        "% Generated by report/generate_exhibits.py. Use inside a table float.",
        r"\begingroup",
        r"\footnotesize",
        r"\setlength{\tabcolsep}{2pt}",
        r"\renewcommand{\arraystretch}{1.15}",
        r"\begin{tabular*}{\columnwidth}{@{\extracolsep{\fill}}" + alignment + r"@{}}",
        r"\hline",
        " & ".join(headers) + r" \\",
        r"\hline",
        *[" & ".join(display(row)) + r" \\" for row in rows],
        r"\hline",
        r"\end{tabular*}",
        r"\endgroup",
    ]
    (directory / f"{name}.tex").write_text("\n".join(tex) + "\n", encoding="utf-8")


def generate(output):
    figures, tables = output / "figures", output / "tables"
    for path in (figures, tables):
        path.mkdir(parents=True, exist_ok=True)
    sweep = keyed(read("outputs/experiments.csv"), "k", "multiplier", "objective", "schedule")
    seasonal, matched = seasonal_rows(sweep), matched_rows()
    with plt.rc_context({
        "font.family": "DejaVu Sans", "font.size": 8, "axes.titlesize": 8.5,
        "axes.spines.top": False, "axes.spines.right": False, "axes.linewidth": .6,
        "xtick.labelsize": 7.5, "ytick.labelsize": 7.5, "legend.fontsize": 7.5,
        "pdf.fonttype": 42,
    }):
        rotation_figure(figures)
        budget_figure(sweep, figures)
    save_table(tables, "table_1_seasonal_models",
               ("objective", "training_weights", "statewide_coverage_pct", "worst_outage_coverage_pct",
                "priority_caught", "priority_total"), seasonal, "llrrr",
               ("Objective", r"\shortstack[l]{Training\\weights}", r"\shortstack[r]{Statewide\\online}",
                r"\shortstack[r]{Worst\\outage}", r"\shortstack[r]{Priority\\caught}"),
               lambda r: (*r[:2], f"{r[2]}\\%", f"{r[3]}\\%", f"{r[4]}/{r[5]}"))
    save_table(tables, "table_s1_matched_greedy",
               ("deployment", "shared_training_statewide_coverage_pct", "shared_2025_statewide_coverage_pct",
                "greedy_milp_site_ids_match"), matched, "lrrr",
               ("Deployment", r"\shortstack[r]{Training\\online}", r"\shortstack[r]{2025\\online}",
                r"\shortstack[r]{Site IDs\\match}"),
               lambda r: (r[0], f"{r[1]}\\%", f"{r[2]}\\%", r[3]))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=HERE, help="Write figures/ and tables/ here")
    generate(parser.parse_args().output)
