#!/usr/bin/env python3
#
# PartCAD, 2026
#
# Licensed under Apache License, Version 2.0.
#
"""Whether the workflow's end-to-end export is a quad mesh of the example bracket.

`pc export` succeeding says the plugin ran; this says what it wrote is what the
plugin promises: quads, more than one patch, and the size of the part it was
made from -- `examples/bracket.py` is 40 x 20 x 24 mm.
"""

import sys

EXTENT = (40.0, 20.0, 24.0)


def main(path):
    vertices = []
    faces = []
    groups = set()
    header = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            fields = line.split()
            if not fields:
                continue
            if fields[0] == "#":
                header.append(line.strip())
            elif fields[0] == "v":
                vertices.append([float(x) for x in fields[1:4]])
            elif fields[0] == "f":
                faces.append(len(fields) - 1)
            elif fields[0] == "g":
                groups.add(fields[1])

    print("\n".join(header))
    failures = []
    if not vertices or not faces:
        failures.append("the file holds no mesh")
    else:
        extent = [max(v[k] for v in vertices) - min(v[k] for v in vertices) for k in range(3)]
        quads = sum(1 for n in faces if n == 4)
        print(
            "%d vertices, %d faces, %d quads, %d patches, extent %s"
            % (len(vertices), len(faces), quads, len(groups), ["%.3f" % e for e in extent])
        )
        if quads != len(faces):
            failures.append("%d of %d faces are not quads" % (len(faces) - quads, len(faces)))
        if len(faces) < 50:
            failures.append("%d faces is too few for a bracket with two holes" % len(faces))
        if len(groups) < 2:
            failures.append("%d patch groups; the layout of a bracket has many" % len(groups))
        for axis, (got, want) in enumerate(zip(extent, EXTENT)):
            if abs(got - want) > 0.02 * want:
                failures.append("the mesh spans %.3f along axis %d, the bracket %.3f" % (got, axis, want))
    if failures:
        print("The export is not a quad mesh of the bracket:\n  " + "\n  ".join(failures), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
