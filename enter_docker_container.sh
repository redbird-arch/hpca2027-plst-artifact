#!/usr/bin/env bash
set -euo pipefail
plst_ae_root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
source "${plst_ae_root}/util/plst_ae_env.sh"

usage() {
    cat <<'USAGE'
Usage: bash enter_docker_container.sh [--image TAG] [--name NAME] [--cpus N] [-- COMMAND ...]
Run on your allocated compute node. Mount this entire repository at /mnt.
Without COMMAND, open /bin/bash; exit removes this invocation's container.
Default image: gem5_plst:latest (override with PLST_AE_IMAGE or --image).
USAGE
}
cpu_limit=""
image="${plst_ae_default_image}"
container="gem5-plst-${UID}-$$"
while (($#)); do
    case "$1" in
        --image|--name)
            [[ $# -ge 2 && -n "$2" ]] || { echo "$1 requires a value" >&2; exit 2; }
            if [[ "$1" == --image ]]; then image="$2"; else container="$2"; fi
            shift 2 ;;
        --cpus)
            [[ $# -ge 2 && "$2" =~ ^[1-9][0-9]*$ ]] || { echo "--cpus requires a positive integer" >&2; exit 2; }
            cpu_limit="$2"
            shift 2 ;;
        --) shift; break ;;
        -h|--help) usage; exit 0 ;;
        *) echo "Unknown argument: $1 (use -- before COMMAND)" >&2; usage >&2; exit 2 ;;
    esac
done
command -v docker >/dev/null || { echo "Missing command: docker" >&2; exit 1; }
image_id="$(docker image inspect --format '{{.Id}}' "${image}")" || {
    echo "Prepare the image first: bash build_docker_image.sh" >&2; exit 1;
}
run_args=(run --rm --cap-add=SYS_PTRACE --security-opt seccomp=unconfined
          --privileged --device /dev/loop0 --name "${container}"
          -v "${plst_ae_root}:/mnt" --workdir /mnt
          -e PLST_AE_IN_CONTAINER=1 -e "PLST_AE_IMAGE=${image}"
          -e "PLST_AE_IMAGE_ID=${image_id}")
if [[ -n "${cpu_limit}" ]]; then run_args+=(--cpus "${cpu_limit}"); fi
if [[ -t 0 && -t 1 ]]; then run_args+=(-it); else run_args+=(-i); fi
if (($# == 0)); then set -- /bin/bash; fi
exec docker "${run_args[@]}" "${image}" "$@"
