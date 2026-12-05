#
# PartCAD, 2026
#
# Licensed under Apache License, Version 2.0.
#
"""A part made of quads: a file remeshed by QuadWild with Bi-MDF, as a boundary representation.

Declared as the `quadmesh` part type in this package's `partcad.yaml`. PartCAD
runs it once per part, in a sandbox, with the part's `request` in its globals:

    request["path"]        -- the file the part is read from
    request["config"]      -- the part's declaration, which may set any of the
                              parameters below
    request["parameters"]  -- the part's `parameters:`, which win over it

The file is one of two things, told apart by its extension:

* **an exact shape** -- STEP (`.step`, `.stp`), IGES (`.iges`, `.igs`) or an
  OpenCASCADE `.brep`. It is triangulated and remeshed exactly as the `quadobj`
  export does it, with the feature lines taken from the shape's own edges
  (`features: brep`, the default for these);
* **a triangle mesh** -- STL (binary or ASCII) or Wavefront OBJ. There are no
  edges to take feature lines from, so QuadWild finds its own by the angle
  between triangles (`features: angle`, the default for these).

What comes back is the quad mesh as faces of a solid -- one face per quad, not
two triangles per quad. A quad whose four corners lie in a plane becomes a
planar face. A quad that does not, which is most of them on anything curved,
becomes **one** face on the bilinear surface through its corners: the ruled
patch every edge of which is the straight edge the mesh has there, so that the
face meets each of its neighbours along a whole edge, and the faces share their
edges and vertices. A closed piece is a solid, oriented outwards; an open one
is a shell. That is the same thing PartCAD's own OBJ importer makes of a quad.

The pipeline is `export_quadwild.py`'s, imported from beside this file: raise
`CACHE_VERSION` here as well whenever a change there changes what it makes,
since a part is keyed on this file's number and not on that one's.
"""

import math
import os
import shutil
import struct
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import export_quadwild as qw  # noqa: E402

# Raised whenever a change here, or in the pipeline imported from
# `export_quadwild.py`, changes the parts this builds.
CACHE_VERSION = 1

# The file extensions read as an exact shape, and those read as a triangle mesh.
BREP_FORMATS = {".step": "step", ".stp": "step", ".iges": "iges", ".igs": "iges", ".brep": "brep"}
MESH_FORMATS = {".stl": "stl", ".obj": "obj"}

# The parameters of the `quadobj` export, which mean the same here, and the one
# only a part has. `features` has no fixed default: it is `brep` for an exact
# shape and `angle` for a mesh, which has no edges to take feature lines from.
DEFAULTS = dict(qw.DEFAULTS, features=None, planarTolerance=1e-5)

# How far apart two vertices of the quad mesh may be and still be one, relative
# to the size of the part. QuadWild writes the mesh with its vertices shared;
# this only joins exact copies, which a mesh written patch by patch could have.
WELD = 1e-9

# The tolerance of every edge and vertex built exactly: OpenCASCADE's own
# confusion distance.
TOLERANCE = 1e-7


class QuadmeshError(Exception):
    """Something the part's author can act on: said as it is, without a traceback."""


# ---------------------------------------------------------------------------
# Reading the file
# ---------------------------------------------------------------------------


def source_format(path):
    """`("brep" | "mesh", format)` of a file by its extension, or QuadmeshError for one this does not read."""
    extension = os.path.splitext(path)[1].lower()
    if extension in BREP_FORMATS:
        return "brep", BREP_FORMATS[extension]
    if extension in MESH_FORMATS:
        return "mesh", MESH_FORMATS[extension]
    raise QuadmeshError(
        "'%s' is not a file this part type reads: it reads %s"
        % (os.path.basename(path), ", ".join(sorted(set(BREP_FORMATS) | set(MESH_FORMATS))))
    )


def read_shape(path, kind):
    """The shape in a STEP, IGES or BREP file, as OpenCASCADE's."""
    from OCP.IFSelect import IFSelect_RetDone

    if kind == "brep":
        from OCP.BRep import BRep_Builder
        from OCP.BRepTools import BRepTools
        from OCP.TopoDS import TopoDS_Shape

        shape = TopoDS_Shape()
        if not BRepTools.Read_s(shape, path, BRep_Builder()):
            raise QuadmeshError("'%s' could not be read as an OpenCASCADE BREP file" % os.path.basename(path))
        return shape

    if kind == "step":
        from OCP.STEPControl import STEPControl_Reader

        reader = STEPControl_Reader()
    else:
        from OCP.IGESControl import IGESControl_Reader

        reader = IGESControl_Reader()
    if reader.ReadFile(path) != IFSelect_RetDone:
        raise QuadmeshError("'%s' could not be read as %s" % (os.path.basename(path), kind.upper()))
    reader.TransferRoots()
    shape = reader.OneShape()
    if shape is None or shape.IsNull():
        raise QuadmeshError("'%s' holds no shape" % os.path.basename(path))
    return shape


def read_stl(path):
    """`(vertices, triangles)` of an STL file, binary or ASCII, with the corners the triangles share welded."""
    with open(path, "rb") as f:
        data = f.read()
    corners = []
    count = struct.unpack_from("<I", data, 80)[0] if len(data) >= 84 else -1
    if count >= 0 and len(data) == 84 + 50 * count:
        for i in range(count):
            values = struct.unpack_from("<12f", data, 84 + 50 * i)
            corners.append((values[3:6], values[6:9], values[9:12]))
    else:
        points = []
        for line in data.decode("utf-8", errors="replace").splitlines():
            fields = line.split()
            if len(fields) == 4 and fields[0] == "vertex":
                points.append(tuple(float(value) for value in fields[1:4]))
        if len(points) % 3:
            raise QuadmeshError("'%s' is not an STL file: its vertices do not make triangles" % os.path.basename(path))
        corners = [tuple(points[i : i + 3]) for i in range(0, len(points), 3)]
    return _weld_triangles(corners)


def read_mesh_obj(path):
    """`(vertices, triangles)` of an OBJ file, every polygon in it fanned into triangles."""
    vertices, faces, _ = qw.read_obj(path)
    corners = []
    for face in faces:
        for k in range(1, len(face) - 1):
            corners.append((vertices[face[0]], vertices[face[k]], vertices[face[k + 1]]))
    return _weld_triangles(corners)


def _weld_triangles(corners):
    if not corners:
        return [], []
    extent = [
        max(c[i][k] for c in corners for i in range(3)) - min(c[i][k] for c in corners for i in range(3))
        for k in range(3)
    ]
    welder = qw.Welder(max(math.sqrt(sum(e * e for e in extent)) * 1e-7, 1e-12))
    triangles = []
    for triangle in corners:
        a, b, c = (welder.add(*point) for point in triangle)
        if a != b and b != c and c != a:
            triangles.append((a, b, c))
    return welder.points, triangles


# ---------------------------------------------------------------------------
# Quads as a boundary representation
# ---------------------------------------------------------------------------


def _sub(p, q):
    return (p[0] - q[0], p[1] - q[1], p[2] - q[2])


def _cross(u, v):
    return (u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0])


def _dot(u, v):
    return u[0] * v[0] + u[1] * v[1] + u[2] * v[2]


def _length(u):
    return math.sqrt(_dot(u, u))


def newell(points):
    """The polygon's normal by Newell's method, as long as twice its area: right-handed about its winding."""
    nx = ny = nz = 0.0
    for k, p in enumerate(points):
        q = points[(k + 1) % len(points)]
        nx += (p[1] - q[1]) * (p[2] + q[2])
        ny += (p[2] - q[2]) * (p[0] + q[0])
        nz += (p[0] - q[0]) * (p[1] + q[1])
    return (nx, ny, nz)


def plane_deviation(points):
    """`(centroid, unit normal, deviation)`: how far the farthest corner is from the polygon's plane."""
    n = len(points)
    centroid = tuple(sum(p[k] for p in points) / n for k in range(3))
    normal = newell(points)
    length = _length(normal)
    if length == 0:
        return centroid, None, float("inf")
    normal = tuple(c / length for c in normal)
    return centroid, normal, max(abs(_dot(_sub(p, centroid), normal)) for p in points)


def weld(vertices, faces):
    """`faces` with exact copies of a vertex made one, and corners repeated in a row dropped."""
    if not vertices:
        return vertices, faces
    extent = [max(v[k] for v in vertices) - min(v[k] for v in vertices) for k in range(3)]
    welder = qw.Welder(max(math.sqrt(sum(e * e for e in extent)) * WELD, 1e-15))
    index = [welder.add(*point) for point in vertices]
    welded = []
    for face in faces:
        polygon = []
        for corner in face:
            corner = index[corner]
            if not polygon or polygon[-1] != corner:
                polygon.append(corner)
        while len(polygon) > 1 and polygon[0] == polygon[-1]:
            polygon.pop()
        welded.append(tuple(polygon))
    return welder.points, welded


def pieces(faces):
    """The faces in groups that share edges, each a list of face indices."""
    parent = list(range(len(faces)))

    def root(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    first = {}
    for f, face in enumerate(faces):
        for k in range(len(face)):
            a, b = face[k], face[(k + 1) % len(face)]
            key = (min(a, b), max(a, b))
            if key in first:
                parent[root(f)] = root(first[key])
            else:
                first[key] = f
    groups = {}
    for f in range(len(faces)):
        groups.setdefault(root(f), []).append(f)
    return list(groups.values())


def orient(faces, piece):
    """Turn the faces of one piece so that every edge two of them share is run once each way.

    QuadWild keeps the winding it was given, so this only matters for a mesh
    that came in inconsistent. Returns whether the piece is closed: every edge
    shared by exactly two faces, run once each way, which is what lets it bound
    a solid.
    """
    faces_of = {}
    for f in piece:
        face = faces[f]
        for k in range(len(face)):
            a, b = face[k], face[(k + 1) % len(face)]
            faces_of.setdefault((min(a, b), max(a, b)), []).append(f)

    def runs(face, a, b):
        """Whether `face` runs from `a` to `b` (rather than from `b` to `a`)."""
        for k in range(len(face)):
            if face[k] == a and face[(k + 1) % len(face)] == b:
                return True
        return False

    done = set()
    for start in piece:
        if start in done:
            continue
        done.add(start)
        stack = [start]
        while stack:
            f = stack.pop()
            face = faces[f]
            for k in range(len(face)):
                a, b = face[k], face[(k + 1) % len(face)]
                sharing = faces_of[(min(a, b), max(a, b))]
                if len(sharing) != 2:
                    continue
                other = sharing[1] if sharing[0] == f else sharing[0]
                if other in done or other == f:
                    continue
                if runs(faces[other], a, b):
                    faces[other] = tuple(reversed(faces[other]))
                done.add(other)
                stack.append(other)

    directed = set()
    for f in piece:
        face = faces[f]
        for k in range(len(face)):
            directed.add((face[k], face[(k + 1) % len(face)]))
    return all(len(sharing) == 2 for sharing in faces_of.values()) and all((b, a) in directed for a, b in directed)


def signed_volume(vertices, faces, piece):
    """The volume a closed piece bounds: positive when its faces wind outwards."""
    volume = 0.0
    for f in piece:
        face = faces[f]
        p0 = vertices[face[0]]
        for k in range(1, len(face) - 1):
            volume += _dot(p0, _cross(vertices[face[k]], vertices[face[k + 1]]))
    return volume / 6.0


class Builder:
    """Faces that share their edges and vertices, built straight into OpenCASCADE's topology.

    Every vertex of the mesh is one `TopoDS_Vertex` and every edge one straight
    `TopoDS_Edge`, made the first time a face needs it and shared by every face
    that has it, so that faces meet along edges rather than merely touching.
    Each face lays the edge onto its own surface with a curve in that surface's
    parameters (a pcurve) that is exact by construction: a straight segment in
    the plane, or one of the four sides of the unit square on a bilinear patch.
    Both are given the 3D edge's parameter range, so each point of a pcurve is
    the point of the edge at the same parameter (SameParameter holds without
    being computed).
    """

    def __init__(self, vertices, planar_tolerance):
        from OCP.BRep import BRep_Builder

        self.builder = BRep_Builder()
        self.vertices = vertices
        self.planar_tolerance = planar_tolerance
        self.topo_vertices = {}
        self.edges = {}
        self.planar = 0
        self.bilinear = 0

    def vertex(self, i):
        from OCP.gp import gp_Pnt
        from OCP.TopoDS import TopoDS_Vertex

        if i not in self.topo_vertices:
            vertex = TopoDS_Vertex()
            self.builder.MakeVertex(vertex, gp_Pnt(*self.vertices[i]), TOLERANCE)
            self.topo_vertices[i] = vertex
        return self.topo_vertices[i]

    def edge(self, a, b):
        """`(edge, length, first)`: the edge between two vertices, and which of them it starts at."""
        from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge

        key = (min(a, b), max(a, b))
        if key not in self.edges:
            p, q = self.vertices[key[0]], self.vertices[key[1]]
            length = _length(_sub(q, p))
            edge = BRepBuilderAPI_MakeEdge(self.vertex(key[0]), self.vertex(key[1])).Edge()
            self.edges[key] = (edge, length, key[0])
        return self.edges[key]

    def _pcurve(self, uv_first, uv_last, length):
        """A straight pcurve from `uv_first` to `uv_last`, parameterized like the edge: over `[0, length]`."""
        from OCP.Geom2d import Geom2d_BSplineCurve
        from OCP.gp import gp_Pnt2d
        from OCP.TColgp import TColgp_Array1OfPnt2d
        from OCP.TColStd import TColStd_Array1OfInteger, TColStd_Array1OfReal

        poles = TColgp_Array1OfPnt2d(1, 2)
        poles.SetValue(1, gp_Pnt2d(*uv_first))
        poles.SetValue(2, gp_Pnt2d(*uv_last))
        knots = TColStd_Array1OfReal(1, 2)
        knots.SetValue(1, 0.0)
        knots.SetValue(2, length)
        multiplicities = TColStd_Array1OfInteger(1, 2)
        multiplicities.SetValue(1, 2)
        multiplicities.SetValue(2, 2)
        return Geom2d_BSplineCurve(poles, knots, multiplicities, 1)

    def face(self, polygon):
        """The face of one polygon of the mesh: planar if its corners are, a bilinear patch if a quad's are not.

        Returns a list, since a polygon of more than four corners that is not
        planar is fanned into planar triangles, and None for a polygon with no
        area.
        """
        points = [self.vertices[i] for i in polygon]
        centroid, normal, deviation = plane_deviation(points)
        if normal is None:
            return None
        if deviation <= self.planar_tolerance:
            self.planar += 1
            return [self._planar(polygon, points, centroid, normal, deviation)]
        if len(polygon) == 4:
            self.bilinear += 1
            return [self._bilinear(polygon, points)]
        made = []
        for k in range(1, len(polygon) - 1):
            made.extend(self.face((polygon[0], polygon[k], polygon[k + 1])) or [])
        return made

    def _planar(self, polygon, points, centroid, normal, deviation):
        from OCP.Geom import Geom_Plane
        from OCP.gp import gp_Ax3, gp_Dir, gp_Pnt

        # Any direction in the plane will do for its X axis: the first side.
        side = _sub(points[1], points[0])
        x_axis = _sub(side, tuple(c * _dot(side, normal) for c in normal))
        if _length(x_axis) == 0:
            x_axis = (1.0, 0.0, 0.0) if abs(normal[0]) < 0.9 else (0.0, 1.0, 0.0)
            x_axis = _sub(x_axis, tuple(c * _dot(x_axis, normal) for c in normal))
        length = _length(x_axis)
        x_axis = tuple(c / length for c in x_axis)
        y_axis = _cross(normal, x_axis)
        plane = Geom_Plane(gp_Ax3(gp_Pnt(*centroid), gp_Dir(*normal), gp_Dir(*x_axis)))

        def uv(i):
            offset = _sub(self.vertices[i], centroid)
            return (_dot(offset, x_axis), _dot(offset, y_axis))

        # Corners off the plane by less than 'planarTolerance' are within the
        # face's tolerance, and the edges and vertices on it say so.
        return self._bounded(plane, polygon, uv, max(TOLERANCE, deviation * 1.01))

    def _bilinear(self, polygon, points):
        from OCP.Geom import Geom_BSplineSurface
        from OCP.gp import gp_Pnt
        from OCP.TColgp import TColgp_Array2OfPnt
        from OCP.TColStd import TColStd_Array1OfInteger, TColStd_Array1OfReal

        # S(u, v) over the unit square, corners in the polygon's order at
        # (0, 0), (1, 0), (1, 1), (0, 1): counterclockwise in (u, v), so the
        # surface's normal at the first corner is (b - a) x (d - a), the way the
        # polygon winds.
        poles = TColgp_Array2OfPnt(1, 2, 1, 2)
        for (i, j), point in zip(((1, 1), (2, 1), (2, 2), (1, 2)), points):
            poles.SetValue(i, j, gp_Pnt(*point))
        knots = TColStd_Array1OfReal(1, 2)
        knots.SetValue(1, 0.0)
        knots.SetValue(2, 1.0)
        multiplicities = TColStd_Array1OfInteger(1, 2)
        multiplicities.SetValue(1, 2)
        multiplicities.SetValue(2, 2)
        surface = Geom_BSplineSurface(poles, knots, knots, multiplicities, multiplicities, 1, 1)
        corners = dict(zip(polygon, ((0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0))))
        return self._bounded(surface, polygon, corners.__getitem__, TOLERANCE)

    def _bounded(self, surface, polygon, uv, tolerance):
        from OCP.TopoDS import TopoDS_Face, TopoDS_Wire

        builder = self.builder
        face = TopoDS_Face()
        builder.MakeFace(face, surface, tolerance)
        wire = TopoDS_Wire()
        builder.MakeWire(wire)
        for k in range(len(polygon)):
            a, b = polygon[k], polygon[(k + 1) % len(polygon)]
            edge, length, first = self.edge(a, b)
            last = b if first == a else a
            builder.UpdateEdge(edge, self._pcurve(uv(first), uv(last), length), face, tolerance)
            builder.Range(edge, face, 0.0, length)
            builder.Add(wire, edge if first == a else edge.Reversed())
            if tolerance > TOLERANCE:
                builder.UpdateVertex(self.vertex(a), tolerance)
        wire.Closed(True)
        builder.Add(face, wire)
        return face


def build_brep(vertices, faces, planar_tolerance=1e-5):
    """`(shape, report)`: the mesh as one face per polygon, sharing edges; a solid per closed piece.

    `report` counts what was made: planar and bilinear faces, solids, shells,
    and polygons dropped for having no area.
    """
    from OCP.TopoDS import TopoDS_Compound, TopoDS_Shell, TopoDS_Solid

    vertices, faces = weld(vertices, faces)
    usable = [face for face in faces if len(face) >= 3]
    report = {"dropped": len(faces) - len(usable), "solids": 0, "shells": 0}
    faces = usable

    builder = Builder(vertices, planar_tolerance)
    shapes = []
    for piece in pieces(faces):
        closed = orient(faces, piece)
        if closed and signed_volume(vertices, faces, piece) < 0:
            for f in piece:
                faces[f] = tuple(reversed(faces[f]))
        shell = TopoDS_Shell()
        builder.builder.MakeShell(shell)
        count = 0
        for f in piece:
            made = builder.face(faces[f])
            if not made:
                report["dropped"] += 1
            for face in made or ():
                builder.builder.Add(shell, face)
                count += 1
        if not count:
            continue
        if closed:
            shell.Closed(True)
            solid = TopoDS_Solid()
            builder.builder.MakeSolid(solid)
            builder.builder.Add(solid, shell)
            shapes.append(solid)
            report["solids"] += 1
        else:
            shapes.append(shell)
            report["shells"] += 1
    report["planar"] = builder.planar
    report["bilinear"] = builder.bilinear

    if len(shapes) == 1:
        return shapes[0], report
    compound = TopoDS_Compound()
    builder.builder.MakeCompound(compound)
    for shape in shapes:
        builder.builder.Add(compound, shape)
    return compound, report


# ---------------------------------------------------------------------------
# The part
# ---------------------------------------------------------------------------


def warnings(name, faces, report):
    """What is worth a warning about a part built from `faces`: what QuadWild left that is not a quad, and so on."""
    said = []
    others = sum(1 for face in faces if len(face) != 4)
    if others:
        said.append("%s: QuadWild left %d of %d faces as something other than a quad" % (name, others, len(faces)))
    if report["dropped"]:
        said.append("%s: %d faces of the quad mesh had no area and were left out" % (name, report["dropped"]))
    if report["shells"]:
        said.append(
            "%s: %d piece(s) of the quad mesh are open, and are shells rather than solids" % (name, report["shells"])
        )
    return said


def parameters(request):
    """The part's parameters: its declaration's, then its `parameters:`, over the defaults."""
    given = {}
    config = request.get("config") or {}
    for key in DEFAULTS:
        if config.get(key) is not None:
            given[key] = config[key]
    for key, value in (request.get("parameters") or {}).items():
        if key in DEFAULTS and value is not None:
            given[key] = value
    planar_tolerance = float(given.pop("planarTolerance", DEFAULTS["planarTolerance"]))
    # Checked as the export checks it; None is put back, for 'build' to decide
    # by what the file turns out to be.
    features = given.pop("features", None)
    parsed = qw._parameters(dict(given, features=features or "brep"))
    if features is None:
        parsed["features"] = None
    parsed["planarTolerance"] = planar_tolerance
    return parsed


def build(request):
    """The `output` of the part type: `{"shape": ...}`, or `{"exception": ...}` saying what went wrong."""
    try:
        path = request.get("path")
        if not path:
            raise QuadmeshError("the part names no file: give it a 'path' (STEP, IGES, BREP, STL or OBJ)")
        kind, file_format = source_format(path)
        options = parameters(request)
        features = options["features"] or ("brep" if kind == "brep" else "angle")
        if features == "brep" and kind == "mesh":
            raise QuadmeshError(
                "'features: brep' takes the feature lines from a shape's edges, and %s is a mesh, which has none: "
                "use 'angle' or 'none'" % os.path.basename(path)
            )

        sharp = None
        if kind == "brep":
            shape = read_shape(path, file_format)
            vertices, triangles, edges = qw.tessellate(shape, options["tolerance"], options["angularTolerance"])
            if features == "brep":
                sharp = qw.sharp_records(vertices, triangles, edges, options["featureAngle"])
        elif file_format == "stl":
            vertices, triangles = read_stl(path)
        else:
            vertices, triangles = read_mesh_obj(path)
        if not triangles:
            raise QuadmeshError("%s has no faces to remesh" % os.path.basename(path))

        feature_angle = -1.0 if features == "none" else options["featureAngle"]
        work = tempfile.mkdtemp(prefix="pc-quadmesh-")
        try:
            quad_vertices, faces, _ = qw.remesh(
                vertices,
                triangles,
                work,
                qw.find_programs(),
                sharp=sharp,
                feature_angle=feature_angle,
                remesh_input=options["remesh"],
                alpha=options["alpha"],
                align=options["alignSingularities"],
                scale=options["scale"],
                quad_size=options["quadSize"],
                smooth=options["smooth"],
                timeout=options["timeout"],
            )
        finally:
            shutil.rmtree(work, ignore_errors=True)

        shape, report = build_brep(quad_vertices, faces, options["planarTolerance"])
        for warning in warnings(os.path.basename(path), faces, report):
            # PartCAD reports what a part type's script writes to stderr as a
            # warning: so only what is one is written there.
            sys.stderr.write(warning + "\n")
        return {"shape": shape}
    except (QuadmeshError, qw.QuadwildError) as e:
        return {"exception": str(e)}


if __name__ == "__partcad_part__":
    output = build(request)  # noqa: F821 -- 'request' is handed in by PartCAD
