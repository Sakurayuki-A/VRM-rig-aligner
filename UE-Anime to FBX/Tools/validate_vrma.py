"""validate_vrma.py - parse a .vrma, rebuild bone directions from the pose and compare with the UE animation.

Checks:
  1) structure: zero scale channels; only hips has a translation channel; all rest rotations identity
  2) T-pose compliance (VRM tpose.md definitions 1.4 / 1.6): upper arm, forearm and hand
     extend horizontally along +-X at rest
  3) pose fidelity: composing N back into a world rotation R, R * d_tpose must equal the
     actual bone direction in the UE animation
  4) hips translation: matches the UE pelvis world position (converted to metres / glTF axes)

Usage:
    python validate_vrma.py <file.vrma> <anim.uasset> <skeleton.uasset>
"""

import json
import math
import os
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from ueanim import load_animation, load_skeleton
from vrm import (build_tpose, detect_axes, BONE_MAP, VRM_HIERARCHY,
                 qmul, qconj, qrot, vsub, vnorm, vdot, to_gltf_vec, to_gltf_quat)


def read_glb(path):
    d = open(path, "rb").read()
    magic, ver, total = struct.unpack_from("<III", d, 0)
    assert magic == 0x46546C67, "not a GLB"
    off = 12
    js = None
    bin_ = None
    while off < total:
        ln, ty = struct.unpack_from("<II", d, off)
        chunk = d[off + 8:off + 8 + ln]
        if ty == 0x4E4F534A:
            js = json.loads(chunk.decode("utf-8"))
        elif ty == 0x004E4942:
            bin_ = chunk
        off += 8 + ln
    return js, bin_


def read_accessor(g, bin_, idx):
    acc = g["accessors"][idx]
    bv = g["bufferViews"][acc["bufferView"]]
    ncomp = {"SCALAR": 1, "VEC3": 3, "VEC4": 4}[acc["type"]]
    count = acc["count"]
    base = bv.get("byteOffset", 0) + acc.get("byteOffset", 0)
    vals = struct.unpack_from("<%df" % (count * ncomp), bin_, base)
    return [vals[i * ncomp:(i + 1) * ncomp] for i in range(count)]


def _anim_positions(sk, anim, tp, frame):
    bones = sk["bones"]
    ref = sk["refpose"]
    tracks = anim["tracks"]
    R = [None] * len(bones)
    P = [None] * len(bones)
    for i in tp["order"]:
        par = bones[i][1]
        if i in tracks:
            pos, rot, _s = tracks[i]
            k = min(frame, len(rot) - 1)
            A = rot[k]
            T = pos[k]
        else:
            A = ref[i][0]
            T = ref[i][1]
        if par < 0:
            R[i] = A
            P[i] = T
        else:
            R[i] = qmul(R[par], A)
            P[i] = tuple(P[par][d] + qrot(R[par], T)[d] for d in range(3))
    return P


def main(vrma_path, anim_path, skel_path):
    g, bin_ = read_glb(vrma_path)
    anim = load_animation(anim_path)
    sk = load_skeleton(skel_path)
    M, MT, axes = detect_axes(sk)
    tp = build_tpose(sk, axes)
    idx = tp["idx"]
    Pt = tp["P"]

    nodes = g["nodes"]
    human = g["extensions"]["VRMC_vrm_animation"]["humanoid"]["humanBones"]
    node_of_bone = {k: v["node"] for k, v in human.items()}

    parent = {}
    for i, n in enumerate(nodes):
        for c in n.get("children", []):
            parent[c] = i

    a = g["animations"][0]
    rot = {}
    trans = {}
    times = None
    for ch in a["channels"]:
        s = a["samplers"][ch["sampler"]]
        t = [v[0] for v in read_accessor(g, bin_, s["input"])]
        times = t
        vals = read_accessor(g, bin_, s["output"])
        tgt = ch["target"]
        if tgt["path"] == "rotation":
            rot[tgt["node"]] = vals
        elif tgt["path"] == "translation":
            trans[tgt["node"]] = vals

    n = len(times)
    print("%d nodes, %d frames, %.2fs, %d rotation channels, %d translation channels"
          % (len(nodes), n, times[-1], len(rot), len(trans)))

    # ---- 1) structure ----
    scales = [c for c in a["channels"] if c["target"]["path"] == "scale"]
    print("scale channels: %d (must be 0)" % len(scales))
    trans_nodes = [c["target"]["node"] for c in a["channels"]
                   if c["target"]["path"] == "translation"]
    ok_trans = trans_nodes == [node_of_bone["hips"]]
    print("translation channel on hips only: %s" % ("yes" if ok_trans else "no -> %s" % trans_nodes))
    bad_rest = [nodes[i]["name"] for i in node_of_bone.values()
                if max(abs(c - d) for c, d in zip(nodes[i].get("rotation", [0, 0, 0, 1]),
                                                  [0, 0, 0, 1])) > 1e-6]
    print("non-identity rest rotations: %d%s"
          % (len(bad_rest), "" if not bad_rest else " " + str(bad_rest[:6])))

    # ---- 2) T-pose compliance ----
    print("\n[VRM T-pose compliance]  (glTF space, expected horizontal along +-X)")
    for vrm_name in ("leftUpperArm", "leftLowerArm", "leftHand",
                     "rightUpperArm", "rightLowerArm", "rightHand"):
        ni = node_of_bone.get(vrm_name)
        if ni is None:
            continue
        kids = nodes[ni].get("children", [])
        if not kids:
            continue
        d = nodes[kids[0]].get("translation", [0, 0, 0])
        u = vnorm(tuple(d))
        tag = "OK" if abs(u[1]) < 0.02 else "!! not horizontal"
        print("  %-14s dir=(%+.3f, %+.3f, %+.3f)  |y|=%.3f  %s"
              % (vrm_name, u[0], u[1], u[2], abs(u[1]), tag))

    # ---- 3) pose fidelity ----
    # Expected: D = W_anim * W_tp^-1 (UE space), mapped into glTF as M*R(D)*M^T
    # Actual: the world rotation Rw obtained by composing N down the glTF tree
    # Both live in glTF space, so quaternion angles can be compared directly
    # (no mixing of frames).
    worst = 0.0
    worst_bone = ""
    errs = []
    hips_err = 0.0
    for f in range(n):
        Rw = {}
        for bone, ni in node_of_bone.items():
            q = tuple(rot[ni][f]) if ni in rot else (0.0, 0.0, 0.0, 1.0)
            p = parent.get(ni)
            Rw[ni] = qmul(Rw[p], q) if p is not None else q

        Pa, Ra = _anim_world(sk, anim, tp, f)
        for bone, ni in node_of_bone.items():
            main_ue, _extra = BONE_MAP[bone]
            if main_ue not in idx:
                continue
            b = idx[main_ue]
            d_ue = qmul(Ra[b], qconj(tp["W"][b]))
            d_g = to_gltf_quat(d_ue, M, MT)
            dot = abs(sum(x * y for x, y in zip(d_g, Rw[ni])))
            ang = math.degrees(2.0 * math.acos(max(-1.0, min(1.0, dot))))
            errs.append((ang, bone))
            if ang > worst:
                worst, worst_bone = ang, bone

        hips_ue = Pa[idx["pelvis"]]
        expect = tuple(c * 0.01 for c in to_gltf_vec(hips_ue, M))
        got = tuple(trans[node_of_bone["hips"]][f])
        hips_err = max(hips_err, max(abs(e - gg) for e, gg in zip(expect, got)))

    errs.sort(reverse=True)
    print("\n[pose fidelity] deviation of the normalised rotation from the expected value (degrees)")
    for ang, bone in errs[:6]:
        print("  %-24s %9.5f" % (bone, ang))
    print("  max %.5f deg  (%s)" % (worst, worst_bone))
    print("  max hips translation deviation %.6f m" % hips_err)
    return worst


def _anim_world(sk, anim, tp, frame):
    bones = sk["bones"]
    ref = sk["refpose"]
    tracks = anim["tracks"]
    R = [None] * len(bones)
    P = [None] * len(bones)
    for i in tp["order"]:
        par = bones[i][1]
        if i in tracks:
            pos, rot, _s = tracks[i]
            k = min(frame, len(rot) - 1)
            A = rot[k]
            T = pos[k]
        else:
            A = ref[i][0]
            T = ref[i][1]
        if par < 0:
            R[i] = A
            P[i] = T
        else:
            R[i] = qmul(R[par], A)
            P[i] = tuple(P[par][d] + qrot(R[par], T)[d] for d in range(3))
    return P, R


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2], sys.argv[3])
