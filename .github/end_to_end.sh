#!/usr/bin/env bash
# This package as a user has it, through one PartCAD: the `quadobj` export of the
# example bracket, and every `quadmesh` part `.github/quadmesh-parts` lists, built
# and written out as STEP -- all in the image this run built, under the name
# users pull it by -- and each result checked.
#
#   .github/end_to_end.sh <label> <pip requirement>
#
# The Image workflow runs it once for each PartCAD it holds this package to: the
# oldest one `partcad.yaml` declares, the newest release, and PartCAD's `devel`.
# What it writes goes to `examples/out-<label>/` and `<label>-*.log`.
#
# Each run installs into a virtualenv of its own and runs with a home of its own.
# PartCAD keeps its daemon, its caches and its sandboxes under the home, and a
# second PartCAD in one job must neither be served by the first one's daemon --
# `pc` asks the daemon of the workspace, and would test the wrong PartCAD -- nor
# read what the first one cached.
#
# EXPORT_TYPE and EXPORT_OBJECT come from the workflow.
set -euo pipefail

LABEL="$1"
REQUIREMENT="$2"
: "${EXPORT_TYPE:?}" "${EXPORT_OBJECT:?}"

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
WORK="${RUNNER_TEMP:-${TMPDIR:-/tmp}}/partcad-${LABEL}"
OUT="out-${LABEL}"
# The interpreter the checks run on, which has the OCP they import: the one on
# PATH before this run's virtualenv is put in front of it.
CHECK_PYTHON="$(command -v python)"

rm -rf "${WORK}" "${ROOT}/examples/${OUT}"
mkdir -p "${WORK}/home" "${ROOT}/examples/${OUT}"
"${CHECK_PYTHON}" -m venv "${WORK}/venv"
export PATH="${WORK}/venv/bin:${PATH}"
export HOME="${WORK}/home"
# Downloads are shared between runs; nothing PartCAD makes of them is.
export PIP_CACHE_DIR="${RUNNER_TEMP:-${TMPDIR:-/tmp}}/pip-cache"

python -m pip install --quiet --upgrade pip
python -m pip install --quiet "${REQUIREMENT}"

cd "${ROOT}/examples"
trap 'pc --no-ansi daemon stop >/dev/null 2>&1 || true' EXIT
pc --no-ansi version 2>&1 | tee "${ROOT}/${LABEL}-version.log"

pc --no-ansi export -t "${EXPORT_TYPE}" -O "./${OUT}" "${EXPORT_OBJECT}" < /dev/null 2>&1 | tee "${ROOT}/${LABEL}-export.log"
"${CHECK_PYTHON}" "${ROOT}/.github/check_export.py" "${OUT}/bracket.obj"

PARTS="$(grep -vE '^ *(#|$)' "${ROOT}/.github/quadmesh-parts")"
while read -r PART _; do
  pc --no-ansi export -t step -O "./${OUT}" ":${PART}" < /dev/null 2>&1 | tee -a "${ROOT}/${LABEL}-parts.log"
done <<< "${PARTS}"

cd "${ROOT}"
FAILED=0
while read -r PART SOURCE OPTIONS; do
  echo "${PART}:"
  # shellcheck disable=SC2086 # the options are words
  "${CHECK_PYTHON}" .github/check_part.py "examples/${OUT}/${PART}.step" "examples/${SOURCE}" ${OPTIONS} || FAILED=1
done <<< "${PARTS}"
exit "${FAILED}"
