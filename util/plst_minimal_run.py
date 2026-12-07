#!/usr/bin/env python3
"""Run the PLST sensitivity experiments (Python 3.6+)."""

import argparse
from collections import deque
import datetime
from fnmatch import fnmatchcase
import getpass
import hashlib
from itertools import product
import json
import os
import re
from pathlib import Path
import shlex
import shutil
import signal
import socket
import subprocess
import sys
import time
import uuid


ROOT = Path(__file__).resolve().parents[1]
CONFIG = "configs/deprecated/example/se.py"
PARSEC_BENCHMARKS = ("dedup", "blackscholes", "swaptions", "freqmine", "fluidanimate")
BENCHMARKS = PARSEC_BENCHMARKS + (
    "btree", "bfs", "lud", "nw", "pathfinder", "particlefilter",
    "cachebw", "bwmem", "multilevel",
)
SCHEMES = {"fbv": (0, 1), "cgv": (1, 4), "plst": (2, 4)}
# Launch these schemes one at a time after the group's other selected schemes exit.
DEFERRED_SCHEMES = {
    "t16_dedup": ("cgv",),
    "t64_freqmine": ("plst",),
    "t64_lud_Conti": ("cgv", "plst"),
}
CORES_PER_GROUP = 3
STOP_SIGNAL = 0


def now():
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def write_json(path, value):
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n")
    temporary.replace(path)


def sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def request_stop(signum, _frame):
    global STOP_SIGNAL
    STOP_SIGNAL = signum


def group_priority(threads, benchmark):
    if threads == 64:
        return 3
    if benchmark in ("freqmine", "swaptions"):
        return 1 if threads == 16 else 2
    return 4 if threads == 16 else 5


def group_id(threads, benchmark, placement):
    key = "t{}_{}".format(threads, benchmark)
    return key if placement == "Random" else key + "_" + placement


def group_plan(args, batch, run_id):
    groups = []
    for threads, benchmark, placement in product(args.threads, args.benchmarks, args.placements):
        key = group_id(threads, benchmark, placement)
        deferred = DEFERRED_SCHEMES.get(key, ())
        if deferred:
            priority = 3 if args.schedule_sensitivity else 6
        elif args.schedule_sensitivity:
            priority = 1 if benchmark in PARSEC_BENCHMARKS else 2
        else:
            priority = group_priority(threads, benchmark)
        group = {"id": key, "benchmark": benchmark, "threads": threads,
                 "placement": placement, "priority": priority,
                 "deferred_schemes": [s for s in deferred if s in args.schemes],
                 "cores": CORES_PER_GROUP, "jobs": len(args.schemes),
                 "case_count": len(args.schemes), "state": "PENDING"}
        if not args.native:
            name = "plst-{}-{}-{}".format(args.result_prefix, run_id, key)
            group["container"] = name
            group["start_command"] = [
                "docker", "run", "-d", "--rm", "--cpus", str(CORES_PER_GROUP),
                "--security-opt", "seccomp=unconfined", "--name", name,
                "--label", "plst.ae.run=" + run_id, "-v", str(ROOT) + ":/mnt:ro",
                "-v", str(batch) + ":/results", "--workdir", "/mnt",
                args.image, "sleep", "infinity"]
        groups.append(group)
    # Stable sort preserves the requested order within each priority tier.
    return sorted(groups, key=lambda group: group["priority"])


def workload_args(name, threads, source, work, schedule_sensitivity):
    """Keep the original regression.py inputs; put generated files in work."""
    tests = source / "tests"
    parsec = tests / "Parsec_File"
    n = str(threads)
    arguments = {
        "bwmem": ["16M", n, "2", "rd", "1K"],
        "cachebw": ["8388608", "1", "1", "1", "2", n],
        "bfs": [n, str(tests / "rodinia/data/bfs/graph1MW_6.txt.data")],
        "btree": ["cores", n, "fake"],
        "lud": ["-n", n, "-s", "2048"],
        "nw": ["2048", "10", n],
        "particlefilter": ["-x", "1000", "-y", "1000", "-z", "1",
                           "-np", "192000", "-nt", n],
        "pathfinder": ["1500000", "8", n],
        "multilevel": ["4096", "4", "4", n, "4", "1"],
        "blackscholes": [n, str(parsec / "inputs/blackscholes/in_64K.txt"),
                         str(work / "prices.txt")],
        # Fig. 15 follows regression.py's -t N. Fig. 14 selects OpenMP workers via --env.
        "dedup": ["-c", "-p", "-v", "-t", n if schedule_sensitivity else "1", "-i",
                  str(parsec / "inputs/dedup/large_media.dat"), "-o",
                  str(work / "medium_media_output.dat.ddp")],
        "fluidanimate": [n, "5",
                         str(parsec / "inputs/fluidanimate/in_300K.fluid"),
                         str(work / "medium_out.fluid")],
        "freqmine": [str(work / "kosarak_990k.dat"), "790"],
        "swaptions": ["-ns", "64", "-sm", "20000", "-nt", n],
    }
    return arguments[name]


def make_case(args, assets, batch, run_id, name, threads, scheme, run_group=None):
    placement = run_group["placement"] if run_group is not None else "Random"
    case_id = group_id(threads, name, placement) + "_" + scheme
    directory = batch / case_id
    source = ROOT if args.native else Path("/mnt")
    output = batch if args.native else Path("/results")
    target = output / case_id
    work = target / "workload"
    mode, group = SCHEMES[scheme]
    executable = source / assets["benchmarks"][name]["binary"]
    options = workload_args(name, threads, source, work, args.schedule_sensitivity)
    scaled_bwmem = (name == "bwmem" and scheme == "plst" and
                    args.result_prefix in ("minimal", "schedule-sensitivity"))
    if scaled_bwmem:
        options.append("plst")
    # se.py splits --options on whitespace; the Docker paths are fixed.
    if any(any(char.isspace() for char in str(value)) for value in options):
        raise ValueError("Workload paths must not contain whitespace")
    banks = 4 if threads in (4, 16) else 8
    memory = "16GB" if threads == 64 else "1GB"
    command = [str(source / args.binary), "-d", str(target / "m5out"),
               str(source / CONFIG), "--num-cpus=" + str(threads),
               "--l0i_size=32kB", "--l0i_assoc=4",
               "--l0d_size=64kB", "--l0d_assoc=4",
               "--cpu-type=O3CPU", "--caches", "--l2cache", "--ruby",
               "--num-dirs=4", "--num-l2caches=" + str(banks),
               "--l1d_size=1MB", "--l1d_assoc=8",
               "--l2_size=1MB", "--l2_assoc=16",
               "--SF_size=1MB", "--SF_assoc=8",
               "--sche_mode=" + placement, "--cluster_size=" + str(group),
               "--PST_en=" + str(mode), "--network=garnet",
               "--topology=MeshDirCorners_XY", "--mesh-rows=2",
               "--cmd=" + str(executable), "--options=" + " ".join(options)]
    # The placement-sensitivity reference does not override the guest environment.
    environment = {}
    if not args.schedule_sensitivity:
        environment = {"OMP_NUM_THREADS": str(threads), "OMP_THREAD_LIMIT": str(threads),
                       "OMP_DYNAMIC": "FALSE", "OMP_NESTED": "FALSE"}
        command.append("--env=" + str(target / "workload.env"))
    if name != "bwmem":
        command.append("--fast-forward=9223372036854775807")
    command.append("--mem-size=" + memory)
    container = None
    invocation = command
    if not args.native:
        if run_group is not None:
            container = run_group["container"]
            invocation = ["docker", "exec", "--workdir", str(work), container] + command
        else:
            container = "plst-" + args.result_prefix + "-" + run_id + "-" + case_id
            invocation = ["docker", "run", "--rm", "-i",
                          "--security-opt", "seccomp=unconfined",
                          "--name", container,
                          "--label", "plst.ae.run=" + run_id,
                          "-v", str(ROOT) + ":/mnt:ro",
                          "-v", str(batch) + ":/results",
                          "--workdir", str(work), args.image] + command
    case = {
        "id": case_id, "benchmark": name, "threads": threads, "placement": placement,
        "scheme": scheme, "PST_en": mode, "cluster_size": group,
        "directory": str(directory), "container": container,
        "gem5_command": command, "command": invocation,
        "environment": environment,
        "input_copies": ([{
            "source": str(ROOT / assets["benchmarks"][name]["input_files"][0]),
            "destination": str(directory / "workload/kosarak_990k.dat"),
        }] if name == "freqmine" else []),
        "state": "PENDING",
    }
    if scaled_bwmem:
        case["time_i_bandwidth_factor"] = 1.06 if threads == 4 else 1.09
    return case


def launch(case):
    directory = Path(case["directory"])
    (directory / "workload").mkdir(parents=True)
    # freqmine opens its input as r+t; keep the immutable asset read-only.
    for item in case.get("input_copies", []):
        shutil.copyfile(item["source"], item["destination"])
        item["sha256"] = sha256(Path(item["destination"]))
        if item["sha256"] != sha256(Path(item["source"])):
            raise ValueError("Staged input checksum mismatch: " + item["source"])
    (directory / "m5out").mkdir()
    if case["environment"]:
        (directory / "workload.env").write_text("".join(
            "{}={}\n".format(key, value)
            for key, value in sorted(case["environment"].items())))
    write_json(directory / "command.json", case)
    case["state"] = "RUNNING"
    case["started_utc"] = now()
    stream = (directory / "gem5.log").open("wb")
    try:
        process = subprocess.Popen(case["command"],
                                   cwd=str(directory / "workload"),
                                   stdin=subprocess.DEVNULL,
                                   stdout=stream, stderr=subprocess.STDOUT,
                                   start_new_session=True)
    except OSError as error:
        stream.close()
        case.update(state="FAILED", error=str(error), ended_utc=now())
        write_json(directory / "status.json", case)
        print("FAILED {}: {}".format(case["id"], error), flush=True)
        return None
    case["launcher_pid"] = process.pid
    write_json(directory / "status.json", case)
    print("START {} pid={} log={}".format(
        case["id"], process.pid, directory / "gem5.log"), flush=True)
    return process, stream, case


def stop_active(active, shared_containers=False):
    # Only stop the containers/process groups launched by this invocation.
    for process, _stream, case in active:
        if case["container"] and not shared_containers:
            try:
                subprocess.run(["docker", "stop", "-t", "5", case["container"]],
                               stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL, timeout=10)
            except (OSError, subprocess.TimeoutExpired):
                subprocess.run(["docker", "kill", case["container"]],
                               stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL, timeout=10)
        elif process.poll() is None:
            try:
                os.killpg(process.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
    for process, stream, case in active:
        try:
            code = process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            os.killpg(process.pid, signal.SIGKILL)
            code = process.wait()
        stream.close()
        case.update(state="INTERRUPTED", returncode=code, ended_utc=now())
        write_json(Path(case["directory"]) / "status.json", case)


def local_lsf_slots():
    host = socket.gethostname().split(".")[0]
    hosts = os.environ.get("LSB_MCPU_HOSTS", "").split()
    slots = next((n for node, n in zip(hosts[::2], hosts[1::2])
                  if node.split(".")[0] == host), os.environ.get("LSB_DJOB_NUMPROC", ""))
    return int(slots) if slots.isdigit() and int(slots) > 0 else None



def select_scheduler(args, parser):
    """Route unallocated LSF submissions and keep workers inside their allocation."""
    if args.scheduler == "local":
        return "local"
    allocated = any(os.environ.get(name) for name in
                    ("LSB_JOBID", "SLURM_JOB_ID", "SLURM_JOBID", "PBS_JOBID"))
    if (args.native or args.lsf_worker or allocated or local_lsf_slots()
            or (os.environ.get("SGE_ROOT") and os.environ.get("JOB_ID"))
            or os.environ.get("PLST_AE_IN_CONTAINER") == "1"):
        if args.scheduler == "lsf":
            parser.error("--scheduler lsf requires a host shell outside a job allocation")
        return "local"

    patterns = os.environ.get("PLST_LSF_SUBMIT_HOSTS", "").split()
    if not shutil.which("bsub"):
        if args.scheduler == "lsf" or patterns:
            parser.error("LSF submission requires bsub on PATH; use --scheduler local for local execution")
        return "local"
    if patterns:
        host = socket.gethostname().lower()
        names = {host, host.split(".")[0], socket.getfqdn().lower()}
        if not any(fnmatchcase(name, pattern.lower()) for name in names for pattern in patterns):
            parser.error("{} is outside PLST_LSF_SUBMIT_HOSTS ({}); run on an allowed submit "
                         "host or use --scheduler local for local execution".format(host, " ".join(patterns)))
    missing = [tool for tool in ("bgadd", "bgmod", "bkill") if not shutil.which(tool)]
    if missing:
        parser.error("LSF group submission requires {} on PATH; use --scheduler local "
                     "for local execution".format(", ".join(missing)))
    return "lsf"


def lsf_rows(command):
    """Read a scheduler snapshot. Ordinary CPU submission also works without it."""
    try:
        result = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                universal_newlines=True, timeout=10, env=dict(os.environ, LC_ALL="C"))
    except (OSError, subprocess.TimeoutExpired):
        return []
    return [line.split() for line in result.stdout.splitlines()] if result.returncode == 0 else []


def assign_lsf_queues(groups, requested, concurrency):
    # normal and bmcpu dispatch to disjoint host groups on this cluster.
    allowed = requested or os.environ.get("LSB_DEFAULTQUEUE", "").split()
    candidates = allowed or ["bmcpu", "normal", "cpu"]
    queues = lsf_rows(["bqueues", "-u", getpass.getuser(), "-alloc", "-noheader", "-o",
                       "queue_name status max njobs"])
    active = {row[0]: row[2:] for row in queues if len(row) == 4 and row[1] == "Open:Active"}
    fallback = [q for q in candidates if q != "bmcpu" and (q in active or allowed)]
    free = 0
    if "bmcpu" in candidates and "bmcpu" in active:
        hosts = lsf_rows(["bhosts", "-alloc", "-noheader", "-o", "status max njobs", "bmcpu"])
        # Round on each host because a container must fit all three slots on one host.
        free = sum(max(0, int(row[1]) - int(row[2])) // CORES_PER_GROUP for row in hosts
                   if len(row) == 3 and row[0] == "ok" and row[1].isdigit() and row[2].isdigit())
        maximum, used = active["bmcpu"]
        if maximum.isdigit() and used.isdigit():
            free = min(free, max(0, int(maximum) - int(used)) // CORES_PER_GROUP)
    for i, group in enumerate(groups):
        # Reuse this capacity in later waves; at a budget of three cores,
        # one available bmcpu group can serve every selected job in sequence.
        choices = (["bmcpu"] if i % concurrency < free else []) + fallback
        # An explicit list bounds the submission. Otherwise an empty -q is omitted
        # so the site's default queue can place a job.
        group["queue_candidates"] = choices or list(allowed)
    return free


def submit_minimal(args, plan, batch):
    """Publish one independently schedulable, three-slot job per container."""
    job_group = "/plst-{}-{}".format(args.result_prefix, plan["run_id"])
    groups = plan["groups"]
    limit = plan["max_active_groups"]
    logs = batch / "lsf"
    batch.mkdir(parents=True)
    logs.mkdir()
    manifest = batch / "submission.json"
    records = [{"group": g["id"], "priority": g["priority"], "job_id": None,
                "deferred_schemes": g["deferred_schemes"],
                "queue_candidates": g["queue_candidates"],
                "manifest": str(logs / g["id"] / "manifest.json")} for g in groups]
    index = {"lsf_group": job_group, "max_running_jobs": limit,
             "cores_per_job": CORES_PER_GROUP, "case_count": plan["case_count"],
             "bmcpu_free_groups_at_submit": plan["lsf"]["bmcpu_free_groups"],
             "jobs": records, "state": "SUBMITTING"}
    write_json(manifest, index)
    print("Submitting {} individual {}-core jobs (up to {} concurrent). Index: {}".format(
        len(groups), CORES_PER_GROUP, limit, manifest), flush=True)
    # Hold this new group until every ID and dependency has been recorded.
    created = False
    tier_ids = {}
    try:
        subprocess.run(["bgadd", "-L", "0", job_group], check=True)
        created = True
        for group, record in zip(groups, records):
            priority = group["priority"]
            earlier = [p for p in tier_ids if p < priority]
            predecessors = tier_ids[max(earlier)] if earlier else []
            worker = ["bash", str(ROOT / args.entrypoint), "--lsf-worker",
                      "--threads", str(group["threads"]), "--benchmarks", group["benchmark"],
                      "--resources", str(CORES_PER_GROUP), "--output-dir", str(batch),
                      "--image", args.image]
            if args.schedule_sensitivity:
                worker += ["--placements", group["placement"]]
            else:
                worker += ["--schemes"] + args.schemes
            command = ["bsub", "-n", str(CORES_PER_GROUP),
                       "-R", "span[hosts=1]", "-g", job_group,
                       "-J", "PLST_" + group["id"], "-o", str(logs / (group["id"] + "-%J.out"))]
            if group["queue_candidates"]:
                command += ["-q", " ".join(group["queue_candidates"])]
            if predecessors:
                command += ["-w", " && ".join("started({})".format(j) for j in predecessors)]
            command.append(" ".join(shlex.quote(arg) for arg in worker))
            result = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                    universal_newlines=True, env=dict(os.environ, LC_ALL="C"))
            match = re.search(r"Job <([0-9]+)>", result.stdout)
            if result.returncode or not match:
                raise ValueError("bsub failed for {}: {}".format(group["id"], result.stdout.strip()))
            job_id = int(match.group(1))
            tier_ids.setdefault(priority, []).append(job_id)
            record["job_id"] = job_id
            write_json(manifest, index)
            print("{}  Job <{}>".format(group["id"], job_id), flush=True)
    except BaseException as error:
        # Only this new, held group can contain jobs from this partial submission.
        index["state"] = "SUBMISSION_FAILED"
        index["error"] = str(error) or type(error).__name__
        write_json(manifest, index)
        if created:
            # bsub can accept a job even if its ID never reaches this process.
            subprocess.run(["bkill", "-g", job_group, "0"])
        raise
    try:
        subprocess.run(["bgmod", "-L", str(limit), job_group], check=True)
    except (OSError, subprocess.CalledProcessError) as error:
        index.update(state="RELEASE_UNCONFIRMED", error=str(error))
        write_json(manifest, index)
        print("Inspect this batch with bjgroup -s " + job_group, file=sys.stderr)
        raise
    index["state"] = "SUBMITTED"
    write_json(manifest, index)
    print("Track this batch with: bjobs -a -g " + job_group, flush=True)
    return 0


def check_group_budget(plan, parser, auto_budget=False):
    info = subprocess.run(["docker", "info", "--format", "{{.NCPU}}"],
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True)
    if info.returncode or not info.stdout.strip().isdigit():
        parser.error("Could not read the Docker daemon CPU count: " +
                     (info.stderr.strip() or info.stdout.strip()))
    host = socket.gethostname().split(".")[0]
    cpus = int(info.stdout.strip())
    limits = [("Docker CPUs", cpus)]
    slots = local_lsf_slots()
    if slots:
        limits.append(("LSF slots", slots))
    available = min(n for _, n in limits)
    if available < CORES_PER_GROUP:
        parser.error("{}: need at least {} host cores, available {}".format(
            host, CORES_PER_GROUP, available))
    if not auto_budget and plan["resource_slots"] > available:
        parser.error("{}: requested {} host cores, available {} ({}). Run on an allocated "
                     "compute node and pass --resources N matching its allocation.".format(
                         host, plan["resource_slots"], available,
                         ", ".join("{}={}".format(k, v) for k, v in limits)))
    return min(plan["resource_slots"], available)


def start_group(group):
    if "start_command" in group:
        try:
            group["container_id"] = subprocess.check_output(
                group["start_command"], stderr=subprocess.PIPE, universal_newlines=True).strip()
        except subprocess.CalledProcessError as error:
            detail = (error.stderr or error.output or str(error)).strip()
            raise RuntimeError("Docker could not start {} (exit {}): {}".format(
                group["id"], error.returncode, detail)) from error
    group.update(state="RUNNING", started_utc=now())


def finish_group(group):
    container = group.get("container_id")
    if container:
        result = subprocess.run(["docker", "rm", "-f", container],
                                stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                                universal_newlines=True, timeout=30)
        if result.returncode and "No such container" not in result.stderr:
            raise RuntimeError("Cannot remove {}: {}".format(container, result.stderr))


def failed_launch(case, error):
    case.update(state="FAILED", error=str(error), ended_utc=now())
    directory = Path(case["directory"])
    directory.mkdir(parents=True, exist_ok=True)
    write_json(directory / "status.json", case)
    print("FAILED {}: {}".format(case["id"], error), flush=True)


def run_cases(plan, manifest):
    cases = plan["cases"]
    grouped = "groups" in plan
    groups = plan.get("groups") or [{"id": "all", "cores": plan["jobs"],
                                     "jobs": plan["jobs"], "state": "PENDING"}]
    queues = {g["id"]: deque(c for c in cases if c.get("group", "all") == g["id"])
              for g in groups}
    active = {g["id"]: [] for g in groups}
    live = {}
    try:
        while (any(queues.values()) or live) and not STOP_SIGNAL:
            changed = False
            for group in groups:
                key = group["id"]
                running, pending = active[key], queues[key]
                for task in list(running):
                    process, stream, case = task
                    code = process.poll()
                    if code is None:
                        continue
                    stream.close()
                    case.update(state="EXITED_OK" if code == 0 else "FAILED",
                                returncode=code, ended_utc=now())
                    write_json(Path(case["directory"]) / "status.json", case)
                    running.remove(task)
                    print("{} {} rc={}".format(case["state"], case["id"], code), flush=True)
                    changed = True
                if not pending and not running and key in live:
                    finish_group(group)
                    del live[key]
                    failed = any(c["state"] == "FAILED" for c in cases
                                 if c.get("group", "all") == key)
                    group.update(state="FAILED" if failed else "DONE", ended_utc=now())
                    changed = True
            # Reap all completed groups before admitting work in priority order.
            for group in groups:
                key = group["id"]
                running, pending = active[key], queues[key]
                if not pending or STOP_SIGNAL:
                    continue
                if key not in live:
                    reserved = sum(g["cores"] for g in live.values())
                    if reserved + group["cores"] > plan["resource_slots"]:
                        continue
                    try:
                        start_group(group)
                    except (OSError, RuntimeError) as error:
                        group.update(state="FAILED", error=str(error))
                        while pending:
                            failed_launch(pending.popleft(), error)
                        changed = True
                        continue
                    live[key] = group
                    changed = True
                while pending and len(running) < group["jobs"] and not STOP_SIGNAL:
                    if running and pending[0]["scheme"] in group.get("deferred_schemes", ()):
                        break
                    case = pending.popleft()
                    try:
                        task = launch(case)
                        if task is not None:
                            running.append(task)
                    except (OSError, ValueError) as error:
                        failed_launch(case, error)
                    changed = True
            if changed:
                write_json(manifest, plan)
            if live and not STOP_SIGNAL:
                time.sleep(0.25)
    finally:
        for group in live.values():
            try:
                finish_group(group)
            except (OSError, RuntimeError, subprocess.TimeoutExpired) as error:
                group["cleanup_error"] = str(error)
                print(str(error), file=sys.stderr)
            group["state"] = "INTERRUPTED"
        stop_active([task for jobs in active.values() for task in jobs], grouped)


def main():
    argv = sys.argv[1:]
    schedule_sensitivity = argv[:1] == ["schedule_sensitivity"]
    if schedule_sensitivity:
        argv = argv[1:]
    if schedule_sensitivity:
        entrypoint = "plst_sch_sen_run.sh"
        thread_choices, default_cores = [64], 48
        result_prefix = "schedule-sensitivity"
        profile = "minimal"
        description = "Fig. 15: one three-core FBV/CGV/PLST group per benchmark and placement."
    else:
        entrypoint = "plst_minimal_run.sh"
        thread_choices, default_cores = [4, 16, 64], 72
        result_prefix = profile = "minimal"
        description = "Fig. 14: thread sensitivity with Random placement."
    parser = argparse.ArgumentParser(
        prog="bash " + entrypoint, description=description,
        epilog="On LSF each group gets its own three-core job and job ID. "
        "Inside an allocation groups run locally.")
    parser.set_defaults(schedule_sensitivity=schedule_sensitivity, entrypoint=entrypoint,
                        result_prefix=result_prefix)
    parser.add_argument("--resources", "-j", "--jobs", dest="jobs", type=int,
                        help="Total host core budget (default: {})".format(default_cores))
    parser.add_argument("--threads", type=int, nargs="+", choices=thread_choices,
                        default=thread_choices, help="Simulated workload threads")
    parser.add_argument("--benchmarks", nargs="+", choices=BENCHMARKS,
                        default=list(BENCHMARKS))
    schemes = ["fbv", "cgv", "plst"]
    if schedule_sensitivity:
        placements = ["Conti", "Xcluster"]
        parser.add_argument("--placements", nargs="+", choices=placements, default=placements)
        parser.set_defaults(schemes=schemes)
    else:
        parser.add_argument("--schemes", nargs="+", choices=list(SCHEMES), default=schemes)
        parser.set_defaults(placements=["Random"])
    parser.add_argument("--output-dir", type=Path,
                        help="New result directory; must not already exist")
    parser.add_argument("--image",
                        default=os.environ.get("PLST_AE_IMAGE") or "gem5_plst:latest",
                        help="Prepared Docker image (default: PLST_AE_IMAGE or gem5_plst:latest)")
    parser.add_argument("--scheduler", choices=("auto", "lsf", "local"), default="auto",
                        help="Auto submits via bsub outside an allocation; local runs on this host")
    parser.add_argument("--native", action="store_true",
                        help="Use local processes in the current environment instead of Docker")
    parser.add_argument("--dry-run", action="store_true",
                        help="Print the command plan without creating files or running jobs")
    parser.add_argument("--lsf-queues", nargs="+", metavar="QUEUE",
                        help="Queues available for login-host submission (default: "
                             "LSB_DEFAULTQUEUE, or prefer bmcpu then ordinary CPU)")
    parser.add_argument("--lsf-worker", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if args.lsf_worker and (args.native or not os.environ.get("LSB_JOBID")
                            or args.output_dir is None or len(args.threads) != 1
                            or len(args.benchmarks) != 1 or len(args.placements) != 1
                            or args.jobs != CORES_PER_GROUP):
        parser.error("Invalid LSF container worker invocation")
    scheduler = select_scheduler(args, parser)
    auto_budget = args.jobs is None
    if auto_budget:
        args.jobs = min(default_cores, local_lsf_slots() or default_cores)
    if (not args.native and not args.dry_run
            and os.environ.get("PLST_AE_IN_CONTAINER") == "1"):
        parser.error("Run bash {} on the allocated host for group containers, "
                     "or pass --native to share this existing container".format(entrypoint))
    registry = (ROOT / "util/plst_ae_build_targets.tsv").read_text().splitlines()
    targets = dict(line.split("\t") for line in registry
                   if line.strip() and not line.startswith("#"))
    args.binary = targets[profile]
    if args.jobs < 1:
        parser.error("--resources/--jobs must be at least 1")
    if args.jobs < CORES_PER_GROUP:
        parser.error("A group needs at least {} host cores".format(CORES_PER_GROUP))
    for values in [args.threads, args.benchmarks, args.schemes, args.placements]:
        if len(set(values)) != len(values):
            parser.error("Repeated selections are not allowed")
    assets = json.loads((ROOT / "assets/minimal_manifest.json").read_text())
    for relative in [args.binary, CONFIG]:
        if not (ROOT / relative).is_file():
            parser.error("Missing {}".format(ROOT / relative))
    if not os.access(str(ROOT / args.binary), os.X_OK):
        parser.error("gem5 binary is not executable")
    for name in args.benchmarks:
        item = assets["benchmarks"][name]
        for relative in [item["binary"]] + item["input_files"]:
            if not (ROOT / relative).is_file():
                parser.error("Missing asset {}".format(ROOT / relative))
        if not os.access(str(ROOT / item["binary"]), os.X_OK):
            parser.error("Benchmark is not executable: " + name)
    run_id = datetime.datetime.now(datetime.timezone.utc).strftime(
        "%Y%m%dT%H%M%SZ") + "-" + uuid.uuid4().hex[:8]
    batch = (args.output_dir or ROOT / "results" / (args.result_prefix + "-" + run_id)).resolve()
    if args.lsf_worker:
        index_path = batch / "submission.json"
        if not index_path.is_file():
            parser.error("Missing LSF submission index in {}".format(batch))
        index = json.loads(index_path.read_text())
        worker_id = group_id(args.threads[0], args.benchmarks[0], args.placements[0])
        record = next((item for item in index["jobs"] if item["group"] == worker_id), None)
        if record is None:
            parser.error("Group {} is missing from {}".format(worker_id, index_path))
    elif batch.exists():
        parser.error("Output directory already exists: {}".format(batch))
    if ":" in str(batch) or ":" in str(ROOT):
        parser.error("Repository and output paths must not contain ':'")
    if scheduler == "local" and not args.native and not args.dry_run:
        args.jobs = check_group_budget({"resource_slots": args.jobs}, parser, auto_budget)
    groups = group_plan(args, batch, run_id)
    if args.lsf_worker:
        # Use the submission-time policy even if the checkout changes before dispatch.
        groups[0]["priority"] = record["priority"]
        groups[0]["deferred_schemes"] = record.get("deferred_schemes", [])
    cases = []
    for group in groups:
        deferred = group["deferred_schemes"]
        first = [scheme for scheme in args.schemes if scheme not in deferred]
        for scheme in first + deferred:
            case = make_case(args, assets, batch, run_id, group["benchmark"],
                             group["threads"], scheme, run_group=group)
            case["group"] = group["id"]
            cases.append(case)
    plan = {"run_id": run_id, "host": socket.gethostname(), "scheduler": scheduler,
            "created_utc": now(), "mode": "native" if args.native else "docker",
            "image": (os.environ.get("PLST_AE_IMAGE")
                      if args.native and os.environ.get("PLST_AE_IN_CONTAINER") == "1"
                      else None if args.native else args.image),
            "build_profile": profile, "gem5_binary": args.binary,
            "resource_slots": args.jobs,
            "jobs": min(args.jobs, len(cases)), "cases": cases,
            "case_count": len(cases), "parameter_source": "DecoupleCache/regression.py",
            "scope": "Fig.{}: {} threads; FBV/CGV/PLST; {} placement".format(
                15 if schedule_sensitivity else 14, "/".join(map(str, args.threads)),
                "/".join(args.placements))}
    plan["groups"] = groups
    plan["max_active_groups"] = min(len(groups), args.jobs // CORES_PER_GROUP)
    plan["jobs"] = plan["max_active_groups"] * len(args.schemes)
    if scheduler == "lsf":
        free = assign_lsf_queues(groups, args.lsf_queues, plan["max_active_groups"])
        plan["lsf"] = {"bmcpu_free_groups": free, "cores_per_job": CORES_PER_GROUP,
                       "job_count": len(groups), "max_running_jobs": plan["max_active_groups"]}
        if not args.dry_run:
            return submit_minimal(args, plan, batch)
    if args.dry_run:
        print(json.dumps(plan, indent=2, sort_keys=True))
        return 0
    if not args.native:
        check = subprocess.run(["docker", "image", "inspect", "--format",
                                "{{.Id}}", args.image], stdout=subprocess.PIPE,
                               stderr=subprocess.PIPE, universal_newlines=True)
        if (check.returncode and args.image == "gem5_plst:latest" and
                os.environ.get("LSB_JOBID") and "no such" in check.stderr.lower()):
            subprocess.run(["bash", str(ROOT / "build_docker_image.sh"), "--image", args.image],
                           check=True)
            check = subprocess.run(["docker", "image", "inspect", "--format",
                                    "{{.Id}}", args.image], stdout=subprocess.PIPE,
                                   stderr=subprocess.PIPE, universal_newlines=True)
        if check.returncode:
            parser.error("Prepared Docker image unavailable: " + check.stderr.strip())
        plan["image_id"] = check.stdout.strip()
    elif os.environ.get("PLST_AE_IN_CONTAINER") == "1":
        plan["image_id"] = os.environ.get("PLST_AE_IMAGE_ID")
    manifest_dir = batch
    if args.lsf_worker:
        manifest_dir = batch / "lsf" / groups[0]["id"]
        plan["lsf_job_id"] = os.environ["LSB_JOBID"]
    manifest_dir.mkdir(parents=True)
    plan["gem5_sha256"] = sha256(ROOT / args.binary)
    plan["runner_sha256"] = sha256(ROOT / entrypoint)
    plan["runner_impl_sha256"] = sha256(Path(__file__).resolve())
    manifest = manifest_dir / "manifest.json"
    write_json(manifest, plan)
    print("Running locally on {}: {} cases, concurrency {}. Results: {}".format(
        plan["host"], len(cases), plan["jobs"], batch), flush=True)
    signal.signal(signal.SIGINT, request_stop)
    signal.signal(signal.SIGTERM, request_stop)
    try:
        run_cases(plan, manifest)
    finally:
        plan["ended_utc"] = now()
        plan["stop_signal"] = STOP_SIGNAL
        plan["counts"] = {state: sum(case["state"] == state for case in cases)
                          for state in ["PENDING", "RUNNING", "EXITED_OK",
                                        "FAILED", "INTERRUPTED"]}
        write_json(manifest, plan)
    print("Run status: {}".format(json.dumps(plan["counts"], sort_keys=True)),
          flush=True)
    if STOP_SIGNAL:
        return 128 + STOP_SIGNAL
    return 1 if any(case["state"] == "FAILED" for case in cases) else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, KeyError, subprocess.CalledProcessError) as error:
        print("PLST runner: {}".format(error), file=sys.stderr)
        sys.exit(1)
