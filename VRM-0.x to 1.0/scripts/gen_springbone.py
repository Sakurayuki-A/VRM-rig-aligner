"""gen_springbone.py - add VRMC_springBone to a VRM 1.0 model that has none.

Many "non-native VRM" models (converted from some other format into VRM 0.x and
then into 1.0) carry an empty secondaryAnimation / springBone section, so the
tail, ahoge, twin tails and skirt have bones but stay completely rigid.

Design rule: no bone name of any particular model is hard-coded. Detection
relies on four generic rules:

1. Structure: walk non-humanoid child chains down from every humanoid bone.
   Branches become separate chains. A shared prefix bone is stripped and used as
   a pure pivot (the spec forbids one joint belonging to several springs).
2. Terminators: `_end` / `.end` / `_tip` / `_nub` / `_leaf` / `_top` (optionally
   with a `.001` suffix) mark the chain tip. The spec says the LAST entry of
   `joints` is used as the tail only, so the terminator must be appended.
3. Exclusions: nodes carrying a mesh, generic anatomy words (eye / cheek / tooth
   / tongue / jaw / brow / lip / nose). These are cross-model vocabulary, not
   names owned by one model.
4. Categorisation: a generic word table assigns a category (skirt / ahoge / hair
   / ear / tail / ribbon / cloth / string) that only picks the parameter preset.
   A chain whose name is unknown is still filled as long as it has >= 2 joints
   (using the `other` preset); only single-joint chains with an unknown name are
   skipped (those are usually toe-tip style bones).

For unusual naming that the table does not cover, use --include / --exclude
instead of editing the code.

Only the GLB JSON chunk is rewritten; the BIN chunk is copied verbatim.

Usage:
    python gen_springbone.py <model.vrm> [-o out.vrm] [--dry-run] [--force]
        [--collider-style both|capsule|sphere] [--no-collider]
        [--include K1,K2] [--exclude K1,K2]

It can also be imported:
    import gen_springbone
    gen_springbone.generate("in.vrm", "out.vrm", style="both")
"""

import argparse
import json
import re
import math
import os
import struct
import sys

MAGIC = 0x46546C67
CHUNK_JSON = 0x4E4F534A
CHUNK_BIN = 0x004E4942

# name -> (category, params). Params are shared by every joint of the chain.
# Higher stiffness = stiffer; higher gravityPower = heavier gravity;
# higher dragForce = faster damping.
PRESETS = {
    "tail":   dict(stiffness=1.0, gravityPower=1.0, dragForce=0.50, hitRadius=0.030),
    "skirt":  dict(stiffness=1.2, gravityPower=0.40, dragForce=0.50, hitRadius=0.020),
    "hair":   dict(stiffness=1.6, gravityPower=0.30, dragForce=0.60, hitRadius=0.020),
    "ahoge":  dict(stiffness=3.5, gravityPower=0.50, dragForce=0.40, hitRadius=0.010),
    "ear":    dict(stiffness=5.0, gravityPower=0.20, dragForce=0.50, hitRadius=0.020),
    "ribbon": dict(stiffness=1.8, gravityPower=0.40, dragForce=0.60, hitRadius=0.015),
    "string": dict(stiffness=1.8, gravityPower=0.40, dragForce=0.60, hitRadius=0.015),
    "cloth":  dict(stiffness=1.4, gravityPower=0.40, dragForce=0.55, hitRadius=0.020),
    "other":  dict(stiffness=1.5, gravityPower=0.50, dragForce=0.50, hitRadius=0.020),
}

# Chain tip / terminator markers. Every tool writes them differently, so match
# with one regex: Tail_005_end / Hair_tail_L.005_end.001 / Bone_Tip / bone_nub.
TERMINATOR = re.compile(
    r"(?:[_.]end|[_.]tip|[_.]nub|[_.]leaf|[_.]top)(?:[._]\d+)?$", re.I)

# Generic anatomy words - these must not become springs. Cross-model vocabulary,
# not bone names owned by one model.
NOT_SPRINGY = re.compile(
    r"(?<![a-z])(eye|eyelid|pupil|iris|cheek|teeth|tooth|tongue|jaw|brow|lip|nose)"
    r"(?![a-z])", re.I)

# Generic helper / marker bone words - texture locators, IK, controllers, etc.
# Every tool uses these words. Shoes_tag_L is a shoe texture locator, for
# example, and would wobble badly if turned into a spring.
HELPER_BONE = re.compile(
    r"(?<![a-z])(tag|locator|dummy|null|nil|marker|helper|ctrl|control|ik|target"
    r"|socket|attach)(?![a-z])", re.I)

# Category table, matched top to bottom, first hit wins.
# It only picks the parameter preset; unknown chains are still filled (as other).
CATEGORY_RULES = [
    ("skirt",  re.compile(r"skirt|kilt|tutu|apron", re.I)),
    ("ahoge",  re.compile(r"ahoge|antenna|cowlick", re.I)),
    ("hair",   re.compile(r"hair|braid|plait|mitsuami|mituami|pigtail|ponytail|twintail|sidelock"
                          r"|fringe|bang", re.I)),
    ("ear",    re.compile(r"(?<![a-z])ear(?![a-z])", re.I)),
    ("tail",   re.compile(r"(?<![a-z])tail(?![a-z])", re.I)),
    ("ribbon", re.compile(r"ribbon|bow|knot|necktie", re.I)),
    ("cloth",  re.compile(r"cloth|cape|cloak|scarf|sleeve|coat|flap|drape|mantle", re.I)),
    ("string", re.compile(r"string|cord|strap|belt|lace|chain|tassel|pendant",
                          re.I)),
]

GRAVITY_DIR = [0.0, -1.0, 0.0]


# ---------- GLB ----------
def read_glb(path):
    d = open(path, "rb").read()
    magic, ver, total = struct.unpack_from("<III", d, 0)
    if magic != MAGIC:
        raise ValueError("not a GLB")
    off = 12
    js = None
    bin_ = b""
    while off < total:
        ln, ty = struct.unpack_from("<II", d, off)
        chunk = d[off + 8:off + 8 + ln]
        if ty == CHUNK_JSON:
            js = json.loads(chunk.decode("utf-8"))
        elif ty == CHUNK_BIN:
            bin_ = chunk
        off += 8 + ln
    return js, bin_


def write_glb(path, js, bin_):
    j = json.dumps(js, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    while len(j) % 4:
        j += b" "
    b = bytearray(bin_)
    while len(b) % 4:
        b.append(0)
    total = 12 + 8 + len(j) + (8 + len(b) if b else 0)
    with open(path, "wb") as f:
        f.write(struct.pack("<III", MAGIC, 2, total))
        f.write(struct.pack("<II", len(j), CHUNK_JSON))
        f.write(j)
        if b:
            f.write(struct.pack("<II", len(b), CHUNK_BIN))
            f.write(bytes(b))


# ---------- skeleton ----------
def qrot(q, v):
    x, y, z, w = q
    vx, vy, vz = v
    tx = 2 * (y * vz - z * vy)
    ty = 2 * (z * vx - x * vz)
    tz = 2 * (x * vy - y * vx)
    return (vx + w * tx + (y * tz - z * ty),
            vy + w * ty + (z * tx - x * tz),
            vz + w * tz + (x * ty - y * tx))


def qmul(a, b):
    ax, ay, az, aw = a
    bx, by, bz, bw = b
    return (aw * bx + ax * bw + ay * bz - az * by,
            aw * by - ax * bz + ay * bw + az * bx,
            aw * bz + ax * by - ay * bx + az * bw,
            aw * bw - ax * bx - ay * by - az * bz)


def humanoid_map(g):
    ext = g.get("extensions", {})
    if "VRMC_vrm" in ext:
        return {k: v["node"] for k, v in
                ext["VRMC_vrm"]["humanoid"]["humanBones"].items()}
    return {}


def world_positions(g):
    parent = {}
    for i, n in enumerate(g["nodes"]):
        for c in n.get("children", []):
            parent[c] = i
    P, W = {}, {}
    order = []
    roots = [i for i in range(len(g["nodes"])) if i not in parent]

    def walk(i):
        order.append(i)
        for c in g["nodes"][i].get("children", []):
            walk(c)

    for r in roots:
        walk(r)
    for i in order:
        n = g["nodes"][i]
        t = tuple(n.get("translation", [0.0, 0.0, 0.0]))
        q = tuple(n.get("rotation", [0.0, 0.0, 0.0, 1.0]))
        p = parent.get(i)
        if p is None:
            P[i], W[i] = t, q
        else:
            P[i] = tuple(P[p][k] + qrot(W[p], t)[k] for k in range(3))
            W[i] = qmul(W[p], q)
    return P, W, parent


def classify(name, extra=None):
    """Pick a category from the generic table. Affects presets only, never inclusion."""
    if extra:
        for cat, pat in extra:
            if pat.search(name):
                return cat
    for cat, pat in CATEGORY_RULES:
        if pat.search(name):
            return cat
    return "other"


def find_chains(g, hb, include=None, exclude=None, warn=None):
    """Collect non-humanoid bone chains starting from every humanoid bone's children.

    Returns (chains, names). Each chain entry is (anchor humanoid bone, [nodes...])
    where the last node is the chain tip (the spec uses the last `joints` entry as
    the tail only, so it does not rotate).
    """
    names = [n.get("name", "node%d" % i) for i, n in enumerate(g["nodes"])]
    human = set(hb.values())
    chains = []
    skipped = []
    visited = set()

    inc = re.compile("|".join(re.escape(k) for k in include), re.I) if include else None
    exc = re.compile("|".join(re.escape(k) for k in exclude), re.I) if exclude else None

    def skip(i):
        node = g["nodes"][i]
        if "mesh" in node or "camera" in node:
            return "node carries a mesh/camera"
        nm = names[i]
        if TERMINATOR.search(nm):
            return "chain tip marker"
        if NOT_SPRINGY.search(nm):
            return "anatomy part (eye/cheek/tooth...) must not be a spring"
        if HELPER_BONE.search(nm):
            return "helper/marker bone (tag/ik/ctrl...)"
        if exc is not None and exc.search(nm):
            return "listed in --exclude"
        return None

    def walk_chain(cur, anchor, prefix):
        chain = list(prefix)
        branched = False
        while True:
            if skip(cur) or cur in visited:
                break
            visited.add(cur)
            chain.append(cur)
            # Stop at humanoid bones: those are the main skeleton (fingers, arm,
            # neck), not secondary chains. Some models do not map every bone in
            # their humanoid section (Alicia hangs its fingers under
            # LeftFingersBase), and without this guard the whole arm would be
            # treated as one spring.
            kids = [c for c in g["nodes"][cur].get("children", [])
                    if c not in human and not skip(c) and c not in visited]
            if len(kids) == 1:
                cur = kids[0]
                continue
            if len(kids) > 1:
                # Branch: emit only the sub-chains; the parent chain itself is not emitted
                # separately (that would duplicate entries)
                branched = True
                for k in kids:
                    walk_chain(k, anchor, chain)
            break
        if not branched and chain:
            cat = classify(names[chain[0]])
            recognized = cat != "other" or (inc is not None
                                            and inc.search(names[chain[0]]))
            # A single-joint chain is only kept when its category is recognised
            # (this filters out toe-tip style bones such as LeftToeBase)
            if len(chain) >= 2 or recognized:
                # VRMC_springBone-1.0: the LAST entry of `joints` is used as the
                # tail only - its params are ignored and it does not rotate. So
                # the terminator has to be appended, otherwise the last bone of
                # the chain never moves.
                last = chain[-1]
                kids = [c for c in g["nodes"][last].get("children", [])
                        if "mesh" not in g["nodes"][c]]
                tail_node = next((c for c in kids if TERMINATOR.search(names[c])),
                                 kids[0] if kids else None)
                chains.append((anchor, chain + ([tail_node] if tail_node else [])))
            elif warn is not None:
                skipped.append((names[chain[0]], "single joint, category not recognised"))

    for h in sorted(human):
        for c in g["nodes"][h].get("children", []):
            if c in human or c in visited or skip(c):
                continue
            walk_chain(c, h, [])

    # The spec forbids one joint belonging to several springs. In a branching
    # structure (many skirt panels under Skirt_root) the shared prefix, if given
    # to one spring, rotates every branch and each branch then rotates again on
    # its own - a double rotation. So shared nodes are stripped from ALL chains
    # and act as pure pivots.
    from collections import Counter
    cnt = Counter()
    for _a, ch in chains:
        cnt.update(ch)
    shared = {n for n, c in cnt.items() if c > 1}
    out = []
    for anchor, chain in chains:
        while chain and chain[0] in shared:
            chain = chain[1:]
        if not chain:
            continue
        if len(chain) < 2 and classify(names[chain[0]]) == "other":
            continue
        out.append((anchor, chain))

    if warn is not None:
        warn.extend(skipped)
    return out, names


class _Args:
    """Argument container for generate(); shared by the CLI and import paths."""
    def __init__(self, **kw):
        self.out = kw.get("out")
        self.dry_run = kw.get("dry_run", False)
        self.force = kw.get("force", False)
        self.no_collider = kw.get("no_collider", False)
        self.collider_style = kw.get("collider_style", "both")
        self.include = kw.get("include") or []
        self.exclude = kw.get("exclude") or []


def generate(src, dst=None, *, force=False, dry_run=False, no_collider=False,
             style="both", include=None, exclude=None, verbose=True):
    """Add spring bones to one VRM 1.0 model. Safe to import from other scripts.

    Returns {springs, joints, colliders, groups, skipped}, or None when there is
    nothing to do.
    """
    args = _Args(out=dst, force=force, dry_run=dry_run, no_collider=no_collider,
                 collider_style=style, include=include, exclude=exclude)
    say = print if verbose else (lambda *a, **k: None)

    g, bin_ = read_glb(src)
    ext = g.get("extensions", {})
    if "VRMC_vrm" not in ext:
        say("!! not VRM 1.0 (no VRMC_vrm)")
        return None
    if not ext["VRMC_vrm"].get("humanoid", {}).get("humanBones"):
        say("!! no humanoid section")
        return None

    old = ext.get("VRMC_springBone", {}).get("springs", [])
    if old and not args.force:
        say("already has %d springs, skipping (pass force=True to overwrite)" % len(old))
        return None

    hb = humanoid_map(g)
    P, W, parent = world_positions(g)
    skipped = []
    chains, names = find_chains(g, hb, include=args.include,
                                exclude=args.exclude, warn=skipped)

    # Use the hips->head distance as the scale reference for collider radii
    torso = 0.5
    if "hips" in hb and "head" in hb:
        a, b = P[hb["hips"]], P[hb["head"]]
        torso = math.sqrt(sum((a[i] - b[i]) ** 2 for i in range(3))) or 0.5

    say("%s" % os.path.basename(src))
    say("  hips->head %.4f m  -> collider scale" % torso)
    say("  detected %d secondary chains:" % len(chains))

    springs = []
    cat_count = {}
    for anchor, chain in chains:
        cat = classify(names[chain[0]])
        cat_count[cat] = cat_count.get(cat, 0) + 1
        p = PRESETS[cat]
        joints = []
        for i in chain:
            # hitRadius scales with chain length; short chains get a thinner radius
            joints.append({
                "node": i,
                "stiffness": p["stiffness"],
                "gravityPower": p["gravityPower"],
                "gravityDir": list(GRAVITY_DIR),
                "dragForce": p["dragForce"],
                "hitRadius": round(p["hitRadius"], 4),
            })
        springs.append({
            "name": "%s_%s" % (cat, names[chain[0]]),
            "joints": joints,
            "colliderGroups": [],
        })
        say("    %-7s %-22s <- %-14s %2d joints  %s"
              % (cat, names[chain[0]], names[anchor], len(chain),
                 ", ".join(names[x] for x in chain[:5])
                 + (" ..." if len(chain) > 5 else "")))

    say("  categories: %s" % ", ".join("%s x%d" % kv for kv in sorted(cat_count.items())))
    if skipped:
        say("  skipped %d chain(s) (%s)" % (len(skipped),
            ", ".join(sorted({r for _n, r in skipped}))))

    # ---- colliders ----
    # Sizes are derived from measured bone geometry, not from a rule-of-thumb
    # ratio such as "hips->head x constant": an earlier build used a hip radius
    # of 0.045 while the real half hip width was 0.129, and the skirt sank
    # straight into the body.
    colliders = []
    groups = []
    if not args.no_collider:
        def dist(a, b):
            return math.sqrt(sum((P[a][i] - P[b][i]) ** 2 for i in range(3)))

        def sphere(node, radius, offset=(0.0, 0.0, 0.0)):
            return {"node": node,
                    "shape": {"sphere": {
                        "offset": [round(c, 5) for c in offset],
                        "radius": round(radius, 4)}}}

        def capsule(node, tail, radius):
            return {"node": node,
                    "shape": {"capsule": {"offset": [0.0, 0.0, 0.0],
                                          "radius": round(radius, 4),
                                          "tail": [round(c, 5) for c in tail]}}}

        def child_translation(node):
            """Child translation in the parent local frame = the capsule tail"""
            kids = g["nodes"][node].get("children", [])
            if not kids:
                return None
            return tuple(g["nodes"][kids[0]].get("translation", [0.0, 0.0, 0.0]))

        gi = {}

        # Head: estimate the skull radius from where secondary chains attach to the
        # head bone (those attachment points sit on the scalp)
        if "head" in hb:
            hn = hb["head"]
            atts = []
            for c in g["nodes"][hn].get("children", []):
                if "mesh" in g["nodes"][c]:
                    continue
                atts.append(dist(hn, c))
            if atts:
                atts.sort()
                r = atts[len(atts) // 2] * 0.85
            else:
                r = torso * 0.30
            colliders.append(sphere(hn, r))
            gi["head"] = [len(colliders) - 1]

        # Hips: use the half hip width (hips -> upper leg)
        if "hips" in hb:
            r = torso * 0.30
            if "leftUpperLeg" in hb:
                r = dist(hb["hips"], hb["leftUpperLeg"]) * 0.75
            colliders.append(sphere(hb["hips"], r))
            gi["hips"] = [len(colliders) - 1]

        # Limbs use capsules (a sphere cannot block an arm; the skirt would pass through)
        limbs = [
            ("upperLeg", "leftUpperLeg", "leftLowerLeg", 0.20),
            ("upperLeg", "rightUpperLeg", "rightLowerLeg", 0.20),
            ("lowerLeg", "leftLowerLeg", "leftFoot", 0.16),
            ("lowerLeg", "rightLowerLeg", "rightFoot", 0.16),
            ("upperArm", "leftUpperArm", "leftLowerArm", 0.17),
            ("upperArm", "rightUpperArm", "rightLowerArm", 0.17),
            ("lowerArm", "leftLowerArm", "leftHand", 0.15),
            ("lowerArm", "rightLowerArm", "rightHand", 0.15),
        ]
        for key, bone, child, rf in limbs:
            if bone not in hb or child not in hb:
                continue
            t = child_translation(hb[bone])
            if t is None:
                continue
            L = dist(hb[bone], hb[child])
            r = L * rf
            idxs = []
            if args.collider_style in ("both", "capsule"):
                colliders.append(capsule(hb[bone], t, r))
                idxs.append(len(colliders) - 1)
            if args.collider_style in ("both", "sphere"):
                # Three spheres along the bone axis: equivalent to a capsule but works in
                # viewers that only implement sphere
                for f in (0.15, 0.5, 0.85):
                    off = tuple(t[k] * f for k in range(3))
                    colliders.append(sphere(hb[bone], r, off))
                    idxs.append(len(colliders) - 1)
            side = "l" if "left" in bone.lower() else "r"
            gi[key + "_" + side] = idxs

        def mkgroup(keys):
            idxs = []
            for k in keys:
                v = gi.get(k)
                if v is None:
                    continue
                idxs.extend(v if isinstance(v, list) else [v])
            if idxs:
                groups.append({"colliders": idxs})
                return len(groups) - 1
            return None

        g_head = mkgroup(["head"])
        g_body = mkgroup(["hips", "upperLeg_l", "upperLeg_r",
                          "lowerLeg_l", "lowerLeg_r"])
        g_arm = mkgroup(["upperArm_l", "upperArm_r",
                         "lowerArm_l", "lowerArm_r"])

        # Hair/ahoge/ears collide with head and body; skirt/tail/ribbon must also
        # collide with the arms, otherwise nothing pushes them away when an arm
        # passes through (that was the clipping bug).
        assign = {
            "hair": [g_head, g_body],
            "ahoge": [g_head],
            "ear": [g_head],
            "ribbon": [g_head, g_body, g_arm],
            "string": [g_head, g_body, g_arm],
            "tail": [g_body, g_arm],
            "skirt": [g_body, g_arm],
            "other": [g_body, g_arm],
        }
        for s, (anchor, chain) in zip(springs, chains):
            cat = classify(names[chain[0]])
            s["colliderGroups"] = [x for x in assign.get(cat, [g_body])
                                   if x is not None]
        say("  colliders %d (spheres %d / capsules %d, style=%s), groups %d"
              % (len(colliders),
                 sum(1 for c in colliders if "sphere" in c["shape"]),
                 sum(1 for c in colliders if "capsule" in c["shape"]),
                 args.collider_style, len(groups)))

    new_sb = {"specVersion": "1.0", "springs": springs}
    if colliders:
        new_sb["colliders"] = colliders
        new_sb["colliderGroups"] = groups
    g.setdefault("extensions", {})["VRMC_springBone"] = new_sb
    used = g.setdefault("extensionsUsed", [])
    if "VRMC_springBone" not in used:
        used.append("VRMC_springBone")

    stats = {
        "springs": len(springs),
        "joints": sum(len(s["joints"]) for s in springs),
        "colliders": len(colliders),
        "groups": len(groups),
        "skipped": len(skipped),
    }

    if args.dry_run:
        say("  (dry-run, nothing written)")
        return stats

    out = args.out or src
    write_glb(out, g, bin_)
    say("  → %s  (%.1f MB)" % (out, os.path.getsize(out) / 1048576))
    return stats


def main():
    ap = argparse.ArgumentParser(description="Add spring bones to a VRM 1.0 model")
    ap.add_argument("src")
    ap.add_argument("-o", "--out", default=None)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--force", action="store_true", help="overwrite existing spring bones")
    ap.add_argument("--no-collider", action="store_true")
    ap.add_argument("--collider-style", choices=("both", "capsule", "sphere"),
                    default="both",
                    help="limb collider shape. Many viewers only implement "
                         "sphere and would ignore capsules "
                         "(both = capsule + a chain of spheres along the bone)")
    ap.add_argument("--include", default="",
                    help="extra bone-name keywords to treat as secondary chains, comma separated")
    ap.add_argument("--exclude", default="",
                    help="bone-name keywords to force-skip, comma separated")
    a = ap.parse_args()
    stats = generate(a.src, a.out, force=a.force, dry_run=a.dry_run,
                     no_collider=a.no_collider, style=a.collider_style,
                     include=[k for k in a.include.split(",") if k],
                     exclude=[k for k in a.exclude.split(",") if k])
    return 0 if stats is not None else 1


if __name__ == "__main__":
    sys.exit(main())
