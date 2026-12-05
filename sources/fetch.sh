#!/bin/sh
#
# QuadWild with Bi-MDF at the commit `upstream.env` pins, with every submodule
# at the commit that commit pins, as a plain tree of files: what the image is
# compiled from, and all of it.
#
#     sources/fetch.sh <directory>
#
# writes `<directory>/quadwild-bimdf/`, the tree; `<directory>/SOURCE`, what it
# is (the repository and commit of it and of every submodule); and
# `<directory>/SOURCE_DATE_EPOCH`, the commit's time, which the snapshot is
# dated with.
#
# This is the one place anything is fetched from where upstream keeps it. Three
# of the submodules (OpenMesh, CoMISo and its Base, and three commits of
# cmake-library between them) are on RWTH Aachen's GitLab, on port 9000, and
# Eigen is on gitlab.com: hosts that some networks do not reach and none of
# which answers for this project. So `.github/workflows/sources.yml` runs this
# once per commit and publishes the result to GHCR, and the image is compiled
# from that, with the network off -- see `sources/Dockerfile`.
#
# What is left out, on purpose:
#
# * `libs/blossom5-cmake`, Blossom V, which is under a non-free, research-only
#   licence. It is never fetched, and the build is configured without it
#   (`SATSUMA_ENABLE_BLOSSOM5=OFF`), so a snapshot of this cannot be built with
#   it by accident.
# * Every `.git`: the history is upstream's to keep, the commits are recorded in
#   `SOURCE`, and a tree with no metadata in it is the same tree however it was
#   fetched (shallow, or in full where a server refuses a shallow fetch).
set -eu

HERE="$(cd "$(dirname "$0")" && pwd)"
# shellcheck source-path=SCRIPTDIR source=upstream.env
. "${HERE}/upstream.env"

if [ "$#" -ne 1 ]; then
    echo "usage: $0 <directory>" >&2
    exit 2
fi
OUT="$1"
TREE="${OUT}/quadwild-bimdf"
if [ -e "${TREE}" ]; then
    echo "${TREE} exists already; fetch into an empty directory" >&2
    exit 1
fi
mkdir -p "${TREE}"
OUT="$(cd "${OUT}" && pwd)"
# Files 0644 and 0755, directories 0755, whatever the caller's umask: the
# modes are part of the snapshot, and a group-writable tree from one machine
# would differ from another's for no reason in the source.
umask 022

cd "${TREE}"
git init --quiet .
git remote add origin "${QUADWILD_BIMDF_REPOSITORY}"
git fetch --quiet --depth 1 origin "${QUADWILD_BIMDF_COMMIT}"
git -c advice.detachedHead=false checkout --quiet FETCH_HEAD
git config submodule.libs/blossom5-cmake.update none

# Shallow where the server allows fetching a commit by its hash, and in full
# where it does not; three attempts, because the hosts this exists to stop
# depending on are the ones that drop connections.
attempt=1
until git submodule update --init --recursive --depth 1 --jobs 4 \
    || { echo "shallow submodule fetch failed (attempt ${attempt}); retrying in full" >&2; \
         git submodule update --init --recursive --jobs 4; }; do
    if [ "${attempt}" -ge 3 ]; then
        echo "the submodules could not be fetched" >&2
        exit 1
    fi
    sleep $((attempt * 20))
    attempt=$((attempt + 1))
done

if [ -n "$(ls -A libs/blossom5-cmake 2>/dev/null)" ]; then
    echo "Blossom V was fetched; it must not be" >&2
    exit 1
fi

# What the tree is, in a form that does not depend on how it was fetched: the
# path, commit and URL of every submodule, as `.gitmodules` names it (a
# server's redirect is not recorded).
{
    echo "repository ${QUADWILD_BIMDF_REPOSITORY}"
    echo "commit ${QUADWILD_BIMDF_COMMIT}"
    echo
    echo "submodules (path, commit, repository):"
    # The single quotes are for git, which expands the variables in each submodule.
    # shellcheck disable=SC2016
    git submodule --quiet foreach --recursive \
        'echo "${displaypath} ${sha1} $(git config --get remote.origin.url)"'
    echo
    echo "not included: libs/blossom5-cmake (Blossom V), under a non-free licence"
} > "${OUT}/SOURCE"
git log -1 --format=%ct > "${OUT}/SOURCE_DATE_EPOCH"

find . -name .git -prune -exec rm -rf {} +
find . -type d -exec chmod 0755 {} +
find . -type f -perm -u+x -exec chmod 0755 {} +
find . -type f ! -perm -u+x -exec chmod 0644 {} +

cat "${OUT}/SOURCE"
echo "$(find . -type f | wc -l) files, $(du -sk . | cut -f1) KiB in ${TREE}"
