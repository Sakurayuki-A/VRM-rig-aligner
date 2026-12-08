"""
ueanim.py - read UE skeletons and animation sequences on top of uasset
"""

import os
from uasset import Package

SKELETON_CLASSES = ("Skeleton",)
ANIM_CLASSES = ("AnimSequence", "AnimComposite", "AnimMontage")


def _export_of_class(pkg, names):
    for e in pkg.exports:
        if pkg.export_class_name(e) in names:
            return e
    return None


def resolve_object_path(pkg, index):
    """Resolve an ObjectProperty package index into /Game/.../Asset.Asset form."""
    if index is None or index == 0:
        return None
    if index < 0:
        im = pkg.imports[-index - 1]
        if im.outer < 0:
            outer = pkg.imports[-im.outer - 1]
            return "%s.%s" % (outer.name, im.name)
        return im.name
    return pkg.exports[index - 1].name


# ---------- skeleton ----------
def load_skeleton(path):
    pkg = Package(path)
    e = _export_of_class(pkg, SKELETON_CLASSES)
    if e is None:
        raise ValueError("not a skeleton asset: %s" % path)

    r = pkg.reader_for(e)
    pkg.read_properties(r)          # the UPROPERTY block of USkeleton
    r.i32()                          # leading 4 bytes (editor extra info)

    n = r.i32()
    bones = []
    for _ in range(n):
        name = pkg.fname_str(r.fname())
        parent = r.i32()
        r.fstring()                  # ExportName
        bones.append((name, parent))

    pn = r.i32()
    refpose = []
    for _ in range(pn):
        quat = (r.f64(), r.f64(), r.f64(), r.f64())
        trans = (r.f64(), r.f64(), r.f64())
        scale = (r.f64(), r.f64(), r.f64())
        refpose.append((quat, trans, scale))

    if len(refpose) < len(bones):
        refpose += [((0.0, 0.0, 0.0, 1.0), (0.0, 0.0, 0.0), (1.0, 1.0, 1.0))] * (len(bones) - len(refpose))

    return {"path": path, "name": e.name, "bones": bones, "refpose": refpose}


# ---------- animation ----------
def load_animation(path, skeleton_path=None):
    pkg = Package(path)

    seq = _export_of_class(pkg, ANIM_CLASSES)
    if seq is None:
        raise ValueError("not an animation asset: %s" % path)
    seq_props = pkg.read_properties(pkg.reader_for(seq))
    skel_ref = resolve_object_path(pkg, seq_props.get("Skeleton"))

    model = _export_of_class(pkg, ("AnimDataModel",))
    if model is None:
        raise ValueError("animation has no AnimDataModel (probably a legacy asset): %s" % path)
    props = pkg.read_properties(pkg.reader_for(model))

    raw_tracks = props.get("BoneAnimationTracks") or []
    if not raw_tracks:
        raise ValueError("animation has no bone tracks: %s" % path)

    rate = props.get("FrameRate") or {}
    num = float(rate.get("Numerator", 30) or 30)
    den = float(rate.get("Denominator", 1) or 1)
    fps = num / den if den else 30.0
    if fps <= 0:
        fps = 30.0

    length = float(props.get("PlayLength") or 0.0)
    num_keys = int(props.get("NumberOfKeys") or 0)
    if num_keys <= 0:
        num_keys = max((len(t.get("InternalTrackData", {}).get("RotKeys") or []) for t in raw_tracks),
                       default=0)
    if length <= 0 and num_keys > 1:
        length = (num_keys - 1) / fps

    tracks = {}
    for t in raw_tracks:
        idx = t.get("BoneTreeIndex")
        it = t.get("InternalTrackData") or {}
        pos = it.get("PosKeys") or []
        rot = it.get("RotKeys") or []
        scl = it.get("ScaleKeys") or []
        if idx is None or idx < 0 or not rot:
            continue
        n = num_keys
        if len(pos) == 0:
            pos = [(0.0, 0.0, 0.0)] * n
        if len(scl) == 0:
            scl = [(1.0, 1.0, 1.0)] * n
        # pad/trim to a common frame count
        pos = _fit(pos, n, (0.0, 0.0, 0.0))
        rot = _fit(rot, n, (0.0, 0.0, 0.0, 1.0))
        scl = _fit(scl, n, (1.0, 1.0, 1.0))
        tracks[int(idx)] = (pos, rot, scl)

    return {
        "path": path,
        "name": seq.name,
        "skeleton": skel_ref,
        "fps": fps,
        "length": length,
        "num_keys": num_keys,
        "tracks": tracks,
    }


def _fit(seq, n, default):
    if len(seq) == n:
        return seq
    if len(seq) > n:
        return seq[:n]
    return list(seq) + [seq[-1] if seq else default] * (n - len(seq))


def guess_skeleton_path(anim, project_root):
    """Infer the on-disk location from the /Game/... path recorded in the animation."""
    ref = anim.get("skeleton")
    if not ref:
        return None
    pkg_path = ref.split(".")[0]
    if pkg_path.startswith("/Game/"):
        rel = pkg_path[len("/Game/"):]
        cand = os.path.join(project_root, "Content", rel + ".uasset")
        if os.path.exists(cand):
            return cand
    return None
