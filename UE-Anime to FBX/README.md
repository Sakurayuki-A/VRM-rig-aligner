# UE Anime to FBX - UE animation -> FBX / VRMA

Parses the skeletal animations out of a UE 5.0 asset pack and exports them as
FBX 7.4 ASCII and VRM Animation (.vrma), plus a live web preview.

**No Unreal Engine and no FBX SDK required.** Everything is pure Python: read the
binary, write the text.

## Why this exists

Unreal Engine animation packs are one of the most abundant sources of
high-quality character motion, and they are locked inside `.uasset` binaries
behind the editor. Meanwhile the VRM ecosystem - the only open, glTF-based,
ISO-bound path for portable humanoid avatars - has almost no tooling that
produces `.vrma` animation from an existing library.

This tool is the bridge: read the UE binary directly, emit FBX for the general
3D pipeline and `.vrma` for VRM 1.0 avatars. No engine, no SDK, pure Python.

The wider motivation (why the VRM ecosystem matters and where the gaps are) is
documented in the parent folder's `README.md`.

## Layout

```
UE Anime to FBX/
├── Tools/                     converters and validators (pure Python, no dependencies)
│   ├── uasset.py              UE5 .uasset parser (summary / name table / properties / export table)
│   ├── ueanim.py              read USkeleton rest pose + AnimDataModel keyframes
│   ├── fbx.py                 FBX 7.4 ASCII writer (skeleton + animation)
│   ├── vrm.py                 VRM Animation 1.0 writer (T-pose / normalised rotation)
│   ├── anim2fbx.py            CLI: UE animation -> FBX
│   ├── anim2vrma.py           CLI: UE animation -> VRMA
│   ├── check_all.py           dump expected world positions per frame for node-side comparison
│   ├── check_vrm.py           apply a .vrma to a given VRM using the spec formula and verify
│   ├── check_fingers.py       per-finger audit (mapping order / base offset / direction)
│   ├── validate.py            decode the FBX back to world positions and diff against the source
│   └── validate_vrma.py       VRMA structure + pose fidelity checks
├── FBX_All/                   all 416 FBX files + manifest.csv (675 MB, 0.5s-18.3s)
├── FBX_Export/               curated 15 FBX files (7 common + 8 KAWAII) + README.txt
├── VRMA_Export/              15 .vrma files (52 bones) + README.txt
├── models/                   VRM models used by the preview (Rusk / Karin / Tlipoca)
├── preview.html              main demo: load a VRM, play a .vrma, optionally overlay the FBX skeleton
└── preview_fbx.html          skeleton-only view (loads FBX only, no VRM)
```

## Running it

### Preview demo

Browsers refuse to read local files over `file://`, so serve the folder:

```bat
cd "<this folder>"
python -m http.server 8777
```

Then open <http://127.0.0.1:8777/preview.html>

Controls: pick a model from the dropdown, click an action or press `left` / `right`,
`space` to play/pause, `B` to overlay the FBX skeleton, drag to orbit, `F` to toggle follow.

### Re-converting animations

The source animations are not in this folder; point `--skeleton` at the original
asset pack:

```bat
:: single file
python Tools\anim2fbx.py "<source>\Anim_KA_Walk01.uasset" -o FBX_Export --flat ^
  --skeleton "<source>\..\Demo\Characters\Mannequins\Meshes\SK_Mannequin.uasset"

:: whole directory
python Tools\anim2fbx.py "<animation dir>" -o FBX_Export --flat ^
  --skeleton "<skeleton path>"

:: VRMA (same arguments, different script)
python Tools\anim2vrma.py "<animation dir>" -o VRMA_Export --flat --skeleton "<skeleton path>"
```

### Validating

```bat
:: VRMA structure and pose fidelity
python Tools\validate_vrma.py VRMA_Export\Anim_KA_Walk01.vrma <anim.uasset> <skeleton.uasset>

:: apply to a concrete VRM model, recompute with the spec formula and compare
python Tools\check_vrm.py models\Rusk_vrm1.vrm VRMA_Export\Anim_KA_Walk01.vrma <anim.uasset> <skeleton.uasset>

:: per-finger mapping audit
python Tools\check_fingers.py models\Rusk_vrm1.vrm VRMA_Export\Anim_KA_Walk01.vrma <anim.uasset> <skeleton.uasset>
```

## Measured accuracy

| item | result |
|---|---|
| 15 curated FBX, per frame per bone world position | error <= 0.00011 cm (float32 limit) |
| all 416 FBX, load check | 416/416 pass, 161 bones, 164-166 tracks |
| 4 sampled files (incl. the 551-frame longest) per-frame diff | error <= 0.000094 cm |
| 15 VRMA rotation fidelity | deviation <= 0.078 deg |
| finger first segment direction | 0.3 - 1.2 deg |
| finger whole direction | 0.3 - 1.8 deg |
| world rotation delta after applying to a VRM model | 0.0000 deg |

## Implementation notes (the traps that were hit)

**Coordinate frames**: the source skeleton is not in the standard UE orientation -
it faces +Y with its left side at +X. So the mapping is not hard-coded;
`vrm.detect_axes()` measures up/left/forward from the clavicles and toes and builds
the matrix from them.

- FBX / glTF / VRM all agree: +Y up, +Z forward, **+X is the character's left**
  (the glTF spec literally says "-X right")
- mapping matrix = `[left, up, forward]`, which for this pack is `(x,y,z) -> (x,z,y)`
- rotations use `R' = M.R.M^T`; det = -1 is the unavoidable result of mapping a
  left-handed frame onto a right-handed one, not a mirror

**FBX ASCII format** (hard requirements of three.js / FBXLoader):

- arrays must carry the `a:` label: `KeyTime: *41 { a: 0,1539,... }`
- when a long array wraps, continuation lines must start at **column 0** (no
  leading tab) and end with a comma
- an AnimationCurveNode must be connected (`OO`) to the AnimationLayer, otherwise
  the track count is zero

**The VRMA T-pose has to be reshaped to match the VRM spec**, otherwise the
rotation deltas are systematically off:

| part | as UE has it | reshaped to | spec |
|---|---|---|---|
| arms | A-pose, 55 deg down | horizontal along +-X | definitions 1.4 / 1.6 |
| legs | splayed 3.2 deg | perfectly vertical | definition 1.1 |
| fingers | drooping 25 deg | along +-X | definition 1.7 |
| palm | tilted 11 deg | exactly facing down | definition 1.6 |

Without those four the measured error was: foot separation 20 cm -> 7 cm, whole
hand 25-31 deg too high, metacarpals tipped up with the thumb 30 deg off.

**Normalised rotation formula** (VRMC_vrm_animation-1.0):

```
N = W * L^-1 * A * W^-1      W = world rest rotation, L = local rest rotation
```

The implementation uses the world-space delta `D = W_anim * W_tp^-1` with
`N = D[parent]^-1 * D[bone]`, which is algebraically equivalent and additionally
handles skipped intermediate bones automatically (spine_02/04, neck_02, the
metacarpals of each finger).

**three-vrm integration**:

- `createVRMAnimationClip` skips optional bones the model lacks instead of folding
  them as the spec requires. When a model has no `upperChest`, its rotation must be
  premultiplied into neck and both shoulders (`foldMissingBones`)
- do **not** set `action.paused = true` if you want to drive time externally -
  it makes `mixer.setTime()` a no-op

## Documentation

- `FBX_Export/README.txt` - the 15 actions, coordinate frames, import hints
- `VRMA_Export/README.txt` - spec details, formulas, what was verified, usage

## Related project

The sibling **VRM 0.x -> 1.0 converter** project - conversion, skeleton audit and spring bone generation
