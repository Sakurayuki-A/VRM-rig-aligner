"""validate.py - decode the generated FBX back to world coordinates and diff it frame by frame against the UE source."""

import math
import re
import sys
import os

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from ueanim import load_animation, load_skeleton
from fbx import convert_vec, convert_quat, q_to_matrix


def _nums(s):
    return [float(x) for x in s.replace(" ", "").split(",") if x not in ("", "-")]


def parse_fbx(path):
    txt = open(path, "r", encoding="utf-8").read()

    models = {}
    for m in re.finditer(r'Model: (\d+), "Model::([^"]*)", "(\w+)" \{(.*?)\n\t\}', txt, re.S):
        mid, name, kind, blk = int(m.group(1)), m.group(2), m.group(3), m.group(4)
        p = {}
        for pm in re.finditer(r'P: "(Lcl Translation|Lcl Rotation|Lcl Scaling)", "[^"]*", "", "A",([-\d.eE,]+)', blk):
            p[pm.group(1)] = _nums(pm.group(2))
        models[mid] = {"name": name, "t": p.get("Lcl Translation", [0, 0, 0]),
                       "r": p.get("Lcl Rotation", [0, 0, 0]),
                       "s": p.get("Lcl Scaling", [1, 1, 1])}

    parents = {}
    for c in re.finditer(r'C: "OO",(\d+),(\d+)\n', txt):
        child, parent = int(c.group(1)), int(c.group(2))
        if child in models:
            parents[child] = parent

    cnodes = {}
    for m in re.finditer(r'AnimationCurveNode: (\d+), "AnimCurveNode::(\w+)", "" \{(.*?)\n\t\}', txt, re.S):
        cid, prop, blk = int(m.group(1)), m.group(2), m.group(3)
        d = {}
        for pm in re.finditer(r'P: "d\|([XYZ])", "Number", "", "A",([-\d.eE]+)', blk):
            d[pm.group(1)] = float(pm.group(2))
        cnodes[cid] = {"prop": prop, "default": d, "curves": {}}

    for c in re.finditer(r'C: "OP",(\d+),(\d+), "(Lcl \w+)"\n', txt):
        cnode_id, model_id, prop = int(c.group(1)), int(c.group(2)), c.group(3)
        if cnode_id in cnodes:
            cnodes[cnode_id]["model"] = model_id
            cnodes[cnode_id]["prop"] = prop
    for c in re.finditer(r'C: "OP",(\d+),(\d+), "d\|([XYZ])"\n', txt):
        cv, cn, axis = int(c.group(1)), int(c.group(2)), c.group(3)
        if cn in cnodes:
            cnodes[cn]["curves"][axis] = cv

    curves = {}
    for m in re.finditer(r'AnimationCurve: (\d+), "AnimCurve::", "" \{(.*?)\n\t\}', txt, re.S):
        cid, blk = int(m.group(1)), m.group(2)
        km = re.search(r'KeyValueFloat: \*(\d+) \{\s*([-\d.eE,]+)\s*\}', blk)
        curves[cid] = _nums(km.group(2)) if km else []

    return models, parents, cnodes, curves


def euler_matrix(rx, ry, rz):
    rx, ry, rz = math.radians(rx), math.radians(ry), math.radians(rz)
    cx, sx = math.cos(rx), math.sin(rx)
    cy, sy = math.cos(ry), math.sin(ry)
    cz, sz = math.cos(rz), math.sin(rz)
    # R = Rz * Ry * Rx  (FBX eEulerXYZ -> three.js Euler 'ZYX', extrinsic composition)
    return [[cz * cy, cz * sy * sx - sz * cx, cz * sy * cx + sz * sx],
            [sz * cy, sz * sy * sx + cz * cx, sz * sy * cx - cz * sx],
            [-sy, cy * sx, cy * cx]]


def mat_mul(a, b):
    return [[sum(a[i][k] * b[k][j] for k in range(3)) for j in range(3)] for i in range(3)]


def mat_vec(m, v):
    return tuple(sum(m[i][k] * v[k] for k in range(3)) for i in range(3))


def main(fbx_path, anim_path, skel_path):
    anim = load_animation(anim_path)
    sk = load_skeleton(skel_path)
    bones, refpose = sk["bones"], sk["refpose"]

    models, parents, cnodes, curves = parse_fbx(fbx_path)
    print("FBX: %d bone nodes, %d curve nodes, %d curves" % (len(models), len(cnodes), len(curves)))

    # name -> model id
    by_name = {v["name"]: k for k, v in models.items()}
    idx_of = {}
    for i, (nm, _p) in enumerate(bones):
        key = nm
        if key in by_name:
            idx_of[i] = by_name[key]
    print("bone name matches: %d / %d" % (len(idx_of), len(bones)))

    # group curve nodes by model
    per_model = {}
    for cn in cnodes.values():
        if "model" not in cn:
            continue
        per_model.setdefault(cn["model"], {})[cn["prop"]] = cn

    def sample(cn, axis, frame):
        cid = cn["curves"].get(axis)
        if cid is None or not curves.get(cid):
            return cn["default"].get(axis, 0.0)
        vals = curves[cid]
        return vals[min(frame, len(vals) - 1)]

    def local(frame, model_id, fallback_t, fallback_r, fallback_s):
        cn = per_model.get(model_id, {})
        if "Lcl Translation" in cn:
            c = cn["Lcl Translation"]
            t = [sample(c, a, frame) for a in "XYZ"]
        else:
            t = fallback_t
        if "Lcl Rotation" in cn:
            c = cn["Lcl Rotation"]
            r = [sample(c, a, frame) for a in "XYZ"]
        else:
            r = fallback_r
        if "Lcl Scaling" in cn:
            c = cn["Lcl Scaling"]
            s = [sample(c, a, frame) for a in "XYZ"]
        else:
            s = fallback_s
        return t, r, s

    # UE side: world = parent * local
    def ue_world(frame):
        world = {}
        for i, (nm, par) in enumerate(bones):
            q, t, s = refpose[i]
            if i in anim["tracks"]:
                pos, rot, scl = anim["tracks"][i]
                k = min(frame, len(rot) - 1)
                q, t, s = rot[k], pos[k], scl[k]
            R = q_to_matrix(q)
            Rp, tp = (world[par] if par >= 0 and par in world else ([[1, 0, 0], [0, 1, 0], [0, 0, 1]], (0, 0, 0)))
            Rw = mat_mul(Rp, R)
            tw = tuple(tp[k2] + sum(Rp[k2][j] * t[j] for j in range(3)) for k2 in range(3))
            world[i] = (Rw, tw)
        return world

    # FBX side: defaults come from the bind pose stored on the Model
    def fbx_world(frame):
        world = {}
        for i, (nm, par) in enumerate(bones):
            if i not in idx_of:
                continue
            mid = idx_of[i]
            m = models[mid]
            t, r, s = local(frame, mid, m["t"], m["r"], m["s"])
            R = euler_matrix(*r)
            pid = parents.get(mid)
            Rp, tp = world.get(pid, ([[1, 0, 0], [0, 1, 0], [0, 0, 1]], (0, 0, 0)))
            Rw = mat_mul(Rp, R)
            tw = tuple(tp[k2] + sum(Rp[k2][j] * t[j] for j in range(3)) for k2 in range(3))
            world[mid] = (Rw, tw)
        return world

    targets = [n for n in ("head", "hand_l", "hand_r", "foot_l", "foot_r", "pelvis") ]
    worst = 0.0
    for frame in range(anim["num_keys"]):
        uw = ue_world(frame)
        fw = fbx_world(frame)
        for i, (nm, _p) in enumerate(bones):
            if nm not in targets or i not in idx_of:
                continue
            exp = convert_vec(uw[i][1])
            got = fw[idx_of[i]][1]
            d = math.dist(exp, got)
            worst = max(worst, d)
    print("max world-position deviation on key bones: %.6f cm" % worst)
    return worst


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2], sys.argv[3])
