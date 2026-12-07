#!/usr/bin/env bash
set -euo pipefail
plst_ae_root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
exec python3 "${plst_ae_root}/util/plst_minimal_run.py" schedule_sensitivity "$@"
