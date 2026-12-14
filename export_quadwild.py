#
# PartCAD, 2026
#
# Licensed under Apache License, Version 2.0.
#
"""A pure-quad remesh of a part, by QuadWild with Bi-MDF, written as Wavefront OBJ.

Declared as the `quadobj` export type in this package's `partcad.yaml`. PartCAD
runs it in a sandbox and hands it:

    request  -- the shape in `request["wrapped"]`, plus every field of the
                `quadobj` section (see `partcad.yaml` for what each one means)
    path     -- the file to write

The pipeline is QuadWild's own, in two programs: `quadwild` remeshes the
triangle mesh it is given, computes a cross field and traces it into patches
whose boundaries follow the model's feature lines; `quad_from_patches` then
decides how many quads each patch gets -- the Bi-MDF quantization this fork of
QuadWild exists for -- and meshes them.

What this script adds to that is the feature lines. Given only triangles,
QuadWild has to guess them from the angle between neighbouring triangles,
which misses the edge where a fillet meets a face and invents ones on a coarse
tessellation of a curved face. PartCAD has the boundary representation the
triangles came from, so the edges are known exactly: every edge of the solid
whose faces meet at `featureAngle` degrees or more is written to QuadWild's
`.sharp` file, and its patches follow them. `features: angle` hands the guess
back to QuadWild; `features: none` asks for no feature lines at all.

The two programs are found in the directory `QUADWILD_BIMDF_DIR` names, then on
PATH, then where this package's image installs them. The image is what PartCAD
runs this in wherever a container runtime answers; elsewhere the programs have
to be installed on the host (the upstream releases carry them for Linux,
macOS and Windows).

Standard library only beyond OCP, and OCP only inside the function that reads
the shape: everything else here runs on whatever interpreter the sandbox has.
"""

import math
import os
import shutil
import subprocess
import sys
import tempfile
import time

# Raised whenever a change here changes the files it writes, which is what a
# cached export is keyed on besides the request -- and when the image moves to
# a QuadWild that remeshes differently, as 2 did (see `sources/upstream.env`).
CACHE_VERSION = 2

PROGRAMS = ("quadwild", "quad_from_patches")

# Searched after PATH, because a sandbox builds a PATH of its own and the image
# puts the programs here (see the Dockerfile).
INSTALL_DIRS = ("/usr/local/bin", "/opt/quadwild-bimdf/bin")

# What the user may name as the directory holding both programs.
ENV_DIR = "QUADWILD_BIMDF_DIR"

FEATURES = ("brep", "angle", "none")

DEFAULTS = {
    "tolerance": 0.1,
    "angularTolerance": 0.1,
    "features": "brep",
    "featureAngle": 35.0,
    "remesh": True,
    "remeshEdgeLength": None,
    "alpha": 0.005,
    "alignSingularities": True,
    "scale": 1.0,
    "quadSize": None,
    "smooth": True,
    "timeout": 900,
}

# What `quad_from_patches` reads besides its setup file. Written into the
# working directory rather than read from the image, so that the script works
# the same against programs installed anywhere -- the setup file names them,
# and upstream's samples name them relative to upstream's checkout.
#
# These are upstream's `config/main_config/flow_virtual_simple.json` and
# `config/satsuma/default.json`, the pair its recommended `flow.txt` and
# `flow_noalign.txt` use.
FLOW_JSON = """{
    "paired_half_target": "simple",
    "paired_resolve_new_targets": true,
    "paired_initial": {
        "iso_weight": 1,
        "iso_objective": "quad",
        "unalign_weight": 2.0
    },
    "paired_resolve": {
        "iso_weight": 1,
        "iso_objective": "abs",
        "unalign_weight": 4.0
    }
}
"""

SATSUMA_JSON = """{
    "double_cover": {
        "max_deviation": 5,
        "matching_solver": "Lemon",
        "evening_mode": "MST",
        "method": "HalfAsymmetric",
        "verbosity": 1
    },
    "refine_with_matching": true,
    "matching_solver": "Lemon",
    "refinement_maxdev_min": 2,
    "refinement_maxdev_max": 2,
    "deviation_limit": "NodeThroughflow",
    "verbosity": 2
}
"""


class QuadwildError(Exception):
    """A step of the pipeline failed; the message says which, and what it printed last."""


# ---------------------------------------------------------------------------
# Finding the programs
# ---------------------------------------------------------------------------


def find_programs(environ=None):
    """`{"quadwild": path, "quad_from_patches": path}`, or QuadwildError saying where it looked."""
    environ = os.environ if environ is None else environ
    places = []
    if environ.get(ENV_DIR):
        places.append(environ[ENV_DIR])
    found = {}
    for program in PROGRAMS:
        candidate = None
        for place in places:
            candidate = shutil.which(program, path=place)
            if candidate:
                break
        candidate = candidate or shutil.which(program, path=environ.get("PATH"))
        if not candidate:
            for place in INSTALL_DIRS:
                candidate = shutil.which(program, path=place)
                if candidate:
                    break
        if candidate:
            found[program] = candidate
    missing = [program for program in PROGRAMS if program not in found]
    if missing:
        raise QuadwildError(
            "QuadWild with Bi-MDF is not installed here: %s not found in %s, on PATH, or in %s. "
            "This export runs in the image this package names wherever PartCAD can use a container "
            "runtime; elsewhere install the programs from https://github.com/cgg-bern/quadwild-bimdf "
            "and name their directory in %s."
            % (
                " and ".join("'%s'" % m for m in missing),
                "$%s" % ENV_DIR,
                ", ".join(INSTALL_DIRS),
                ENV_DIR,
            )
        )
    return found


# ---------------------------------------------------------------------------
# The shape, as triangles and the edges between its faces
# ---------------------------------------------------------------------------


class Welder:
    """One index per point in space: points closer than `eps` are the same vertex.

    OpenCASCADE triangulates each face on its own, so a point on an edge between
    two faces is a node of both triangulations -- the same point, computed from
    the same curve at the same parameter, but two nodes. So is every node on a
    seam (a cylinder's, which its one face meets twice) and every node at a pole
    (a sphere's, which is a whole degenerate edge). Welding by position closes
    all three the same way; looking in the neighbouring cells as well as the
    point's own is what keeps two copies of one point that round to either side
    of a cell boundary from staying two.
    """

    def __init__(self, eps):
        self.eps = eps
        self.cells = {}
        self.points = []

    def add(self, x, y, z):
        key = (round(x / self.eps), round(y / self.eps), round(z / self.eps))
        eps2 = self.eps * self.eps
        for dx in (0, -1, 1):
            for dy in (0, -1, 1):
                for dz in (0, -1, 1):
                    for index in self.cells.get((key[0] + dx, key[1] + dy, key[2] + dz), ()):
                        px, py, pz = self.points[index]
                        if (px - x) ** 2 + (py - y) ** 2 + (pz - z) ** 2 <= eps2:
                            return index
        index = len(self.points)
        self.points.append((x, y, z))
        self.cells.setdefault(key, []).append(index)
        return index


def tessellate(shape, tolerance, angular_tolerance):
    """`(vertices, triangles, edges)`: one closed triangle mesh, and the solid's edges along it.

    `edges` is one entry per edge of the boundary representation that two
    different faces meet at -- not a seam, not a degenerate edge, not the free
    edge of an open shell, which QuadWild treats as a feature line anyway -- each
    a list of `(a, b)` vertex pairs along it.
    """
    from OCP.Bnd import Bnd_Box
    from OCP.BRep import BRep_Tool
    from OCP.BRepBndLib import BRepBndLib
    from OCP.BRepMesh import BRepMesh_IncrementalMesh
    from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE, TopAbs_REVERSED
    from OCP.TopExp import TopExp, TopExp_Explorer
    from OCP.TopLoc import TopLoc_Location
    from OCP.TopoDS import TopoDS
    from OCP.TopTools import TopTools_IndexedDataMapOfShapeListOfShape, TopTools_IndexedMapOfShape

    box = Bnd_Box()
    BRepBndLib.Add_s(shape, box)
    if box.IsVoid():
        raise QuadwildError("the shape is empty: there is nothing to remesh")
    xmin, ymin, zmin, xmax, ymax, zmax = box.Get()
    diagonal = math.sqrt((xmax - xmin) ** 2 + (ymax - ymin) ** 2 + (zmax - zmin) ** 2)

    BRepMesh_IncrementalMesh(shape, tolerance, False, angular_tolerance, True)

    welder = Welder(max(diagonal * 1e-7, 1e-9))
    triangles = []

    edge_map = TopTools_IndexedMapOfShape()
    TopExp.MapShapes_s(shape, TopAbs_EDGE, edge_map)
    edge_faces = TopTools_IndexedDataMapOfShapeListOfShape()
    TopExp.MapShapesAndAncestors_s(shape, TopAbs_EDGE, TopAbs_FACE, edge_faces)

    # Edge index -> the vertex chain along it, recorded from the first face
    # that has it: welding makes the chain the same from either face.
    chains = {}
    # Edge indices that are a seam of some face they bound.
    seams = set()

    explorer = TopExp_Explorer(shape, TopAbs_FACE)
    while explorer.More():
        face = TopoDS.Face_s(explorer.Current())
        explorer.Next()
        location = TopLoc_Location()
        triangulation = BRep_Tool.Triangulation_s(face, location)
        if triangulation is None:
            continue
        transformation = location.Transformation()
        local = [None]
        for node in range(1, triangulation.NbNodes() + 1):
            point = triangulation.Node(node).Transformed(transformation)
            local.append(welder.add(point.X(), point.Y(), point.Z()))

        reverse = face.Orientation() == TopAbs_REVERSED
        for index in range(1, triangulation.NbTriangles() + 1):
            corners = triangulation.Triangle(index)
            a, b, c = local[corners.Value(1)], local[corners.Value(2)], local[corners.Value(3)]
            if a == b or b == c or c == a:
                # A triangle at a pole, or along any other degenerate edge,
                # which welding has collapsed.
                continue
            triangles.append((a, c, b) if reverse else (a, b, c))

        edges = TopExp_Explorer(face, TopAbs_EDGE)
        while edges.More():
            edge = TopoDS.Edge_s(edges.Current())
            edges.Next()
            number = edge_map.FindIndex(edge)
            if BRep_Tool.IsClosed_s(edge, face):
                seams.add(number)
            if number in chains or BRep_Tool.Degenerated_s(edge):
                continue
            polygon = BRep_Tool.PolygonOnTriangulation_s(edge, triangulation, location)
            if polygon is None:
                continue
            nodes = polygon.Nodes()
            chain = [local[nodes.Value(k)] for k in range(nodes.Lower(), nodes.Upper() + 1)]
            chains[number] = chain

    edges = []
    for number, chain in sorted(chains.items()):
        if number in seams:
            continue
        faces = edge_faces.FindFromKey(edge_map.FindKey(number))
        distinct = []
        for neighbour in faces:
            if not any(neighbour.IsSame(seen) for seen in distinct):
                distinct.append(neighbour)
        if len(distinct) < 2:
            continue
        segments = [(chain[k], chain[k + 1]) for k in range(len(chain) - 1) if chain[k] != chain[k + 1]]
        if segments:
            edges.append(segments)

    return welder.points, triangles, edges


# ---------------------------------------------------------------------------
# Feature lines
# ---------------------------------------------------------------------------


def _sub(p, q):
    return (p[0] - q[0], p[1] - q[1], p[2] - q[2])


def _cross(u, v):
    return (u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0])


def _dot(u, v):
    return u[0] * v[0] + u[1] * v[1] + u[2] * v[2]


def _normal(vertices, triangle):
    a, b, c = (vertices[i] for i in triangle)
    n = _cross(_sub(b, a), _sub(c, a))
    length = math.sqrt(_dot(n, n))
    return (n[0] / length, n[1] / length, n[2] / length) if length > 0 else (0.0, 0.0, 0.0)


def edge_triangles(triangles):
    """`{(min, max): [(triangle index, edge index in it), ...]}` for every edge of the mesh."""
    adjacency = {}
    for t, triangle in enumerate(triangles):
        for j in range(3):
            a, b = triangle[j], triangle[(j + 1) % 3]
            adjacency.setdefault((min(a, b), max(a, b)), []).append((t, j))
    return adjacency


def dihedral(vertices, triangles, adjacency, a, b):
    """`(angle in degrees, convex)` across the mesh edge `a`-`b`; None unless exactly two triangles share it."""
    sides = adjacency.get((min(a, b), max(a, b)))
    if not sides or len(sides) != 2:
        return None
    (t1, j1), (t2, j2) = sides
    n1 = _normal(vertices, triangles[t1])
    n2 = _normal(vertices, triangles[t2])
    angle = math.degrees(math.acos(max(-1.0, min(1.0, _dot(n1, n2)))))
    opposite = vertices[triangles[t2][(j2 + 2) % 3]]
    # Convex where the far triangle falls away below the near one's plane.
    convex = _dot(n1, _sub(opposite, vertices[a])) <= 0
    return angle, convex


# The angle below which QuadWild's own remesh (`remesh: true`) drops a feature
# line it found itself (`features: angle`). It is `AutoRemesher::Params::
# creaseAngle`, 25 degrees and not a setting: between its passes the remesher
# clears every feature edge whose faces meet at less (`UpdateCoherentSharp`).
#
# Feature lines it is handed in a `.sharp` file -- the part's edges, or a
# part's `sharp` -- are kept whatever their angle: that is the first of the
# three fixes the image is built with (cgg-bern/quadwild-bimdf#31; see
# `sources/upstream.env`). Upstream's own `main` dropped those too.
REMESH_CREASE_ANGLE = 25.0


def angle_warning(name, features, feature_angle, remesh_input):
    """What to say when QuadWild finds feature lines by an angle its remesh then drops, or None."""
    if features != "angle" or not remesh_input or not 0 <= feature_angle < REMESH_CREASE_ANGLE:
        return None
    return (
        "'featureAngle' is %g, and QuadWild's remesh keeps no feature line it finds itself under %g degrees, so "
        "%s has none under %g: 'features: brep', a .sharp file ('sharp', for a mesh) or 'remesh: false' keeps them"
        % (feature_angle, REMESH_CREASE_ANGLE, name, REMESH_CREASE_ANGLE)
    )


def sharp_records(vertices, triangles, edges, feature_angle):
    """QuadWild's `.sharp` records for the edges whose faces meet at `feature_angle` degrees or more.

    An edge is a feature line or it is not, as a whole: its steepest segment
    decides, so a line does not break up where one stretch of it happens to be
    shallower. `feature_angle` 0 keeps every edge, tangent ones included.

    Each record is `(kind, triangle, edge in it)`, `kind` 1 for a convex edge
    and 0 for a concave one, naming one of the two triangles that share the
    segment -- QuadWild marks the other itself.
    """
    adjacency = edge_triangles(triangles)
    records = []
    for segments in edges:
        measured = []
        for a, b in segments:
            answer = dihedral(vertices, triangles, adjacency, a, b)
            if answer is not None:
                measured.append((a, b, answer[0], answer[1]))
        if not measured or max(m[2] for m in measured) < feature_angle:
            continue
        for a, b, _, convex in measured:
            t, j = adjacency[(min(a, b), max(a, b))][0]
            records.append((1 if convex else 0, t, j))
    return records


# ---------------------------------------------------------------------------
# Files
# ---------------------------------------------------------------------------


def write_triangles(path, vertices, triangles):
    with open(path, "w", encoding="utf-8") as f:
        for x, y, z in vertices:
            f.write("v %.9g %.9g %.9g\n" % (x, y, z))
        for a, b, c in triangles:
            f.write("f %d %d %d\n" % (a + 1, b + 1, c + 1))


def write_sharp(path, records):
    """QuadWild's `.sharp`: a count, then `kind,triangle,edge,` per line (`LoadSharpFeatures`)."""
    with open(path, "w", encoding="utf-8") as f:
        f.write("%d\n" % len(records))
        for kind, t, j in records:
            f.write("%d,%d,%d,\n" % (kind, t, j))


def write_prep_config(path, remesh, feature_angle, alpha, scale, remesh_edge_length=None):
    """The setup file of `quadwild`, in the order its `loadConfigFile` reads it.

    `remesh_edge_length` is the length QuadWild's remesh aims at, written only
    when it is given, and last: the key is one of the fixes the image is built
    with (cgg-bern/quadwild-bimdf#33), optional and read after the others.
    """
    with open(path, "w", encoding="utf-8") as f:
        f.write("do_remesh %d\n" % (1 if remesh else 0))
        f.write("sharp_feature_thr %g\n" % feature_angle)
        f.write("alpha %g\n" % alpha)
        f.write("scaleFact %g\n" % scale)
        if remesh_edge_length:
            f.write("remesh_edge_length %g\n" % remesh_edge_length)


def write_flow_config(path, alpha, align, scale, flow_json, satsuma_json):
    """The setup file of `quad_from_patches`: upstream's `flow.txt` / `flow_noalign.txt`.

    Its parser reads the keys in this order and no other ("the parser is a bit
    finicky", says upstream), so this is written out whole rather than patched.
    """
    with open(path, "w", encoding="utf-8") as f:
        f.write("alpha %g\n" % alpha)
        f.write("ilpMethod 1\n")
        f.write("timeLimit 200\n")
        f.write("gapLimit 0.0\n")
        f.write("callbackTimeLimit 8 3.00 5.000 10.0 20.0 30.0 60.0 90.0 120.0\n")
        f.write("callbackGapLimit 8 0.005 0.02 0.05 0.10 0.15 0.20 0.25 0.3\n")
        f.write("minimumGap 0.4\n")
        f.write("isometry 1\n")
        f.write("regularityQuadrilaterals 1\n")
        f.write("regularityNonQuadrilaterals 1\n")
        f.write("regularityNonQuadrilateralsWeight 0.9\n")
        f.write("alignSingularities %d\n" % (1 if align else 0))
        f.write("alignSingularitiesWeight 0.1\n")
        f.write("repeatLosingConstraintsIterations 1\n")
        f.write("repeatLosingConstraintsQuads 0\n")
        f.write("repeatLosingConstraintsNonQuads 0\n")
        f.write("repeatLosingConstraintsAlign %d\n" % (1 if align else 0))
        f.write("hardParityConstraint 1\n")
        f.write("scaleFact %g\n" % scale)
        f.write("fixedChartClusters 0\n")
        f.write("useFlowSolver 1\n")
        f.write('flow_config_filename "%s"\n' % flow_json)
        f.write('satsuma_config_filename "%s"\n' % satsuma_json)


def read_obj(path):
    """`(vertices, faces, groups)` of an OBJ file: a face is a tuple of 0-based indices.

    `groups[i]` is the material face `i` was written under. `quad_from_patches`
    colours every patch differently and writes one material per colour, so the
    material is the patch.
    """
    vertices = []
    faces = []
    groups = []
    group = None
    with open(path, "r", encoding="utf-8", errors="replace") as f:
        for line in f:
            fields = line.split()
            if not fields:
                continue
            if fields[0] == "v":
                vertices.append(tuple(float(value) for value in fields[1:4]))
            elif fields[0] == "usemtl":
                group = fields[1] if len(fields) > 1 else None
            elif fields[0] == "f":
                face = []
                for token in fields[1:]:
                    index = int(token.split("/")[0])
                    face.append(index - 1 if index > 0 else len(vertices) + index)
                faces.append(tuple(face))
                groups.append(group)
    return vertices, faces, groups


def average_edge(vertices, faces):
    total = 0.0
    count = 0
    for face in faces:
        for k in range(len(face)):
            p, q = vertices[face[k]], vertices[face[(k + 1) % len(face)]]
            total += math.sqrt(_dot(_sub(p, q), _sub(p, q)))
            count += 1
    return total / count if count else 0.0


def write_quads(path, vertices, faces, groups, header=()):
    """The result, as plain OBJ: no materials, one `g patch_<n>` per patch QuadWild meshed."""
    numbers = {}
    for group in groups:
        if group not in numbers:
            numbers[group] = len(numbers)
    order = sorted(range(len(faces)), key=lambda i: numbers[groups[i]])
    with open(path, "w", encoding="utf-8", buffering=256 * 1024) as f:
        for line in header:
            f.write("# %s\n" % line)
        for x, y, z in vertices:
            f.write("v %.9g %.9g %.9g\n" % (x, y, z))
        current = None
        for i in order:
            if groups[i] != current or current is None:
                current = groups[i]
                f.write("g patch_%d\n" % numbers[current])
            f.write("f %s\n" % " ".join(str(index + 1) for index in faces[i]))


# ---------------------------------------------------------------------------
# The pipeline
# ---------------------------------------------------------------------------


def _run(arguments, cwd, timeout, step):
    started = time.monotonic()
    try:
        completed = subprocess.run(
            arguments,
            cwd=cwd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        raise QuadwildError("%s did not finish within %s seconds ('timeout')" % (step, timeout))
    output = completed.stdout.decode("utf-8", errors="replace")
    if completed.returncode != 0:
        tail = "\n".join(output.strip().splitlines()[-25:])
        raise QuadwildError("%s failed with exit status %d:\n%s" % (step, completed.returncode, tail))
    return output, time.monotonic() - started


def _expect(cwd, names, step, output):
    missing = [name for name in names if not os.path.exists(os.path.join(cwd, name))]
    if missing:
        tail = "\n".join(output.strip().splitlines()[-25:])
        raise QuadwildError("%s wrote no %s:\n%s" % (step, ", ".join(missing), tail))


def remesh(
    vertices,
    triangles,
    work,
    programs,
    sharp=None,
    feature_angle=35.0,
    remesh_input=True,
    alpha=0.005,
    align=True,
    scale=1.0,
    quad_size=None,
    smooth=True,
    timeout=900,
    remesh_edge_length=None,
):
    """The quad mesh QuadWild makes of `triangles`, as `(vertices, faces, groups)` (see `read_obj`).

    `sharp` is a list of `.sharp` records (see `sharp_records`), and makes those
    the feature lines; with None, QuadWild finds its own from `feature_angle`,
    or none at all where that is negative. `quad_size`, when given, overrides
    `scale` with the factor that makes the quads' edges that long on average.
    `remesh_edge_length`, when given, is the edge length QuadWild remeshes the
    triangles to, instead of the one it chooses (see `write_prep_config`).
    """
    write_triangles(os.path.join(work, "mesh.obj"), vertices, triangles)
    arguments = [programs["quadwild"], "mesh.obj", "2", "prep.txt"]
    if sharp is not None:
        write_sharp(os.path.join(work, "mesh.sharp"), sharp)
        arguments.append("mesh.sharp")
    write_prep_config(os.path.join(work, "prep.txt"), remesh_input, feature_angle, alpha, scale, remesh_edge_length)

    output, _ = _run(arguments, work, timeout, "quadwild (remesh, field, tracing)")
    patches = ["mesh_rem_p0.%s" % extension for extension in ("obj", "patch", "corners", "feature", "c_feature")]
    _expect(work, patches, "quadwild", output)

    if quad_size:
        traced_vertices, traced_faces, _ = read_obj(os.path.join(work, "mesh_rem_p0.obj"))
        mean = average_edge(traced_vertices, traced_faces)
        if mean <= 0:
            raise QuadwildError("quadwild traced a mesh with no edges; there is nothing to size quads against")
        scale = float(quad_size) / mean

    with open(os.path.join(work, "flow.json"), "w", encoding="utf-8") as f:
        f.write(FLOW_JSON)
    with open(os.path.join(work, "satsuma.json"), "w", encoding="utf-8") as f:
        f.write(SATSUMA_JSON)
    write_flow_config(os.path.join(work, "flow.txt"), alpha, align, scale, "flow.json", "satsuma.json")

    output, _ = _run(
        [programs["quad_from_patches"], "mesh_rem_p0.obj", "0", "flow.txt"],
        work,
        timeout,
        "quad_from_patches (quantization, quadrangulation)",
    )
    result = "mesh_rem_p0_0_quadrangulation%s.obj" % ("_smooth" if smooth else "")
    _expect(work, [result], "quad_from_patches", output)
    quad_vertices, faces, groups = read_obj(os.path.join(work, result))
    if not faces:
        raise QuadwildError("quad_from_patches wrote a mesh with no faces:\n%s" % output[-2000:])
    return quad_vertices, faces, groups


def _parameters(request):
    parameters = dict(DEFAULTS)
    for key in DEFAULTS:
        if request.get(key) is not None:
            parameters[key] = request[key]
    features = str(parameters["features"]).lower()
    if features not in FEATURES:
        raise QuadwildError("'features' is '%s'; it has to be one of %s" % (features, ", ".join(FEATURES)))
    parameters["features"] = features
    for key in ("tolerance", "angularTolerance", "featureAngle", "alpha", "scale", "timeout"):
        parameters[key] = float(parameters[key])
    for key in ("quadSize", "remeshEdgeLength"):
        if parameters[key] is not None:
            parameters[key] = float(parameters[key])
            if not parameters[key] > 0:
                raise QuadwildError("'%s' has to be a length greater than zero" % key)
    for key in ("remesh", "alignSingularities", "smooth"):
        value = parameters[key]
        parameters[key] = value if isinstance(value, bool) else str(value).lower() in ("1", "true", "yes", "on")
    if parameters["remeshEdgeLength"] is not None and not parameters["remesh"]:
        raise QuadwildError(
            "'remeshEdgeLength' is the edge length of QuadWild's remesh, and 'remesh' is false: leave one of them out"
        )
    return parameters


def process(path, request):
    try:
        parameters = _parameters(request)
        programs = find_programs()

        vertices, triangles, edges = tessellate(
            request["wrapped"], parameters["tolerance"], parameters["angularTolerance"]
        )
        if not triangles:
            raise QuadwildError("the shape has no faces to remesh (is it a sketch or a wire?)")

        sharp = None
        feature_angle = parameters["featureAngle"]
        if parameters["features"] == "brep":
            sharp = sharp_records(vertices, triangles, edges, feature_angle)
        elif parameters["features"] == "none":
            feature_angle = -1.0

        work = tempfile.mkdtemp(prefix="pc-quadwild-")
        try:
            quad_vertices, faces, groups = remesh(
                vertices,
                triangles,
                work,
                programs,
                sharp=sharp,
                feature_angle=feature_angle,
                remesh_input=parameters["remesh"],
                alpha=parameters["alpha"],
                align=parameters["alignSingularities"],
                scale=parameters["scale"],
                quad_size=parameters["quadSize"],
                smooth=parameters["smooth"],
                timeout=parameters["timeout"],
                remesh_edge_length=parameters["remeshEdgeLength"],
            )
        finally:
            shutil.rmtree(work, ignore_errors=True)

        quads = sum(1 for face in faces if len(face) == 4)
        others = len(faces) - quads
        patches = len(set(groups))
        name = request.get("shape_name") or "the shape"
        write_quads(
            path,
            quad_vertices,
            faces,
            groups,
            header=(
                "Quad mesh of %s, by QuadWild with Bi-MDF (https://github.com/cgg-bern/quadwild-bimdf)" % name,
                "%d vertices, %d quads, %d other faces, %d patches" % (len(quad_vertices), quads, others, patches),
                "features: %s%s"
                % (
                    parameters["features"],
                    " (%d feature segments)" % len(sharp) if sharp is not None else "",
                ),
            ),
        )

        warnings = []
        dropped = angle_warning(name, parameters["features"], feature_angle, parameters["remesh"])
        if dropped:
            warnings.append(dropped)
        if others:
            warnings.append(
                "QuadWild left %d of %d faces of %s as something other than a quad" % (others, len(faces), name)
            )
        return {"success": True, "exception": None, "files": [], "warnings": warnings}
    except Exception as e:
        return {"success": False, "exception": "%s: %s" % (type(e).__name__, e)}


if __name__ == "__main__":
    # `python export_quadwild.py in.obj out.obj` remeshes a triangle mesh with
    # the same pipeline, letting QuadWild find the feature lines -- for trying
    # parameters, or the programs, without PartCAD.
    if len(sys.argv) != 3:
        sys.exit("usage: %s <input triangles .obj> <output quads .obj>" % sys.argv[0])
    tri_vertices, tri_faces, _ = read_obj(sys.argv[1])
    workdir = tempfile.mkdtemp(prefix="pc-quadwild-")
    try:
        result = remesh(tri_vertices, [tuple(face) for face in tri_faces], workdir, find_programs())
    finally:
        shutil.rmtree(workdir, ignore_errors=True)
    write_quads(sys.argv[2], *result)
