# The runtime this package's export runs in: PartCAD's Python base image plus
# the two native programs of QuadWild with Bi-MDF, `quadwild` and
# `quad_from_patches`.
#
# pip cannot install them -- they are C++ programs with no Python packaging --
# so this image is what lets the package promise a quad mesh on a machine that
# has nothing installed. Everything the export script imports from Python (OCP,
# to read the shape PartCAD hands it) is declared in `partcad.yaml` as
# `pythonRequirements` and installed by PartCAD into the environment it builds
# in this image, exactly as on a host that has the programs installed itself.
#
# It does NOT carry this package's code. PartCAD mounts the package at run time,
# so a user who fetches a newer version of the package gets that version.
#
# Built once per architecture (`ARCH`, `amd64` or `arm64`) and published as
# `<tag>-<arch>`; PartCAD appends the machine's architecture to the tag it is
# given before pulling. See `.github/workflows/image.yml` and `image-tag.sh`.
ARG PYTHON_VERSION=3.11
ARG ARCH=amd64

# ---------------------------------------------------------------------------
# The compile, in a stage that keeps the toolchain out of the image.
#
# It is built FROM the very image the programs will run in, not from a Debian
# image of its own choosing. That is what makes "the libraries it was linked
# against are the ones that are there at run time" true by construction, today
# and after the base image moves to its next Debian release: the two stages
# cannot disagree about which Debian they are, because they are the same one.
# ---------------------------------------------------------------------------
FROM ghcr.io/partcad/partcad-container-python:py${PYTHON_VERSION}-${ARCH} AS build

USER root
ENV DEBIAN_FRONTEND=noninteractive

# What upstream's own Dockerfile installs, less what is only for Gurobi and
# for the compiler cache. `libgmm++-dev` matters beyond the compile: without it
# CMake downloads GMM from savannah.gnu.org, which is one more host a build can
# fail on.
#
# Unpinned for the reason PartCAD's base image gives at length: this file is
# built for whichever Debian release the base image is on, and no one version
# string exists in two of them. A package apt cannot install says what this
# Debian offers before the build fails, because "exit 100" alone cannot tell a
# renamed package from a dropped one.
# hadolint ignore=DL3008
RUN apt-get update \
  && { apt-get install --yes --no-install-recommends \
         build-essential \
         ca-certificates \
         cmake \
         git \
         libboost-filesystem-dev \
         libboost-regex-dev \
         libboost-system-dev \
         libgmm++-dev \
         liblapack-dev \
         libopenblas64-serial-dev \
         ninja-build \
       || { echo "=== apt cannot install the toolchain ==="; \
            . /etc/os-release && echo "base: ${PRETTY_NAME}"; \
            apt-cache policy libboost-filesystem-dev libgmm++-dev libopenblas64-serial-dev || true; \
            exit 1; }; } \
  && rm -rf /var/lib/apt/lists/*

# The source, at one commit. A branch name here would make "an image built
# from this file" mean whatever upstream pushed last, and `image-tag.sh` names
# the image by a hash of this file -- so the commit is what makes that hash
# mean something.
#
# Submodules come at the commits that commit pins, shallow where the server
# allows it and in full where it does not. Three of them are on the RWTH
# GitLab at port 9000 (OpenMesh, CoMISo, cmake-library), which a GitHub runner
# reaches and some sandboxes do not.
#
# `libs/blossom5-cmake` is never fetched. Blossom V is under a non-free,
# research-only license; upstream builds without it when asked
# (`SATSUMA_ENABLE_BLOSSOM5=OFF` below), and a source tree that never had it
# cannot be built with it by accident.
ARG QUADWILD_BIMDF_REPOSITORY=https://github.com/cgg-bern/quadwild-bimdf
ARG QUADWILD_BIMDF_COMMIT=e722c7e961982cf61db7c10812329dd0fc7d60df
WORKDIR /src/quadwild-bimdf
RUN set -eu; \
    git init --quiet .; \
    git remote add origin "${QUADWILD_BIMDF_REPOSITORY}"; \
    git fetch --quiet --depth 1 origin "${QUADWILD_BIMDF_COMMIT}"; \
    git checkout --quiet FETCH_HEAD; \
    git config submodule.libs/blossom5-cmake.update none; \
    for attempt in 1 2 3; do \
      if git submodule update --init --recursive --depth 1 --jobs 4; then break; fi; \
      echo "shallow submodule fetch failed (attempt ${attempt}); retrying in full" >&2; \
      if git submodule update --init --recursive --jobs 4; then break; fi; \
      if [ "${attempt}" = 3 ]; then exit 1; fi; \
      sleep $((attempt * 20)); \
    done; \
    test -z "$(ls -A libs/blossom5-cmake 2>/dev/null)" || { echo "Blossom V was fetched; it must not be" >&2; exit 1; }; \
    git submodule status --recursive

# Release, without Gurobi (commercial) and without Blossom V (non-free): what
# is left is the Bi-MDF solver this fork exists for, plus lp_solve and lemon.
#
# Upstream's Dockerfile passes `-march=native`, which is right for a machine
# that builds for itself and wrong for an image: it would publish code for the
# CPU of whichever runner happened to build it, and crash with SIGILL on an
# older one. The compiler's default target for the architecture is what goes
# out here.
#
# Only the two programs the export runs are built; the visualisers and the
# field-computation GUI are not, and nothing here would run them.
RUN cmake -S . -B build -G Ninja \
      -D CMAKE_BUILD_TYPE=Release \
      -D CMAKE_INTERPROCEDURAL_OPTIMIZATION=ON \
      -D QUADRETOPOLOGY_WITH_GUROBI=OFF \
      -D SATSUMA_ENABLE_BLOSSOM5=OFF \
  && cmake --build build --target quadwild quad_from_patches

# Installed under one prefix, with the licence it is distributed under and the
# commit it was built from, so that whoever has the image can tell what is in
# it and where its source is (GPL-3.0, section 6).
#
# `runtime-packages.txt` is what the programs load at run time, as Debian
# package names: worked out here from `ldd` rather than written down, because
# a list written down is right for one Debian release, and this stage is
# whatever release the base image is. A library `ldd` cannot find fails the
# build here, naming it, rather than the first export.
RUN set -eu; \
    PREFIX=/opt/quadwild-bimdf; \
    mkdir -p "${PREFIX}/bin"; \
    install -m 0755 build/Build/bin/quadwild build/Build/bin/quad_from_patches "${PREFIX}/bin/"; \
    cp LICENSE "${PREFIX}/LICENSE"; \
    { echo "repository ${QUADWILD_BIMDF_REPOSITORY}"; \
      echo "commit ${QUADWILD_BIMDF_COMMIT}"; \
      git submodule status --recursive; } > "${PREFIX}/SOURCE"; \
    ldd "${PREFIX}/bin/quadwild" "${PREFIX}/bin/quad_from_patches" | tee /tmp/ldd.txt; \
    if grep -q "not found" /tmp/ldd.txt; then echo "a library the programs need is missing" >&2; exit 1; fi; \
    for LIB in $(awk '/=> \// { print $3 }' /tmp/ldd.txt | sort -u); do \
      dpkg -S "${LIB}" 2>/dev/null \
        || dpkg -S "$(readlink -f "${LIB}")" 2>/dev/null \
        || dpkg -S "/usr${LIB}" 2>/dev/null \
        || dpkg -S "${LIB#/usr}" 2>/dev/null \
        || { echo "no Debian package owns ${LIB}" >&2; exit 1; }; \
    done | cut -d: -f1 | sort -u > "${PREFIX}/runtime-packages.txt"; \
    echo "=== runtime packages ==="; cat "${PREFIX}/runtime-packages.txt"


# ---------------------------------------------------------------------------
# The image.
#
# The moving base tag, deliberately: what this image publishes is immutable
# and is what the package pins, while what it is built from moves, so that a
# base image that breaks this plugin fails this repository's nightly build
# rather than a user's export.
# ---------------------------------------------------------------------------
FROM ghcr.io/partcad/partcad-container-python:py${PYTHON_VERSION}-${ARCH}

LABEL partcad.image="1"
LABEL org.opencontainers.image.title="partcad-quadwild-bimdf"
LABEL org.opencontainers.image.description="PartCAD's Python runtime with QuadWild with Bi-MDF (quadwild, quad_from_patches)"
LABEL org.opencontainers.image.source="https://github.com/partcad/partcad-quadwild-bimdf"
# This repository's files are Apache-2.0; the two programs are GPL-3.0, and
# their source is the commit /opt/quadwild-bimdf/SOURCE names.
LABEL org.opencontainers.image.licenses="Apache-2.0 AND GPL-3.0-or-later"

USER root
ENV DEBIAN_FRONTEND=noninteractive

COPY --from=build /opt/quadwild-bimdf /opt/quadwild-bimdf

# The shared libraries the build stage found the programs linked against.
# Most of them (libc, libstdc++, libgomp) the base image has already; installing
# them again is a no-op, and naming them is what keeps this right when that
# stops being true.
# hadolint ignore=DL3008,SC2046
RUN apt-get update \
  && apt-get install --yes --no-install-recommends $(cat /opt/quadwild-bimdf/runtime-packages.txt) \
  && rm -rf /var/lib/apt/lists/*

# On PATH, and in /usr/local/bin, which the export script searches even when
# PATH says nothing. Symlinks rather than an edit to PATH, because PartCAD
# builds a sandbox inside this container and a sandbox rebuilds PATH.
RUN ln -s /opt/quadwild-bimdf/bin/quadwild /usr/local/bin/quadwild \
  && ln -s /opt/quadwild-bimdf/bin/quad_from_patches /usr/local/bin/quad_from_patches

# What a caller may run, extending the base image's allowlist rather than
# replacing it: the interpreter stays reachable, and the two programs become so
# for anybody driving the container by hand. The export script does not need
# them listed: it starts them itself, from Python.
ENV PC_CONTAINER_ALLOWED_COMMANDS='{"python": "/usr/local/bin/python3", "quadwild": "/usr/local/bin/quadwild", "quad_from_patches": "/usr/local/bin/quad_from_patches"}'

# Two checks, and neither is redundant. The first is the base image's own: it
# says whether anything above broke the contract PartCAD talks to this image
# through. The second is this package's: it remeshes a cube, twice, the way the
# export does, as the user PartCAD will run it as.
COPY verify_image.py /tmp/verify_image.py
RUN python3 /pc/verify.py
USER pc
RUN python3 /tmp/verify_image.py
USER root
RUN rm /tmp/verify_image.py
USER pc
