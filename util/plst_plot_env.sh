# Launch an AE plotter using the host font and resolve optional input directories.
plst_plot() {
    local program=$1
    shift
    local root path inside index font family choice python image_id
    local rc font_index=0
    local -a volumes run_args probe
    root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)
    for path in "$@"; do
        if [[ -f $path && ( ${path##*/} == submission.json || ${path##*/} == manifest.json ) ]]; then
            path=$(dirname -- "$path")
        fi
        if [[ ! -d $path ]]; then echo "Missing batch directory: $path" >&2; return 2; fi
        path=$(cd -- "$path" && pwd -P)
        shift
        set -- "$@" "$path"
    done

    # Fontconfig may substitute another family for a missing font. In that case
    # request the host default explicitly. A host font is used only for this run.
    font=
    if command -v fc-match >/dev/null; then
        family=$(fc-match -f '%{family}' 'Tw Cen MT') || family=
        if [[ ,${family,,}, == *',tw cen mt,'* ]]; then choice='Tw Cen MT'; else choice='sans-serif'; fi
        read -r font_index font < <(fc-match -f '%{index} %{file}\n' "$choice") || font=
        [[ $font_index =~ ^[0-9]+$ ]] || font_index=0
    fi
    if [[ -n $font && ! -r $font ]]; then font=; fi
    python=/opt/plst-plot/bin/python
    if [[ -x $python || ${PLST_AE_IN_CONTAINER:-} == 1 ]]; then
        if [[ ! -x $python ]]; then echo 'This container needs the plotting-enabled AE image. Run build_docker_image.sh and re-enter the prepared image.' >&2; exit 1; fi
        PLST_PLOT_FONT_INDEX=$font_index exec "$python" -B "$root/util/$program" --root "$root" --font "$font" "$@"
    fi
    source "$root/util/plst_ae_env.sh"
    image_id=$(docker image inspect --format '{{.Id}}' "$plst_ae_default_image" 2>/dev/null) || image_id=
    if [[ $image_id != "$plst_ae_snapshot_id" ]] &&
        [[ -z $image_id || $(docker image inspect --format '{{index .Config.Labels "org.plst-ae.runtime"}}' "$image_id") != gem5-plot-v1 ]]; then
        bash "$root/build_docker_image.sh" --image "$plst_ae_default_image"
        image_id=$(docker image inspect --format '{{.Id}}' "$plst_ae_default_image")
    fi
    mkdir -p -- "$root/picture"
    volumes=(-v "$root:/mnt:ro" -v "$root/picture:/mnt/picture")
    index=0
    for path in "$@"; do
        inside="/plst-input/$index/${path##*/}"
        volumes+=(-v "$path:$inside:ro")
        shift
        set -- "$@" "$inside"
        ((index+=1))
    done
    # Matplotlib creates a thread while loading fonts, even with single-threaded BLAS.
    run_args=(--rm --network none --user "$(id -u):$(id -g)" -e OPENBLAS_NUM_THREADS=1)
    probe=(-v "$root:/mnt:ro" --entrypoint "$python" "$image_id" -I -B -c '
import sys
import threading
thread = threading.Thread()
try:
    thread.start()
except RuntimeError:
    sys.exit(77)
thread.join()
')
    if docker run "${run_args[@]}" "${probe[@]}"; then
        :
    else
        rc=$?
        [[ $rc -eq 77 ]] || return "$rc"
        # Confirm the old Docker seccomp profile caused the failure before plotting.
        run_args+=(--security-opt seccomp=unconfined)
        docker run "${run_args[@]}" "${probe[@]}" || return $?
    fi
    docker run "${run_args[@]}" -i -e "PLST_PLOT_FONT_INDEX=$font_index" "${volumes[@]}" \
        --entrypoint "$python" "$image_id" -B "/mnt/util/$program" \
        --root /mnt --font - "$@" < "${font:-/dev/null}"
}
