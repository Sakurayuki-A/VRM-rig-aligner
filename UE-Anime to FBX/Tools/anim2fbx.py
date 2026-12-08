"""
anim2fbx.py - convert UE animation assets (.uasset) into FBX animation

Usage:
    python anim2fbx.py <anim.uasset|dir> [-o out dir] [--skeleton skeleton.uasset]
                       [--project project root] [--flat]
"""

import argparse
import os
import sys
import traceback

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from ueanim import load_animation, load_skeleton, guess_skeleton_path
from vrm import detect_axes
from fbx import FbxSkeletonWriter


def find_project_root(path):
    """Walk up to the directory containing Content and use it as the project root."""
    d = os.path.abspath(path if os.path.isdir(path) else os.path.dirname(path))
    while True:
        if os.path.isdir(os.path.join(d, "Content")):
            return d
        parent = os.path.dirname(d)
        if parent == d:
            return None
        d = parent


def convert(anim_path, out_dir, skeleton, project_root, flat=False):
    anim = load_animation(anim_path)
    sk_path = skeleton
    if sk_path is None:
        sk_path = guess_skeleton_path(anim, project_root)
    if sk_path is None or not os.path.exists(sk_path):
        raise ValueError("skeleton asset not found; pass --skeleton (the animation references %s)" % anim.get("skeleton"))

    sk = load_skeleton(sk_path)
    _M, _MT, axes = detect_axes(sk)
    writer = FbxSkeletonWriter(sk["bones"], sk["refpose"],
                               anim_name=anim["name"], axes=axes)

    name = anim["name"]
    if flat or not project_root:
        out_path = os.path.join(out_dir, name + ".fbx")
    else:
        sub = os.path.relpath(os.path.dirname(os.path.abspath(anim_path)),
                              os.path.join(project_root, "Content"))
        out_path = os.path.join(out_dir, sub, name + ".fbx")

    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    writer.save(out_path, anim)
    return out_path, anim


def main():
    ap = argparse.ArgumentParser(description="UE animation -> FBX")
    ap.add_argument("src", help="an animation .uasset or a directory of them")
    ap.add_argument("-o", "--out", default="fbx_out", help="output directory")
    ap.add_argument("--skeleton", default=None, help="path to the skeleton .uasset")
    ap.add_argument("--project", default=None, help="UE project root (contains Content)")
    ap.add_argument("--flat", action="store_true", help="write all outputs into one flat directory")
    ap.add_argument("--quiet", action="store_true")
    args = ap.parse_args()

    project_root = args.project or find_project_root(args.src)
    if os.path.isdir(args.src):
        files = sorted(
            os.path.join(dp, f)
            for dp, _dn, fn in os.walk(args.src)
            for f in fn if f.lower().endswith(".uasset")
        )
    else:
        files = [args.src]

    ok = 0
    fail = 0
    for i, f in enumerate(files, 1):
        try:
            out, anim = convert(f, args.out, args.skeleton, project_root, args.flat)
            ok += 1
            if not args.quiet:
                print("[%d/%d] %-44s -> %s  (%.2fs, %d frames, %d bones)" % (
                    i, len(files), os.path.basename(f), os.path.basename(out),
                    anim["length"], anim["num_keys"], len(anim["tracks"])))
        except Exception as ex:
            fail += 1
            print("[%d/%d] %-44s !! %s" % (i, len(files), os.path.basename(f), ex))
            if os.environ.get("A2F_DEBUG"):
                traceback.print_exc()

    print("\ndone: %d converted, %d failed, output directory %s" % (ok, fail, os.path.abspath(args.out)))
    return 0 if fail == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
