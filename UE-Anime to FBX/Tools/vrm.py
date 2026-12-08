"""
vrm.py - UE skeleton/animation -> VRM Animation (.vrma)

Follows VRMC_vrm_animation-1.0:
  - node hierarchy is the VRM Humanoid; the rest pose is the VRM T-pose
    (all rest rotations are identity quaternions)
  - pose data is NormalizedLocalRotation: N = W * L^-1 * A * W^-1
  - only hips may translate; no bone may scale
  - glTF axes: +Y up, +Z forward (right-handed), units in metres
    UE -> glTF： (x, y, z) -> (y, z, x)
"""

import json
import math
import struct

from fbx import qmul, qnorm

# ---------- VRM Humanoid hierarchy ----------
# (bone name, parent bone name)
VRM_HIERARCHY = [
    ("hips", None),
    ("spine", "hips"),
    ("chest", "spine"),
    ("upperChest", "chest"),
    ("neck", "upperChest"),
    ("head", "neck"),

    ("leftShoulder", "upperChest"),
    ("leftUpperArm", "leftShoulder"),
    ("leftLowerArm", "leftUpperArm"),
    ("leftHand", "leftLowerArm"),
    ("rightShoulder", "upperChest"),
    ("rightUpperArm", "rightShoulder"),
    ("rightLowerArm", "rightUpperArm"),
    ("rightHand", "rightLowerArm"),

    ("leftUpperLeg", "hips"),
    ("leftLowerLeg", "leftUpperLeg"),
    ("leftFoot", "leftLowerLeg"),
    ("leftToes", "leftFoot"),
    ("rightUpperLeg", "hips"),
    ("rightLowerLeg", "rightUpperLeg"),
    ("rightFoot", "rightLowerLeg"),
    ("rightToes", "rightFoot"),
]

_FINGERS = ["Index", "Middle", "Ring", "Little"]
_PHALANX = ["Proximal", "Intermediate", "Distal"]
for _s in ("left", "right"):
    _sfx = "_l" if _s == "left" else "_r"
    VRM_HIERARCHY.append(("%sThumbMetacarpal" % _s, "%sHand" % _s))
    VRM_HIERARCHY.append(("%sThumbProximal" % _s, "%sThumbMetacarpal" % _s))
    VRM_HIERARCHY.append(("%sThumbDistal" % _s, "%sThumbProximal" % _s))
    for _f in _FINGERS:
        parent = "%sHand" % _s
        for _i, _p in enumerate(_PHALANX):
            name = "%s%s%s" % (_s, _f, _p)
            VRM_HIERARCHY.append((name, parent))
            parent = name


def _finger_ue(side, finger, phalanx):
    n = {"Proximal": 1, "Intermediate": 2, "Distal": 3}[phalanx]
    # The UE Mannequin calls the little finger pinky_*, not little_*
    ue_finger = {"Index": "index", "Middle": "middle",
                 "Ring": "ring", "Little": "pinky"}[finger]
    return "%s_%02d_%s" % (ue_finger, n, side)


# VRM bone -> (main UE bone, intermediate bones to fold in)
BONE_MAP = {
    "hips": ("pelvis", []),
    "spine": ("spine_01", []),
    "chest": ("spine_03", ["spine_02"]),
    "upperChest": ("spine_05", ["spine_04"]),
    "neck": ("neck_01", []),
    "head": ("head", ["neck_02"]),

    "leftShoulder": ("clavicle_l", []),
    "leftUpperArm": ("upperarm_l", []),
    "leftLowerArm": ("lowerarm_l", []),
    "leftHand": ("hand_l", []),
    "rightShoulder": ("clavicle_r", []),
    "rightUpperArm": ("upperarm_r", []),
    "rightLowerArm": ("lowerarm_r", []),
    "rightHand": ("hand_r", []),

    "leftUpperLeg": ("thigh_l", []),
    "leftLowerLeg": ("calf_l", []),
    "leftFoot": ("foot_l", []),
    "leftToes": ("ball_l", []),
    "rightUpperLeg": ("thigh_r", []),
    "rightLowerLeg": ("calf_r", []),
    "rightFoot": ("foot_r", []),
    "rightToes": ("ball_r", []),

    "leftThumbMetacarpal": ("thumb_01_l", []),
    "leftThumbProximal": ("thumb_02_l", []),
    "leftThumbDistal": ("thumb_03_l", []),
    "rightThumbMetacarpal": ("thumb_01_r", []),
    "rightThumbProximal": ("thumb_02_r", []),
    "rightThumbDistal": ("thumb_03_r", []),
}
for _s in ("left", "right"):
    _side = "l" if _s == "left" else "r"
    for _f in _FINGERS:
        for _p in _PHALANX:
            BONE_MAP["%s%s%s" % (_s, _f, _p)] = (_finger_ue(_side, _f, _p), [])


# ---------- quaternions / vectors ----------
def qconj(q):
    return (-q[0], -q[1], -q[2], q[3])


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
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def vadd(a, b):
    return (a[0] + b[0], a[1] + b[1], a[2] + b[2])


def vnorm(a):
    n = math.sqrt(sum(c * c for c in a))
    return (a[0] / n, a[1] / n, a[2] / n) if n > 1e-12 else (0.0, 0.0, 0.0)


def vdot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def vcross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def quat_from_to(a, b):
    """Minimal rotation that turns direction a into direction b."""
    a, b = vnorm(a), vnorm(b)
    d = vdot(a, b)
    if d > 0.9999995:
        return (0.0, 0.0, 0.0, 1.0)
    if d < -0.9999995:
        axis = vcross(a, (1.0, 0.0, 0.0))
        if sum(c * c for c in axis) < 1e-6:
            axis = vcross(a, (0.0, 1.0, 0.0))
        axis = vnorm(axis)
        return (axis[0], axis[1], axis[2], 0.0)
    c = vcross(a, b)
    return qnorm((c[0], c[1], c[2], 1.0 + d))


def quat_to_mat(q):
    x, y, z, w = qnorm(q)
    return [[1 - 2 * (y * y + z * z), 2 * (x * y - w * z), 2 * (x * z + w * y)],
            [2 * (x * y + w * z), 1 - 2 * (x * x + z * z), 2 * (y * z - w * x)],
            [2 * (x * z - w * y), 2 * (y * z + w * x), 1 - 2 * (x * x + y * y)]]


def mat_to_quat(m):
    tr = m[0][0] + m[1][1] + m[2][2]
    if tr > 0:
        s = math.sqrt(tr + 1.0) * 2
        w = 0.25 * s
        x = (m[2][1] - m[1][2]) / s
        y = (m[0][2] - m[2][0]) / s
        z = (m[1][0] - m[0][1]) / s
    elif m[0][0] > m[1][1] and m[0][0] > m[2][2]:
        s = math.sqrt(1.0 + m[0][0] - m[1][1] - m[2][2]) * 2
        w = (m[2][1] - m[1][2]) / s
        x = 0.25 * s
        y = (m[0][1] + m[1][0]) / s
        z = (m[0][2] + m[2][0]) / s
    elif m[1][1] > m[2][2]:
        s = math.sqrt(1.0 + m[1][1] - m[0][0] - m[2][2]) * 2
        w = (m[0][2] - m[2][0]) / s
        x = (m[0][1] + m[1][0]) / s
        y = 0.25 * s
        z = (m[1][2] + m[2][1]) / s
    else:
        s = math.sqrt(1.0 + m[2][2] - m[0][0] - m[1][1]) * 2
        w = (m[1][0] - m[0][1]) / s
        x = (m[0][2] + m[2][0]) / s
        y = (m[1][2] + m[2][1]) / s
        z = 0.25 * s
    return qnorm((x, y, z, w))


# ---------- coordinate frames ----------
# glTF / VRM 1.0: right-handed, +Y up, +Z forward (the character faces +Z),
# +X is the character's LEFT side (glTF spec: "+Y up, +Z forward, -X right")
#
# UE is left-handed (X forward / Y right / Z up). This asset pack's skeleton
# does not use the standard UE orientation: the clavicle_l/r and hand_l/r rest
# poses show the character facing +Y with its left side at +X.
# So the mapping is not hard-coded here - up / left / forward are measured from
# the skeleton and a 3x3 matrix M is built with glTF = M * UE. Because this goes
# from a left-handed to a right-handed frame, det(M) = -1 (that is not a mirror
# flip: all three physical directions are preserved).
_UP_UE = (0.0, 0.0, 1.0)


def detect_axes(sk):
    """Measure the up / left / forward axes from the rest pose; returns (M, MT, info)."""
    bones = sk["bones"]
    ref = sk["refpose"]
    n = len(bones)
    children, roots = _build_tree(bones)
    W = [None] * n
    P = [None] * n
    order = []
    st = list(roots)
    while st:
        i = st.pop()
        order.append(i)
        st.extend(children[i])
    for i in order:
        q, t, _s = ref[i]
        par = bones[i][1]
        if par < 0:
            W[i] = q
            P[i] = t
        else:
            W[i] = qmul(W[par], q)
            P[i] = vadd(P[par], qrot(W[par], t))

    idx = {nm: i for i, (nm, _p) in enumerate(bones)}
    up = _UP_UE

    # left/right: judged from the horizontal offset of the clavicle/upperarm/hand midpoints
    def pair_mid(a, b):
        pa, pb = P[idx[a]], P[idx[b]]
        return tuple((pa[k] + pb[k]) * 0.5 for k in range(3))

    left = None
    for cand in (("clavicle_l", "clavicle_r"), ("upperarm_l", "upperarm_r"),
                 ("hand_l", "hand_r")):
        if cand[0] in idx and cand[1] in idx:
            d = vsub(P[idx[cand[0]]], P[idx[cand[1]]])
            h = [d[0], d[1], 0.0]
            if math.sqrt(sum(c * c for c in h)) > 1.0:
                left = vnorm(h)
                break
    if left is None:
        left = (1.0, 0.0, 0.0)

    # left-handed: forward = up x left
    fwd = vnorm(vcross(up, left))
    left = vnorm(vcross(fwd, up))   # re-orthogonalise

    # Snap to the nearest axis: skeletons are usually skewed by a few thousandths
    # of a degree, and without snapping every output matrix carries ~1e-5 noise.
    def snap(v):
        k = max(range(3), key=lambda i: abs(v[i]))
        if abs(v[k]) > 0.999:
            out = [0.0, 0.0, 0.0]
            out[k] = 1.0 if v[k] > 0 else -1.0
            return tuple(out)
        return v

    left, up, fwd = snap(left), snap(up), snap(fwd)

    M = [list(left), list(up), list(fwd)]
    MT = [[M[j][i] for j in range(3)] for i in range(3)]
    return M, MT, {"up": up, "left": left, "forward": fwd}


def to_gltf_vec(v, M=None):
    m = M if M is not None else _M_DEFAULT
    return tuple(sum(m[i][k] * v[k] for k in range(3)) for i in range(3))


def to_gltf_quat(q, M=None, MT=None):
    m = M if M is not None else _M_DEFAULT
    mt = MT if MT is not None else _MT_DEFAULT
    r = quat_to_mat(q)
    tmp = [[sum(m[i][k] * r[k][j] for k in range(3)) for j in range(3)] for i in range(3)]
    out = [[sum(tmp[i][k] * mt[k][j] for k in range(3)) for j in range(3)] for i in range(3)]
    return mat_to_quat(out)


# Fallback when no frame is supplied (standard UE: faces +X, left side -Y)
_M_DEFAULT = [[0.0, -1.0, 0.0], [0.0, 0.0, 1.0], [1.0, 0.0, 0.0]]
_MT_DEFAULT = [[_M_DEFAULT[j][i] for j in range(3)] for i in range(3)]


# ---------- skeleton and T-pose ----------
def _build_tree(bones):
    children = {i: [] for i in range(len(bones))}
    roots = []
    for i, (_n, p) in enumerate(bones):
        if p < 0:
            roots.append(i)
        else:
            children[p].append(i)
    return children, roots


def _subtree(children, root):
    out = []
    stack = [root]
    while stack:
        c = stack.pop()
        out.append(c)
        stack.extend(children[c])
    return out


def build_tpose(sk, axes=None):
    """Compute VRM T-pose world rotations and positions from the UE rest pose (UE space)."""
    bones = sk["bones"]
    ref = sk["refpose"]
    n = len(bones)
    children, roots = _build_tree(bones)

    if axes is None:
        _M, _MT, axes = detect_axes(sk)
    left_axis = axes["left"]

    W = [None] * n
    P = [None] * n
    T = [ref[i][1] for i in range(n)]

    order = []
    stack = list(roots)
    while stack:
        i = stack.pop()
        order.append(i)
        stack.extend(children[i])

    for i in order:
        q, t, _s = ref[i]
        par = bones[i][1]
        if par < 0:
            W[i] = q
            P[i] = t
        else:
            W[i] = qmul(W[par], q)
            P[i] = vadd(P[par], qrot(W[par], t))

    idx = {nm: i for i, (nm, _p) in enumerate(bones)}

    def realign(bone_name, child_name, d_des):
        if bone_name not in idx or child_name not in idx:
            return
        b = idx[bone_name]
        c = idx[child_name]
        d_cur = vsub(P[c], P[b])
        if sum(x * x for x in d_cur) < 1e-12:
            return
        qd = quat_from_to(d_cur, d_des)
        sub = set(_subtree(children, b))
        for i in sub:
            W[i] = qmul(qd, W[i])
        # recompute subtree positions in topological order
        for i in order:
            if i not in sub:
                continue
            par = bones[i][1]
            if par < 0:
                P[i] = T[i]
            else:
                P[i] = vadd(P[par], qrot(W[par], T[i]))

    # The UE mannequin is in an A-pose: raise the upper arm and forearm to
    # horizontal (along the left/right axis) to get a T-pose.
    # VRM tpose.md definitions 1.4 / 1.6: arms and hands must extend horizontally
    # along the X axis (the character's left/right direction).
    for side, sgn in (("l", 1.0), ("r", -1.0)):
        d_des = tuple(left_axis[k] * sgn for k in range(3))
        realign("upperarm_" + side, "lowerarm_" + side, d_des)
        realign("lowerarm_" + side, "hand_" + side, d_des)

    # VRM tpose.md definition 1.1: stand with both legs straight.
    # The UE bind pose splays the legs outward (thigh 3.2 deg, calf 2.4 deg).
    # Without straightening them the rotation deltas are computed against a
    # splayed reference; applied to a VRM model whose legs are perfectly straight
    # (identical hip/knee/ankle x) the legs visibly pinch together - measured
    # foot separation drops from 20 cm in the source animation to 7 cm.
    down = tuple(-c for c in axes["up"])
    for side in ("l", "r"):
        realign("thigh_" + side, "calf_" + side, down)
        realign("calf_" + side, "foot_" + side, down)

    # VRM tpose.md definition 1.6: the palm must face -Y, i.e. parallel to the
    # ground. The UE bind pose tilts the palm (back-of-hand normal off by 11 deg),
    # which tips the metacarpals upward: finger roots end up 4-8 deg off and the
    # thumb 30 deg off. This must run BEFORE the finger pass because it rotates
    # the whole hand.
    def roll_hand(side, sgn):
        h = "hand_" + side
        i1 = "index_01_" + side
        p1 = "pinky_01_" + side
        if h not in idx or i1 not in idx or p1 not in idx:
            return
        b = idx[h]
        n = vnorm(vcross(vsub(P[idx[i1]], P[b]), vsub(P[idx[p1]], P[b])))
        axis = tuple(left_axis[k] * sgn for k in range(3))
        upv = tuple(axes["up"])
        # Aim at the NEAREST vertical direction so it never flips 180 deg
        s = 1.0 if vdot(n, upv) >= 0 else -1.0
        target = tuple(upv[k] * s for k in range(3))
        na = vnorm(tuple(n[k] - axis[k] * vdot(n, axis) for k in range(3)))
        ta = vnorm(tuple(target[k] - axis[k] * vdot(target, axis) for k in range(3)))
        if sum(c * c for c in na) < 1e-9 or sum(c * c for c in ta) < 1e-9:
            return
        q = quat_from_to(na, ta)
        sub = set(_subtree(children, b))
        for i in sub:
            W[i] = qmul(q, W[i])
        for i in order:
            if i not in sub:
                continue
            par = bones[i][1]
            P[i] = T[i] if par < 0 else vadd(P[par], qrot(W[par], T[i]))

    for side, sgn in (("l", 1.0), ("r", -1.0)):
        roll_hand(side, sgn)

    # VRM tpose.md definition 1.7: the four fingers (index/middle/ring/little)
    # must be parallel to the X axis and to the ground. In the UE mannequin's
    # T-pose the fingers droop (first segment 0.90,-0.42,-0.06, about 25 deg
    # down). Without straightening them the deltas are computed against a drooping
    # hand, so on a model with level fingers everything sits 25-30 deg too high.
    fwd = tuple(axes["forward"])
    for side, sgn in (("l", 1.0), ("r", -1.0)):
        d_finger = tuple(left_axis[k] * sgn for k in range(3))
        for f in ("index", "middle", "ring", "pinky"):
            realign("%s_01_%s" % (f, side), "%s_02_%s" % (f, side), d_finger)
            realign("%s_02_%s" % (f, side), "%s_03_%s" % (f, side), d_finger)
        # Definition 1.8: the thumb points 45 deg between X and Z, parallel to
        # the ground. Only the metacarpal (thumb_01) is realigned; the last two
        # segments are genuinely bent in real models and forcing them is worse.
        d_thumb = vnorm(tuple(left_axis[k] * sgn + fwd[k] for k in range(3)))
        realign("thumb_01_%s" % side, "thumb_02_%s" % side, d_thumb)

    # The foot is NOT realigned: definition 1.2 asks for toes along +Z, but real
    # models (this one included) have a foot->toes bone that already slopes about
    # 30 deg down, so forcing it only adds error.

    return {"W": W, "P": P, "T": T, "idx": idx, "children": children,
            "order": order, "axes": axes}


# ---------- pose normalisation ----------
def _world_rot(tpose, sk, anim, frame):
    """Return (W_anim, P_anim): per-bone world rotation / world position, in UE space."""
    bones = sk["bones"]
    ref = sk["refpose"]
    order = tpose["order"]
    tracks = anim["tracks"]

    A = [None] * len(bones)
    R = [None] * len(bones)
    P = [None] * len(bones)
    T = [None] * len(bones)
    for i, (nm, par) in enumerate(bones):
        if i in tracks:
            pos, rot, _s = tracks[i]
            k = min(frame, len(rot) - 1)
            A[i] = rot[k]
            T[i] = pos[k]
        else:
            A[i] = ref[i][0]
            T[i] = ref[i][1]

    for i in order:
        par = bones[i][1]
        if par < 0:
            R[i] = A[i]
            P[i] = T[i]
        else:
            R[i] = qmul(R[par], A[i])
            P[i] = vadd(P[par], qrot(R[par], T[i]))
    return R, P


def compute_pose(tpose, sk, anim, frame):
    """Return ({VRM bone name: NormalizedLocalRotation}, hips_world_pos_ue).

    Spec: how_to_transform_human_pose.md
        N = W * L^-1 * A * W^-1
    where W is the T-pose WORLD rest rotation and L the T-pose LOCAL rest
    rotation. W*L^-1 is exactly the parent's T-pose world rotation, so this is
    equivalent to

        N = W_tp[parent] · A · W_tp[bone]⁻¹

    A clearer formulation - and one that handles skipped intermediate bones
    automatically - uses the world-space delta D = W_anim * W_tp^-1 (the rotation
    that takes the T-pose model straight to the animated pose), giving
        N = D[parent]⁻¹ · D[bone]
    The two are algebraically equivalent; the latter is naturally correct for
    merged intermediate bones such as spine_02/04 and neck_02.
    """
    bones = sk["bones"]
    idx = tpose["idx"]
    Wt = tpose["W"]
    R, P = _world_rot(tpose, sk, anim, frame)

    def delta(b):
        return qmul(R[b], qconj(Wt[b]))

    D = {}
    for vrm_name, _parent in VRM_HIERARCHY:
        main, _extra = BONE_MAP.get(vrm_name, (None, []))
        if main is None or main not in idx:
            continue
        D[vrm_name] = delta(idx[main])

    out = {}
    for vrm_name, parent in VRM_HIERARCHY:
        if vrm_name not in D:
            continue
        if parent is None or parent not in D:
            out[vrm_name] = qnorm(D[vrm_name])
        else:
            out[vrm_name] = qnorm(qmul(qconj(D[parent]), D[vrm_name]))

    return out, P[idx["pelvis"]]


# ---------- glTF / GLB ----------
def _f32(values):
    return struct.pack("<%df" % len(values), *values)


def write_vrma(path, sk, anim, tpose):
    bones = sk["bones"]
    idx = tpose["idx"]
    Wt = tpose["W"]
    Pt = tpose["P"]
    axes = tpose.get("axes")
    M, MT, _info = detect_axes(sk) if axes is None else (None, None, None)
    if axes is not None:
        _M = [list(axes["left"]), list(axes["up"]), list(axes["forward"])]
        _MT = [[_M[j][i] for j in range(3)] for i in range(3)]
        M, MT = _M, _MT

    # nodes: identity rest rotations, positions taken from the T-pose offsets (metres)
    node_index = {}
    nodes = []
    for vrm_name, parent in VRM_HIERARCHY:
        main, _e = BONE_MAP.get(vrm_name, (None, []))
        if main is None or main not in idx:
            continue
        b = idx[main]
        if parent is None:
            world = Pt[b]
            pos = (world[0] * 0.01, world[1] * 0.01, world[2] * 0.01)
        else:
            pb = idx[BONE_MAP[parent][0]]
            pos = tuple((Pt[b][k] - Pt[pb][k]) * 0.01 for k in range(3))
        g = to_gltf_vec(pos, M)
        node_index[vrm_name] = len(nodes)
        nodes.append({"name": vrm_name,
                      "translation": [round(g[0], 6), round(g[1], 6), round(g[2], 6)],
                      "rotation": [0.0, 0.0, 0.0, 1.0]})

    for vrm_name, parent in VRM_HIERARCHY:
        if vrm_name in node_index and parent in node_index:
            nodes[node_index[parent]].setdefault("children", []).append(node_index[vrm_name])

    # sampling
    n_frames = anim["num_keys"]
    fps = anim["fps"]
    times = [i / fps for i in range(n_frames)]

    rot_series = {}
    hips_series = []
    for f in range(n_frames):
        pose, hips_ue = compute_pose(tpose, sk, anim, f)
        for k, v in pose.items():
            rot_series.setdefault(k, []).append(v)
        hips_series.append(hips_ue)

    blob = bytearray()
    buffer_views = []
    accessors = []

    def add_accessor(data_bytes, comp_type, type_str, count, minmax=None):
        while len(blob) % 4:
            blob.append(0)
        offset = len(blob)
        blob.extend(data_bytes)
        bv = {"buffer": 0, "byteOffset": offset, "byteLength": len(data_bytes)}
        buffer_views.append(bv)
        acc = {"bufferView": len(buffer_views) - 1, "componentType": comp_type,
               "count": count, "type": type_str}
        if minmax:
            acc["min"], acc["max"] = minmax
        accessors.append(acc)
        return len(accessors) - 1

    time_acc = add_accessor(_f32(times), 5126, "SCALAR", n_frames,
                            ([round(times[0], 6)], [round(times[-1], 6)]))

    samplers = []
    channels = []

    def add_channel(node_i, path_str, values, type_str, comps):
        flat = []
        for v in values:
            flat.extend(v)
        acc = add_accessor(_f32(flat), 5126, type_str, len(values))
        samplers.append({"input": time_acc, "output": acc, "interpolation": "LINEAR"})
        channels.append({"sampler": len(samplers) - 1,
                         "target": {"node": node_i, "path": path_str}})

    for vrm_name, _p in VRM_HIERARCHY:
        if vrm_name not in node_index or vrm_name not in rot_series:
            continue
        quats = []
        prev = None
        for q in rot_series[vrm_name]:
            g = to_gltf_quat(q, M, MT)
            if prev is not None and sum(a * b for a, b in zip(g, prev)) < 0:
                g = (-g[0], -g[1], -g[2], -g[3])
            prev = g
            quats.append((g[0], g[1], g[2], g[3]))
        add_channel(node_index[vrm_name], "rotation", quats, "VEC4", 4)

    # hips translation
    hips_pos = []
    for p in hips_series:
        g = to_gltf_vec(p, M)
        hips_pos.append((g[0] * 0.01, g[1] * 0.01, g[2] * 0.01))
    add_channel(node_index["hips"], "translation", hips_pos, "VEC3", 3)

    human_bones = {n: {"node": i} for n, i in node_index.items()}

    gltf = {
        "asset": {"version": "2.0", "generator": "UE Anim -> VRMA"},
        "scene": 0,
        "scenes": [{"name": anim["name"], "nodes": [node_index["hips"]]}],
        "nodes": nodes,
        "animations": [{"name": anim["name"], "channels": channels, "samplers": samplers}],
        "bufferViews": buffer_views,
        "accessors": accessors,
        "buffers": [{"byteLength": 0}],
        "extensionsUsed": ["VRMC_vrm_animation"],
        "extensions": {
            "VRMC_vrm_animation": {
                "specVersion": "1.0",
                "humanoid": {"humanBones": human_bones},
            }
        },
    }

    while len(blob) % 4:
        blob.append(0)
    gltf["buffers"][0]["byteLength"] = len(blob)

    js = json.dumps(gltf, separators=(",", ":")).encode("utf-8")
    while len(js) % 4:
        js += b" "

    total = 12 + 8 + len(js) + 8 + len(blob)
    with open(path, "wb") as f:
        f.write(struct.pack("<III", 0x46546C67, 2, total))
        f.write(struct.pack("<II", len(js), 0x4E4F534A))
        f.write(js)
        f.write(struct.pack("<II", len(blob), 0x004E4942))
        f.write(bytes(blob))

    return {"nodes": len(nodes), "channels": len(channels), "frames": n_frames,
            "duration": times[-1], "bones": len(node_index)}
