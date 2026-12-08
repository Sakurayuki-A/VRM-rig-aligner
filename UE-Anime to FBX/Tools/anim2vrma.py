"""
anim2vrma.py - convert UE animations into VRM Animation (.vrma)

Usage:
    python anim2vrma.py <anim.uasset|dir> [-o out dir] [--skeleton skeleton.uasset] [--flat]
"""

import argparse
import os
import sys
import traceback

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from ueanim import load_animation, load_skeleton, guess_skeleton_path
from anim2fbx import find_project_root
from vrm import build_tpose, write_vrma


def convert(anim_path, out_dir, skeleton, project_root, flat=False):
    anim = load_animation(anim_path)
    sk_path = skeleton or guess_skeleton_path(anim, project_root)
    if sk_path is None or not os.path.exists(sk_path):
        raise ValueError("skeleton asset not found; pass --skeleton")

    sk = load_skeleton(sk_path)
    tpose = build_tpose(sk)

    name = anim["name"]
    if flat or not project_root:
        out_path = os.path.join(out_dir, name + ".vrma")
    else:
        sub = os.path.relpath(os.path.dirname(os.path.abspath(anim_path)),
                              os.path.join(project_root, "Content"))
        out_path = os.path.join(out_dir, sub, name + ".vrma")
    os.makedirs(os.path.dirname(out_path), exist_ok=True)

    info = write_vrma(out_path, sk, anim, tpose)
    return out_path, anim, info


def main():
    ap = argparse.ArgumentParser(description="UE animation -> VRMA")
    ap.add_argument("src")
    ap.add_argument("-o", "--out", default="vrma_out")
    ap.add_argument("--skeleton", default=None)
    ap.add_argument("--project", default=None)
    ap.add_argument("--flat", action="store_true")
    ap.add_argument("--quiet", action="store_true")
    args = ap.parse_args()

    project_root = args.project or find_project_root(args.src)
    if os.path.isdir(args.src):
        files = sorted(os.path.join(dp, f)
                       for dp, _dn, fn in os.walk(args.src)
                       for f in fn if f.lower().endswith(".uasset"))
    else:
        files = [args.src]

    ok = fail = 0
    for i, f in enumerate(files, 1):
        try:
            out, anim, info = convert(f, args.out, args.skeleton, project_root, args.flat)
            ok += 1
            if not args.quiet:
                print("[%d/%d] %-42s -> %s  (%.2fs, %d frames, %d bones, %d channels, %.0fKB)" % (
                    i, len(files), os.path.basename(f), os.path.basename(out),
                    info["duration"], info["frames"], info["bones"], info["channels"],
                    os.path.getsize(out) / 1024))
        except Exception as ex:
            fail += 1
            print("[%d/%d] %-42s !! %s" % (i, len(files), os.path.basename(f), ex))
            if os.environ.get("A2F_DEBUG"):
                traceback.print_exc()

    print("\ndone: %d converted, %d failed, output directory %s" % (ok, fail, os.path.abspath(args.out)))
    return 0 if fail == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
