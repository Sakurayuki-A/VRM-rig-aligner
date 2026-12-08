"""check_fingers.py - audit whether the finger bone mapping is correct.

For every finger it compares the model side against the source skeleton (UE):
  1. direction of the finger base offset from the wrist (detects index/middle/ring/little swaps)
  2. overall direction of the whole finger
Both sides are converted to glTF world space and the angles compared directly.

Usage:
    python check_fingers.py <model.vrm> <anim.vrma> <anim.uasset> <skeleton.uasset> [frame]
"""

import math
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from ueanim import load_animation, load_skeleton
from vrm import (build_tpose, detect_axes, qmul, qconj, qnorm, qrot,
                 to_gltf_vec, to_gltf_quat)
from check_vrm import read_glb, hierarchy, node_trs, rest_world
from validate_vrma import read_accessor

# (VRM finger name, model 3 segments, UE 3 segments, UE metacarpal)
FINGERS = [
    ("index",  ["IndexProximal", "IndexIntermediate", "IndexDistal"],
               ["index_01_l", "index_02_l", "index_03_l"], "index_metacarpal_l"),
    ("middle", ["MiddleProximal", "MiddleIntermediate", "MiddleDistal"],
               ["middle_01_l", "middle_02_l", "middle_03_l"], "middle_metacarpal_l"),
    ("ring",   ["RingProximal", "RingIntermediate", "RingDistal"],
               ["ring_01_l", "ring_02_l", "ring_03_l"], "ring_metacarpal_l"),
    ("little", ["LittleProximal", "LittleIntermediate", "LittleDistal"],
               ["pinky_01_l", "pinky_02_l", "pinky_03_l"], "pinky_metacarpal_l"),
    ("thumb",  ["ThumbMetacarpal", "ThumbProximal", "ThumbDistal"],
               ["thumb_01_l", "thumb_02_l", "thumb_03_l"], None),
]


def angle(a, b):
    na = math.sqrt(sum(c * c for c in a)) or 1.0
    nb = math.sqrt(sum(c * c for c in b)) or 1.0
    d = sum(a[i] * b[i] for i in range(3)) / (na * nb)
    return math.degrees(math.acos(max(-1.0, min(1.0, d))))


def main(model_path, vrma_path, anim_path, skel_path, frame=0):
    gm, _ = read_glb(model_path)
    ga, ba = read_glb(vrma_path)
    parent = hierarchy(gm)
    W_rest = rest_world(gm, parent)
    human = gm["extensions"]["VRMC_vrm"]["humanoid"]["humanBones"]

    order = []
    roots = [i for i in range(len(gm["nodes"])) if i not in parent]

    def walk(i):
        order.append(i)
        for c in gm["nodes"][i].get("children", []):
            walk(c)

    for r in roots:
        walk(r)

    # --- VRMA rotations ---
    a = ga["animations"][0]
    rot = {}
    for ch in a["channels"]:
        if ch["target"]["path"] != "rotation":
            continue
        s = a["samplers"][ch["sampler"]]
        rot[ch["target"]["node"]] = read_accessor(ga, ba, s["output"])
    anim_human = {k: v["node"] for k, v in
                  ga["extensions"]["VRMC_vrm_animation"]["humanoid"]["humanBones"].items()}

    # --- model: turn N into local rotations per the spec, then compose ---
    local = {}
    for bone, v in human.items():
        ni = v["node"]
        src = anim_human.get(bone)
        if src is None or src not in rot:
            continue
        N = tuple(rot[src][frame])
        L = node_trs(gm, ni)[1]
        W = W_rest[ni]
        local[ni] = qnorm(qmul(qmul(qmul(L, qconj(W)), N), W))
    W_anim = {}
    for i in order:
        _t, r = node_trs(gm, i)
        r = local.get(i, r)
        p = parent.get(i)
        W_anim[i] = qmul(W_anim[p], r) if p is not None else r

    # --- source skeleton (UE) ---
    sk = load_skeleton(skel_path)
    anim = load_animation(anim_path)
    M, MT, axes = detect_axes(sk)
    tp = build_tpose(sk, axes)
    idx = tp["idx"]
    from validate_vrma import _anim_world
    _P, R = _anim_world(sk, anim, tp, frame)

    def ue_dir(bone, child):
        """UE side: world direction of bone -> child, converted to glTF."""
        b = idx[bone]
        return to_gltf_vec(qrot(R[b], tp["T"][idx[child]]), M)

    def model_dir(bone, child):
        """Model side: world direction of bone -> child (the child offset is carried by the parent rotation)."""
        nb = human[bone]["node"]
        nc = human[child]["node"]
        t = node_trs(gm, nc)[0]
        return qrot(W_anim[nb], t)

    print("frame %d  left hand" % frame)
    print("%-8s %-14s %-16s %-16s" % ("finger", "base offset", "whole finger", "first segment"))
    print("-" * 52)
    worst_base = 0.0
    worst_name = ""

    hand_m = human["leftHand"]["node"]
    for name, m3, u3, meta in FINGERS:
        # base offset: from the wrist to the first phalanx of this finger
        base_m = model_dir("leftHand", "left" + m3[0])
        if meta:
            # UE: hand -> metacarpal -> first phalanx, two hops
            b = idx["hand_l"]
            d1 = to_gltf_vec(qrot(R[b], tp["T"][idx[meta]]), M)
            bm = idx[meta]
            d2 = to_gltf_vec(qrot(R[bm], tp["T"][idx[u3[0]]]), M)
            base_u = [d1[i] + d2[i] for i in range(3)]
        else:
            base_u = ue_dir("hand_l", u3[0])

        # whole finger: first phalanx -> third phalanx
        tip_m = model_dir("leftHand", "left" + m3[0])
        # use the first phalanx rotation to derive the tip
        n1 = human["left" + m3[0]]["node"]
        t2 = node_trs(gm, human["left" + m3[1]]["node"])[0]
        t3 = node_trs(gm, human["left" + m3[2]]["node"])[0]
        d_m = qrot(W_anim[n1], t2)
        n2 = human["left" + m3[1]]["node"]
        d_m2 = qrot(W_anim[n2], t3)
        whole_m = [d_m[i] + d_m2[i] for i in range(3)]

        d_u = ue_dir(u3[0], u3[1])
        d_u2 = ue_dir(u3[1], u3[2])
        whole_u = [d_u[i] + d_u2[i] for i in range(3)]

        ab = angle(base_m, base_u)
        aw = angle(whole_m, whole_u)
        a1 = angle(d_m, d_u)
        print("%-8s %11.1f° %11.1f° %11.1f°" % (name, ab, aw, a1))
        if ab > worst_base:
            worst_base, worst_name = ab, name

    print()
    print("max base-offset deviation %.1f deg (%s)" % (worst_base, worst_name))
    return worst_base


if __name__ == "__main__":
    f = int(sys.argv[5]) if len(sys.argv) > 5 else 0
    main(sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4], f)
