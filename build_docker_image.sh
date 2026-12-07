#!/usr/bin/env bash
set -euo pipefail
plst_ae_root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
source "${plst_ae_root}/util/plst_ae_env.sh"

usage() {
    cat <<'USAGE'
Usage: bash build_docker_image.sh [--image TAG]
Use GEM5_PLST_Docker.tar when present, or build the root Dockerfile.
Default tag: gem5_plst:latest (override with PLST_AE_IMAGE or --image).
Building from source requires network access to the public package and image registries.
USAGE
}
image="${plst_ae_default_image}"
while (($#)); do
    case "$1" in
        --image)
            [[ $# -ge 2 && -n "$2" ]] || { echo "--image requires a tag" >&2; exit 2; }
            image="$2"; shift 2 ;;
        -h|--help) usage; exit 0 ;;
        *) echo "Unknown argument: $1" >&2; usage >&2; exit 2 ;;
    esac
done
command -v docker >/dev/null || { echo "Missing command: docker" >&2; exit 1; }
if [[ -e "${plst_ae_root}/GEM5_PLST_Docker.tar" || -L "${plst_ae_root}/GEM5_PLST_Docker.tar" ]]; then
    echo "Checking GEM5_PLST_Docker.tar ..."
    (cd -- "${plst_ae_root}" && sha256sum --check GEM5_PLST_Docker.tar.sha256)
    if ! docker image inspect "${plst_ae_snapshot_id}" >/dev/null 2>&1; then
        docker image load --input "${plst_ae_root}/GEM5_PLST_Docker.tar"
    fi
    actual_id="$(docker image inspect --format '{{.Id}}' "${plst_ae_snapshot_id}")"
    [[ "${actual_id}" == "${plst_ae_snapshot_id}" ]] || { echo "Archived image ID mismatch" >&2; exit 1; }
    docker image tag "${actual_id}" "${image}"
else
    echo "GEM5_PLST_Docker.tar is absent. Building ${image} from Dockerfile ..."
    # The cluster Docker CLI requires a home-directory mount. Expose only the
    # private scratch subdirectory read-only, on both cluster and stock Docker.
    scratch=$(mktemp -d "${HOME}/.plst-image.XXXXXXXX")
    token=${scratch##*.}
    bootstrap="plst-ae-build:bootstrap-$token"
    candidate="plst-ae-build:candidate-$token"
    cleanup() {
        if [[ -s "$scratch/builder.cid" ]]; then
            docker rm -f "$(<"$scratch/builder.cid")" >/dev/null 2>&1 || :
        fi
        docker image rm "$candidate" "$bootstrap" >/dev/null 2>&1 || :
        rm -rf -- "$scratch"
    }
    trap cleanup EXIT
    trap 'exit 130' INT
    trap 'exit 143' TERM

    mkdir -m 755 "$scratch/probe"
    cp "$plst_ae_root/assets/image-runtime.py" "$scratch/probe/"
    mount=(-v "$scratch/probe:/mnt:ro")
    docker build --platform linux/amd64 --target bootstrap --tag "$bootstrap" "$plst_ae_root"
    base=$(docker image inspect --format '{{.Id}}' "$bootstrap")
    # Check the same access() operation apt-key runs as _apt. A launch error,
    # missing program, or failed second probe is a real error, not a fallback.
    probe=(--rm --network none "${mount[@]}" "$base" setpriv --reuid=_apt
           --regid=nogroup --clear-groups /bin/sh -c
           'test -r /etc/apt/trusted.gpg.d/ubuntu-keyring-2018-archive.gpg')
    verify_run=(--rm --network none --read-only "${mount[@]}")
    compat=false
    if docker run "${probe[@]}"; then
        echo "Using the standard Docker builder."
    else
        rc=$?
        if [[ $rc != 1 ]]; then exit "$rc"; fi
        compat=true
        verify_run+=(--security-opt seccomp=unconfined)
        docker run --security-opt seccomp=unconfined "${probe[@]}" || {
            echo "The build container cannot read the Ubuntu archive key as _apt." >&2
            exit 1
        }
        echo "Using a compatibility container for the Jammy package installation."
    fi

    # A local image is reusable only for the same bootstrap recipe and after
    # passing the reference check below. Build under a private tag until then.
    previous=$(docker image inspect --format '{{.Id}}' "$image" 2>/dev/null) || previous=
    lineage=
    if [[ -n $previous ]]; then
        lineage=$(docker image inspect --format '{{index .Config.Labels "org.plst-ae.bootstrap"}}' "$previous") || lineage=
    fi
    if [[ $lineage == "$base" ]]; then
        actual_id=$previous
    elif [[ $compat == true ]]; then
        docker run --cidfile "$scratch/builder.cid" "${mount[@]}" --security-opt seccomp=unconfined \
            "$base" /bin/sh /tmp/plst-build/install-image.sh
        docker commit --change 'CMD ["/bin/bash"]' \
            --change 'LABEL org.plst-ae.runtime=gem5-plot-v1' \
            --change "LABEL org.plst-ae.bootstrap=$base" "$(<"$scratch/builder.cid")" "$candidate" >/dev/null
        actual_id=$(docker image inspect --format '{{.Id}}' "$candidate")
    else
        docker build --platform linux/amd64 --label "org.plst-ae.bootstrap=$base" \
            --tag "$candidate" "$plst_ae_root"
        actual_id=$(docker image inspect --format '{{.Id}}' "$candidate")
    fi

    echo "Verifying the installed AE runtime against the archived image ..."
    config=$(docker image inspect --format '{{.Os}}/{{.Architecture}}|{{json .Config.Env}}|{{json .Config.Cmd}}|{{json .Config.Entrypoint}}|{{.Config.User}}|{{.Config.WorkingDir}}' "$actual_id")
    expected='linux/amd64|["PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin","DEBIAN_FRONTEND=noninteractive"]|["/bin/bash"]|null||'
    [[ $config == "$expected" ]] || { echo "Runtime configuration differs: $config" >&2; exit 1; }
    docker run "${verify_run[@]}" \
        "$actual_id" python3 -B /mnt/image-runtime.py > "$scratch/actual.json"
    diff -u "$plst_ae_root/assets/image-runtime.json" "$scratch/actual.json"
    docker image tag "$actual_id" "$image"
fi
echo "Image ready: ${image} (${actual_id})"
