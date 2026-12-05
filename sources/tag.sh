#!/bin/sh
#
# The tag the source snapshot is published under: the upstream commit, then a
# hash of how the snapshot is made of it.
#
#     sources/tag.sh       # e.g. e722c7e96198-3f1a9c0b
#
# The commit alone would not do: a change to `fetch.sh` (a submodule left out,
# a manifest written differently) makes a different snapshot of the same
# commit, and the one already published under that tag is never replaced.
set -eu

cd "$(dirname "$0")"
# shellcheck source-path=SCRIPTDIR source=upstream.env
. ./upstream.env

if command -v sha256sum >/dev/null 2>&1; then
    SUM="sha256sum"
elif command -v shasum >/dev/null 2>&1; then
    SUM="shasum -a 256"
else
    echo "tag.sh needs sha256sum or shasum" >&2
    exit 1
fi

RECIPE="$(cat upstream.env fetch.sh Dockerfile | ${SUM} | cut -c1-8)"
echo "$(echo "${QUADWILD_BIMDF_COMMIT}" | cut -c1-12)-${RECIPE}"
