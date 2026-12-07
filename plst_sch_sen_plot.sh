#!/usr/bin/env bash
# Plotting is silent. Callers use the exit status and the PDF.
exec >/dev/null 2>&1
set -euo pipefail

case ${1:-} in -h|--help) exit 0 ;; esac
(( $# <= 2 )) || exit 2
source "$(dirname -- "${BASH_SOURCE[0]}")/util/plst_plot_env.sh"
plst_plot plst_sch_sen_plot.py "$@"
