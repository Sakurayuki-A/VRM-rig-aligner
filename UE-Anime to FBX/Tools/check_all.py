"""check_all.py - dump the expected world positions of every animation for frame-by-frame comparison in node."""
import json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from ueanim import load_animation, load_skeleton
from vrm import detect_axes, _build_tree, qmul, qrot, vadd
from fbx import convert_vec, axes_to_matrix

SK = sys.argv[1]
OUT = sys.argv[2]
os.makedirs(OUT, exist_ok=True)
sk = load_skeleton(SK)
M, MT, axes = detect_axes(sk)
MF = axes_to_matrix(axes)
bones = sk["bones"]; ref = sk["refpose"]; n = len(bones)
ch, roots = _build_tree(bones); order = []; st = list(roots)
while st:
    i = st.pop(); order.append(i); st.extend(ch[i])
idx = {nm: i for i, (nm, _p) in enumerate(bones)}
want = [nm for nm, _p in bones if nm in
        ("root", "pelvis", "spine_01", "head", "hand_l", "hand_r",
         "foot_l", "foot_r", "upperarm_l", "upperarm_r")]

for path in sys.argv[3:]:
    anim = load_animation(path)
    tr = anim["tracks"]
    out = {"bones": {}, "frames": anim["num_keys"], "fps": anim["fps"]}
    for f in range(anim["num_keys"]):
        R = [None] * n; P = [None] * n
        for i in order:
            par = bones[i][1]
            if i in tr:
                pos, rot, _s = tr[i]; k = min(f, len(rot) - 1)
                A, T = rot[k], pos[k]
            else:
                A, T = ref[i][0], ref[i][1]
            if par < 0:
                R[i], P[i] = A, T
            else:
                R[i] = qmul(R[par], A)
                P[i] = vadd(P[par], qrot(R[par], T))
        for w in want:
            out["bones"].setdefault(w, []).append(
                [round(c, 4) for c in convert_vec(P[idx[w]], MF)])
    json.dump(out, open(os.path.join(OUT, anim["name"] + ".json"), "w"))
    print("  %-42s %d frames" % (anim["name"], anim["num_keys"]))
