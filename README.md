# partcad-quadwild-bimdf

A [PartCAD](https://github.com/partcad/partcad) package that remeshes into **quads**, with
[QuadWild with Bi-MDF](https://github.com/cgg-bern/quadwild-bimdf). It declares two things:

* `quadobj`, an **export type**: any part, written as a quad mesh in Wavefront OBJ;
* `quadmesh`, a **part type**: a STEP, IGES, BREP, STL or OBJ file remeshed into a solid whose faces are the quads.

```shell
pc export -t //pub/feature/remesh/quadwild-bimdf:quadobj :bracket
```

The patches of the quad mesh follow the part's feature lines. QuadWild normally has to guess those from the angle
between triangles. This package takes them from the part's own edges instead, because PartCAD has the boundary
representation the triangles came from. So the facets of a coarsely triangulated cylinder are not patch boundaries,
and the edge where a fillet meets a face can be one, with `featureAngle: 0` as below: the faces either side of a
tangent edge meet at 0 degrees.

Use it for subdivision modelling, rendering, game assets, or anything else that wants quads rather than STEP or
triangles.

## Using it

It needs PartCAD 0.10.43 or later (`pip install -U partcad`, or `pc upgrade`).

Import the package and name the type through it, either from the command line or on the part, with parameters:

```yaml
dependencies:
  quadwild:
    type: git
    url: https://github.com/partcad/partcad-quadwild-bimdf

parts:
  bracket:
    type: build123d
    export:
      quadwild:quadobj:
        quadSize: 2          # quads about 2 mm across
        featureAngle: 0      # every edge of the part is a patch boundary, tangent ones too
```

`examples/` is a package with one part, the bracket the workflow exports:

```shell
cd examples
mkdir -p out
pc export -t //pub/feature/remesh/quadwild-bimdf:quadobj -O ./out :bracket
```

## The part type

`quadmesh` makes a part of a file, remeshed into quads:

```yaml
dependencies:
  quadwild:
    type: git
    url: https://github.com/partcad/partcad-quadwild-bimdf

parts:
  housing:
    type: quadwild:quadmesh
    path: housing.step       # or .stp, .iges, .igs, .brep, .stl, .obj
    quadSize: 2
```

The result is a boundary representation with **one face per quad**:

* a quad whose corners lie in a plane is a planar face;
* a quad whose corners do not, which is most of them on anything curved, is **one** face on the bilinear patch through
  its corners. It is never split into two triangles. Every edge of that patch is the straight edge the mesh has there,
  so neighbouring faces meet along whole edges.

The faces share their edges and vertices. A closed piece is a solid, oriented outwards, and booleans, STEP export and
the rest of PartCAD work on it. An open piece is a shell.

From a STEP, IGES or BREP file the feature lines are the shape's own edges, as for the export. From an STL or OBJ mesh
there are no edges to take them from, so QuadWild finds its own by angle (`features: angle`), unless the part names a
`.sharp` file of them. A part takes every parameter of `quadobj` below, as a key of its own or under `parameters:`,
plus two of its own:

* `planarTolerance` (default `1e-5` mm): how far a quad's corners may be from a plane and still make a planar face;
* `sharp` (unset by default): a `.sharp` file of feature lines for a triangle mesh, relative to the mesh's directory.

### Feature lines from a `.sharp` file

A mesh can carry its feature lines in a file beside it, in QuadWild's own `.sharp` format:

```text
72
1,0,0,
1,17,1,
...
```

The first line is the number of records. Each record after it is `<type>,<triangle>,<edge>,`:

* `type` is `1` for a convex edge and `0` for a concave one;
* `triangle` numbers the triangles of the mesh file in their order, from 0;
* `edge` is `0`, `1` or `2`, the edge from that triangle's corner `edge` to the next.

```yaml
parts:
  torus_ringed:
    type: quadwild:quadmesh
    path: torus.stl
    sharp: torus.sharp
```

The feature lines are then those in the file, and only those, as they are for a STEP file's edges. So `sharp` and
`features` cannot both be given. The file works for an STL and for an OBJ of triangles. An OBJ with faces of more than
three corners is refused, because its triangles are not numbered until it is split.

The part type renumbers the records onto the mesh QuadWild is given, after the corners are welded and any triangle
with no area is dropped, and keeps one record per edge. PartCAD keys the part on the `.sharp` file as well as on the
mesh, so editing either one rebuilds the part. Keep the file beside the mesh or in a directory below it: that
directory is what reaches the container.

QuadWild's own remesh (`remesh: true`, the default) keeps the file's lines whatever the angle between their faces, so
a ring round a smooth body or a panel line on a scan stays a patch boundary. Lines QuadWild finds itself, by angle,
are another matter: its remesh drops those whose faces meet at less than 25 degrees (see `featureAngle` below).

`examples/` has three parts of this type:

* `bracket_quads`, from a STEP file of the bracket;
* `torus_quads`, from a faceted STL torus;
* `torus_ringed`, the same torus with its two equators as feature lines, from `torus.sharp`.

```shell
cd examples
pc export -t step -O ./out :bracket_quads
pc info :torus_quads
pc export -t step -O ./out :torus_ringed
```

## Parameters

Every parameter of `quadobj` is documented in [`partcad.yaml`](partcad.yaml), with its default:

| parameter | default | |
| --- | --- | --- |
| `tolerance`, `angularTolerance` | `0.1`, `0.1` | How finely the part is triangulated before QuadWild remeshes it (mm, rad). |
| `features` | `brep` | Where patch boundaries come from: `brep`, the part's edges; `angle`, QuadWild's guess from the triangles; `none`, for organic shapes. |
| `featureAngle` | `35` | The angle (degrees) at which two faces meet for their edge to be a feature line. `0` keeps every edge. With `features: angle`, QuadWild's remesh drops the lines it finds under 25 degrees. |
| `remesh` | `true` | Whether QuadWild remeshes the triangles first. That makes it robust to the long thin triangles of a CAD triangulation. |
| `remeshEdgeLength` | unset | The edge length (mm) of that remesh, instead of the one QuadWild chooses. See below. |
| `alpha` | `0.005` | Regularity against isometry, from 0 to 1. |
| `alignSingularities` | `true` | Whether the quantization lines irregular vertices up, for cleaner edge loops. |
| `scale` / `quadSize` | `1` / unset | Quad size: a factor on QuadWild's own edge length, or an average edge length in mm. |
| `smooth` | `true` | Whether to write the mesh smoothed onto the shape, or the one before smoothing. |
| `timeout` | `900` | Seconds each of the two programs may take. |

The output has one `g patch_<n>` group per patch of the quad layout.

QuadWild remeshes a part into 10,000 triangles or more, whatever size the quads are. Quads much smaller than those
triangles lie on them, not on the surface. `remeshEdgeLength` sets the triangles' size instead: about `quadSize` is
a good start. On a torus of R = 200 mm and r = 10 mm with 1 mm quads, the automatic remesh (3.1 mm) left the quads
0.17 mm off the surface on average and 0.56 mm at most. `remeshEdgeLength: 1` brought that to 0.02 mm and 0.04 mm,
and `quadwild` took 98 seconds instead of 9.

## How it runs

QuadWild with Bi-MDF is two native C++ programs, `quadwild` and `quad_from_patches`. pip cannot install them, so
this package names an image that carries them, as the `container:` of both the export and the part type:

```text
ghcr.io/partcad/partcad-quadwild-bimdf:<tag>-amd64
ghcr.io/partcad/partcad-quadwild-bimdf:<tag>-arm64
```

PartCAD runs the scripts in that image as it is. It builds no Python sandbox there and installs nothing into it, at
the first export or at any other. Everything a run needs went in when the image was built:

* the two programs;
* OCP, at the version PartCAD pins, already compiled to bytecode;
* zstd, which PartCAD's wrapper protocol compresses shapes with.

So a machine's first export costs a pull and nothing else, and needs no PyPI.

PartCAD adds the machine's architecture to the tag `partcad.yaml` pins before it pulls, so those two images cover every
machine PartCAD runs Linux containers on:

* Linux, on x86-64 and on ARM;
* macOS, Intel and Apple silicon, through Docker Desktop or similar;
* Windows, through Docker Desktop.

A machine without a container runtime cannot run this package. PartCAD says so, naming the image; there is no
fallback to a sandbox on the host. The scripts still find programs installed on a host (`QUADWILD_BIMDF_DIR`, or
`PATH`), for running them by hand.

The image is [PartCAD's Python base image](https://github.com/partcad/partcad/tree/main/tools/containers/python) plus
the two programs and OCP. The programs are compiled from the source snapshot the [`Dockerfile`](Dockerfile) pins
(see [The source](#the-source)):

* without Gurobi, which is commercial;
* without Blossom V, which is non-free, and never even fetched;
* without `-march=native`, so the image runs on any CPU of its architecture;
* with the network off, so nothing is fetched from anywhere during the compile.

## The source

QuadWild with Bi-MDF has twelve submodules on three git hosts:

* GitHub;
* gitlab.com, for Eigen;
* RWTH Aachen's GitLab on port 9000, for OpenMesh, CoMISo, its Base and three commits of cmake-library.

Fetching them in every build made every build depend on all three hosts. Some networks do not reach the RWTH host at
all.

So the source is fetched once per commit and published to GHCR, beside the image:

```text
ghcr.io/partcad/partcad-quadwild-bimdf-src:<commit>-<recipe>
```

* [`sources/upstream.env`](sources/upstream.env) pins the repository and commit.
* [`sources/fetch.sh`](sources/fetch.sh) fetches that commit with every submodule except Blossom V. It drops the git
  metadata and records every commit and URL in `/SOURCE`.
* [`.github/workflows/sources.yml`](.github/workflows/sources.yml) publishes the result for both platforms, once. A
  published tag is never replaced. A manual run with `verify` fetches upstream again and compares it, file by file,
  with what is published.

The [`Dockerfile`](Dockerfile) copies the snapshot in **by digest**, and that workflow is the only thing that talks to
upstream's hosts. An image build needs GHCR, Debian's archive for the compiler, and PyPI for OCP. The snapshot is also
the source of what the image distributes, published by the same owner for as long as the image is.

The repository is [PartCAD's fork](https://github.com/partcad/quadwild-bimdf) for now, not upstream itself. It is
upstream's `main` with three fixes merged, each proposed upstream and not merged there yet:

* [#31](https://github.com/cgg-bern/quadwild-bimdf/pull/31): the remesh keeps the feature lines of a `.sharp` file
  whatever their angle. Upstream drops those under 25 degrees, which made `featureAngle: 0` and soft `.sharp` lines
  need `remesh: false`;
* [#32](https://github.com/cgg-bern/quadwild-bimdf/pull/32): a failure exits with a non-zero status. Upstream exits
  0 when it cannot read an input, and crashes on a malformed `.sharp` file;
* [#33](https://github.com/cgg-bern/quadwild-bimdf/pull/33): the mesh's volume starts from 0, so the remesh is the
  same from run to run, and the setup file can set the remesh edge length (`remeshEdgeLength`). Upstream sums the
  volume into an uninitialised variable, so the same part could come out as different quad meshes, or skip the
  remesh altogether.

`verify_image.py` fails an image built without the last two. Once upstream has all three, move `sources/upstream.env`
back to `https://github.com/cgg-bern/quadwild-bimdf` and the commit that merged them.

To move to a newer commit:

1. Change `sources/upstream.env` and push. The `Sources` workflow publishes the snapshot and prints the line to pin.
2. Put that `ARG QUADWILD_BIMDF_SOURCE=...@sha256:...` line in the `Dockerfile`.
3. Run `./image-tag.sh` and pin its output in `partcad.yaml`, as below.

## The image, and how it is published

[`.github/workflows/image.yml`](.github/workflows/image.yml) builds the image on every push, on a runner of each
architecture: `ubuntu-24.04` and `ubuntu-24.04-arm`. Native runners, not QEMU, because compiling QuadWild emulated
takes hours. For each architecture it:

1. checks that `partcad.yaml` pins the tag this commit builds, and that the `Dockerfile` pins the snapshot of the
   commit `sources/upstream.env` names, by digest. It then runs the unit tests;
2. builds the image from that snapshot, with the compile offline. The build runs the base image's contract check,
   then [`verify_image.py`](verify_image.py). That check imports OCP and builds a solid with it, and remeshes a cube
   both ways the export runs QuadWild. It also imports OCP as a uid the image does not know, as PartCAD runs it;
3. installs PartCAD and exports `examples/` through it, in the image just built and under the name users will pull
   it by. It then checks the result is a quad mesh of the bracket. The OBJ is kept as a workflow artifact;
4. builds the `quadmesh` example parts the same way and exports them as STEP. The parts are listed in
   [`.github/quadmesh-parts`](.github/quadmesh-parts). It checks each is one valid solid of quad faces, planar and
   bilinear, with the size and volume of the file it was made from. For `torus_ringed` it also checks that edges of
   the part run along the feature lines its `.sharp` file names;
5. on `main` only, publishes `<tag>-<arch>` (once, never overwritten) and `latest-<arch>`, then the multi-arch
   `<tag>` and `latest`.

Steps 3 and 4 are [`.github/end_to_end.sh`](.github/end_to_end.sh), run through each PartCAD this package is held to,
each in a virtualenv and a home of its own:

* the oldest one `partcad.yaml` declares (`partcad: ">=0.10.43"`), so that the claim is tested;
* the newest release, when that is another one;
* PartCAD's `devel`, in a job of its own on amd64, so that a change there that breaks this package is found before
  it is released. It does not hold back publishing, which the two releases decide.

A nightly run rebuilds against the moving base image and publishes only `latest-<arch>`. That way a base image that
breaks this plugin fails here first.

The tag is a hash of what the image is built from ([`image-tag.sh`](image-tag.sh)), not a version. The `Dockerfile`
pins the source snapshot by digest, so the tag covers the source too. After changing the `Dockerfile` or
`verify_image.py`, including when you pin a new snapshot:

```shell
./image-tag.sh        # prints the new tag
```

Then pin `ghcr.io/partcad/partcad-quadwild-bimdf:<that>` in `partcad.yaml` in the same commit. CI fails the build
if the two disagree.

PartCAD pulls the image anonymously, and so does anyone rebuilding it from the snapshot, so both packages have to
be public. The source snapshot came out public when the
workflow first published it. If GitHub creates the `partcad-quadwild-bimdf` package private instead, make it public in
the package's settings.

## Tests

```shell
pip install cadquery-ocp-novtk==7.9.3.1.1 build123d==0.11.1 pytest
pytest test_export_quadwild.py test_part_quadwild.py
```

These cover everything that runs without the programs:

* triangulating a shape into one closed mesh, and which edges become feature lines;
* the files the programs read;
* reading STL and OBJ files, and reading `.sharp` files and renumbering them onto the welded mesh;
* making solids of quad meshes: planar and bilinear faces, shared edges, winding, open meshes, and booleans on the
  result.

Stand-in programs check how the scripts call the real ones.

## Licence

This repository is Apache-2.0. QuadWild with Bi-MDF is GPL-3.0. It runs as a separate program, and only the image
contains it. The image records the exact source it was built from in `/opt/quadwild-bimdf/SOURCE`, beside the GPL
in `/opt/quadwild-bimdf/LICENSE`. That source is the snapshot it names, published beside the image. Each part of the
snapshot is under its own licence.

Since December 2026 the image carries a modified QuadWild with Bi-MDF: upstream's with the three fixes listed under
[The source](#the-source), each in [PartCAD's fork](https://github.com/partcad/quadwild-bimdf) as a commit of its
own.

If you use this in research, cite the work it rests on:

* the Bi-MDF quantization: see its [project page](https://www.algohex.eu/publications/bimdf-quantization);
* N. Pietroni, S. Nuvoli, T. Alderighi, P. Cignoni, M. Tarini. *Reliable Feature-Line Driven Quad-Remeshing.*
  ACM Transactions on Graphics (SIGGRAPH 2021). [doi:10.1145/3450626.3459941](https://doi.org/10.1145/3450626.3459941)
