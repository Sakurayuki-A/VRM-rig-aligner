"""audit_skeleton.py - skeleton audit: dump VRM 0.x / VRM 1.0 rigs into one table.

Purpose: check whether a VRM 0.x -> 1.0 conversion damaged the skeleton.
Handles both VRM 0.x (extensions.VRM) and VRM 1.0 (extensions.VRMC_vrm).

Per model it reports:/n  - spec version, humanoid bone count, node count
  - world positions of hips / head / ankle (glTF space, metres)
  - world direction of each T-pose segment - used to judge facing, left/right,
    whether the arms are horizontal, whether the legs are straight, and
    whether the toes point to +Z
  - palm normal (VRM1 definition 1.6 requires -Y)
  - root node rotation (VRM0->1 needs a 180 deg turn about Y; getting it wrong
    flips the model)
  - number of nodes with a non-identity rest rotation

Usage:
    python audit_skeleton.py <a.vrm> [b.vrm ...]
"""

import json
import math
import os
import struct
import sys


# ---------- GLB ----------
def read_glb(path):
    d = open(path, "rb").read()
    magic, ver, total = struct.unpack_from("<III", d, 0)
    if magic != 0x46546C67:
        raise ValueError("not a GLB: %s" % path)
    off = 12
    js = None
    while off < total:
        ln, ty = struct.unpack_from("<II", d, off)
        if ty == 0x4E4F534A:
            js = json.loads(d[off + 8:off + 8 + ln].decode("utf-8"))
        off += 8 + ln
    return js


# ---------- math ----------
def qnorm(q):
    n = math.sqrt(sum(c * c for c in q)) or 1.0
    return tuple(c / n for c in q)


def qmul(a, b):
    ax, ay, az, aw = a
    bx, by, bz, bw = b
    return (aw * bx + ax * bw + ay * bz - az * by,
            aw * by - ax * bz + ay * bw + az * bx,
            aw * bz + ax * by - ay * bx + az * bw,
            aw * bw - ax * bx - ay * by - az * bz)


def qrot(q, v):
    x, y, z, w = q
    vx, vy, vz = v
    tx = 2 * (y * vz - z * vy)
    ty = 2 * (z * vx - x * vz)
    tz = 2 * (x * vy - y * vx)
    return (vx + w * tx + (y * tz - z * ty),
            vy + w * ty + (z * tx - x * tz),
            vz + w * tz + (x * ty - y * tx))


def vsub(a, b):
    return tuple(a[i] - b[i] for i in range(3))


def vnorm(a):
    n = math.sqrt(sum(c * c for c in a)) or 1.0
    return tuple(c / n for c in a)


def vdot(a, b):
    return sum(a[i] * b[i] for i in range(3))


def vcross(a, b):
    return (a[1] * b[2] - a[2] * b[1],
            a[2] * b[0] - a[0] * b[2],
            a[0] * b[1] - a[1] * b[0])


# ---------- skeleton ----------
def humanoid_map(g):
    """Return {VRM bone name: node index}; handles 0.x (array) and 1.0 (dict)."""
    ext = g.get("extensions", {})
    if "VRMC_vrm" in ext:
        hb = ext["VRMC_vrm"]["humanoid"]["humanBones"]
        return {k: v["node"] for k, v in hb.items()}, "1.0"
    if "VRM" in ext:
        hb = ext["VRM"]["humanoid"]["humanBones"]
        return {b["bone"]: b["node"] for b in hb}, "0.x"
    raise ValueError("no VRM extension")


def parents_of(g):
    p = {}
    for i, n in enumerate(g["nodes"]):
        for c in n.get("children", []):
            p[c] = i
    return p


def rest_world(g, parent):
    W, P = {}, {}
    order = []
    roots = [i for i in range(len(g["nodes"])) if i not in parent]

    def walk(i):
        order.append(i)
        for c in g["nodes"][i].get("children", []):
            walk(c)

    for r in roots:
        walk(r)
    for i in order:
        n = g["nodes"][i]
        t = tuple(n.get("translation", [0.0, 0.0, 0.0]))
        r = qnorm(tuple(n.get("rotation", [0.0, 0.0, 0.0, 1.0])))
        p = parent.get(i)
        if p is None:
            W[i], P[i] = r, t
        else:
            W[i] = qmul(W[p], r)
            P[i] = tuple(P[p][k] + qrot(W[p], t)[k] for k in range(3))
    return W, P, order


def bone_dir(g, W, P, hb, name, child):
    """World direction of name -> child (the child offset is carried by the parent rotation)."""
    if name not in hb or child not in hb:
        return None
    nb, nc = hb[name], hb[child]
    t = tuple(g["nodes"][nc].get("translation", [0.0, 0.0, 0.0]))
    return vnorm(qrot(W[nb], t))


def r3(v):
    return "(%+.3f, %+.3f, %+.3f)" % v if v else "-"


def audit(path):
    g = read_glb(path)
    hb, ver = humanoid_map(g)
    parent = parents_of(g)
    W, P, order = rest_world(g, parent)

    name = os.path.basename(path)
    print("=" * 78)
    print("%s   [VRM %s]" % (name, ver))
    print("  nodes %d   humanoid bones %d   meshes %d   materials %d"
          % (len(g["nodes"]), len(hb), len(g.get("meshes", [])),
             len(g.get("materials", []))))

    # root node rotation
    roots = [i for i in range(len(g["nodes"])) if i not in parent]
    for r in roots:
        rr = g["nodes"][r].get("rotation", [0, 0, 0, 1])
        if abs(abs(rr[3]) - 1.0) > 1e-4:
            ang = 2 * math.degrees(math.acos(min(1.0, abs(rr[3]))))
            print("  root #%d %-20s rotation %.1f deg  axis %s"
                  % (r, g["nodes"][r].get("name", ""), ang,
                     [round(c, 3) for c in rr[:3]]))

    # non-identity rest rotations
    nonid = sum(1 for i in range(len(g["nodes"]))
                if max(abs(c - d) for c, d in
                       zip(qnorm(tuple(g["nodes"][i].get("rotation", [0, 0, 0, 1]))),
                           (0, 0, 0, 1))) > 1e-4)
    print("  non-identity rest rotation nodes: %d / %d" % (nonid, len(g["nodes"])))

    def pos(n):
        return P[hb[n]] if n in hb else None

    if "hips" in hb and "head" in hb:
        h, hd = pos("hips"), pos("head")
        print("  hips y=%.4f  head y=%.4f  hips->head=%.4f" % (h[1], hd[1], hd[1] - h[1]))
    if "leftFoot" in hb:
        print("  ankle x=%.4f  y=%.4f" % (pos("leftFoot")[0], pos("leftFoot")[1]))

    print("  --- T-pose world directions ---")
    pairs = [
        ("upperarm L", "leftUpperArm", "leftLowerArm"),
        ("forearm  L", "leftLowerArm", "leftHand"),
        ("hand     L", "leftHand", "leftMiddleProximal"),
        ("upperarm R", "rightUpperArm", "rightLowerArm"),
        ("thigh    L", "leftUpperLeg", "leftLowerLeg"),
        ("calf     L", "leftLowerLeg", "leftFoot"),
        ("toes     L", "leftFoot", "leftToes"),
        ("spine", "spine", "chest"),
        ("neck", "neck", "head"),
    ]
    for label, a, b in pairs:
        d = bone_dir(g, W, P, hb, a, b)
        print("    %-7s %s" % (label, r3(d)))

    # back-of-hand normal (index x little)
    if all(k in hb for k in ("leftHand", "leftIndexProximal", "leftLittleProximal")):
        h = P[hb["leftHand"]]
        i1 = P[hb["leftIndexProximal"]]
        p1 = P[hb["leftLittleProximal"]]
        n = vnorm(vcross(vsub(i1, h), vsub(p1, h)))
        print("    back-of-hand normal %s  (palm down => about (0,+1,0))" % r3(n))

    # facing check: toes should point to +Z (VRM1 definition 1.2)
    toes = bone_dir(g, W, P, hb, "leftFoot", "leftToes")
    if toes:
        facing = "+Z OK" if toes[2] > 0.5 else ("-Z BAD" if toes[2] < -0.5 else "sideways ?")
        print("  facing: toes z=%+.3f  -> faces %s" % (toes[2], facing))
    return {"name": name, "ver": ver, "hb": len(hb), "nodes": len(g["nodes"])}


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print(__doc__)
        sys.exit(1)
    for p in sys.argv[1:]:
        try:
            audit(p)
        except Exception as ex:
            print("!! %s: %s" % (os.path.basename(p), ex))
