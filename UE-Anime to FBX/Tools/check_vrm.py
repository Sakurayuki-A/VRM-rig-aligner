"""check_vrm.py - apply a .vrma to a real VRM model and verify the result.

Per the formula in VRMC_vrm_animation-1.0 / how_to_transform_human_pose.md:

    B.LocalRotation = L_B · W_B⁻¹ · N · W_B

Here W_B / L_B are the T-pose world/local rest rotations of the TARGET model
 (this .vrm) and N is the NormalizedLocalRotation from the .vrma.

The invariant being verified: a bone's "world rotation delta from the T-pose"
D = W_anim * W_rest^-1 must match the source animation's (UE) D exactly - that is
the necessary and sufficient condition for a correct retarget.

Usage:
    python check_vrm.py <model.vrm> <anim.vrma> <anim.uasset> <skeleton.uasset>
"""

import json
import math
import os
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from ueanim import load_animation, load_skeleton
from vrm import (build_tpose, detect_axes, BONE_MAP, qmul, qconj, qnorm,
                 to_gltf_quat)
from validate_vrma import read_glb, read_accessor, _anim_world

IDENT = (0.0, 0.0, 0.0, 1.0)


def node_trs(g, i):
    n = g["nodes"][i]
    t = tuple(n.get("translation", [0.0, 0.0, 0.0]))
    r = tuple(n.get("rotation", [0.0, 0.0, 0.0, 1.0]))
    return t, qnorm(r)


def hierarchy(g):
    parent = {}
    for i, n in enumerate(g["nodes"]):
        for c in n.get("children", []):
            parent[c] = i
    return parent


def rest_world(g, parent):
    """T-pose world rotation per node (rotation only; scale is a positive uniform value per spec)."""
    W = {}
    order = []
    roots = [i for i in range(len(g["nodes"])) if i not in parent]

    def walk(i):
        order.append(i)
        for c in g["nodes"][i].get("children", []):
            walk(c)

    for r in roots:
        walk(r)
    for i in order:
        _t, r = node_trs(g, i)
        p = parent.get(i)
        W[i] = qmul(W[p], r) if p is not None else r
    return W


def angle_between(a, b):
    d = abs(sum(x * y for x, y in zip(a, b)))
    return math.degrees(2.0 * math.acos(max(-1.0, min(1.0, d))))


def main(model_path, vrma_path, anim_path, skel_path):
    gm, _bm = read_glb(model_path)
    ga, _ba = read_glb(vrma_path)
    parent = hierarchy(gm)
    W_rest = rest_world(gm, parent)

    human = gm["extensions"]["VRMC_vrm"]["humanoid"]["humanBones"]
    node_of = {k: v["node"] for k, v in human.items()}
    name_of = {i: gm["nodes"][i].get("name", "node%d" % i) for i in range(len(gm["nodes"]))}

    print("model humanBones: %d" % len(node_of))

    # Model T-pose hand directions (glTF space; VRM requires horizontal along +-X).
    # Note: a child's translation is expressed in the PARENT's local frame, so it
    # must be rotated by the parent's world rest rotation to get a world direction.
    from vrm import qrot
    print("\n[model T-pose check]  (glTF world space; VRM requires arms horizontal along +-X)")
    for bone in ("leftUpperArm", "rightUpperArm", "leftHand", "rightHand",
                 "leftUpperLeg", "leftFoot"):
        ni = node_of.get(bone)
        if ni is None:
            continue
        kids = gm["nodes"][ni].get("children", [])
        if not kids:
            continue
        d = gm["nodes"][kids[0]].get("translation", [0, 0, 0])
        d = qrot(W_rest[ni], tuple(d))
        n = math.sqrt(sum(c * c for c in d)) or 1.0
        u = [c / n for c in d]
        print("  %-14s world dir (%+.3f, %+.3f, %+.3f)   |y|=%.3f"
              % (bone, u[0], u[1], u[2], abs(u[1])))

    # ---- VRMA curves ----
    a = ga["animations"][0]
    rot = {}
    times = None
    for ch in a["channels"]:
        s = a["samplers"][ch["sampler"]]
        times = [v[0] for v in read_accessor(ga, _ba, s["input"])]
        if ch["target"]["path"] == "rotation":
            rot[ch["target"]["node"]] = read_accessor(ga, _ba, s["output"])
    anim_human = {k: v["node"] for k, v in
                  ga["extensions"]["VRMC_vrm_animation"]["humanoid"]["humanBones"].items()}

    # ---- D of the source animation (UE) ----
    sk = load_skeleton(skel_path)
    anim = load_animation(anim_path)
    M, MT, axes = detect_axes(sk)
    tp = build_tpose(sk, axes)
    idx = tp["idx"]

    n_frames = min(len(times), anim["num_keys"])
    worst = 0.0
    worst_desc = ""
    missing = []

    for bone, ni in node_of.items():
        if bone not in anim_human:
            missing.append(bone)

    # node order (parents first)
    order = []
    roots = [i for i in range(len(gm["nodes"])) if i not in parent]

    def walk(i):
        order.append(i)
        for c in gm["nodes"][i].get("children", []):
            walk(c)

    for r in roots:
        walk(r)

    for f in range(n_frames):
        # 1) turn N into a local rotation of the model
        local = {}
        for bone, ni in node_of.items():
            if bone not in anim_human:
                continue
            src = anim_human[bone]
            if src not in rot:
                continue
            N = tuple(rot[src][f])
            L = node_trs(gm, ni)[1]
            W = W_rest[ni]
            local[ni] = qnorm(qmul(qmul(qmul(L, qconj(W)), N), W))

        # 2) compose down the model hierarchy to get the animated world rotation
        W_anim = {}
        for i in order:
            _t, r = node_trs(gm, i)
            r = local.get(i, r)
            p = parent.get(i)
            W_anim[i] = qmul(W_anim[p], r) if p is not None else r

        # 3) D of the source animation (UE -> glTF)
        _P, R = _anim_world(sk, anim, tp, f)
        for bone, ni in node_of.items():
            main_ue, _extra = BONE_MAP.get(bone, (None, []))
            if main_ue is None or main_ue not in idx:
                continue
            b = idx[main_ue]
            D_src = to_gltf_quat(qmul(R[b], qconj(tp["W"][b])), M, MT)
            D_dst = qmul(W_anim[ni], qconj(W_rest[ni]))
            ang = angle_between(D_src, D_dst)
            if ang > worst:
                worst, worst_desc = ang, "%s @frame %d" % (bone, f)

    if missing:
        print("\nin the model but not driven by the .vrma (stay in T-pose): %s" % ", ".join(sorted(missing)))
    print("\n[retarget fidelity] max deviation of world rotation delta D from the source: %.4f deg  (%s)"
          % (worst, worst_desc))
    return worst


if __name__ == "__main__":
    main(*sys.argv[1:5])
