# An angle bracket: a base plate and an upright, a fillet in the corner between
# them and two holes through the base -- flat faces, a cylinder, holes, and the
# tangent edges a fillet makes, which is what feature lines are about.
import build123d as bd

with bd.BuildPart() as bracket:
    bd.Box(40, 20, 4, align=(bd.Align.MIN, bd.Align.CENTER, bd.Align.MIN))
    bd.Box(4, 20, 24, align=(bd.Align.MIN, bd.Align.CENTER, bd.Align.MIN))
    corner = [e for e in bracket.edges() if abs(e.center().X - 4) < 1e-6 and abs(e.center().Z - 4) < 1e-6]
    bd.fillet(corner, radius=3)
    with bd.Locations((18, 0, 4), (32, 0, 4)):
        bd.Hole(radius=2.5)

if "show_object" in locals():
    show_object(bracket.part.wrapped, name="bracket")  # noqa: F821
