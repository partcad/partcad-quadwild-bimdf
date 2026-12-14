#
# PartCAD, 2026
#
# Licensed under Apache License, Version 2.0.
#
"""What `part_quadwild.py` does without the two programs: read a file, and make a solid of a quad mesh.

The programs themselves are exercised by `verify_image.py` and by the
workflow, which builds the example parts through PartCAD in the image. Here
stand-ins play them, and the quad meshes are made by hand. Run with:

    pip install cadquery-ocp-novtk==7.9.3.1.1 build123d==0.11.1 pytest
    pytest test_part_quadwild.py
"""

import math
import os
import stat
import struct
import sys
import textwrap

import pytest
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeVertex
from OCP.BRepCheck import BRepCheck_Analyzer
from OCP.BRepExtrema import BRepExtrema_DistShapeShape
from OCP.BRepGProp import BRepGProp
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
from OCP.GeomAbs import GeomAbs_BSplineSurface, GeomAbs_Plane
from OCP.gp import gp_Pnt
from OCP.GProp import GProp_GProps
from OCP.TopAbs import (
    TopAbs_COMPOUND,
    TopAbs_EDGE,
    TopAbs_FACE,
    TopAbs_SHELL,
    TopAbs_SOLID,
    TopAbs_VERTEX,
)
from OCP.TopExp import TopExp, TopExp_Explorer
from OCP.TopoDS import TopoDS
from OCP.TopTools import TopTools_IndexedMapOfShape

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import part_quadwild as pq  # noqa: E402

bd = pytest.importorskip("build123d")


CUBE_VERTICES = [(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0), (0, 0, 1), (1, 0, 1), (1, 1, 1), (0, 1, 1)]
# Outwards: counterclockwise seen from outside.
CUBE_FACES = [(0, 3, 2, 1), (4, 5, 6, 7), (0, 1, 5, 4), (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7)]


def _count(shape, kind):
    found = TopTools_IndexedMapOfShape()
    TopExp.MapShapes_s(shape, kind, found)
    return found.Extent()


def _volume(shape):
    properties = GProp_GProps()
    BRepGProp.VolumeProperties_s(shape, properties)
    return properties.Mass()


def _faces(shape):
    explorer = TopExp_Explorer(shape, TopAbs_FACE)
    while explorer.More():
        yield TopoDS.Face_s(explorer.Current())
        explorer.Next()


def _valid(shape):
    return BRepCheck_Analyzer(shape).IsValid()


def cube_sphere(n, radius):
    """A sphere of `6 n^2` quads, outwards: a cube's subdivided sides pushed out onto it. Hardly a quad is planar."""
    index = {}
    vertices = []
    faces = []

    def vertex(p):
        key = tuple(round(c, 9) for c in p)
        if key not in index:
            index[key] = len(vertices)
            length = math.sqrt(sum(c * c for c in p))
            vertices.append(tuple(c / length * radius for c in p))
        return index[key]

    for axis in range(3):
        for side in (-1.0, 1.0):
            u_axis, v_axis = (axis + 1) % 3, (axis + 2) % 3
            for i in range(n):
                for j in range(n):
                    corners = []
                    for di, dj in ((0, 0), (1, 0), (1, 1), (0, 1)):
                        p = [0.0, 0.0, 0.0]
                        p[axis] = side
                        p[u_axis] = -1 + 2 * (i + di) / n
                        p[v_axis] = -1 + 2 * (j + dj) / n
                        corners.append(vertex(p))
                    faces.append(tuple(corners if side > 0 else corners[::-1]))
    return vertices, faces


# ---------------------------------------------------------------------------
# Quads as faces
# ---------------------------------------------------------------------------


def test_a_non_planar_quad_is_one_face_on_its_bilinear_patch():
    shape, report = pq.build_brep([(0, 0, 0), (1, 0, 0), (1, 1, 1), (0, 1, 0)], [(0, 1, 2, 3)])
    assert report["bilinear"] == 1 and report["planar"] == 0
    assert shape.ShapeType() == TopAbs_SHELL
    assert _valid(shape)
    (face,) = list(_faces(shape))
    surface = BRepAdaptor_Surface(face)
    assert surface.GetType() == GeomAbs_BSplineSurface
    assert (surface.UDegree(), surface.VDegree()) == (1, 1)
    assert _count(face, TopAbs_EDGE) == 4
    # The middle of the patch is the average of its corners: not on the
    # diagonal either pair of triangles would have put there.
    distance = BRepExtrema_DistShapeShape(BRepBuilderAPI_MakeVertex(gp_Pnt(0.5, 0.5, 0.25)).Vertex(), face)
    assert distance.Value() < 1e-9


def test_a_closed_mesh_of_planar_quads_is_a_solid_whose_faces_share_their_edges():
    shape, report = pq.build_brep(CUBE_VERTICES, CUBE_FACES)
    assert report == {"dropped": 0, "solids": 1, "shells": 0, "planar": 6, "bilinear": 0}
    assert shape.ShapeType() == TopAbs_SOLID
    assert _valid(shape)
    assert (_count(shape, TopAbs_FACE), _count(shape, TopAbs_EDGE), _count(shape, TopAbs_VERTEX)) == (6, 12, 8)
    assert all(BRepAdaptor_Surface(face).GetType() == GeomAbs_Plane for face in _faces(shape))
    assert _volume(shape) == pytest.approx(1.0)


def test_a_closed_mesh_of_curved_quads_is_a_solid_booleans_work_on():
    vertices, faces = cube_sphere(8, 10.0)
    shape, report = pq.build_brep(vertices, faces)
    assert shape.ShapeType() == TopAbs_SOLID
    assert _valid(shape)
    assert report["planar"] + report["bilinear"] == len(faces) == _count(shape, TopAbs_FACE)
    assert report["bilinear"] > len(faces) // 2
    # Euler: V - E + F = 2 for a sphere, which holds only if every edge and
    # vertex is shared rather than repeated per face.
    assert _count(shape, TopAbs_VERTEX) - _count(shape, TopAbs_EDGE) + _count(shape, TopAbs_FACE) == 2
    volume = _volume(shape)
    assert 0.95 * 4 / 3 * math.pi * 1000 < volume < 4 / 3 * math.pi * 1000
    # An eighth of it cut away leaves seven eighths, by symmetry.
    cut = BRepAlgoAPI_Cut(shape, BRepPrimAPI_MakeBox(gp_Pnt(0, 0, 0), 20, 20, 20).Shape())
    assert cut.IsDone() and _valid(cut.Shape())
    assert _volume(cut.Shape()) == pytest.approx(volume * 7 / 8, rel=1e-6)


def test_a_mesh_wound_inwards_or_inconsistently_is_turned_outwards():
    vertices, faces = cube_sphere(4, 1.0)
    expected = _volume(pq.build_brep(vertices, faces)[0])
    inwards = [tuple(reversed(face)) for face in faces]
    mixed = [tuple(reversed(face)) if k % 7 == 3 else face for k, face in enumerate(faces)]
    for given in (inwards, mixed):
        shape, report = pq.build_brep(vertices, given)
        assert shape.ShapeType() == TopAbs_SOLID and _valid(shape)
        assert _volume(shape) == pytest.approx(expected)


def test_an_open_mesh_is_a_shell():
    vertices, faces = cube_sphere(4, 1.0)
    shape, report = pq.build_brep(vertices, faces[1:])
    assert shape.ShapeType() == TopAbs_SHELL
    assert report["shells"] == 1 and report["solids"] == 0
    assert _valid(shape)
    assert pq.warnings("sphere.stl", faces[1:], report) == [
        "sphere.stl: 1 piece(s) of the quad mesh are open, and are shells rather than solids"
    ]


def test_copies_of_a_vertex_are_one_vertex():
    vertices, faces = [], []
    for face in CUBE_FACES:
        faces.append(tuple(range(len(vertices), len(vertices) + 4)))
        vertices += [CUBE_VERTICES[i] for i in face]
    shape, report = pq.build_brep(vertices, faces)
    assert shape.ShapeType() == TopAbs_SOLID and _valid(shape)
    assert (_count(shape, TopAbs_EDGE), _count(shape, TopAbs_VERTEX)) == (12, 8)


def test_a_quad_flat_to_six_decimals_is_a_planar_face():
    noisy = [
        (x + 3e-7 * ((i * 7) % 3 - 1), y, z + 2e-7 * ((i * 5) % 3 - 1)) for i, (x, y, z) in enumerate(CUBE_VERTICES)
    ]
    shape, report = pq.build_brep(noisy, CUBE_FACES)
    assert report["planar"] == 6
    assert _valid(shape)
    _, strict = pq.build_brep(noisy, CUBE_FACES, planar_tolerance=1e-9)
    assert strict["bilinear"] > 0


def test_separate_pieces_are_separate_solids():
    vertices = CUBE_VERTICES + [(x + 3, y, z) for x, y, z in CUBE_VERTICES]
    faces = CUBE_FACES + [tuple(i + 8 for i in face) for face in CUBE_FACES]
    shape, report = pq.build_brep(vertices, faces)
    assert shape.ShapeType() == TopAbs_COMPOUND
    assert report["solids"] == 2 and _count(shape, TopAbs_SOLID) == 2
    assert _valid(shape)
    assert _volume(shape) == pytest.approx(2.0)


def test_other_polygons_are_planar_faces_fanned_where_they_are_not_planar():
    shape, report = pq.build_brep(
        [(0, 0, 0), (2, 0, 0), (3, 1, 1), (1, 2, 0), (-1, 1, 0.5), (0, 0, 5)],
        [(0, 1, 2, 3, 4), (0, 1, 5), (1, 1, 1, 2)],
    )
    # The pentagon in three planar triangles, the triangle as it is, and the
    # polygon with no area dropped.
    assert report["planar"] == 4 and report["bilinear"] == 0 and report["dropped"] == 1
    assert _count(shape, TopAbs_FACE) == 4
    assert _valid(shape)


# ---------------------------------------------------------------------------
# Reading the file
# ---------------------------------------------------------------------------


def _tetrahedron():
    a, b, c, d = (0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0)
    return [(a, c, b), (a, b, d), (a, d, c), (b, c, d)]


def test_binary_and_ascii_stl_read_as_one_welded_mesh(tmp_path):
    triangles = _tetrahedron()
    binary = tmp_path / "t.stl"
    with open(binary, "wb") as f:
        f.write(b"solid but binary".ljust(80, b" "))
        f.write(struct.pack("<I", len(triangles)))
        for triangle in triangles:
            f.write(struct.pack("<12fH", 0, 0, 0, *triangle[0], *triangle[1], *triangle[2], 0))
    ascii_stl = tmp_path / "a.stl"
    ascii_stl.write_text(
        "solid t\n"
        + "".join(
            "facet normal 0 0 0\nouter loop\n%sendloop\nendfacet\n" % "".join("vertex %r %r %r\n" % p for p in t)
            for t in triangles
        )
        + "endsolid t\n"
    )
    for path in (binary, ascii_stl):
        vertices, faces = pq.read_stl(str(path))
        assert len(vertices) == 4 and len(faces) == 4


def test_an_obj_mesh_is_read_as_triangles(tmp_path):
    path = tmp_path / "q.obj"
    path.write_text("v 0 0 0\nv 1 0 0\nv 1 1 0\nv 0 1 0\nv 0 0 1\nf 1/1 2/2 3/3 4/4\nf 1 2 5\n")
    vertices, triangles = pq.read_mesh_obj(str(path))
    assert len(vertices) == 5
    assert len(triangles) == 3


def test_a_file_is_read_by_its_extension():
    assert pq.source_format("a/b.STEP") == ("brep", "step")
    assert pq.source_format("x.igs") == ("brep", "iges")
    assert pq.source_format("x.stl") == ("mesh", "stl")
    with pytest.raises(pq.QuadmeshError) as raised:
        pq.source_format("x.ply")
    assert ".stl" in str(raised.value) and ".step" in str(raised.value)


def test_parameters_are_the_declarations_then_the_parameters():
    options = pq.parameters(
        {"config": {"quadSize": 3, "remesh": "false", "planarTolerance": 1e-4}, "parameters": {"quadSize": 2.5}}
    )
    assert options["quadSize"] == 2.5
    assert options["remesh"] is False
    assert options["planarTolerance"] == 1e-4
    assert options["features"] is None
    assert pq.parameters({"config": {"features": "None"}})["features"] == "none"


def test_feature_lines_from_edges_are_refused_for_a_mesh(tmp_path):
    path = tmp_path / "m.stl"
    path.write_bytes(b"\0" * 84)
    result = pq.build({"path": str(path), "config": {"features": "brep"}})
    assert "has none" in result["exception"]


# ---------------------------------------------------------------------------
# Feature lines from a .sharp file
# ---------------------------------------------------------------------------


def _write_stl(path, triangles):
    with open(path, "wb") as f:
        f.write(b" " * 80 + struct.pack("<I", len(triangles)))
        for triangle in triangles:
            f.write(struct.pack("<12fH", 0, 0, 0, *triangle[0], *triangle[1], *triangle[2], 0))


def _tetrahedron_with_a_sliver():
    """The tetrahedron with a triangle of no area second in the file: what renumbers the rest."""
    tetrahedron = _tetrahedron()
    a, b = tetrahedron[0][0], tetrahedron[0][2]
    return [tetrahedron[0], (a, a, b)] + tetrahedron[1:]


def test_a_sharp_file_is_read_with_or_without_its_trailing_commas(tmp_path):
    path = tmp_path / "m.sharp"
    path.write_text("3\n1,0,0,\n0,2,1\n\n1, 3, 2,\n")
    assert pq.read_sharp(str(path)) == [(1, 0, 0), (0, 2, 1), (1, 3, 2)]
    path.write_text("0\n")
    assert pq.read_sharp(str(path)) == []


@pytest.mark.parametrize(
    "text, said",
    [
        ("", "is empty"),
        ("two\n1,0,0,\n", "not the number of records"),
        ("2\n1,0,0,\n", "says it has 2 records and has 1"),
        ("1\n1,0\n", "line 2: '1,0' is not a record"),
        ("1\n2,0,0,\n", "kind is 0 (concave) or 1 (convex)"),
        ("1\n1,0,3,\n", "edge 0, 1 or 2"),
        ("1\n1,-1,0,\n", "triangle a number from 0"),
    ],
)
def test_a_sharp_file_that_is_not_one_says_what_is_wrong_and_where(tmp_path, text, said):
    path = tmp_path / "m.sharp"
    path.write_text(text)
    with pytest.raises(pq.QuadmeshError) as raised:
        pq.read_sharp(str(path))
    assert said in str(raised.value) and "m.sharp" in str(raised.value)


def test_sharp_records_are_carried_onto_the_welded_mesh_by_the_edge_they_name():
    vertices, triangles, welded = pq.weld_triangles(_tetrahedron_with_a_sliver())
    assert len(vertices) == 4 and len(triangles) == 4 and len(welded) == 5
    records, skipped = pq.sharp_onto(
        [
            # The file's third triangle is the mesh's second; the edge a-b it
            # names is the mesh's first triangle's edge 2, the first to have it.
            (1, 2, 0),
            # The same edge, from the triangle across it: one feature, one record.
            (1, 0, 2),
            # The sliver's edge from a to a has no length; it is left out.
            (0, 1, 0),
            # The file's last triangle (b, c, d), edge c-d: the mesh's third
            # triangle has it first, as its edge 1.
            (0, 4, 1),
        ],
        welded,
        triangles,
    )
    assert records == [(1, 0, 2), (0, 2, 1)]
    assert skipped == 1
    with pytest.raises(pq.QuadmeshError) as raised:
        pq.sharp_onto([(1, 5, 0)], welded, triangles, "m.sharp")
    assert "m.sharp names triangle 5, and the mesh has 5" in str(raised.value)


def test_sharp_is_a_parameter_of_its_own():
    assert pq.parameters({"config": {}})["sharp"] is None
    options = pq.parameters({"config": {"sharp": "a.sharp"}, "parameters": {"sharp": "edges/b.sharp"}})
    assert options["sharp"] == "edges/b.sharp"
    assert options["features"] is None


def test_a_sharp_file_is_refused_where_it_cannot_mean_what_it_says(tmp_path):
    stl = tmp_path / "m.stl"
    _write_stl(stl, _tetrahedron())
    (tmp_path / "m.sharp").write_text("1\n1,0,0,\n")

    both = pq.build({"path": str(stl), "config": {"sharp": "m.sharp", "features": "angle"}})
    assert "give one of them" in both["exception"]

    shape = pq.build({"path": str(tmp_path / "m.step"), "config": {"sharp": "m.sharp"}})
    assert "exact shape" in shape["exception"] and "featureAngle" in shape["exception"]

    polygons = tmp_path / "q.obj"
    polygons.write_text("v 0 0 0\nv 1 0 0\nv 1 1 0\nv 0 1 0\nv 0 0 1\nf 1 2 3 4\nf 1 2 5\n")
    split = pq.build({"path": str(polygons), "config": {"sharp": "m.sharp"}})
    assert "1 faces of more than three corners" in split["exception"]

    missing = pq.build({"path": str(stl), "config": {"sharp": "nowhere.sharp"}})
    assert "'%s' cannot be read" % (tmp_path / "nowhere.sharp") in missing["exception"]

    (tmp_path / "m.sharp").write_text("1\n1,4,0,\n")
    beyond = pq.build({"path": str(stl), "config": {"sharp": "m.sharp"}, "parameters": {}})
    assert "names triangle 4, and the mesh has 4" in beyond["exception"]


# ---------------------------------------------------------------------------
# The whole part, with stand-ins for the programs
# ---------------------------------------------------------------------------


def _stub(directory, name, body):
    path = directory / name
    path.write_text("#!%s\nimport sys\n%s" % (sys.executable, textwrap.dedent(body)))
    path.chmod(path.stat().st_mode | stat.S_IXUSR)


@pytest.fixture
def programs(tmp_path, monkeypatch):
    """`quadwild` handing its input on, and `quad_from_patches` splitting every triangle into three quads."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    _stub(
        bin_dir,
        "quadwild",
        """
        import os
        import shutil
        open(os.path.join(os.path.dirname(sys.argv[0]), "arguments"), "w").write(" ".join(sys.argv[1:]))
        shutil.copy("prep.txt", os.path.dirname(sys.argv[0]))
        if "mesh.sharp" in sys.argv:
            shutil.copy("mesh.sharp", os.path.dirname(sys.argv[0]))
        shutil.copy(sys.argv[1], "mesh_rem_p0.obj")
        for ext in ("patch", "corners", "feature", "c_feature"):
            open("mesh_rem_p0." + ext, "w").close()
        """,
    )
    _stub(
        bin_dir,
        "quad_from_patches",
        """
        v, f = [], []
        for line in open(sys.argv[1]):
            s = line.split()
            if s and s[0] == "v":
                v.append(tuple(map(float, s[1:4])))
            elif s and s[0] == "f":
                f.append([int(t) - 1 for t in s[1:]])
        middle = {}

        def m(a, b):
            k = (min(a, b), max(a, b))
            if k not in middle:
                middle[k] = len(v)
                v.append(tuple((v[a][i] + v[b][i]) / 2 for i in range(3)))
            return middle[k]

        quads = []
        for a, b, c in f:
            g = len(v)
            v.append(tuple((v[a][i] + v[b][i] + v[c][i]) / 3 for i in range(3)))
            quads += [(a, m(a, b), g, m(c, a)), (b, m(b, c), g, m(a, b)), (c, m(c, a), g, m(b, c))]
        with open("mesh_rem_p0_0_quadrangulation_smooth.obj", "w") as out:
            out.writelines("v %r %r %r\\n" % p for p in v)
            out.writelines("usemtl m%d\\nf %d %d %d %d\\n" % (i % 3, *(x + 1 for x in q)) for i, q in enumerate(quads))
        """,
    )
    monkeypatch.setenv(pq.qw.ENV_DIR, str(bin_dir))
    return bin_dir


@pytest.mark.skipif(sys.platform == "win32", reason="the stand-in programs are scripts with a shebang")
def test_a_step_file_becomes_a_solid_of_quads_with_feature_lines_from_its_edges(tmp_path, programs):
    path = tmp_path / "box.step"
    bd.export_step(bd.Box(20, 10, 5), str(path))
    output = pq.build({"path": str(path), "config": {"tolerance": 0.5}, "parameters": {}})
    assert "exception" not in output, output
    shape = output["shape"]
    assert shape.ShapeType() == TopAbs_SOLID and _valid(shape)
    assert _volume(shape) == pytest.approx(1000.0, rel=1e-6)
    assert all(_count(face, TopAbs_EDGE) == 4 for face in _faces(shape))
    # 'features: brep' is the default for a STEP file: QuadWild is handed the
    # box's edges.
    assert (programs / "arguments").read_text().endswith(" mesh.sharp")


@pytest.mark.skipif(sys.platform == "win32", reason="the stand-in programs are scripts with a shebang")
def test_an_stl_file_becomes_a_solid_of_quads(tmp_path, programs):
    path = tmp_path / "tetra.stl"
    with open(path, "wb") as f:
        f.write(b" " * 80 + struct.pack("<I", 4))
        for triangle in _tetrahedron():
            f.write(struct.pack("<12fH", 0, 0, 0, *triangle[0], *triangle[1], *triangle[2], 0))
    output = pq.build({"path": str(path), "config": {}, "parameters": {}})
    assert "exception" not in output, output
    shape = output["shape"]
    assert shape.ShapeType() == TopAbs_SOLID and _valid(shape)
    assert _count(shape, TopAbs_FACE) == 12
    assert _volume(shape) == pytest.approx(1 / 6)
    # And 'features: angle' for a mesh: QuadWild finds its own.
    assert "mesh.sharp" not in (programs / "arguments").read_text()


@pytest.mark.skipif(sys.platform == "win32", reason="the stand-in programs are scripts with a shebang")
def test_a_mesh_takes_its_feature_lines_from_the_sharp_file_it_names(tmp_path, programs):
    path = tmp_path / "tetra.stl"
    _write_stl(path, _tetrahedron_with_a_sliver())
    (tmp_path / "edges").mkdir()
    (tmp_path / "edges" / "tetra.sharp").write_text("3\n1,2,0,\n1,0,2,\n0,4,1,\n")
    output = pq.build({"path": str(path), "config": {"sharp": "edges/tetra.sharp"}, "parameters": {}})
    assert "exception" not in output, output
    shape = output["shape"]
    assert shape.ShapeType() == TopAbs_SOLID and _valid(shape)
    assert _volume(shape) == pytest.approx(1 / 6)
    # QuadWild is handed the records renumbered onto the mesh it is given, one
    # per edge -- and that file alone decides, angle detection being off.
    assert (programs / "arguments").read_text().endswith(" mesh.sharp")
    assert (programs / "mesh.sharp").read_text() == "2\n1,0,2,\n0,2,1,\n"
    # And PartCAD is told the part was read from it too, as the part named it.
    assert output["dependencies"] == ["edges/tetra.sharp"]


def _flat_octahedron(height=0.1):
    """An octahedron squashed flat: its rim a sharp edge, the meridians of its top and bottom soft ones."""
    px, nx, py, ny = (1.0, 0.0, 0.0), (-1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, -1.0, 0.0)
    top, bottom = (0.0, 0.0, height), (0.0, 0.0, -height)
    return [
        (px, py, top),
        (py, nx, top),
        (nx, ny, top),
        (ny, px, top),
        (py, px, bottom),
        (nx, py, bottom),
        (ny, nx, bottom),
        (px, ny, bottom),
    ]


@pytest.mark.skipif(sys.platform == "win32", reason="the stand-in programs are scripts with a shebang")
def test_a_sharp_file_of_soft_lines_is_handed_on_through_the_remesh_without_a_warning(tmp_path, programs, capsys):
    # The first triangle's edge 1 is a meridian of the top: its faces meet at
    # about 11 degrees. Its edge 0 is the rim, where they meet at about 164.
    # QuadWild keeps both through its remesh now, so neither is warned about.
    path = tmp_path / "flat.stl"
    _write_stl(path, _flat_octahedron())
    (tmp_path / "flat.sharp").write_text("2\n1,0,1,\n1,0,0,\n")
    output = pq.build({"path": str(path), "config": {"sharp": "flat.sharp"}, "parameters": {}})
    assert "exception" not in output, output
    assert (programs / "prep.txt").read_text().startswith("do_remesh 1\n")
    assert (programs / "mesh.sharp").read_text().count("\n") == 3
    assert "degrees" not in capsys.readouterr().err


@pytest.mark.skipif(sys.platform == "win32", reason="the stand-in programs are scripts with a shebang")
def test_feature_lines_found_by_an_angle_the_remesh_drops_are_warned_about(tmp_path, programs, capsys):
    path = tmp_path / "flat.stl"
    _write_stl(path, _flat_octahedron())
    assert "exception" not in pq.build({"path": str(path), "config": {"featureAngle": 10}, "parameters": {}})
    said = capsys.readouterr().err
    assert "'featureAngle' is 10" in said and "flat.stl has none under 25" in said
    for config in ({"featureAngle": 10, "remesh": False}, {"featureAngle": 30}, {"features": "none"}):
        assert "exception" not in pq.build({"path": str(path), "config": config, "parameters": {}})
        assert "featureAngle" not in capsys.readouterr().err, config


@pytest.mark.skipif(sys.platform == "win32", reason="the stand-in programs are scripts with a shebang")
def test_the_remesh_edge_length_is_the_last_line_of_quadwilds_setup_file(tmp_path, programs):
    path = tmp_path / "tetra.stl"
    _write_stl(path, _tetrahedron())
    output = pq.build({"path": str(path), "config": {"remeshEdgeLength": 2}, "parameters": {"remeshEdgeLength": 0.5}})
    assert "exception" not in output, output
    assert (programs / "prep.txt").read_text().splitlines()[-1] == "remesh_edge_length 0.5"
    assert "exception" not in pq.build({"path": str(path), "config": {}, "parameters": {}})
    assert "remesh_edge_length" not in (programs / "prep.txt").read_text()
    refused = pq.build({"path": str(path), "config": {"remeshEdgeLength": 1, "remesh": False}, "parameters": {}})
    assert "'remeshEdgeLength'" in refused["exception"] and "'remesh' is false" in refused["exception"]


@pytest.mark.skipif(sys.platform == "win32", reason="the stand-in programs are scripts with a shebang")
def test_a_part_with_no_sharp_file_reports_no_other_file(tmp_path, programs):
    path = tmp_path / "tetra.stl"
    _write_stl(path, _tetrahedron())
    assert pq.build({"path": str(path), "config": {}, "parameters": {}})["dependencies"] == []


def test_a_failing_program_fails_the_part_with_what_it_said(tmp_path, monkeypatch):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    _stub(bin_dir, "quadwild", 'print("no manifold, no field")\nsys.exit(2)\n')
    _stub(bin_dir, "quad_from_patches", "sys.exit(0)\n")
    monkeypatch.setenv(pq.qw.ENV_DIR, str(bin_dir))
    path = tmp_path / "box.step"
    bd.export_step(bd.Box(2, 2, 2), str(path))
    if sys.platform == "win32":
        pytest.skip("the stand-in programs are scripts with a shebang")
    output = pq.build({"path": str(path), "config": {}, "parameters": {}})
    assert "exit status 2" in output["exception"]
    assert "no manifold, no field" in output["exception"]
