"""Plot the Random-placement performance panel from one minimal AE run."""
import argparse
from datetime import datetime, timezone
import json
import math
import mmap
import os
from pathlib import Path
import re
from statistics import geometric_mean
import sys
import tempfile


BENCHMARKS = ("dedup", "blackscholes", "swaptions", "freqmine", "fluidanimate",
              "cachebw", "bwmem", "btree", "bfs", "lud", "multilevel", "nw",
              "pathfinder", "particlefilter")
THREADS = (4, 16, 64)
SCHEMES = ("cgv", "plst")
COLORS = ("#8ECFC9", "#d899c3", "#82b0d2")
RUN_ID = re.compile(r"(\d{8}T\d{6}Z)-[\w-]+")
SWITCH = re.compile(rb"Switched CPUS @ tick (\d+)")
EXIT = re.compile(rb"Exiting @ tick (\d+) because exiting with last active thread context")
BANDWIDTH = re.compile(rb"time\[(\d+)\]\s*=\s*([\d.]+(?:[Ee][+-]?\d+)?)\s*GBps\b")


def read_json(path):
    with path.open() as stream:
        return json.load(stream)


def batch_time(directory, profile="minimal"):
    submission = directory / "submission.json"
    if submission.is_file():
        group = read_json(submission).get("lsf_group", "")
        prefix = f"/plst-{profile}-"
        if not group.startswith(prefix):
            return None
        run_id = group[len(prefix):]
    else:
        meta = read_json(directory / "manifest.json")
        scope = meta.get("scope", "").lower().replace(" ", "")
        if profile == "minimal":
            matches = meta.get("build_profile") == "minimal" and "fig.14" in scope and "random" in scope
        else:
            matches = "fig.15" in scope and ("conti" in scope or "xcluster" in scope)
        if not matches:
            return None
        run_id = meta.get("run_id", "")
        if not RUN_ID.fullmatch(run_id) and meta.get("created_utc"):
            return datetime.fromisoformat(meta["created_utc"].replace("Z", "+00:00")).timestamp()
    match = RUN_ID.fullmatch(run_id)
    if match:
        return datetime.strptime(match[1], "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc).timestamp()
    return None


def latest_batch(results, profile="minimal", pattern="t*_*_*/status.json", live_or_completed=False):
    candidates = []
    for directory in results.iterdir():
        if not directory.is_dir():
            continue
        try:
            stamp = batch_time(directory, profile)
        except FileNotFoundError:
            continue
        except (ValueError, OSError) as error:
            print(f"Skipping unreadable batch metadata in {directory.name}: {error}", file=sys.stderr)
            continue
        if stamp is not None:
            candidates.append((stamp, directory))
    for _, directory in sorted(candidates, reverse=True):
        paths = directory.glob(pattern)
        if live_or_completed:
            # LSF submission indexes may still say SUBMITTED after cancellation.
            states = {read_json(path).get("state") for path in paths}
            if "RUNNING" in states or ("EXITED_OK" in states and "INTERRUPTED" not in states):
                return directory
            continue
        for path in paths:
            state = read_json(path)
            if state.get("started_utc") or state.get("state") in ("RUNNING", "EXITED_OK", "FAILED"):
                return directory
    raise ValueError(f"No started {profile} batch found in {results}. Pass its directory explicitly.")


def measure(batch, bench, threads, scheme, placement=None):
    suffix = f"_{placement}" if placement else ""
    case = batch / f"t{threads}_{bench}{suffix}_{scheme}"
    status = read_json(case / "status.json")
    if status.get("state") != "EXITED_OK" or status.get("returncode") != 0:
        raise ValueError(status.get("state", "no case state"))
    with (case / "gem5.log").open("rb") as stream, mmap.mmap(
            stream.fileno(), 0, access=mmap.ACCESS_READ) as log:
        exits = EXIT.findall(log)
        if len(exits) != 1:
            raise ValueError("missing or ambiguous normal exit tick")
        if bench == "bwmem":
            readings = BANDWIDTH.findall(log)
            rates = {int(i): float(rate) for i, rate in readings}
            if (len(readings) != threads or set(rates) != set(range(threads))
                    or not all(math.isfinite(r) and r > 0 for r in rates.values())):
                raise ValueError("expected one positive bandwidth per worker")
            return math.fsum(rates.values())
        switches = SWITCH.findall(log)
        if len(switches) != 1 or int(exits[0]) <= int(switches[0]):
            raise ValueError("missing or invalid ROI tick interval")
        return int(exits[0]) - int(switches[0])


def performance(batch, bench, threads, placement, notes):
    values = {}
    for scheme in ("fbv", *SCHEMES):
        try:
            values[scheme] = measure(batch, bench, threads, scheme,
                                     None if placement == "Random" else placement)
        except (OSError, ValueError) as error:
            reason = error.strerror if isinstance(error, OSError) else str(error)
            notes.append(f"Unavailable {bench} {placement} {threads}T {scheme.upper()}: {reason}")
    if "fbv" not in values:
        return {}
    baseline = values["fbv"]
    return {scheme: (values[scheme] / baseline if bench == "bwmem" else baseline / values[scheme])
            for scheme in SCHEMES if scheme in values}


def collect(batch):
    bars, notes = {}, []
    for bench in BENCHMARKS:
        for threads in THREADS:
            for scheme, ratio in performance(batch, bench, threads, "Random", notes).items():
                bars[bench, threads, scheme] = ratio
    if not bars:
        raise ValueError("No completed FBV/scheme pair with usable measurements in this batch.")
    for threads in THREADS:
        for scheme in SCHEMES:
            missing = [b for b in BENCHMARKS if (b, threads, scheme) not in bars]
            if missing:
                notes.append(f"Blank {threads}T {scheme.upper()}: {', '.join(missing)} and geomean")
            else:
                bars["geomean", threads, scheme] = geometric_mean(bars[b, threads, scheme] for b in BENCHMARKS)
    return bars, notes


def select_font(font, scratch, fm):
    if font == "-":
        data = sys.stdin.buffer.read()
        font = None
        if data:
            font = scratch / "host-font.ttf"
            font.write_bytes(data)
    fallback = None
    if font:
        from fontTools.ttLib import TTFont, TTLibError

        try:
            with Path(font).open("rb") as stream:
                collection = stream.read(4) == b"ttcf"
            if collection:
                # The PDF backend needs one standalone face from a TTC/OTC.
                index = int(os.environ.get("PLST_PLOT_FONT_INDEX", "0")) & 0xffff
                with TTFont(font, fontNumber=index) as face:
                    font = scratch / ("host-face.otf" if face.sfntVersion == "OTTO" else "host-face.ttf")
                    face.save(font)
            fm.fontManager.addfont(font)
            if collection:
                # Prefer the extracted face even if the original TTC is installed locally.
                entries = fm.fontManager.ttflist
                entries.insert(0, entries.pop())
            fallback = fm.FontProperties(fname=font).get_name()
        except (RuntimeError, OSError, ValueError, TTLibError) as error:
            print(f"Host font unavailable: {error}", file=sys.stderr)
    try:
        fm.findfont("Tw Cen MT", fallback_to_default=False)
        return "Tw Cen MT"
    except ValueError:
        default = fm.findfont(fm.FontProperties(family=["sans-serif"]))
        return fallback or fm.FontProperties(fname=default).get_name()


def set_performance_axis(ax, bars):
    low = min(bars.values())
    bottom_tick = 7 if low >= 0.69 else math.floor(10 * low)
    ticks = [i / 10 for i in range(bottom_tick, 11)]
    ax.set_ylabel("Norm. Perf. over FBV", fontsize=41, labelpad=-3)
    ax.set_yticks(ticks, [f"${v:.1f}$" for v in ticks])
    ax.set_ylim(ticks[0] - 0.01, 1.01)


def draw(root, batch, bars, notes, font, scratch):
    os.environ["MPLCONFIGDIR"] = str(scratch)
    import matplotlib
    matplotlib.use("Agg")
    from matplotlib import font_manager, pyplot as plt
    from matplotlib.patches import Patch

    family = select_font(font, scratch, font_manager)
    print(f"Font: {family}")
    plt.rcParams.update({"font.family": family, "pdf.fonttype": 42})
    labels = (*BENCHMARKS, "geomean")
    width = 0.85 / 8
    fig, ax = plt.subplots(figsize=(42, 6))
    for i, (threads, color) in enumerate(zip(THREADS, COLORS)):
        for j, scheme in enumerate(SCHEMES):
            xs, ys = [], []
            for k, bench in enumerate(labels):
                key = (bench, threads, scheme)
                if key in bars:
                    xs.append(k + (2*i + j - 3.5)*width)
                    ys.append(min(bars[key], 1.0))
            ax.bar(xs, ys, width=width, facecolor=color, edgecolor="black",
                   hatch="." if scheme == "plst" else None)
    ax.set_xlim(-0.5, len(labels)-0.5)
    set_performance_axis(ax, bars)
    ax.set_xticks(range(len(labels)), labels)
    ax.tick_params(axis="both", labelsize=41, pad=1)
    fig.autofmt_xdate(rotation=10)
    ax.minorticks_off()
    ax.grid(axis="y", ls="--")
    handles = [Patch(facecolor=c, edgecolor="black", label=f"{t} Threads")
               for t, c in zip(THREADS, COLORS)]
    handles.extend(Patch(facecolor="white", edgecolor="black", label=s.upper(),
                         hatch="." if s == "plst" else None) for s in SCHEMES)
    legend = fig.legend(handles=handles, ncol=5, loc="upper center", bbox_to_anchor=(0.36, 0.96),
                        frameon=False, fontsize=41, labelspacing=0.5, columnspacing=0.5, handletextpad=0.05)
    fig.tight_layout(rect=(0, 0, 1, 0.82))
    subject = "\n".join([f"Batch {batch.name}. Bars use completed FBV/scheme pairs.", *notes])
    output = root / "picture" / "minimal_results.pdf"
    output.parent.mkdir(exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=output.parent, suffix=".pdf", delete=False) as tmp:
        pending = Path(tmp.name)
    try:
        fig.savefig(pending, bbox_inches="tight", bbox_extra_artists=(ax.yaxis.label, legend),
                    metadata={"Title": "PLST minimal benchmark performance", "Subject": subject})
        os.chmod(pending, 0o666 & ~current_umask())
        os.replace(pending, output)
    finally:
        pending.unlink(missing_ok=True)
        plt.close(fig)
    print(f"Wrote picture/{output.name}")


def current_umask():
    mask = os.umask(0)
    os.umask(mask)
    return mask


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True, type=Path)
    parser.add_argument("--font", default="")
    parser.add_argument("batch", nargs="?", type=Path)
    args = parser.parse_args()
    batch = args.batch or latest_batch(args.root / "results")
    if args.batch and any((batch / f).exists() for f in ("manifest.json", "submission.json")):
        if batch_time(batch) is None:
            raise ValueError(f"{batch.name} is not a Fig. 14 minimal batch.")
    print(f"Batch: {batch.name}", flush=True)
    bars, notes = collect(batch)
    with tempfile.TemporaryDirectory(prefix="plst-plot-") as tmp:
        draw(args.root, batch, bars, notes, args.font, Path(tmp))


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError) as error:
        sys.exit(f"Plot failed: {error}")
