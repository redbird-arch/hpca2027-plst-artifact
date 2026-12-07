# PLST: Process-Level Sharer Tracking for Large-Scale Coherence Management

This HPCA 2027 artifact evaluates PLST in gem5 syscall-emulation mode. It includes 14 benchmarks, their inputs, and scripts for the performance panels.

## Structure

```text
hpca2027-plst-artifact/
├── Dockerfile                        Docker environment for building, running and plotting
├── build_docker_image.sh             Build the gem5_plst:latest image
├── enter_docker_container.sh         Open the container with the checkout mounted at /mnt
├── plst_gem5_compilation.sh          Compile gem5 from source
├── plst_minimal_run.sh               Random placement at 4, 16 and 64 threads
├── plst_minimal_plot.sh              Plot performance
├── plst_sch_sen_run.sh               Contiguous and Cross Group placement at 64 threads
├── plst_sch_sen_plot.sh              Plot performance at 64 threads across all three placements
├── src/mem/ruby/                     Coherence protocols, directory structures and network models
├── configs/
│   ├── deprecated/example/se.py      gem5 syscall-emulation entry point
│   └── ruby/MESI_Three_Level.py      Cache and directory configuration
├── build_opts/                       gem5 build profiles
├── tests/
│   ├── Parsec_File/                  PARSEC binaries and inputs, plus cachebw
│   ├── rodinia/                      Rodinia inputs and binaries, including multilevel
│   ├── rodinia_bin/                  Additional Rodinia executables
│   └── test-progs/bw_memrdwr/        bwmem workload
├── assets/minimal_manifest.json      Paths and checksums for the benchmark binaries and inputs
├── util/                             Experiment runners, plotting code and build target registry
├── build/                            Compiled gem5 binaries (generated)
├── results/                          Per-case commands, status, gem5.log and m5out/ (generated)
└── picture/                          PDF figures (generated)
```

## Requirements

Use an x86-64 Linux compute node with Bash, Python 3, Docker, and at least three allocated CPU cores. The container launcher needs access to `/dev/loop0` and permission to start privileged containers. The initial image build needs internet access.

## Clone the repository and download the inputs

On the host, use Git 2.30 or newer for this SHA-256 repository and install Git LFS for the dedup input.

```bash
git clone https://github.com/redbird-arch/hpca2027-plst-artifact.git
cd hpca2027-plst-artifact
git lfs install --local
git lfs pull
```

Check that the downloaded dedup input is **193024000 bytes**.

```bash
stat -c %s tests/Parsec_File/inputs/dedup/large_media.dat
```

## 1. Build the image and compile gem5

From the repository root, run on the host.

```bash
./build_docker_image.sh
./enter_docker_container.sh
```

Inside the container, compile the default profile for both figures, then return to the host.

```bash
./plst_gem5_compilation.sh
exit
```

The default uses 16 build jobs. Use `./plst_gem5_compilation.sh -j 8` for eight jobs.

## 2. Run the experiments

Run the following commands from the repository root. On an LSF submit host, each three-core group receives its own job ID. Inside an allocation or on a standalone Docker host, the scripts run locally. Section 2.a produces the minimal performance figure on its own.

Both runners accept `--scheduler auto|lsf|local` (default `auto`). Auto selects LSF when `bsub` is on PATH outside an allocation. If you SSH directly onto an allocated node and the shell has lost its job environment, use `--scheduler local`. Sites that restrict submission by hostname can set `PLST_LSF_SUBMIT_HOSTS` to space-separated shell patterns, for example `export PLST_LSF_SUBMIT_HOSTS='vm_* manager01'`. With this variable unset, submit hosts can have any name. Use `--dry-run` to see the selected `scheduler` before launching jobs.

### 2.a Run minimal experiments

The minimal run reproduces the 4-, 16- and 64-thread performance bars in under Random placement. It runs FBV, CGV and PLST for each of 14 benchmarks (42 groups) using up to 72 host cores by default.

```bash
./plst_minimal_run.sh
```

**For a quick check**, run one group on three cores instead. In an earlier 16-thread Random run, the three `particlefilter` simulations took about 27 to 36 minutes each and ran in parallel. Allow roughly 40 minutes on a comparable host. For the full minimal run, budget **five days or more**. In our reference batch, 42 groups had completed after nearly ten days. Wall time varies substantially with the benchmark, simulated thread count and available host cores.

```bash
./plst_minimal_run.sh --benchmarks particlefilter --threads 16 --resources 3
```

**For the fastest full run**, we recommend at least 64 host CPU cores. If you have 128 or more cores available, request 126 so that all 42 three-core groups can run concurrently when resources are available.

```bash
./plst_minimal_run.sh --resources 126
```

**Plot minimal results** After the selected run finishes, plot the latest minimal batch. The quick check produces just the completed benchmark.

```bash
./plst_minimal_plot.sh
```

The plot is saved to `picture/minimal_results.pdf`. To select an earlier batch, use `./plst_minimal_plot.sh /path/to/minimal-batch`.

### 2.b Run scheduling sensitivity experiments (optional)

Scheduling sensitivity experiments compares three thread placements at 64 threads. This run adds Contiguous and Cross Group for all 14 benchmarks (28 groups). The plot takes its Random measurements from the 64-thread results of the full minimal run in Section 2.a.

```bash
./plst_sch_sen_run.sh
```

The default budget is up to 48 host cores. Use `./plst_sch_sen_run.sh --resources 12` for a 12-core allocation. Allow several days for the full run. Some 64-thread groups in our reference batch were still running after nearly four days.

**Plot scheduling sensitivity results** After the scheduling run finishes, plot the latest scheduling and minimal batches.

```bash
./plst_sch_sen_plot.sh
```

The plot is saved to `picture/thread_sensitivity_results.pdf`. To select specific batches, pass the scheduling directory first and the minimal directory second.

```bash
./plst_sch_sen_plot.sh /path/to/scheduling-batch /path/to/minimal-batch
```
