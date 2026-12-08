# VRM 0.x -> VRM 1.0 batch converter

Converts VRM 0.x models to VRM 1.0 with Blender in the background (requires the
[VRM Add-on for Blender](https://github.com/saturday06/VRM_Addon_for_Blender)),
producing output that conforms to the official
[vrm-c specification](https://github.com/vrm-c/vrm-specification)
(local clone in `vrm-specification/`).

## Why this exists

There is a large installed base of VRM 0.x models and VRM 1.0 is where the future
is (the Khronos/ISO standardisation path, `.vrma` animation, cleaner rest-pose
semantics). But the existing migration route is Blender-only and, more
importantly, **cannot invent physics the source never had**: a model whose 0.x
file has an empty `secondaryAnimation` block converts into a perfectly valid
VRM 1.0 file whose tail, hair and skirt are rigid.

This project keeps the Blender migration but adds the parts it is missing - a
skeleton audit, a per-bone conversion diff, and automatic spring bone generation
that uses structural rules instead of hardcoded bone names.

The wider motivation (why the VRM ecosystem matters and where the gaps are) is
documented in the parent folder's `README.md`.

## Layout

```
VRM0.0 to 1.0/
├── convert.bat          one-click launcher (Windows, Blender path is set inside)
├── webui.bat            one-click local WebUI launcher
├── scripts/
│   ├── vrm0_to_vrm1.py  the converter itself (runs inside Blender)
│   ├── validate_vrm1.py VRM 1.0 validator (no Blender needed)
│   ├── webui.py         local WebUI server (stdlib only)
│   ├── webui.html       WebUI page
│   ├── audit_skeleton.py    skeleton audit (T-pose directions / root rotation / rest rotations)
│   ├── diff_vrm0_vrm1.py    per-bone diff of a conversion (position / direction / roll / length)
│   └── gen_springbone.py    fill in VRMC_springBone for models that have none
├── models/              model files (inputs and outputs side by side; WebUI uploads land here too)
└── vrm-specification/   clone of vrm-c/vrm-specification (reference, validator data source)
```

## Usage

### Option 1: WebUI (recommended)

Double-click `webui.bat` (or run `python scripts\webui.py`); the browser opens
http://127.0.0.1:8765:

1. Drag one or more `.vrm` files onto the page (or click to pick)
2. Optionally change the output suffix (default `_vrm1`)
3. Click **Start** - each file streams live logs; when done it is validated
   against the official schemas and a badge is shown
4. Click **Download** to save; converted files also stay in `models/`
5. **Validate only (VRM 1.0)** converts nothing, it just runs the official schema
   plus semantic checks (useful for checking a VRM 1.0 model downloaded elsewhere)

The server binds 127.0.0.1 only; files never leave the machine. Blender is looked
up via the `BLENDER_EXE` environment variable, then a default Steam install path,
then `C:\Program Files\Blender Foundation`.

### Option 2: command line (convert.bat)

```bat
:: single file (outputs 588677097234375411_vrm1.vrm next to the source)
convert.bat models\588677097234375411.vrm

:: whole folder (non-recursive)
convert.bat models

:: recursive + explicit output directory
convert.bat models -r -o D:\models_vrm1

:: custom output suffix
convert.bat model.vrm -s _1.0

:: also fill in spring bones when the output has none
convert.bat models -r --auto-springbone
```

Or call Blender directly:

```bat
"D:\APP\steam\steamapps\common\Blender\blender.exe" --background --python scripts\vrm0_to_vrm1.py -- [options] <file or dir> ...
```

Options: `-r` recurse; `-o <dir>` output directory (default: next to each source);
`-s <suffix>` output suffix (default `_vrm1`); `--auto-springbone` add
`VRMC_springBone` when the output has none (see below).

### Validation (no Blender, needs `pip install jsonschema`)

```bat
python scripts\validate_vrm1.py models\588677097234375411_vrm1.vrm
python scripts\validate_vrm1.py a.vrm b.vrm          :: batch
python scripts\validate_vrm1.py --schema-dir <spec dir>\specification a.vrm
```

Runs the official JSON Schema (VRMC_vrm / VRMC_springBone / MToon) plus the
spec's semantic rules: spring joint ancestry (`joints[n]` must be a parent or
ancestor of `joints[n+1]`), a joint may not belong to two springs, and `center`
must be the first joint or an ancestor of it. Prints `PASS` or the failing items.

## What the conversion does (per the official migration rules)

- **meta**: title/version/authors/contact/thumbnail copied; `allowedUserName -> avatarPermission`;
  violence/sexual fields become VRM1 booleans; `commercialUssageName` Allow -> `personalProfit`,
  Disallow -> `personalNonProfit`; `licenseName=Redistribution_Prohibited -> allowRedistribution=false`;
  `otherLicenseUrl` copied; `licenseUrl` is written by the add-on as `https://vrm.dev/licenses/1.0/`.
  Fields that VRM 0.x lacks (political/religious use, antisocial use, modification permission)
  keep the spec defaults `false / prohibited` - permissions are never widened silently.
- **expressions** (`blendShapeMaster` -> `expressions`): preset names map automatically
  (`a->aa, i->ih, u->ou, e->ee, o->oh, joy->happy, sorrow->sad, fun->relaxed,
  blink_l/r->blinkLeft/Right, lookup/lookdown/lookleft/lookright->lookUp/...`);
  mouth/blink/look presets are set to `block` against each other as VRM1 recommends;
  unknown presets become custom expressions. Morph binds, material colour binds
  (`_Color/_EmissionColor/_ShadeColor/_RimColor/_MatcapColor`) and UV binds
  (`_MainTex_ST`) are all migrated.
- **firstPerson**: mesh render restriction annotations copied.
- **lookAt**: `offsetFromHeadBone` (head bone local space; equals world y-up when
  the chain rotation cancels out), look-at type, and the four rangeMaps
  (`inputMaxValue=xRange`, `outputScale=yRange`, matching the official examples) are migrated.
- **spring bones** (`secondaryAnimation` -> `VRMC_springBone`): handled by the add-on's
  own migration (collider positions/radii, per-joint stiffness/gravity/drag/hitRadius,
  `center`, collider group references all preserved; springs are split into the chains
  VRM1 requires), then names are cleaned (uuid suffix removed).
- **materials**: converted to `VRMC_materials_mtoon` by the add-on.
- **skeleton**: the humanoid mapping is written in VRM1 form on import and used as is.

## Notes

- Conversion runs headless; the scene is cleared after every file
- Files that are already VRM 1.0 are skipped automatically
- The console prints the per-file result and a validation summary (specVersion,
  expressions, spring joint count, ...)
- Finishes with `done: N converted, M failed`; exit code is 1 if anything failed
- Some VRM 0.x licence fields (e.g. `otherPermissionUrl`) no longer exist in VRM 1.0 and are not migrated
- Conversion is one-shot: do not re-import the output into Blender and export again -
  the add-on's importer rotates the lookAt offset and head collider offset (a known
  quirk of the add-on). The exported VRM file itself is spec-compliant.

---

# Skeleton audit and spring bone filling (diagnostics / repair, **not** a required step)

To be clear about the flow: **conversion is fully automatic; nobody has to run a
diff first.**

`vrm0_to_vrm1.py` (or one click in the WebUI) does the following on its own:

1. Import each file -> migrate meta / expressions / spring bones / materials -> export VRM 1.0
2. **Validate every output immediately** (`verify_output()`): is specVersion 1.0,
   is the VRMC_vrm extension present, are the meta / expression / spring counts sane -
   a failure is reported as a failed file
3. Keep going through the batch and finish with `done: N converted, M failed`

The three scripts below are for **troubleshooting**; normal conversions never need
them. They were written while fixing the Rusk/Karin skeleton and spring bone
problems, and are kept so future anomalies can be located quickly. None of them
needs Blender.

## 1. Skeleton audit (diagnostic)

```bat
python scripts\audit_skeleton.py models\Rusk_vrm1.vrm
```

Reports spec version, humanoid bone count, hips/head/ankle positions, T-pose
segment directions (to judge facing, left/right, whether the arms are horizontal,
whether the legs are straight, whether the toes point to +Z), the palm normal, the
root node rotation, and the number of nodes with a non-identity rest rotation.
Handles both VRM 0.x and 1.0.

## 2. Per-bone conversion diff (diagnostic)

```bat
python scripts\diff_vrm0_vrm1.py models\Rusk.vrm models\Rusk_vrm1.vrm
```

Maps the 0.x rig into the 1.0 frame with the expected 180 deg turn about Y, then
compares bone by bone:

| model | position error | bone-direction error | max roll change |
|---|---|---|---|
| Rusk | 0.000000 m | 0.0 deg | 180 deg |
| Karin | 0.000000 m | 0.0 deg | 180 deg |
| AliciaSolid | 0.000000 m | 0.0 deg | 180 deg |
| 588677097234375411 | 0.000000 m | 0.0 deg | 180 deg |
| Tlipoca_school | 0.000001 m | 0.0 deg | 180 deg |

**Conclusion: geometry is fully preserved** (bone length, bone position and bone
direction all zero-error).

What changes is **roll** (rotation about each bone's own axis): legs 180 deg,
feet 122, toes 90, arms/hands/fingers 120, shoulders 119, thumb 149. That is an
inevitable result of Blender re-deriving bone orientations on export; the look is
unchanged, and the VRM 1.0 retargeting formula uses `W` and `L` (the rest
rotations themselves), so any roll is absorbed and animation is unaffected. Only
old pipelines that apply raw local rotations while assuming an identity rest
rotation will break.

### Two things that look like errors but are not

1. **Thumb bones were renamed by the spec**:
   `0.x ThumbProximal/ThumbIntermediate/ThumbDistal` ->
   `1.0 ThumbMetacarpal/ThumbProximal/ThumbDistal` (meaning shifts down one joint).
   Comparing by name alone reports "thumb off by 2-4 cm, 148 deg apart".
2. **A missing `upperChest` is the source model's own limitation**, not something
   the conversion dropped.

## 3. Spring bone filling (repair; run once when needed)

"Non-native VRM" models such as Rusk and Karin (converted from another format into
0.x and then into 1.0) have an empty `secondaryAnimation.boneGroups` in their 0.x
source, so there is nothing to migrate and the tail / ahoge / twin tails / ears /
ribbons / skirt end up completely rigid.

### Hooked into the conversion (recommended)

```bat
convert.bat models --auto-springbone
```

After a file is exported and validated, `convert_file()` looks at exactly one
thing: **does the output contain `VRMC_springBone.springs`?** If not, it calls
`gen_springbone.generate()`; if yes, it leaves the file alone. The decision is
based on the data itself and is not specific to any model - models that already
carry physics (Alicia / 588 / Tlipoca) are untouched.

### Standalone

```bat
python scripts\gen_springbone.py models\Rusk_vrm1.vrm --dry-run     :: preview
python scripts\gen_springbone.py models\Rusk_vrm1.vrm -o out.vrm    :: write
python scripts\gen_springbone.py in.vrm --include "K1,K2" --exclude "K3"
```

### Detection: no bone name of any model is hard-coded

1. **Structure**: walk non-humanoid child chains down from humanoid bones and stop
   immediately at any humanoid bone (that is the main skeleton). Branches become
   separate chains; a shared prefix bone is stripped and used as a pure pivot (the
   spec forbids one joint belonging to several springs).
2. **Terminators**: `_end` / `.end` / `_tip` / `_nub` / `_leaf` / `_top` (optionally
   with a `.001` suffix) are matched by regex. The spec uses the last `joints` entry
   as the tail only, so the terminator is appended to the end of the list.
3. **Exclusions**: nodes carrying a mesh, generic anatomy words (eye / eyelid /
   pupil / iris / cheek / teeth / tooth / tongue / jaw / brow / lip / nose), and
   generic helper-bone words (tag / locator / dummy / null / marker / helper /
   ctrl / ik / target / socket / attach). All of these are naming conventions
   shared across tools, not names owned by one model.
4. **Categorisation**: a generic word table assigns a category (skirt / ahoge /
   hair / ear / tail / ribbon / cloth / string) that **only picks the parameter
   preset**. A chain with an unrecognised name is still filled as long as it has
   >= 2 joints (using the `other` preset); only single-joint chains with an
   unrecognised name are skipped (those are usually toe-tip style bones).

For naming the table does not cover, use `--include` / `--exclude`; no code change
is needed.

### Generality check

Three models that were **already converted officially** serve as the reference
(none of them was tuned for):

| model | this tool | official conversion (Blender add-on) |
|---|---|---|
| Tlipoca_school | **21 springs / 60 joints** | **21 / 60** - exact match |
| AliciaSolid | 19 / 49 | 18 / 48 (extra `mituami_F`, a single-joint braid) |
| 588677097234375411 | 19 / 49 | 18 / 48 (same) |
| Rusk | 12 / 43 | source had no physics, nothing to compare |
| Karin | 35 / 126 | source had no physics, nothing to compare |

Tlipoca matching exactly shows the rules are generic; the extra chain on Alicia is
genuinely a braid bone, i.e. "the original author did not make it springy, but
doing so is still correct".

### Two spec details that matter

1. **The last entry of `joints` is used as the tail only** (VRMC_springBone-1.0:
   "The SpringJoint at the end is only used as a Tail"). Its params are ignored and
   it does not rotate. Without appending the terminator, the last bone of every
   chain never moves (three-vrm parses with `if (prevSchemaJoint)` and therefore
   builds only N-1 joints).
2. **One joint may not belong to several springs.** In a branching structure (16
   skirt panels under `Skirt_root`) the shared prefix must be stripped from **all**
   chains and used as a pure pivot; otherwise it rotates once, each branch rotates
   again, and the skirt collapses inward from the doubled rotation.

### Colliders

Sizes are derived from measured bone geometry rather than a rule-of-thumb ratio
(Rusk's real half hip width is 0.129 m while the ratio gave 0.045 m - three times
too small, and the skirt sank straight into the body):

- **spheres**: head (median distance from the head bone to the secondary-chain
  attachment points x 0.85), hips (half hip width x 0.75)
- **capsules + sphere chains**: upper arm / forearm / thigh / calf, radius =
  bone length x 0.15-0.20

`--collider-style` controls the limb shape, default `both`:

- `capsule` - spec-compliant and the tightest fit
- `sphere` - three spheres along the bone axis, for viewers that only do spheres
- `both` - write both (spheres and capsule overlap and the union is taken, so the
  result is identical in viewers that support capsules)

**Why `both`**: the spec has both sphere and capsule, but many viewers only
implement sphere. Given capsules alone they drop them, the arm stops being a
collider, and the skirt passes through again. Unity/UniVRM and most engine-side
VRM runtimes support both, so this only bites web previewers.

Current output: 34 colliders = 26 spheres + 8 capsules, in 3 groups
(head / body / arms).

### Using it as a library

```python
import gen_springbone
stats = gen_springbone.generate("in.vrm", "out.vrm", style="both")
# -> {'springs': 35, 'joints': 126, 'colliders': 34, 'groups': 3, 'skipped': 0}
```
