#!/usr/bin/env python3
#
# PartCAD, 2026
#
# Licensed under Apache License, Version 2.0.
#
"""Whether this image can actually remesh anything.

Run at build time, as the user PartCAD runs the container as, so that an image
which cannot is never published. The base image's own `verify.py` checks the
contract PartCAD talks to a container through; this checks what this image adds
on top of it, the way `export_quadwild.py` uses it:

* both programs are on PATH and start, which is where a shared library the
  build stage did not see would show;
* `quadwild` remeshes, computes a field and traces patches -- once finding the
  feature lines itself, once reading them from a `.sharp` file, the two ways
  the export runs it;
* `quad_from_patches` quantizes with the Bi-MDF solver (no Gurobi in here) and
  writes a mesh of quads only, the size of the cube it was given;
* the programs are the fork `sources/upstream.env` names, with the fixes the
  scripts rely on: `quadwild` remeshes to the `remesh_edge_length` its setup
  file gives, and exits non-zero, naming the file, when its mesh is missing;
* the image's own interpreter -- the one `container:` runs the scripts with,
  installing nothing -- imports OCP and builds a solid with it, and has zstd,
  which PartCAD's wrapper protocol compresses shapes with.

The standard library and those two only: this runs on the image's interpreter
as it will be at run time. The cube is small on purpose: the whole check takes
seconds, and a cube is still a mesh with corners, feature lines and patches.
"""

import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time

SIZE = 20.0
DIVISIONS = 6

PREP = "do_remesh 1\nsharp_feature_thr {angle}\nalpha 0.005\nscaleFact 1\n"

# What the third run asks the remesh for, and how `quadwild` says it heard.
EDGE_LENGTH = 2.0
REMESHING_TO = re.compile(r"Remeshing to an edge length of ([-+0-9.eE]+)")

FLOW = """alpha 0.005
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
"""

FLOW_JSON = """{"paired_half_target": "simple", "paired_resolve_new_targets": true,
 "paired_initial": {"iso_weight": 1, "iso_objective": "quad", "unalign_weight": 2.0},
 "paired_resolve": {"iso_weight": 1, "iso_objective": "abs", "unalign_weight": 4.0}}
"""

SATSUMA_JSON = """{"double_cover": {"max_deviation": 5, "matching_solver": "Lemon", "evening_mode": "MST",
                  "method": "HalfAsymmetric", "verbosity": 1},
 "refine_with_matching": true, "matching_solver": "Lemon", "refinement_maxdev_min": 2,
 "refinement_maxdev_max": 2, "deviation_limit": "NodeThroughflow", "verbosity": 2}
"""


def cube(size, n):
    """A closed cube of `2 * 6 * n * n` triangles, outward, with its vertices shared."""
    index = {}
    vertices = []

    def vertex(p):
        key = tuple(round(c, 9) for c in p)
        if key not in index:
            index[key] = len(vertices)
            vertices.append(key)
        return index[key]

    triangles = []
    step = size / n
    for axis in range(3):
        for side in (0.0, size):
            u_axis, v_axis = (axis + 1) % 3, (axis + 2) % 3
            for i in range(n):
                for j in range(n):
                    corners = []
                    for di, dj in ((0, 0), (1, 0), (1, 1), (0, 1)):
                        p = [0.0, 0.0, 0.0]
                        p[axis] = side
                        p[u_axis] = (i + di) * step
                        p[v_axis] = (j + dj) * step
                        corners.append(vertex(p))
                    a, b, c, d = corners if side else corners[::-1]
                    triangles += [(a, b, c), (a, c, d)]
    return vertices, triangles


def sharp(vertices, triangles):
    """`.sharp` records for every edge of the mesh across which the normal turns (the cube's 12 edges)."""

    def normal(t):
        a, b, c = (vertices[i] for i in t)
        u = [b[k] - a[k] for k in range(3)]
        v = [c[k] - a[k] for k in range(3)]
        n = (u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0])
        length = math.sqrt(sum(x * x for x in n))
        return tuple(x / length for x in n)

    first = {}
    records = []
    for t, triangle in enumerate(triangles):
        for j in range(3):
            key = tuple(sorted((triangle[j], triangle[(j + 1) % 3])))
            if key not in first:
                first[key] = (t, j)
                continue
            other, k = first[key]
            if sum(x * y for x, y in zip(normal(triangles[other]), normal(triangle))) < 0.5:
                records.append((1, other, k))
    return records


def run(arguments, cwd):
    started = time.monotonic()
    completed = subprocess.run(arguments, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=900)
    output = completed.stdout.decode("utf-8", errors="replace")
    if completed.returncode != 0:
        raise RuntimeError("%s exited with %d:\n%s" % (" ".join(arguments), completed.returncode, output[-3000:]))
    return output, time.monotonic() - started


def remesh(work, vertices, triangles, records, edge_length=None):
    with open(os.path.join(work, "mesh.obj"), "w") as f:
        f.writelines("v %r %r %r\n" % v for v in vertices)
        f.writelines("f %d %d %d\n" % (a + 1, b + 1, c + 1) for a, b, c in triangles)
    arguments = ["quadwild", "mesh.obj", "2", "prep.txt"]
    with open(os.path.join(work, "prep.txt"), "w") as f:
        f.write(PREP.format(angle=35 if records is None else -1))
        if edge_length is not None:
            f.write("remesh_edge_length %g\n" % edge_length)
    if records is not None:
        with open(os.path.join(work, "mesh.sharp"), "w") as f:
            f.write("%d\n" % len(records))
            f.writelines("%d,%d,%d,\n" % r for r in records)
        arguments.append("mesh.sharp")
    output, prep_seconds = run(arguments, work)
    for extension in ("obj", "patch", "corners", "feature", "c_feature"):
        if not os.path.exists(os.path.join(work, "mesh_rem_p0." + extension)):
            raise RuntimeError("quadwild wrote no mesh_rem_p0.%s:\n%s" % (extension, output[-3000:]))
    if edge_length is not None:
        heard = REMESHING_TO.search(output)
        if not heard or abs(float(heard.group(1)) - edge_length) > 1e-6:
            raise RuntimeError(
                "quadwild was asked to remesh to an edge length of %g, and said %r: it is not a build with "
                "remesh_edge_length (cgg-bern/quadwild-bimdf#33)" % (edge_length, heard and heard.group(0))
            )

    for name, text in (("flow.txt", FLOW), ("flow.json", FLOW_JSON), ("satsuma.json", SATSUMA_JSON)):
        with open(os.path.join(work, name), "w") as f:
            f.write(text)
    output, quad_seconds = run(["quad_from_patches", "mesh_rem_p0.obj", "0", "flow.txt"], work)
    result = os.path.join(work, "mesh_rem_p0_0_quadrangulation_smooth.obj")
    if not os.path.exists(result):
        raise RuntimeError("quad_from_patches wrote no quad mesh:\n%s" % output[-3000:])

    points = []
    faces = []
    with open(result) as f:
        for line in f:
            fields = line.split()
            if fields and fields[0] == "v":
                points.append([float(x) for x in fields[1:4]])
            elif fields and fields[0] == "f":
                faces.append(len(fields) - 1)
    return points, faces, prep_seconds, quad_seconds


def missing_mesh():
    """What is wrong with how `quadwild` fails on a mesh that is not there, as a list of failures."""
    work = tempfile.mkdtemp(prefix="verify-quadwild-")
    try:
        with open(os.path.join(work, "prep.txt"), "w") as f:
            f.write(PREP.format(angle=35))
        completed = subprocess.run(
            ["quadwild", "missing.obj", "2", "prep.txt"],
            cwd=work,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            timeout=60,
        )
    finally:
        shutil.rmtree(work, ignore_errors=True)
    output = completed.stdout.decode("utf-8", errors="replace")
    if completed.returncode == 0 or "missing.obj" not in output:
        return [
            "quadwild given a mesh that is not there exited with %d, saying %r: it is not a build that fails "
            "with a non-zero status (cgg-bern/quadwild-bimdf#32)" % (completed.returncode, output[-500:])
        ]
    print("quadwild exits with %d when its mesh is missing, and names it" % completed.returncode)
    return []


def python_packages():
    """What is wrong with what the scripts import from this interpreter, as a list of failures."""
    try:
        from backports.zstd import compress, decompress
        from OCP.BRepGProp import BRepGProp
        from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
        from OCP.GProp import GProp_GProps
    except ImportError as e:
        return ["the interpreter cannot import what the scripts need: %s" % e]
    properties = GProp_GProps()
    BRepGProp.VolumeProperties_s(BRepPrimAPI_MakeBox(1.0, 2.0, 3.0).Shape(), properties)
    failures = []
    if abs(properties.Mass() - 6.0) > 1e-9:
        failures.append("OCP says a 1 x 2 x 3 box has a volume of %r" % properties.Mass())
    if decompress(compress(b"partcad" * 100)) != b"partcad" * 100:
        failures.append("zstd does not read back what it wrote")
    if not failures:
        print("OCP and zstd import, and OCP builds a solid")
    return failures


def main():
    failures = python_packages()
    for program in ("quadwild", "quad_from_patches"):
        if not shutil.which(program):
            failures.append("'%s' is not on PATH" % program)
        if not os.access(os.path.join("/usr/local/bin", program), os.X_OK):
            failures.append("'%s' is not in /usr/local/bin, where the export script looks" % program)
    if failures:
        print("\n".join(failures), file=sys.stderr)
        return 1

    vertices, triangles = cube(SIZE, DIVISIONS)
    records = sharp(vertices, triangles)
    if len(records) != 12 * DIVISIONS:
        failures.append("this check built %d feature segments for a cube, not %d" % (len(records), 12 * DIVISIONS))

    failures += missing_mesh()

    for label, given, edge_length in (
        ("feature lines found by quadwild", None, None),
        ("feature lines from a .sharp file", records, None),
        ("a remesh edge length of %g" % EDGE_LENGTH, records, EDGE_LENGTH),
    ):
        work = tempfile.mkdtemp(prefix="verify-quadwild-")
        try:
            points, faces, prep_seconds, quad_seconds = remesh(work, vertices, triangles, given, edge_length)
        except Exception as e:
            failures.append("%s: %s" % (label, e))
            continue
        finally:
            shutil.rmtree(work, ignore_errors=True)
        others = [n for n in faces if n != 4]
        extent = [max(p[k] for p in points) - min(p[k] for p in points) for k in range(3)] if points else []
        print(
            "%s: %d quads, %d other faces, extent %s, in %.1f s + %.1f s"
            % (label, len(faces) - len(others), len(others), ["%.3f" % e for e in extent], prep_seconds, quad_seconds)
        )
        if len(faces) < 6:
            failures.append("%s: %d faces is fewer than a cube has sides" % (label, len(faces)))
        if others:
            failures.append("%s: %d faces are not quads" % (label, len(others)))
        if not extent or any(abs(e - SIZE) > SIZE * 0.02 for e in extent):
            failures.append("%s: the quad mesh spans %s, not the cube's %g" % (label, extent, SIZE))

    if failures:
        print("This image cannot remesh:\n  " + "\n  ".join(failures), file=sys.stderr)
        return 1
    print("quadwild and quad_from_patches remesh a cube into quads")
    return 0


if __name__ == "__main__":
    sys.exit(main())
