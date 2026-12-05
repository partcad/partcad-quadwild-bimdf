# The source the image is compiled from, as an image of its own: QuadWild with
# Bi-MDF and every submodule, at the commits `upstream.env` pins, as
# `fetch.sh` writes them. Nothing runs; it holds files.
#
#     /quadwild-bimdf/   the tree
#     /SOURCE            the repository and commit of it and of every submodule
#
# Published once per commit by `.github/workflows/sources.yml` as
# `ghcr.io/partcad/partcad-quadwild-bimdf-src:<tag.sh>` and never overwritten;
# the image's Dockerfile copies it in by digest. So the image is built from
# GHCR alone, with no network at all during the compile, rather than from four
# git hosts of which three are not GitHub's -- and the source of what the image
# distributes is published beside it, by the same owner, for as long as the
# image is (GPL-3.0, section 6).
#
# FROM scratch, with nothing to run, so one build serves every platform without
# emulating any: both platforms' images are these same files.
FROM scratch

LABEL org.opencontainers.image.title="partcad-quadwild-bimdf-src"
LABEL org.opencontainers.image.description="The source of QuadWild with Bi-MDF that partcad-quadwild-bimdf is compiled from, every submodule included: /quadwild-bimdf, described by /SOURCE. Each part is under its own licence."
LABEL org.opencontainers.image.source="https://github.com/partcad/partcad-quadwild-bimdf"

COPY SOURCE /SOURCE
COPY quadwild-bimdf /quadwild-bimdf
