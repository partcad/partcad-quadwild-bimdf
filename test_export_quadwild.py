#
# PartCAD, 2026
#
# Licensed under Apache License, Version 2.0.
#
"""What `export_quadwild.py` does without the two programs: read a shape, find its edges, write the files.

The programs themselves are exercised where they are: by `verify_image.py`,
when the image is built, and by the workflow's end-to-end export, which runs
this script through PartCAD in that image. Run with:

    pip install cadquery-ocp-novtk==7.9.3.1.1 build123d==0.11.1 pytest
    pytest test_export_quadwild.py
"""

import os
import stat
import sys
import textwrap

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import export_quadwild as qw  # noqa: E402

bd = pytest.importorskip("build123d")


def _closed(triangles):
    """Whether every edge of the mesh is shared by exactly two triangles, once in each direction."""
    directed = {}
    for a, b, c in triangles:
        for p, q in ((a, b), (b, c), (c, a)):
            directed[(p, q)] = directed.get((p, q), 0) + 1
    return all(count == 1 and directed.get((q, p)) == 1 for (p, q), count in directed.items())


def _features(shape, angle):
    vertices, triangles, edges = qw.tessellate(shape.wrapped, 0.05, 0.1)
    return vertices, triangles, edges, qw.sharp_records(vertices, triangles, edges, angle)


def _lines(records, triangles, edges):
    """How many of the solid's edges `records` covers, as a whole."""
    marked = set()
    for _, t, j in records:
        a, b = triangles[t][j], triangles[t][(j + 1) % 3]
        marked.add((min(a, b), max(a, b)))
    return sum(1 for segments in edges if all((min(a, b), max(a, b)) in marked for a, b in segments))


def test_a_box_is_one_closed_mesh_with_twelve_convex_feature_lines():
    vertices, triangles, edges, records = _features(bd.Box(20, 10, 5), 35)
    assert _closed(triangles)
    assert len(edges) == 12
    assert _lines(records, triangles, edges) == 12
    assert all(kind == 1 for kind, _, _ in records)


def test_a_cylinder_has_its_two_rims_and_not_its_seam():
    vertices, triangles, edges, records = _features(bd.Cylinder(5, 10), 35)
    assert _closed(triangles)
    # The two circles. The seam joins the cylindrical face to itself, so it is
    # not an edge between two faces and must not become a feature line.
    assert len(edges) == 2
    assert _lines(records, triangles, edges) == 2


def test_a_sphere_is_closed_at_its_poles_and_has_no_feature_lines():
    vertices, triangles, edges, records = _features(bd.Sphere(5), 35)
    assert _closed(triangles)
    assert edges == []
    assert records == []


def test_a_fillet_is_a_feature_line_only_when_asked_for_every_edge():
    box = bd.Box(20, 20, 10)
    filleted = bd.fillet(box.edges().sort_by(bd.Axis.Z)[-1], radius=2)
    _, triangles, edges, steep = _features(filleted, 35)
    _, _, _, every = _features(filleted, 0)
    # The box's 12 edges less the one filleted, plus the fillet's two tangent
    # edges and the two arcs where it meets the side faces.
    assert len(edges) == 15
    assert _lines(steep, triangles, edges) == 13
    assert _lines(every, triangles, edges) == 15


def test_the_inner_corner_of_an_l_is_concave():
    l_shape = bd.Box(20, 10, 10) + bd.Pos(-5, 10, 0) * bd.Box(10, 10, 10)
    vertices, triangles, edges, records = _features(l_shape, 35)
    assert _closed(triangles)
    assert any(kind == 0 for kind, _, _ in records)
    assert any(kind == 1 for kind, _, _ in records)


def test_sharp_file_is_what_load_sharp_features_reads(tmp_path):
    path = tmp_path / "mesh.sharp"
    qw.write_sharp(str(path), [(1, 0, 2), (0, 5, 1)])
    assert path.read_text() == "2\n1,0,2,\n0,5,1,\n"


def test_flow_config_is_upstreams_flow_txt_with_the_paths_ours(tmp_path):
    path = tmp_path / "flow.txt"
    qw.write_flow_config(str(path), 0.005, True, 1, "flow.json", "satsuma.json")
    assert path.read_text() == textwrap.dedent("""\
        alpha 0.005
        ilpMethod 1
        timeLimit 200
        gapLimit 0.0
        callbackTimeLimit 8 3.00 5.000 10.0 20.0 30.0 60.0 90.0 120.0
        callbackGapLimit 8 0.005 0.02 0.05 0.10 0.15 0.20 0.25 0.3
        minimumGap 0.4
        isometry 1
        regularityQuadrilaterals 1
        regularityNonQuadrilaterals 1
        regularityNonQuadrilateralsWeight 0.9
        alignSingularities 1
        alignSingularitiesWeight 0.1
        repeatLosingConstraintsIterations 1
        repeatLosingConstraintsQuads 0
        repeatLosingConstraintsNonQuads 0
        repeatLosingConstraintsAlign 1
        hardParityConstraint 1
        scaleFact 1
        fixedChartClusters 0
        useFlowSolver 1
        flow_config_filename "flow.json"
        satsuma_config_filename "satsuma.json"
        """)


def test_the_result_is_written_without_materials_one_group_per_patch(tmp_path):
    source = tmp_path / "in.obj"
    source.write_text(
        "mtllib ./in.obj.mtl\n"
        "v 0 0 0\nv 1 0 0\nv 1 1 0\nv 0 1 0\nv 2 0 0\nv 2 1 0\n"
        "usemtl material_0\nf 1 2 3 4\n"
        "usemtl material_1\nf 2//2 5//5 6//6 3//3\n"
        "usemtl material_0\nf -6 -5 -4 -3\n"
    )
    vertices, faces, groups = qw.read_obj(str(source))
    assert faces == [(0, 1, 2, 3), (1, 4, 5, 2), (0, 1, 2, 3)]
    target = tmp_path / "out.obj"
    qw.write_quads(str(target), vertices, faces, groups, header=("a header",))
    text = target.read_text()
    assert "mtl" not in text
    assert text.startswith("# a header\n")
    assert text.count("g patch_") == 2
    assert text.index("g patch_0") < text.index("g patch_1")


def test_missing_programs_are_named_with_where_to_get_them(tmp_path):
    with pytest.raises(qw.QuadwildError) as raised:
        qw.find_programs({"PATH": str(tmp_path)})
    assert "'quadwild' and 'quad_from_patches'" in str(raised.value)
    assert qw.ENV_DIR in str(raised.value)


def _stub(directory, name, body):
    path = directory / name
    path.write_text("#!%s\nimport sys\n%s" % (sys.executable, textwrap.dedent(body)))
    path.chmod(path.stat().st_mode | stat.S_IXUSR)


@pytest.mark.skipif(sys.platform == "win32", reason="the stand-in programs are scripts with a shebang")
def test_the_pipeline_calls_the_programs_the_way_they_read_their_arguments(tmp_path):
    """Two stand-ins that check their arguments and write what the real ones would."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    _stub(
        bin_dir,
        "quadwild",
        """
        assert sys.argv[1:] == ["mesh.obj", "2", "prep.txt", "mesh.sharp"], sys.argv
        assert open("prep.txt").read().startswith("do_remesh 1\\nsharp_feature_thr 35\\n")
        assert open("mesh.sharp").read() == "1\\n1,0,0,\\n"
        for ext in ("patch", "corners", "feature", "c_feature"):
            open("mesh_rem_p0." + ext, "w").close()
        # A unit square in two triangles: an average edge of (4 + 2 sqrt 2) / 6.
        open("mesh_rem_p0.obj", "w").write("v 0 0 0\\nv 1 0 0\\nv 1 1 0\\nv 0 1 0\\nf 1 2 3\\nf 1 3 4\\n")
        """,
    )
    _stub(
        bin_dir,
        "quad_from_patches",
        """
        assert sys.argv[1:] == ["mesh_rem_p0.obj", "0", "flow.txt"], sys.argv
        setup = open("flow.txt").read()
        scale = float(setup.split("scaleFact ")[1].split()[0])
        assert abs(scale - 0.5 / ((4 + 2 * 2 ** 0.5) / 6)) < 1e-4, scale
        assert 'flow_config_filename "flow.json"' in setup
        open("mesh_rem_p0_0_quadrangulation_smooth.obj", "w").write(
            "v 0 0 0\\nv 1 0 0\\nv 1 1 0\\nv 0 1 0\\nusemtl m\\nf 1 2 3 4\\n"
        )
        """,
    )
    work = tmp_path / "work"
    work.mkdir()
    programs = qw.find_programs({qw.ENV_DIR: str(bin_dir), "PATH": ""})
    vertices, faces, groups = qw.remesh(
        [(0, 0, 0), (1, 0, 0), (0, 1, 0)],
        [(0, 1, 2)],
        str(work),
        programs,
        sharp=[(1, 0, 0)],
        quad_size=0.5,
    )
    assert faces == [(0, 1, 2, 3)]
    assert groups == ["m"]


def test_a_failing_program_is_reported_with_what_it_printed(tmp_path):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    _stub(bin_dir, "quadwild", 'print("fatal error: something upstream said")\nsys.exit(3)\n')
    _stub(bin_dir, "quad_from_patches", "sys.exit(0)\n")
    work = tmp_path / "work"
    work.mkdir()
    with pytest.raises(qw.QuadwildError) as raised:
        qw.remesh(
            [(0, 0, 0), (1, 0, 0), (0, 1, 0)],
            [(0, 1, 2)],
            str(work),
            qw.find_programs({qw.ENV_DIR: str(bin_dir), "PATH": ""}),
        )
    assert "exit status 3" in str(raised.value)
    assert "something upstream said" in str(raised.value)


def test_the_prep_config_ends_with_the_remesh_edge_length_only_when_one_is_given(tmp_path):
    qw.write_prep_config(str(tmp_path / "a.txt"), True, 35, 0.005, 1)
    assert (tmp_path / "a.txt").read_text() == "do_remesh 1\nsharp_feature_thr 35\nalpha 0.005\nscaleFact 1\n"
    qw.write_prep_config(str(tmp_path / "b.txt"), True, 35, 0.005, 1, remesh_edge_length=0.75)
    assert (tmp_path / "b.txt").read_text() == (
        "do_remesh 1\nsharp_feature_thr 35\nalpha 0.005\nscaleFact 1\nremesh_edge_length 0.75\n"
    )


@pytest.mark.parametrize(
    "given, said",
    [
        ({"remeshEdgeLength": 0}, "'remeshEdgeLength' has to be a length greater than zero"),
        ({"remeshEdgeLength": -1}, "'remeshEdgeLength' has to be a length greater than zero"),
        ({"remeshEdgeLength": 1, "remesh": "false"}, "and 'remesh' is false"),
    ],
)
def test_a_remesh_edge_length_that_cannot_be_one_is_refused(given, said):
    result = qw.process("unused.obj", dict({"wrapped": None}, **given))
    assert result["success"] is False
    assert said in result["exception"]


def test_a_remesh_edge_length_is_read_as_a_number():
    assert qw._parameters({"remeshEdgeLength": "1.5"})["remeshEdgeLength"] == 1.5
    assert qw._parameters({})["remeshEdgeLength"] is None


def test_only_feature_lines_quadwild_finds_by_an_angle_its_remesh_drops_are_warned_about():
    said = qw.angle_warning("the bracket", "angle", 10, True)
    assert "'featureAngle' is 10" in said and "the bracket has none under 25" in said
    assert qw.angle_warning("the bracket", "angle", 25, True) is None
    assert qw.angle_warning("the bracket", "angle", 10, False) is None
    assert qw.angle_warning("the bracket", "brep", 0, True) is None
    assert qw.angle_warning("the bracket", "none", -1, True) is None


def test_unknown_features_are_refused():
    result = qw.process("unused.obj", {"wrapped": None, "features": "guess"})
    assert result["success"] is False
    assert "'features'" in result["exception"]
