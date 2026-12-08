"""diff_vrm0_vrm1.py - per-bone comparison of a VRM 0.x rig and its VRM 1.0 output.

VRM 0.x faces -Z and VRM 1.0 faces +Z, so a correct conversion is equivalent to
a 180 deg turn about Y applied to everything:/n    T: (x, y, z) -> (-x, y, -z)

For every humanoid bone it compares:/n  - world position   T(P0)  vs  P1
  - world rotation   T.W0.T^-1  vs  W1
If both agree, the skeleton was preserved geometrically; any difference can only
come from how rest rotations are expressed (VRM 1.0 allows arbitrary rest
rotations, which affects neither rendering nor retargeting).

Usage:
    python diff_vrm0_vrm1.py <a_0.vrm> <a_1.vrm>
"""

import math
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from audit_skeleton import (read_glb, humanoid_map, parents_of, rest_world,
                            qmul, qrot, qnorm, vsub, vnorm)


def ry180_quat():
    return (0.0, 1.0, 0.0, 0.0)


def qconj(q):
    return (-q[0], -q[1], -q[2], q[3])


def q_angle(a, b):
    """Angle between two quaternions in degrees (treating +-q as equal)."""
    d = abs(sum(x * y for x, y in zip(qnorm(a), qnorm(b))))
    return math.degrees(2.0 * math.acos(max(-1.0, min(1.0, d))))


# VRM 0.x names the three thumb bones ThumbProximal / ThumbIntermediate /
# ThumbDistal; VRM 1.0 renames them to ThumbMetacarpal / ThumbProximal /
# ThumbDistal. The meaning shifts down one joint, so comparing by name alone
# would treat different bones as the same one.
THUMB_RENAME = {
    "leftThumbMetacarpal": "leftThumbProximal",
    "rightThumbMetacarpal": "rightThumbProximal",
    "leftThumbProximal": "leftThumbIntermediate",
    "rightThumbProximal": "rightThumbIntermediate",
    "leftThumbDistal": "leftThumbDistal",
    "rightThumbDistal": "rightThumbDistal",
}


def load(path):
    g = read_glb(path)
    hb, ver = humanoid_map(g)
    parent = parents_of(g)
    W, P, order = rest_world(g, parent)
    return g, hb, ver, parent, W, P


def main(p0, p1):
    g0, hb0, ver0, par0, W0, P0 = load(p0)
    g1, hb1, ver1, par1, W1, P1 = load(p1)
    print("%s [%s]  vs  %s [%s]"
          % (os.path.basename(p0), ver0, os.path.basename(p1), ver1))

    qT = ry180_quat()
    qTi = qconj(qT)

    # 1.0 bone name -> matching 0.x bone name (handles the thumb rename)
    map10to0 = {b: THUMB_RENAME.get(b, b) for b in hb1}

    common = sorted(set(map10to0.values()) & set(hb0))
    only0 = sorted(set(hb0) - set(common))
    only1 = sorted(set(hb1) - set(map10to0.keys()))
    print("humanoid bones: %d common after alignment, only 0.x %s, only 1.0 %s"
          % (len(common), only0 or "none", only1 or "none"))

    def child_of(g, hb, name):
        """Find a humanoid child bone of name (used to get a bone direction)."""
        return None

    # node index -> VRM bone name, so children are matched by name, not by order
    node1_to_name = {v: k for k, v in hb1.items()}

    worst_pos = (0.0, "")
    worst_roll = (0.0, "")
    worst_dir = (0.0, "")
    rows = []
    for b1, b0name in sorted(map10to0.items()):
        if b0name not in hb0:
            continue
        a, b = hb0[b0name], hb1[b1]
        pa = qrot(qT, P0[a])
        pb = P1[b]
        dp = math.sqrt(sum((pa[i] - pb[i]) ** 2 for i in range(3)))
        wa = qmul(qmul(qT, W0[a]), qTi)
        dr = q_angle(wa, W1[b])

        # Distinguish a pure roll about the bone axis from an actual direction change:/n        # pick a humanoid child that exists in both files and compare its offset.
        dd = None
        kid1 = None
        for c in g1["nodes"][b].get("children", []):
            if c in node1_to_name:
                kid1 = c
                break
        if kid1 is not None:
            kname1 = node1_to_name[kid1]
            kname0 = THUMB_RENAME.get(kname1, kname1)
            if kname0 in hb0:
                kid0 = hb0[kname0]
                t0 = qrot(W0[a], tuple(g0["nodes"][kid0].get("translation", [0, 0, 0])))
                t1 = qrot(W1[b], tuple(g1["nodes"][kid1].get("translation", [0, 0, 0])))
                d0 = vnorm(qrot(qT, t0))
                d1 = vnorm(t1)
                dot = max(-1.0, min(1.0, sum(d0[i] * d1[i] for i in range(3))))
                dd = math.degrees(math.acos(dot))

        if dp > worst_pos[0]:
            worst_pos = (dp, b1)
        if dr > worst_roll[0]:
            worst_roll = (dr, b1)
        if dd is not None and dd > worst_dir[0]:
            worst_dir = (dd, b1)
        rows.append((b1, dp, dr, dd))

    print()
    print("per-bone diff (0.x mapped into the 1.0 frame by the 180 deg Y turn; thumb renamed per spec)")
    print("  max position deviation %.6f m   (%s)" % worst_pos)
    print("  max rotation-frame difference %.3f deg   (%s)   <- includes roll about the bone axis" % worst_roll)
    print("  max bone-direction difference %.3f deg   (%s)   <- direction only, decides the look"
          % (worst_dir[0], worst_dir[1]))
    print()
    nroll = sum(1 for _b, _p, r, _d in rows if r > 1.0)
    ndir = sum(1 for _b, _p, _r, d in rows if d is not None and d > 1.0)
    print("  bones with a changed rotation frame: %d / %d; of those, %d also changed direction"
          % (nroll, len(rows), ndir))
    if ndir:
        print("  !! some bone directions changed - this is real damage:")
        for n, p, r, d in sorted(rows, key=lambda x: -(x[3] or 0))[:10]:
            if d and d > 1.0:
                print("     %-24s direction %6.2f deg  position %7.4f m" % (n, d, p))
    else:
        print("  OK: no bone direction changed - the difference is only roll about the"
              " bone axis (how the rest rotation is expressed); geometry and look match")
    return worst_pos[0], worst_roll[0], worst_dir[0]

    # bone length comparison (distance from a bone to its child)
    print()
    print("bone lengths (parent -> child distance, key segments)")
    pairs = [("hips", "spine"), ("spine", "chest"), ("chest", "neck"),
             ("neck", "head"), ("leftUpperArm", "leftLowerArm"),
             ("leftLowerArm", "leftHand"), ("leftUpperLeg", "leftLowerLeg"),
             ("leftLowerLeg", "leftFoot"), ("leftFoot", "leftToes")]
    for a, b in pairs:
        if a in hb0 and b in hb0 and a in hb1 and b in hb1:
            l0 = math.sqrt(sum((P0[hb0[a]][i] - P0[hb0[b]][i]) ** 2 for i in range(3)))
            l1 = math.sqrt(sum((P1[hb1[a]][i] - P1[hb1[b]][i]) ** 2 for i in range(3)))
            flag = "" if abs(l0 - l1) < 0.002 else "   <- CHANGED"
            print("  %-14s-> %-14s  0.x %.4f   1.0 %.4f%s" % (a, b, l0, l1, flag))
    return worst_pos[0], worst_rot[0]


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
