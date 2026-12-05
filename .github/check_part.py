#!/usr/bin/env python3
#
# PartCAD, 2026
#
# Licensed under Apache License, Version 2.0.
#
"""Whether a part the `quadmesh` type built is a solid of quad faces, the shape of the file it was built from.

    check_part.py <the part, exported as STEP> <the file it was built from: STEP or STL>
                  [--sharp <the .sharp file it named>] [--volume <how far its volume may be off, as a fraction>]

`pc export` succeeding says the part type ran; this says what it built is what
the type promises: one valid solid, made of faces that are each one quad --
planar, or bilinear where the quad is not -- and the size and volume of what it
was made from, within what remeshing moves a surface by. Given the `.sharp` file
the part named, it also says the feature lines in it were followed: that edges
of the part run along the whole of them. Runs on a Python with OCP.
"""

import argparse
import math
import struct
import sys

from OCP.Bnd import Bnd_Box
from OCP.BRepBndLib import BRepBndLib
from OCP.BRepCheck import BRepCheck_Analyzer
from OCP.BRepGProp import BRepGProp
from OCP.GeomAbs import GeomAbs_BSplineSurface, GeomAbs_Plane
from OCP.BRep import BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.GProp import GProp_GProps
from OCP.STEPControl import STEPControl_Reader
from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE, TopAbs_SOLID
from OCP.TopExp import TopExp, TopExp_Explorer
from OCP.TopoDS import TopoDS
from OCP.TopTools import TopTools_IndexedMapOfShape

# How far the result may be from its source: QuadWild remeshes the surface and
# smooths the result back onto it, so it is close, not exact.
VOLUME = 0.03
EXTENT = 0.02

# How close to a feature line (mm) both ends of an edge have to be for it to run
# along it, and how much of the lines' length such edges have to add up to.
ON_FEATURE = 0.01
FEATURE_COVERED = 0.95


def read_step(path):
    reader = STEPControl_Reader()
    if reader.ReadFile(path) != 1:
        raise SystemExit("%s could not be read as STEP" % path)
    reader.TransferRoots()
    return reader.OneShape()


def stl_triangles(path):
    with open(path, "rb") as f:
        data = f.read()
    count = struct.unpack_from("<I", data, 80)[0]
    triangles = []
    for i in range(count):
        values = struct.unpack_from("<12f", data, 84 + 50 * i)
        triangles.append((values[3:6], values[6:9], values[9:12]))
    return triangles


def feature_segments(stl_path, sharp_path):
    """The segments a `.sharp` file names, as pairs of points of the STL it numbers the triangles of."""
    triangles = stl_triangles(stl_path)
    with open(sharp_path) as f:
        lines = [line.strip() for line in f if line.strip()]
    segments = []
    for line in lines[1:]:
        _, t, e = (int(field) for field in line.rstrip(",").split(","))
        segments.append((triangles[t][e], triangles[t][(e + 1) % 3]))
    return segments


def distance_to_segment(p, segment):
    a, b = segment
    ab = [b[k] - a[k] for k in range(3)]
    ap = [p[k] - a[k] for k in range(3)]
    length2 = sum(x * x for x in ab)
    s = max(0.0, min(1.0, sum(ab[k] * ap[k] for k in range(3)) / length2)) if length2 else 0.0
    return math.sqrt(sum((ap[k] - s * ab[k]) ** 2 for k in range(3)))


def length_along(part, segments):
    """How long the part's edges are that run along `segments`, both their ends within ON_FEATURE of one."""
    edges = TopTools_IndexedMapOfShape()
    TopExp.MapShapes_s(part, TopAbs_EDGE, edges)
    total = 0.0
    for i in range(1, edges.Extent() + 1):
        edge = TopoDS.Edge_s(edges.FindKey(i))
        ends = []
        for vertex in (TopExp.FirstVertex_s(edge), TopExp.LastVertex_s(edge)):
            point = BRep_Tool.Pnt_s(vertex)
            ends.append((point.X(), point.Y(), point.Z()))
        if all(min(distance_to_segment(p, s) for s in segments) <= ON_FEATURE for p in ends):
            total += math.dist(ends[0], ends[1])
    return total


def stl_volume_and_extent(path):
    with open(path, "rb") as f:
        data = f.read()
    count = struct.unpack_from("<I", data, 80)[0]
    volume = 0.0
    low = [float("inf")] * 3
    high = [float("-inf")] * 3
    for i in range(count):
        values = struct.unpack_from("<12f", data, 84 + 50 * i)
        a, b, c = values[3:6], values[6:9], values[9:12]
        volume += (
            a[0] * (b[1] * c[2] - b[2] * c[1]) + a[1] * (b[2] * c[0] - b[0] * c[2]) + a[2] * (b[0] * c[1] - b[1] * c[0])
        ) / 6
        for p in (a, b, c):
            for k in range(3):
                low[k] = min(low[k], p[k])
                high[k] = max(high[k], p[k])
    return volume, [high[k] - low[k] for k in range(3)]


def volume_and_extent(shape):
    properties = GProp_GProps()
    BRepGProp.VolumeProperties_s(shape, properties)
    box = Bnd_Box()
    BRepBndLib.AddOptimal_s(shape, box, False, False)
    xmin, ymin, zmin, xmax, ymax, zmax = box.Get()
    return properties.Mass(), [xmax - xmin, ymax - ymin, zmax - zmin]


def main(part_path, source_path, sharp_path=None, volume_tolerance=VOLUME):
    part = read_step(part_path)
    if source_path.lower().endswith(".stl"):
        want_volume, want_extent = stl_volume_and_extent(source_path)
    else:
        want_volume, want_extent = volume_and_extent(read_step(source_path))

    solids = 0
    explorer = TopExp_Explorer(part, TopAbs_SOLID)
    while explorer.More():
        solids += 1
        explorer.Next()

    faces = planar = bilinear = other_surfaces = not_quads = 0
    explorer = TopExp_Explorer(part, TopAbs_FACE)
    while explorer.More():
        face = TopoDS.Face_s(explorer.Current())
        explorer.Next()
        faces += 1
        surface = BRepAdaptor_Surface(face)
        kind = surface.GetType()
        if kind == GeomAbs_Plane:
            planar += 1
        elif kind == GeomAbs_BSplineSurface and surface.UDegree() == 1 and surface.VDegree() == 1:
            bilinear += 1
        else:
            other_surfaces += 1
        edges = 0
        walk = TopExp_Explorer(face, TopAbs_EDGE)
        while walk.More():
            edges += 1
            walk.Next()
        if edges != 4:
            not_quads += 1

    valid = BRepCheck_Analyzer(part).IsValid()
    volume, extent = volume_and_extent(part)
    print(
        "%d solid(s), %d faces: %d planar, %d bilinear, %d other; %d not quads; valid: %s"
        % (solids, faces, planar, bilinear, other_surfaces, not_quads, valid)
    )
    print(
        "volume %.2f (source %.2f), extent %s (source %s)"
        % (volume, want_volume, ["%.3f" % e for e in extent], ["%.3f" % e for e in want_extent])
    )

    failures = []
    if solids != 1:
        failures.append("%d solids, not one" % solids)
    if not valid:
        failures.append("the shape is not valid (BRepCheck_Analyzer)")
    if faces < 50:
        failures.append("%d faces is too few for a remesh" % faces)
    if not bilinear:
        failures.append("no face is a bilinear patch: non-planar quads were not made faces of their own")
    if other_surfaces:
        failures.append("%d faces are neither planar nor bilinear" % other_surfaces)
    if not_quads > faces * 0.01:
        failures.append("%d of %d faces are not quads" % (not_quads, faces))
    if abs(volume - want_volume) > volume_tolerance * abs(want_volume):
        failures.append("the volume is %.2f, the source's %.2f" % (volume, want_volume))
    for axis, (got, want) in enumerate(zip(extent, want_extent)):
        if abs(got - want) > EXTENT * want:
            failures.append("the part spans %.3f along axis %d, its source %.3f" % (got, axis, want))
    if sharp_path:
        segments = feature_segments(source_path, sharp_path)
        want = sum(math.dist(a, b) for a, b in segments)
        along = length_along(part, segments)
        print("edges along the %d feature segments: %.2f mm of %.2f mm" % (len(segments), along, want))
        if along < FEATURE_COVERED * want:
            failures.append(
                "edges of the part run along %.2f mm of the %.2f mm of feature lines %s names"
                % (along, want, sharp_path)
            )
    if failures:
        print("The part is not a quad solid of its source:\n  " + "\n  ".join(failures), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("part")
    parser.add_argument("source")
    parser.add_argument("--sharp")
    parser.add_argument("--volume", type=float, default=VOLUME)
    arguments = parser.parse_args()
    sys.exit(main(arguments.part, arguments.source, arguments.sharp, arguments.volume))
