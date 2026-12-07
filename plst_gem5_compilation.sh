#!/usr/bin/env bash
set -euo pipefail
plst_ae_root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"

usage() {
    cat <<'USAGE'
Usage: bash plst_gem5_compilation.sh [minimal|All|PROFILE ...] [-j N] [--dry-run]
       bash plst_gem5_compilation.sh --list
Run in the prepared container, or another environment with the same build tools.
Defaults: profile minimal; SCons -j16. All builds every registered profile.
Every build sets NUMBER_BITS_PER_SET=1024 and verifies it in the resulting gem5.opt.
-j N, -jN and --jobs N override the per-build parallelism.
Future profiles are registered in util/plst_ae_build_targets.tsv.
USAGE
}
readonly required_bits=1024
jobs=16
dry_run=0
list_only=0
requested=()
while (($#)); do
    case "$1" in
        -j|--jobs)
            [[ $# -ge 2 ]] || { echo "$1 requires a positive integer" >&2; exit 2; }
            jobs="$2"; shift 2 ;;
        -j?*) jobs="${1#-j}"; shift ;;
        --jobs=*) jobs="${1#--jobs=}"; shift ;;
        --dry-run) dry_run=1; shift ;;
        --list) list_only=1; shift ;;
        -h|--help) usage; exit 0 ;;
        --*) echo "Unknown option: $1" >&2; exit 2 ;;
        -*) echo "Unknown option: $1" >&2; exit 2 ;;
        *) requested+=("$1"); shift ;;
    esac
done
[[ "${jobs}" =~ ^[1-9][0-9]*$ ]] || { echo "Build jobs must be a positive integer" >&2; exit 2; }
profiles=()
declare -A targets=()
while IFS=$'\t' read -r profile target extra; do
    [[ -z "${profile}" || "${profile}" == \#* ]] && continue
    [[ "${profile}" =~ ^[a-z][a-z0-9_]*$ && "${target}" =~ ^build/[A-Za-z0-9_]+/gem5\.opt$ && -z "${extra}" ]] || {
        echo "Invalid build profile entry: ${profile}" >&2; exit 2;
    }
    [[ -z "${targets[${profile}]+present}" ]] || { echo "Duplicate profile: ${profile}" >&2; exit 2; }
    profiles+=("${profile}")
    targets["${profile}"]="${target}"
done < "${plst_ae_root}/util/plst_ae_build_targets.tsv"
(("${#profiles[@]}" > 0)) || { echo "No registered build profiles" >&2; exit 2; }
if ((list_only)); then
    for profile in "${profiles[@]}"; do printf '%s\t%s\n' "${profile}" "${targets[${profile}]}"; done
    exit 0
fi
if (("${#requested[@]}" == 0)); then requested=(minimal); fi
selected=()
for profile in "${requested[@]}"; do
    if [[ "${profile}" == All || "${profile}" == all ]]; then
        (("${#requested[@]}" == 1)) || { echo "Use All by itself" >&2; exit 2; }
        selected=("${profiles[@]}")
        break
    fi
    [[ -n "${targets[${profile}]+present}" ]] || { echo "Unknown profile: ${profile}; use --list" >&2; exit 2; }
    for prior in "${selected[@]-}"; do
        [[ "${prior}" != "${profile}" ]] || { echo "Duplicate selection: ${profile}" >&2; exit 2; }
    done
    selected+=("${profile}")
done
cd -- "${plst_ae_root}"
for profile in "${selected[@]-}"; do
    target="${targets[${profile}]}"
    option="${target#build/}"
    option="${option%/gem5.opt}"
    [[ -f "build_opts/${option}" ]] || { echo "Missing build_opts/${option}" >&2; exit 1; }
done
if ((!dry_run)); then
    command -v scons >/dev/null || { echo "Missing scons; enter the prepared Docker container first." >&2; exit 1; }
fi
run_cmd() {
    if ((dry_run)); then
        printf '%q ' "$@"
        printf '\n'
    else
        "$@" </dev/null
    fi
}

for profile in "${selected[@]-}"; do
    target="${targets[${profile}]}"
    build_dir="${target%/gem5.opt}"
    config="${build_dir}/gem5.build/config"
    printf 'Profile %s -> %s (jobs %s)\n' "${profile}" "${target}" "${jobs}"

    # A new build needs its ISA and protocol defaults before applying the width.
    if [[ ! -f "${config}" ]]; then
        run_cmd scons defconfig "${build_dir}" "build_opts/${build_dir##*/}"
    fi
    run_cmd scons setconfig "${build_dir}" "NUMBER_BITS_PER_SET=${required_bits}"
    if ((!dry_run)) && ! grep -Fxq "NUMBER_BITS_PER_SET=${required_bits}" "${config}"; then
        echo "Failed to set NUMBER_BITS_PER_SET=${required_bits} in ${config}" >&2
        exit 1
    fi

    run_cmd scons "${target}" "-j${jobs}"
    # This gem5 version exposes its compiled options through m5.defines.buildEnv.
    run_cmd "${target}" -d "${build_dir}" -q -c '
import sys
from m5.defines import buildEnv

actual = buildEnv.get("NUMBER_BITS_PER_SET")
expected = sys.argv[1]
if str(actual) != expected:
    print(f"Expected NUMBER_BITS_PER_SET={expected}, got {actual}", file=sys.stderr)
    sys.exit(1)
print(f"Verified NUMBER_BITS_PER_SET={actual}")' "${required_bits}"
done
