"""Desk Companion case: a pod for the Waveshare ESP32-C6-LCD-1.47 and
magnetic mounts that clip onto the side edge of a laptop lid or monitor.

Run (from this folder):
  "%LOCALAPPDATA%\\Programs\\FreeCAD 1.1\\bin\\freecadcmd.exe" desk_pod.py
Writes STL + STEP files and preview PNGs into ./out.

Board dimensions are from Waveshare's drawing (ESP32-C6-LCD-1.47-Dimensions):
PCB 20.32 x 36.37, LCD module 19.39 x 36.28, active area 17.39 x 32.35
(1.0 mm from the module's top edge), glass front to PCB back 5.10,
side buttons 7.04 from the USB end. Anything marked "est." is read off
the drawing by eye: print test_fit first if you want to be sure.

Pod coordinates: X across the board, Y along it (USB end at -Y),
Z from the front face (0) going back.
"""
import os
import FreeCAD as App
import Part
import MeshPart

V = App.Vector
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "out")

# ---------------------------------------------------------------- parameters
FIT = 0.25            # clearance around the board, per side (raise if your printer runs tight)
PCB_W, PCB_H = 20.32, 36.37
LCM_W, LCM_H = 19.39, 36.28
AA_W, AA_H, AA_TOP = 17.39, 32.35, 1.0
PCB_BACK = 5.10       # glass front -> PCB back face
BACK_PARTS = 8.4      # glass front -> back of USB-C shell (est.)
USB_OUT = 1.1         # USB-C shell sticks out past the PCB end (est.)
USB_Z = 6.73          # USB-C centre, from glass front (est.)
BTN_Y = 7.04          # side buttons, from the USB end of the PCB

LIP = 1.2             # front bezel thickness
CAV = 8.8             # cavity depth behind the bezel
LID = 3.6             # lid thickness
W, H, R = 29.0, 46.0, 4.0          # pod outline and corner radius
SCREW_XY = (11.6, 19.8)            # 4x M2 x 10 self-tapping screws
MAG_D, MAG_T, MAG_XY = 6.0, 2.0, 6.0   # 4x 6x2 mm disc magnets, square pattern (rotate in 90 deg steps)
KEY = 20.0            # square key: recess in the pod, boss on the mount
KEY_H = 0.7

# display edge thickness (measure yours with test_fit's gauge!) and bezel reach
DISPLAYS = {
    "laptop":  {"T": 6.0, "front_reach": 4.0},   # HP Omen 16 lid (est.)
    "monitor": {"T": 7.5, "front_reach": 3.0},   # ASUS VA249HG side edge (est.)
}
# Unmeasured screens: also export each clip in a few thicknesses; keep the one that grips
CLIP_VARIANTS = {"laptop": [5.5, 6.0, 6.5, 7.0], "monitor": [7.0, 7.5, 8.0, 8.5]}
CLIP_H = 30.0         # clip height along the display edge
CLIP_WALL = 2.4
BACK_REACH = 18.0     # how far the back finger reaches behind the display
PLATE_T = 4.0
GRIP = 0.3            # clip gap is this much tighter than T, for spring preload

# ---------------------------------------------------------------- helpers
def box(x0, x1, y0, y1, z0, z1):
    return Part.makeBox(x1 - x0, y1 - y0, z1 - z0, V(x0, y0, z0))


def rbox(w, h, z0, z1, r, cx=0.0, cy=0.0):
    b = box(cx - w / 2, cx + w / 2, cy - h / 2, cy + h / 2, z0, z1)
    edges = [e for e in b.Edges if abs(e.Vertexes[0].Point.z - e.Vertexes[1].Point.z) > 1e-6]
    return b.makeFillet(r, edges)


def cyl(r, x, y, z0, z1):
    return Part.makeCylinder(r, z1 - z0, V(x, y, z0))


def rect_wire(x0, x1, y0, y1, z):
    pts = [V(x0, y0, z), V(x1, y0, z), V(x1, y1, z), V(x0, y1, z), V(x0, y0, z)]
    return Part.makePolygon(pts)


def quads(xy):
    return [(sx * xy[0], sy * xy[1]) for sx in (-1, 1) for sy in (-1, 1)]


# ---------------------------------------------------------------- derived board positions
PCB_TOP = PCB_H / 2
LCM_TOP = PCB_TOP                         # module flush with the PCB's far end
AA_Y1 = LCM_TOP - AA_TOP
AA_Y0 = AA_Y1 - AA_H
USB_FACE = -PCB_H / 2 - USB_OUT
CX, CY = PCB_W / 2 + FIT, PCB_H / 2 + FIT  # cavity half-sizes
Z_BACK = LIP + CAV                         # shell back / lid inner face


def port_cut():
    """USB-C: slot for the receptacle, and a pocket so the plug's overmould can seat."""
    zc = LIP + USB_Z
    slot = box(-5.0, 5.0, -H, USB_FACE + 0.5, LIP + USB_Z - 1.9, Z_BACK + 0.01)
    plug = box(-6.4, 6.4, -H, USB_FACE - 0.2, zc - 3.6, zc + 3.6)
    return slot.fuse(plug)


def shell():
    s = rbox(W, H, 0, Z_BACK, R)
    s = s.cut(box(-CX, CX, -CY, CY, LIP, Z_BACK + 1))                    # board cavity
    m = 0.3                                                               # window = active area + margin
    win = Part.makeLoft([rect_wire(-AA_W / 2 - m - 1.0, AA_W / 2 + m + 1.0, AA_Y0 - m - 1.0, AA_Y1 + m + 1.0, -0.01),
                         rect_wire(-AA_W / 2 - m, AA_W / 2 + m, AA_Y0 - m, AA_Y1 + m, 1.0),
                         rect_wire(-AA_W / 2 - m, AA_W / 2 + m, AA_Y0 - m, AA_Y1 + m, LIP + 0.01)], True)
    s = s.cut(win)                                                        # 45 deg chamfered window
    by = -PCB_H / 2 + BTN_Y
    for sx in (-1, 1):                                                    # side buttons: pocket + pin hole
        s = s.cut(box(min(sx * 9.8, sx * 12.2), max(sx * 9.8, sx * 12.2), by - 2.2, by + 2.2, LIP + 3.8, Z_BACK + 1))
        s = s.cut(Part.makeCylinder(0.8, W, V(-W / 2 - 1, by, LIP + 6.0), V(1, 0, 0)))
    s = s.cut(port_cut())
    s = s.cut(box(-1.6, 1.6, CY - 0.5, H, LIP + PCB_BACK, Z_BACK + 1))    # RGB LED light slot
    for x, y in quads(SCREW_XY):
        s = s.cut(cyl(0.8, x, y, 2.0, Z_BACK + 1))                       # M2 pilot holes
    return s


def lid():
    l = rbox(W, H, Z_BACK, Z_BACK + LID, R)
    for sx in (-1, 1):                                                    # ribs press the PCB onto the bezel
        l = l.fuse(box(min(sx * 8.9, sx * 10.1), max(sx * 8.9, sx * 10.1), -6.0, 16.0, LIP + PCB_BACK + 0.1, Z_BACK + 0.01))
    l = l.cut(port_cut())
    zo = Z_BACK + LID
    for x, y in quads(SCREW_XY):
        l = l.cut(cyl(1.15, x, y, Z_BACK - 1, zo + 1))                    # M2 clearance
        l = l.cut(cyl(2.0, x, y, zo - 1.4, zo + 1))                       # head counterbore
    l = l.cut(box(-KEY / 2 - 0.2, KEY / 2 + 0.2, -KEY / 2 - 0.2, KEY / 2 + 0.2, zo - KEY_H - 0.1, zo + 1))
    for x, y in quads((MAG_XY, MAG_XY)):
        l = l.cut(cyl(MAG_D / 2 + 0.1, x, y, zo - KEY_H - 0.1 - MAG_T - 0.1, zo + 1))
    return l


def magnet_plate(x0, x1, y0, y1, z_front):
    """Plate whose front face (+Z side) carries the key boss and magnets; centred key."""
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    p = box(x0, x1, y0, y1, z_front - PLATE_T, z_front)
    p = p.fuse(box(cx - KEY / 2, cx + KEY / 2, cy - KEY / 2, cy + KEY / 2, z_front, z_front + KEY_H))
    for x, y in quads((MAG_XY, MAG_XY)):
        p = p.cut(cyl(MAG_D / 2 + 0.1, cx + x, cy + y, z_front + KEY_H - MAG_T - 0.1, z_front + KEY_H + 1))
    return p


POD_DEPTH = Z_BACK + LID


def clip(T, front_reach):
    """Mount coordinates: display panel at x < 0, its front (screen) at z = 0 facing +Z,
    back at z = -T. The clip hooks over the side edge at x = 0. The pod sits beside the
    display with its front ~1 mm proud of the screen."""
    g = T - GRIP
    plate_front = 1.0 - POD_DEPTH - KEY_H        # pod back rests on the boss
    zb = plate_front - PLATE_T
    xc = CLIP_WALL + 0.6 + H / 2                 # pod centre: clears the spine even in landscape
    c = box(0, CLIP_WALL, 0, CLIP_H, min(zb, -g - CLIP_WALL), 1.6)               # spine
    c = c.fuse(box(-front_reach, 0.01, 0, CLIP_H, 0, 1.6))                        # front finger (on the bezel)
    c = c.fuse(box(-BACK_REACH, 0.01, 0, CLIP_H, -g - CLIP_WALL, -g))             # back finger
    c = c.fuse(magnet_plate(0, xc + 15, 0, CLIP_H, plate_front))                  # arm + plate
    # soften the front finger tip so it doesn't scratch the bezel
    tip = box(-front_reach - 1, -front_reach + 0.8, -1, CLIP_H + 1, 0.8, 2)
    c = c.cut(tip)
    return c, xc, plate_front


def flat_mount():
    """Stick-on version (VHB tape on the back), for any surface."""
    return magnet_plate(-15, 15, -15, 15, PLATE_T)


def test_fit():
    """Gauge: slots 5.0 .. 9.0 mm in 0.5 steps (chamfered corner = 5.0 end).
    Slide it onto the display edge; the slot that grips snugly is your T."""
    widths = [5.0 + 0.5 * i for i in range(9)]
    total = sum(widths) + 3.0 * (len(widths) + 1)
    g = box(0, total, 0, 12, 0, 14)
    x = 3.0
    for w in widths:
        g = g.cut(box(x, x + w, -1, 13, 4, 15))
        x += w + 3.0
    g = g.cut(box(-1, 2, -1, 13, 12, 15))          # notch marks the 5.0 end
    return g


# ---------------------------------------------------------------- export
def export(shape, name):
    os.makedirs(os.path.dirname(os.path.join(OUT, name)), exist_ok=True)
    mesh = MeshPart.meshFromShape(Shape=shape, LinearDeflection=0.02, AngularDeflection=0.15)
    mesh.write(os.path.join(OUT, name + ".stl"))
    shape.exportStep(os.path.join(OUT, name + ".step"))
    print("wrote", name, "valid" if shape.isValid() else "INVALID", f"{shape.Volume:.0f} mm3")
    return shape


def render(parts, path, views, title=""):
    """Quick shaded preview with matplotlib (FreeCAD ships it)."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from mpl_toolkits.mplot3d.art3d import Poly3DCollection
    import numpy as np
    fig = plt.figure(figsize=(5 * len(views), 5), facecolor="#111113")
    light = np.array([0.4, -0.5, 0.75])
    light /= np.linalg.norm(light)
    for i, (elev, azim) in enumerate(views):
        ax = fig.add_subplot(1, len(views), i + 1, projection="3d")
        ax.set_facecolor("#111113")
        allp = []
        for shape, color, alpha in parts:
            pts, tris = shape.tessellate(0.1)
            P = np.array([[p.x, p.y, p.z] for p in pts])
            T = np.array(tris)
            tri = P[T]
            n = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
            n /= np.linalg.norm(n, axis=1)[:, None] + 1e-12
            shade = 0.35 + 0.65 * np.abs(n @ light)
            base = np.array(matplotlib.colors.to_rgb(color))
            cols = np.clip(base[None, :] * shade[:, None], 0, 1)
            pc = Poly3DCollection(tri, facecolors=np.c_[cols, np.full(len(cols), alpha)], linewidths=0)
            ax.add_collection3d(pc)
            allp.append(P)
        A = np.vstack(allp)
        mid, span = (A.max(0) + A.min(0)) / 2, (A.max(0) - A.min(0)).max() / 2
        ax.set_xlim(mid[0] - span, mid[0] + span)
        ax.set_ylim(mid[1] - span, mid[1] + span)
        ax.set_zlim(mid[2] - span, mid[2] + span)
        ax.view_init(elev=elev, azim=azim)
        ax.set_axis_off()
    if title:
        fig.suptitle(title, color="#E6E7EA", fontsize=13)
    fig.savefig(path, dpi=110, facecolor=fig.get_facecolor(), bbox_inches="tight")
    plt.close(fig)
    print("wrote", os.path.basename(path))


def main():
    sh = export(shell(), "pod_shell")
    ld = export(lid(), "pod_lid")
    export(flat_mount(), "mount_stick_on")
    export(test_fit(), "test_fit_gauge")
    for name, d in DISPLAYS.items():
        c, xc, pf = clip(d["T"], d["front_reach"])
        export(c, f"mount_clip_{name}")
        for t in CLIP_VARIANTS.get(name, []):
            export(clip(t, d["front_reach"])[0], f"sizes/mount_clip_{name}_{t:.1f}mm")
        if name != "laptop":
            continue
        # assembled previews: pod flipped (front facing +Z) and placed on the plate
        def placed(shape, rot_deg):
            s = shape.copy()
            s.rotate(V(0, 0, 0), V(0, 1, 0), 180)          # pod front now faces +Z
            s.rotate(V(0, 0, 0), V(0, 0, 1), rot_deg)
            s.translate(V(xc, CLIP_H / 2, pf + KEY_H + POD_DEPTH))
            return s
        panel = box(-35, 0, -10, CLIP_H + 10, -d["T"], 0)
        for rot, label in ((90, "landscape"), (0, "portrait")):
            render([(panel, "#3a3a40", 0.35), (c, "#c9cbd1", 1.0),
                    (placed(sh, rot), "#d3a497", 1.0), (placed(ld, rot), "#b98a7d", 1.0)],
                   os.path.join(OUT, f"preview_{label}.png"),
                   [(35, -65), (0, -90)], f"Laptop clip, pod {label}: 3/4 view and edge-on (display = dark slab)")
    pod = [(sh, "#d3a497", 1.0)]
    render(pod, os.path.join(OUT, "preview_shell.png"), [(-60, -90), (60, -60)], "Shell: front / inside")
    render([(ld, "#b98a7d", 1.0)], os.path.join(OUT, "preview_lid.png"), [(60, -60), (-60, -60)], "Lid: back (key + magnets) / inside (ribs)")


main()
