"""Plot 64-thread placement sensitivity from one scheduling and one minimal batch."""
import argparse
import os
from pathlib import Path
from statistics import geometric_mean
import sys
import tempfile

from plst_minimal_plot import (SCHEMES, batch_time, current_umask, latest_batch,
                               performance, select_font, set_performance_axis)


SUITES = (
    ("PARSEC", ("dedup", "blackscholes", "swaptions", "freqmine", "fluidanimate")),
    ("Rodinia", ("btree", "bfs", "lud", "nw", "pathfinder", "particlefilter")),
    ("Microbenchmarks", ("cachebw", "bwmem", "multilevel")),
)
# Placement colors from the paper. Solid and dotted bars encode CGV and PLST.
PLACEMENTS = (("Conti", "Contiguous", "#8ECFC9"), ("Random", "Random", "#FFBE7A"),
              ("Xcluster", "Cross Group", "#82b0d2"))


def resolve_batch(path, results, profile):
    if path is None:
        return latest_batch(results, profile, "t64_*/status.json", live_or_completed=True)
    if any((path / name).is_file() for name in ("submission.json", "manifest.json")):
        if batch_time(path, profile) is None:
            raise ValueError(f"Expected a {profile} batch in {path}")
    else:
        layout = "t64_*_[cfp]*"
        if profile == "minimal":
            matches = any(len(case.name.split("_")) == 3 for case in path.glob(layout))
        else:
            matches = any(case.name.split("_")[-2] in ("Conti", "Xcluster") for case in path.glob(layout))
        if not matches:
            raise ValueError(f"No {profile} case directories in {path}")
    return path


def collect(schedule, minimal):
    bars, notes = {}, []
    for suite, benches in SUITES:
        for bench in benches:
            for placement, _, _ in PLACEMENTS:
                source = minimal if placement == "Random" else schedule
                ratios = performance(source, bench, 64, placement, notes)
                for scheme, value in ratios.items():
                    bars[bench, placement, scheme] = value
        for placement, _, _ in PLACEMENTS:
            for scheme in SCHEMES:
                members = [(b, placement, scheme) for b in benches]
                key = (suite, placement, scheme)
                if all(m in bars for m in members):
                    bars[key] = geometric_mean(bars[m] for m in members)
                else:
                    names = ", ".join(m[0] for m in members if m not in bars)
                    notes.append(f"Blank {suite} geomean, {placement} {scheme.upper()}: missing {names}")
    if not bars:
        raise ValueError("No usable performance ratios in the selected batches.")
    return bars, notes


def draw(output, bars, notes, font, scratch):
    os.environ["MPLCONFIGDIR"] = str(scratch)
    import matplotlib
    matplotlib.use("Agg")
    from matplotlib import font_manager, pyplot as plt
    from matplotlib.patches import Patch

    family = select_font(font, scratch, font_manager)
    print(f"Font: {family}")
    plt.rcParams.update({"font.family": family, "pdf.fonttype": 42})
    fig, ax = plt.subplots(figsize=(42, 6))
    columns = [b for suite, benches in SUITES for b in (*benches, suite)]
    suite_names = {s for s, _ in SUITES}
    width = 0.85 / 6
    for i, (placement, _, color) in enumerate(PLACEMENTS):
        for j, scheme in enumerate(SCHEMES):
            xs, ys = [], []
            for k, name in enumerate(columns):
                key = (name, placement, scheme)
                if key not in bars:
                    continue
                x = k + (2*i + j - 2.5)*width
                xs.append(x)
                ys.append(min(bars[key], 1.0))
            ax.bar(xs, ys, width=width, facecolor=color, edgecolor="black",
                   hatch="." if scheme == "plst" else None)
    ax.set_xlim(-0.5, len(columns)-0.5)
    set_performance_axis(ax, bars)
    ax.set_xticks(range(len(columns)), ["geomean" if b in suite_names else b for b in columns])
    ax.tick_params(axis="both", labelsize=41, pad=1)
    fig.autofmt_xdate(rotation=10)
    ax.minorticks_off()
    ax.grid(axis="y", ls="--")
    handles = [Patch(facecolor=c, edgecolor="black", label=label) for _, label, c in PLACEMENTS]
    handles.extend(Patch(facecolor="white", edgecolor="black", label=s.upper(),
                         hatch="." if s == "plst" else None) for s in SCHEMES)
    legend = fig.legend(handles=handles, ncol=5, loc="upper center", bbox_to_anchor=(0.36, 0.96),
                        frameon=False, fontsize=41, labelspacing=0.5, columnspacing=0.5,
                        handletextpad=0.05)
    group_lines = []
    start = 0
    for name, benches in SUITES:
        end = start + len(benches) + 1
        ax.text((start+end-1)/2, 1.02, name, ha="center",
                transform=ax.get_xaxis_transform(), fontsize=39)
        if end < len(columns):
            group_lines.append(ax.axvline(end-0.5, color="black", ls="--", lw=3,
                                          clip_on=False, zorder=0.5))
            ax.get_xticklabels()[end].set_bbox(dict(facecolor="white", edgecolor="none", pad=0.2))
        start = end
    fig.tight_layout(rect=(0, 0, 1, 0.82))
    fig.canvas.draw()
    renderer = fig.canvas.get_renderer()
    bottom = min(label.get_window_extent(renderer).y0 for label in ax.get_xticklabels())
    for line in group_lines:
        line.set_ydata([ax.transAxes.inverted().transform((0, bottom))[1], 1])

    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=output.parent, suffix=".pdf", delete=False) as tmp:
        pending = Path(tmp.name)
    try:
        fig.savefig(pending, bbox_inches="tight", bbox_extra_artists=(legend, ax.yaxis.label),
                    metadata={"Title": "64-thread scheduling sensitivity", "Subject": "\n".join(notes)})
        os.chmod(pending, 0o666 & ~current_umask())
        os.replace(pending, output)
    finally:
        pending.unlink(missing_ok=True)
        plt.close(fig)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True, type=Path)
    parser.add_argument("--font", default="")
    parser.add_argument("schedule", nargs="?", type=Path)
    parser.add_argument("minimal", nargs="?", type=Path)
    args = parser.parse_args()
    results_root = args.root / "results"
    if args.schedule and not args.minimal and (
            any(args.schedule.glob("*/submission.json")) or any(args.schedule.glob("*/manifest.json"))):
        results_root = args.schedule
        args.schedule = None
    schedule = resolve_batch(args.schedule, results_root, "schedule-sensitivity")
    minimal = resolve_batch(args.minimal, results_root, "minimal")
    bars, notes = collect(schedule, minimal)
    notes[:0] = [f"Scheduling batch: {schedule.name}", f"64-thread Random batch: {minimal.name}"]
    for note in notes:
        print(note)
    output = args.root / "picture/thread_sensitivity_results.pdf"
    with tempfile.TemporaryDirectory(prefix="plst-plot-") as tmp:
        draw(output, bars, notes, args.font, Path(tmp))
    print(f"Wrote picture/{output.name}")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError) as error:
        sys.exit(f"Plot failed: {error}")
