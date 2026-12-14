# The runtime this package's export and part type run in: PartCAD's Python base
# image plus the two native programs of QuadWild with Bi-MDF, `quadwild` and
# `quad_from_patches`, and OCP, which is what PartCAD's wrapper and this
# package's scripts hand shapes to each other in.
#
# pip cannot install the programs -- they are C++ programs with no Python
# packaging -- so this image is what lets the package promise a quad mesh on a
# machine that has nothing installed. `partcad.yaml` names it as `container:`,
# which PartCAD runs as it is: no sandbox is built in it and nothing is
# installed into it at run time. So everything a run needs is put here, once,
# when the image is built -- the programs, OCP, its compiled bytecode -- and the
# first export on a machine costs a pull and nothing else.
#
# It does NOT carry this package's code. PartCAD sends the package's scripts
# with each command, so a user who fetches a newer version of the package gets
# that version.
#
# Built once per architecture (`ARCH`, `amd64` or `arm64`) and published as
# `<tag>-<arch>`; PartCAD appends the machine's architecture to the tag it is
# given before pulling. See `.github/workflows/image.yml` and `image-tag.sh`.
#
# Nothing in it is fetched from where upstream keeps it. The source is the
# snapshot `.github/workflows/sources.yml` published, pinned below by digest,
# and the compile runs with the network off: what this needs is GHCR, Debian's
# archive for the toolchain and PyPI for OCP, and nothing else.
ARG PYTHON_VERSION=3.11
ARG ARCH=amd64

# The source: QuadWild with Bi-MDF and every submodule, at the commit
# `sources/upstream.env` pins (see `sources/Dockerfile`) -- PartCAD's fork,
# upstream with three fixes proposed there, until upstream has them. By digest, so the
# compile is of these files and no others, whatever is pushed under the tag;
# the tag is there for whoever reads this, and `image.yml` holds it to
# `sources/tag.sh`. `image-tag.sh` hashes this file, so moving the pin moves the
# image's tag.
ARG QUADWILD_BIMDF_SOURCE=ghcr.io/partcad/partcad-quadwild-bimdf-src:2a09c323994e-0e167ac7@sha256:7f18dccfd5a37d62460dc06b49bc4ca26fad192cfd42fe1fd8ce62b44df7ffe9

# What the scripts import, at the version PartCAD pins it at
# (`sandbox_versions.OCP`), so the shape a script builds here is read back by an
# OCP of the very same build; and zstd for Python 3.11, which the wrapper
# protocol compresses shapes with (`sandbox_versions.ZSTD`). Exact pins: this
# file's hash is the image's name, and a name has to mean one image.
ARG OCP_REQUIREMENT=cadquery-ocp-novtk==7.9.3.1.1
ARG ZSTD_REQUIREMENT=backports.zstd==1.8.1

FROM ${QUADWILD_BIMDF_SOURCE} AS source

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

# What upstream's own Dockerfile installs, less what is only for Gurobi, for
# the compiler cache and for fetching the source, which is in the snapshot.
# `libgmm++-dev` matters beyond the compile: without it CMake downloads GMM from
# savannah.gnu.org, and the compile below has no network to do that with.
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
         cmake \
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

# The source, from the snapshot: every file the compile reads, and a record of
# which commits they are.
COPY --from=source /quadwild-bimdf /src/quadwild-bimdf
COPY --from=source /SOURCE /src/SOURCE
WORKDIR /src/quadwild-bimdf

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
#
# With no network: a dependency the snapshot does not have fails here, naming
# itself, rather than being fetched from wherever its CMake file says -- which
# is how a host this image does not depend on would come back. FetchContent is
# told the same, so it does not even try.
RUN --network=none cmake -S . -B build -G Ninja \
      -D CMAKE_BUILD_TYPE=Release \
      -D CMAKE_INTERPROCEDURAL_OPTIMIZATION=ON \
      -D FETCHCONTENT_FULLY_DISCONNECTED=ON \
      -D QUADRETOPOLOGY_WITH_GUROBI=OFF \
      -D SATSUMA_ENABLE_BLOSSOM5=OFF \
  && cmake --build build --target quadwild quad_from_patches

# Installed under one prefix, with the licence it is distributed under and the
# commits it was built from, so that whoever has the image can tell what is in
# it and where its source is (GPL-3.0, section 6): the snapshot it names is
# published beside this image, by the same owner.
#
# `runtime-packages.txt` is what the programs load at run time, as Debian
# package names: worked out here from `ldd` rather than written down, because
# a list written down is right for one Debian release, and this stage is
# whatever release the base image is. A library `ldd` cannot find fails the
# build here, naming it, rather than the first export.
ARG QUADWILD_BIMDF_SOURCE
RUN set -eu; \
    PREFIX=/opt/quadwild-bimdf; \
    mkdir -p "${PREFIX}/bin"; \
    install -m 0755 build/Build/bin/quadwild build/Build/bin/quad_from_patches "${PREFIX}/bin/"; \
    cp LICENSE "${PREFIX}/LICENSE"; \
    { cat /src/SOURCE; echo; echo "source snapshot ${QUADWILD_BIMDF_SOURCE}"; } > "${PREFIX}/SOURCE"; \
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
LABEL org.opencontainers.image.description="PartCAD's Python runtime with QuadWild with Bi-MDF (quadwild, quad_from_patches) and OCP"
LABEL org.opencontainers.image.source="https://github.com/partcad/partcad-quadwild-bimdf"
# This repository's files are Apache-2.0; the two programs are GPL-3.0, and
# their source is the snapshot /opt/quadwild-bimdf/SOURCE names.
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

# OCP, and zstd for the wrapper protocol, into the image's own interpreter --
# the one `container:` runs the scripts with. Here rather than as
# `pythonRequirements`, which PartCAD would install at the first export on
# every machine, into a sandbox it built for the purpose: that is a download of
# a few hundred megabytes, a minute of `pip` and a failure wherever PyPI is not
# reachable, all to arrive at the same files every time.
#
# Wheels only, so a platform without one fails here rather than compiling OCCT.
# As root, into the system site-packages: readable by whichever uid PartCAD runs
# the container as, and compiled to bytecode now (pip does that by default),
# since that uid cannot write it next to the sources at run time.
ARG OCP_REQUIREMENT
ARG ZSTD_REQUIREMENT
RUN pip install --no-cache-dir --only-binary=:all: "${OCP_REQUIREMENT}" "${ZSTD_REQUIREMENT}" \
  && python3 -c "import OCP, backports.zstd" \
  && pip list --format=freeze > /opt/quadwild-bimdf/python-packages.txt

# On PATH, and in /usr/local/bin, which the scripts search even when PATH says
# nothing. Symlinks rather than an edit to PATH, so that whatever starts a
# process with an environment of its own still finds them there.
RUN ln -s /opt/quadwild-bimdf/bin/quadwild /usr/local/bin/quadwild \
  && ln -s /opt/quadwild-bimdf/bin/quad_from_patches /usr/local/bin/quad_from_patches

# What a caller may run, extending the base image's allowlist rather than
# replacing it: the interpreter, which `container:` runs the scripts with
# (`python`, its default command), stays reachable, and the two programs become
# so for anybody driving the container by hand. The scripts do not need them
# listed: they start them themselves, from Python.
ENV PC_CONTAINER_ALLOWED_COMMANDS='{"python": "/usr/local/bin/python3", "quadwild": "/usr/local/bin/quadwild", "quad_from_patches": "/usr/local/bin/quad_from_patches"}'

# Three checks, and none is redundant. The first is the base image's own: it
# says whether anything above broke the contract PartCAD talks to this image
# through. The second is this package's: it remeshes a cube, twice, the way the
# export does, and makes an OCP solid, as the user the image runs as. The third
# imports OCP as a uid the image has never heard of, which is what PartCAD runs
# a container as on Linux: the host user's own.
COPY verify_image.py /tmp/verify_image.py
RUN python3 /pc/verify.py
USER pc
RUN python3 /tmp/verify_image.py
USER 4242:4242
RUN python3 -c "import OCP.BRepPrimAPI, backports.zstd; OCP.BRepPrimAPI.BRepPrimAPI_MakeBox(1.0, 2.0, 3.0).Shape()"
USER root
RUN rm /tmp/verify_image.py
USER pc
