# VRM Ecosystem Support

Two tools that bring existing 3D assets into the VRM ecosystem. This file explains
**why** they exist.

## The short version

VRM is technically the best open answer to portable avatars. But a standard only
becomes infrastructure when tooling exists, and most VRM tooling is built in and
for Japan. Meanwhile a large amount of high-quality character and animation work
is produced elsewhere - including China - in formats that cannot enter the VRM
ecosystem without manual, Blender-heavy rework.

These two projects are bridges across that gap. Neither invents a format; both
target the official specs.

## Why VRM is worth the effort

VRM sits on glTF 2.0 (ISO/IEC 12113:2022) and adds exactly what a humanoid avatar
needs: a named bone rig, defined blend shapes, spring bones for hair and cloth, a
first-person camera convention, and permission metadata that travels with the
file. A conformant viewer can interpret any VRM without rebuilding a character
pipeline.

The trajectory is going the right way:

- **2018** - VRM first released
- **February 2019** - VRM Consortium founded by 13 Japanese companies (pixiv,
  Unity Japan, Dwango, ...)
- **September 2022** - VRM 1.0 released
- **October 2024** - VRM Consortium and the Khronos Group announce work to propose
  VRM capabilities as official glTF extensions, which opens the path to ISO/IEC
  recognition

That last step matters: Khronos/ISO adoption is what turns "a Japanese avatar
format" into long-term infrastructure that users and studios can build on without
betting on a niche.

## Where the gap actually is

Three observations, all checkable:

**1. Demand is global, tooling is not.** pixiv has publicly stated that roughly
**90% of VRoid Studio users are outside Japan**. The people who want VRM are
everywhere; the authoring tools, the documentation culture and most of the
reference implementations are concentrated in one country.

**2. `.vrma` is the newest and least supported piece.** VRM Animation
(`VRMC_vrm_animation-1.0`) solves the "one animation, any avatar" problem - it
stores humanoid-relative motion so a single clip drives any VRM 1.0 model.
It is also the part of the ecosystem with the thinnest tooling. Almost nothing
produces `.vrma` from an existing animation library.

**3. In China the gap is structural, not cosmetic.**

- The 2D VTuber scene runs on Live2D, not VRM
- 3D production is dominated by Unreal Engine and Unity with custom rigs, on top
  of a very large legacy of MMD and XPS assets
- VRM is mostly *consumed*: a creator downloads a `.vrm` and imports it into a
  driving app. Most Chinese-language material about VRM stops at "how do I
  import this file"

The result is a large stock of Chinese-made character and animation work that
technically *could* live in the VRM ecosystem but practically cannot, because the
last mile is manual per-asset work in Blender.

## What these two tools do about it

Both are converters, not new standards. Both validate against the official specs.

The intended consumer is not a commercial engine: it is a **self-built renderer** -
in this case a Rust + wgpu engine - where the asset pipeline is written from
scratch. That is precisely why the output sticks to the published formats instead
of a convenience format: a custom engine only has to implement the spec once, and
it gets every asset produced by these tools for free.

### 1. `UE Anime to FBX` - unlock animation

Unreal Engine animation packs are one of the most abundant sources of
high-quality character motion. They are locked inside `.uasset` binaries behind
the editor.

This tool parses the UE 5 binary format directly - **no Unreal Engine, no FBX
SDK, pure Python** - and emits two things:

- **FBX 7.4 ASCII**, for the general 3D pipeline (Unity, Maya, Blender, UE, or a
  custom engine importer)
- **`.vrma`**, so the same motion can drive any VRM 1.0 avatar

416 animations converted. Every file verified frame by frame against the source
to float32 precision (<= 0.00011 cm), and the `.vrma` output verified to
<= 0.078 deg.

The hard part was not parsing. It was the T-pose: VRM's rotation deltas are
computed relative to a T-pose, so a source rig that is A-posed, splay-legged or
droop-fingered produces systematically wrong results. Getting that right moved
finger accuracy from 25-31 deg of error to 0.6 deg.

### 2. `VRM 0.x -> 1.0 converter` - unlock the model library

There is a large installed base of VRM 0.x models. VRM 1.0 is where the future
is (the Khronos/ISO path, `.vrma` support, cleaner rest-pose semantics), but the
existing migration route is Blender-only and, more importantly, **cannot invent
physics the source never had**. A model whose 0.x file has an empty
`secondaryAnimation` block converts into a perfectly valid VRM 1.0 file whose
tail and skirt are rigid.

This project adds three things on top of the Blender migration:

- **Skeleton audit** - is the rig still valid after conversion, and in what way
  did it change
- **Per-bone diff** - position, direction, roll and bone length, before vs after
- **Automatic spring bone generation** - detect secondary chains and write
  `VRMC_springBone` with colliders, using structural rules and a generic
  vocabulary rather than hardcoded bone names

On five models the conversion preserves geometry exactly (0.000000 m position
error, 0.0 deg direction error). The spring bone generator reproduces the
official Blender output exactly on a model it was never tuned for
(21 springs / 60 joints).

## Previews

The preview pages are diagnostics, not a product: they load a `.vrma` clip, bind it to an
arbitrary VRM 1.0 model and let you scrub the 15 actions that ship with the tool. Bones are
resolved through the VRM humanoid map rather than node names, so any model plays any clip.

| | |
| :---: | :---: |
| ![Karin - Idol pose](View/karin-idol-pose.png) | ![Rusk - Cat paw](View/rusk-cat-paw.png) |
| **Karin** - `Anim_KA_Idle73_IdolPose`, spring bones generated by `gen_springbone.py` | **Rusk** - `Anim_KA_Idle71_CatPose` |
| ![Tipoca - Cheer with skeleton overlay](View/tipoca-cheer-skeleton.png) | ![Dev demo scene](View/devdemo-scene-render.png) |
| **Tipoca** - `Anim_KA_Idle74_Cheer` with the skeleton overlay on | The same assets in a **Rust + wgpu** renderer, not the preview page |

[**vrm-preview-actions.mp4**](View/vrm-preview-actions.mp4) - 21 s capture of the preview page
switching actions on one model (Cheer, Yay, Cat paw).

## Consuming these from a custom engine

The converters emit standard files; the runtime side is yours to write. The
reference use case is a **self-built Rust + wgpu engine**, so here is the minimum
a custom renderer has to implement, in order.

**1. VRM 1.0 model loading** - glTF 2.0 plus the `VRMC_vrm`,
`VRMC_springBone` and `VRMC_materials_mtoon` extensions.

- Read the humanoid bone map from the extension. Do not rely on node names.
- Cache `W` (world rest rotation) and `L` (local rest rotation) per bone. VRM 1.0
  permits non-identity rest rotations - a Blender round-trip changes every roll -
  so a loader that assumes identity will be wrong on some models.

**2. `.vrma` playback** - no skeleton binding at load time; per bone:

```
B.local = L_B * W_B^-1 * N * W_B
```

where `N` is the quaternion track value. `.vrma` rest rotations are always
identity, so `N` is directly usable; a *model's* rest rotations are not.
Scale the hips translation by `modelHeight / animationHeight` if your avatars
differ in size.

If the model lacks an optional humanoid bone, fold the parent's rotation into its
children (`upperChest` -> neck and both shoulders). Skipping it instead makes the
whole torso lean.

**3. Spring bones** - `VRMC_springBone`, per joint: inertia from the previous
frame's tail position, then `stiffness`, `dragForce`, `gravityPower * gravityDir`,
then collide.

- Implement **both** sphere and capsule colliders. Capsules are the easy one to
  skip and the easy one to get wrong; the models here ship both, so a
  sphere-only runtime will let the skirt pass through the arms.
- The last entry of `joints` is the tail only and does not rotate.
- One joint may not belong to two springs.

**4. MToon** - at minimum the lit/shade step, rim, and outline (inverted hull or
post-process). Without MToon the models read as flat grey.

**FBX gotcha**: `RotationOrder 0` is `eEulerXYZ`, which composes as
`Rz * Ry * Rx` (extrinsic). Getting this wrong produces a subtly twisted rig that
looks fine in a T-pose and wrong the moment anything rotates.

## What "helping the ecosystem" means here

1. **Lower the entry cost.** No paid software, no engine install. Pure Python
   plus a static web page.
2. **Do not fork the standard.** Every output targets the official
   `vrm-specification` schemas and is validated against them.
3. **Be verifiable.** Every number quoted in the docs is measured, and the
   measuring scripts ship with the project.
4. **Be generic.** No model-specific hardcoding. When a rule is needed, it is a
   structural rule or a generic vocabulary word, extensible via CLI flags.
5. **Do not touch permissions.** Model licensing metadata is migrated as-is and
   never widened.

## What this is not

- Not a replacement for VRoid Studio, Blender, or UniVRM - it feeds them
- Not a runtime or a viewer product; the preview pages are diagnostics
- Not a licence bypass. VRM permission fields are preserved, not expanded

## If you want to help

The most useful contributions are not code:

- **Report models that convert badly.** A single failing rig is worth more than a
  feature request, because it usually exposes a rule that was too narrow.
- **Extend the vocabulary.** `gen_springbone.py` classifies chains by generic
  words (hair, skirt, ribbon, cloth, ...). Other languages and naming conventions
  are currently missing - Chinese and Japanese bone names in particular.
- **Translate the docs.** The specs are English and Japanese. Chinese-language
  material that goes deeper than "how to import a .vrm" is still rare.
