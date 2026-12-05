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
representation the triangles came from. So the edge where a fillet meets a face can be a patch boundary, and the
facets of a coarsely triangulated cylinder are not.

Use it for subdivision modelling, rendering, game assets, or anything else that wants quads rather than STEP or
triangles.

## Using it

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
there are no edges to take them from, so QuadWild finds its own by angle (`features: angle`). A part takes every
parameter of `quadobj` below, as a key of its own or under `parameters:`, plus `planarTolerance` (default `1e-5` mm):
how far a quad's corners may be from a plane and still make a planar face.

`examples/` has two: `bracket_quads`, from a STEP file of the bracket, and `torus_quads`, from a faceted STL torus.

```shell
cd examples
pc export -t step -O ./out :bracket_quads
pc info :torus_quads
```

## Parameters

Every parameter of `quadobj` is documented in [`partcad.yaml`](partcad.yaml), with its default:

| parameter | default | |
| --- | --- | --- |
| `tolerance`, `angularTolerance` | `0.1`, `0.1` | How finely the part is triangulated before QuadWild remeshes it (mm, rad). |
| `features` | `brep` | Where patch boundaries come from: `brep`, the part's edges; `angle`, QuadWild's guess from the triangles; `none`, for organic shapes. |
| `featureAngle` | `35` | The angle (degrees) at which two faces meet for their edge to be a feature line. `0` keeps every edge. |
| `remesh` | `true` | Whether QuadWild remeshes the triangles first. That makes it robust to the long thin triangles of a CAD triangulation. |
| `alpha` | `0.005` | Regularity against isometry, from 0 to 1. |
| `alignSingularities` | `true` | Whether the quantization lines irregular vertices up, for cleaner edge loops. |
| `scale` / `quadSize` | `1` / unset | Quad size: a factor on QuadWild's own edge length, or an average edge length in mm. |
| `smooth` | `true` | Whether to write the mesh smoothed onto the shape, or the one before smoothing. |
| `timeout` | `900` | Seconds each of the two programs may take. |

The output has one `g patch_<n>` group per patch of the quad layout.

## How it runs

QuadWild with Bi-MDF is two native C++ programs, `quadwild` and `quad_from_patches`. pip cannot install them, so
this package names an image that carries them:

```text
ghcr.io/partcad/partcad-quadwild-bimdf:<tag>-amd64
ghcr.io/partcad/partcad-quadwild-bimdf:<tag>-arm64
```

PartCAD's `docker` sandbox runs the export in that image wherever a container runtime answers. PartCAD adds the
machine's architecture to the tag `partcad.yaml` pins before it pulls, so those two images cover every machine
PartCAD runs Linux containers on:

* Linux, on x86-64 and on ARM;
* macOS, Intel and Apple silicon, through Docker Desktop or similar;
* Windows, through Docker Desktop.

Without a container runtime, install the programs on the host. They are on the
[upstream releases page](https://github.com/cgg-bern/quadwild-bimdf/releases) for Linux, macOS and Windows.
Name their directory in `QUADWILD_BIMDF_DIR`, or put them on `PATH`.

The image is [PartCAD's Python base image](https://github.com/partcad/partcad/tree/main/tools/containers/python) plus
the two programs. They are compiled from upstream at the commit the [`Dockerfile`](Dockerfile) pins:

* without Gurobi, which is commercial;
* without Blossom V, which is non-free, and never even fetched;
* without `-march=native`, so the image runs on any CPU of its architecture.

## The image, and how it is published

[`.github/workflows/image.yml`](.github/workflows/image.yml) builds the image on every push, on a runner of each
architecture: `ubuntu-24.04` and `ubuntu-24.04-arm`. Native runners, not QEMU, because compiling QuadWild emulated
takes hours. For each architecture it:

1. checks that `partcad.yaml` pins the tag this commit builds, and runs `test_export_quadwild.py`;
2. builds the image. The build runs the base image's contract check, then [`verify_image.py`](verify_image.py),
   which remeshes a cube both ways the export runs QuadWild;
3. installs the latest PartCAD release and exports `examples/` through it, in the image just built and under the
   name users will pull it by. It then checks the result is a quad mesh of the bracket. The OBJ is kept as a
   workflow artifact;
4. builds the two `quadmesh` example parts the same way, exports them as STEP, and checks each is one valid solid of
   quad faces, planar and bilinear, with the size and volume of the file it was made from;
5. on `main` only, publishes `<tag>-<arch>` (once, never overwritten) and `latest-<arch>`, then the multi-arch
   `<tag>` and `latest`.

A nightly run rebuilds against the moving base image and publishes only `latest-<arch>`. That way a base image that
breaks this plugin fails here first.

The tag is a hash of what the image is built from ([`image-tag.sh`](image-tag.sh)), not a version. After changing the
`Dockerfile` or `verify_image.py`, for example to move to a newer upstream commit:

```shell
./image-tag.sh        # prints the new tag
```

Then pin `ghcr.io/partcad/partcad-quadwild-bimdf:<that>` in `partcad.yaml` in the same commit. CI fails the build
if the two disagree.

The first time the image is published, GitHub creates the `partcad-quadwild-bimdf` package **private**. Make it
public in the package's settings, because PartCAD pulls images anonymously.

## Tests

```shell
pip install cadquery-ocp-novtk==7.9.3.1.1 build123d==0.11.1 pytest
pytest test_export_quadwild.py test_part_quadwild.py
```

These cover everything that runs without the programs: triangulating a shape into one closed mesh, which edges
become feature lines, the files the programs read, reading STL and OBJ, and making solids of quad meshes -- planar
and bilinear faces, shared edges, winding, open meshes, booleans on the result. Stand-in programs check how the
scripts call the real ones.

## Licence

This repository is Apache-2.0. QuadWild with Bi-MDF is GPL-3.0. It runs as a separate program, and only the image
contains it. The image records the exact source it was built from in `/opt/quadwild-bimdf/SOURCE`, beside the GPL
in `/opt/quadwild-bimdf/LICENSE`.

If you use this in research, cite the work it rests on:

* the Bi-MDF quantization: see its [project page](https://www.algohex.eu/publications/bimdf-quantization);
* N. Pietroni, S. Nuvoli, T. Alderighi, P. Cignoni, M. Tarini. *Reliable Feature-Line Driven Quad-Remeshing.*
  ACM Transactions on Graphics (SIGGRAPH 2021). [doi:10.1145/3450626.3459941](https://doi.org/10.1145/3450626.3459941)
