# SPDX-License-Identifier: MIT
"""VRM 0.x -> VRM 1.0 converter, driven by "VRM Add-on for Blender".

Runs inside Blender (headless):

    blender --background --python vrm0_to_vrm1.py -- [options] <file.vrm | dir> ...

Requires the VRM add-on (bl_ext.blender_org.vrm) to be installed. The add-on
imports VRM 0.x into its VRM0 property groups; this script transfers that data
into the add-on's VRM1 property groups (meta, expressions, first person,
lookAt, spring bones), switches the armature's spec version to 1.0 and exports
with the add-on's VRM1 exporter.
"""

from __future__ import annotations

import argparse
import json
import re
import struct
import sys
from pathlib import Path

import bpy

# make the pure-python helpers in this directory (gen_springbone, ...) importable
_SCRIPT_DIR = str(Path(__file__).resolve().parent)
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)

# ---------------------------------------------------------------------------
# Constants / mapping tables
# ---------------------------------------------------------------------------

VRM_ADDON_CANDIDATES = (
    "bl_ext.blender_org.vrm",
    "bl_ext.user_default.vrm",
    "io_scene_vrm",
)
GLTF_ADDON_CANDIDATES = (
    "io_scene_gltf2",
    "bl_ext.blender_org.gltf2",
    "bl_ext.user_default.io_scene_gltf2",
)

# VRM 0.x blendshape preset name -> add-on VRM1 preset property name.
PRESET_MAP = {
    "a": "aa",
    "i": "ih",
    "u": "ou",
    "e": "ee",
    "o": "oh",
    "blink": "blink",
    "joy": "happy",
    "angry": "angry",
    "sorrow": "sad",
    "fun": "relaxed",
    "lookUp": "look_up",
    "lookup": "look_up",
    "lookdown": "look_down",
    "lookleft": "look_left",
    "lookright": "look_right",
    "lookDown": "look_down",
    "lookLeft": "look_left",
    "lookRight": "look_right",
    "blink_l": "blink_left",
    "blink_r": "blink_right",
    "neutral": "neutral",
}
BLINK_PRESETS = {"blink", "blink_left", "blink_right"}
LOOK_PRESETS = {"look_up", "look_down", "look_left", "look_right"}
MOUTH_PRESETS = {"aa", "ih", "ou", "ee", "oh"}

# VRM 0.x firstPersonFlag -> VRM 1.0 mesh annotation type.
FIRST_PERSON_FLAG_MAP = {
    "Auto": "auto",
    "FirstPersonOnly": "firstPersonOnly",
    "ThirdPersonOnly": "thirdPersonOnly",
    "Both": "both",
}

# VRM 0.x allowedUserName -> VRM 1.0 avatarPermission.
AVATAR_PERMISSION_MAP = {
    "Everyone": "everyone",
    "ExplicitlyLicensedPerson": "onlySeparatelyLicensedPerson",
    "OnlyAuthor": "onlyAuthor",
}

# VRM 0.x material bind propertyName -> VRM 1.0 materialColorBind type.
MATERIAL_COLOR_TYPE_MAP = {
    "_Color": "color",
    "_EmissionColor": "emissionColor",
    "_ShadeColor": "shadeColor",
    "_RimColor": "rimColor",
    "_MatcapColor": "matcapColor",
}


def _log(message: str) -> None:
    print(f"[vrm0->vrm1] {message}", flush=True)


# ---------------------------------------------------------------------------
# Add-on management
# ---------------------------------------------------------------------------


def _vrm_ops_available() -> bool:
    return hasattr(bpy.ops.import_scene, "vrm")


def _gltf_ops_available() -> bool:
    return "gltf" in dir(bpy.ops.export_scene)


def _enable_until_available(module_candidates: tuple[str, ...], check) -> bool:
    for module in module_candidates:
        try:
            bpy.ops.preferences.addon_enable(module=module)
        except Exception:
            continue
        if check():
            return True
    return False


def ensure_addons() -> None:
    if not _vrm_ops_available() and not _enable_until_available(
        VRM_ADDON_CANDIDATES, _vrm_ops_available
    ):
        # Last resort: scan every installed module for the VRM add-on.
        import addon_utils

        for module in addon_utils.modules(refresh=True):
            name = module.__name__
            if not name.endswith("vrm"):
                continue
            try:
                bpy.ops.preferences.addon_enable(module=name)
            except Exception:
                continue
            if _vrm_ops_available():
                break
    if not _vrm_ops_available():
        raise RuntimeError(
            "VRM add-on not found. Install 'VRM Add-on for Blender' first."
        )
    if not _gltf_ops_available() and not _enable_until_available(
        GLTF_ADDON_CANDIDATES, _gltf_ops_available
    ):
        raise RuntimeError("glTF 2.0 add-on is not enabled; VRM export needs it.")


# ---------------------------------------------------------------------------
# glTF/VRM inspection helpers
# ---------------------------------------------------------------------------


def read_glb_json(path: Path) -> dict:
    data = path.read_bytes()
    if data[:4] != b"glTF":
        raise ValueError("not a glTF binary (GLB) file")
    json_length, json_type = struct.unpack_from("<II", data, 12)
    if json_type != 0x4E4F534A:  # "JSON"
        raise ValueError("first GLB chunk is not JSON")
    return json.loads(data[20 : 20 + json_length])


def detect_vrm_spec_version(path: Path) -> str | None:
    try:
        json_dict = read_glb_json(path)
    except Exception:
        return None
    extensions = json_dict.get("extensions", {})
    vrm1 = extensions.get("VRMC_vrm")
    if isinstance(vrm1, dict):
        return str(vrm1.get("specVersion", "1.0"))
    if "VRM" in extensions:
        return "0.x"
    return None


# ---------------------------------------------------------------------------
# Conversion
# ---------------------------------------------------------------------------


def _split_authors(raw: str) -> list[str]:
    authors: list[str] = []
    for chunk in str(raw).splitlines():
        chunk = chunk.strip()
        if chunk and chunk not in authors:
            authors.append(chunk)
    return authors


def convert_meta(vrm0, meta) -> None:
    """VRM 0.x meta -> VRM 1.0 meta (mirrors UniVRM's migration rules)."""
    meta.vrm_name = vrm0.meta.title
    meta.version = vrm0.meta.version

    meta.authors.clear()
    for author in _split_authors(vrm0.meta.author):
        meta.authors.add().value = author

    meta.contact_information = vrm0.meta.contact_information
    meta.references.clear()
    reference = vrm0.meta.reference.strip()
    if reference:
        meta.references.add().value = reference
    meta.thumbnail_image = vrm0.meta.texture
    thumbnail = meta.thumbnail_image
    if thumbnail is not None and thumbnail.size[0] != thumbnail.size[1]:
        _log(
            f"  ! VRM 1.0 expects a square thumbnail; '{thumbnail.name}' is"
            f" {thumbnail.size[0]}x{thumbnail.size[1]}"
        )

    meta.avatar_permission = AVATAR_PERMISSION_MAP.get(
        vrm0.meta.allowed_user_name, "onlyAuthor"
    )
    meta.allow_excessively_violent_usage = vrm0.meta.violent_ussage_name == "Allow"
    meta.allow_excessively_sexual_usage = vrm0.meta.sexual_ussage_name == "Allow"
    meta.commercial_usage = (
        "personalProfit"
        if vrm0.meta.commercial_ussage_name == "Allow"
        else "personalNonProfit"
    )
    # VRM 0.x has no equivalent; keep the VRM 1.0 spec defaults (false /
    # prohibited) instead of granting permissions the original never granted.
    meta.allow_political_or_religious_usage = False
    meta.allow_antisocial_or_hate_usage = False
    meta.credit_notation = "required"
    meta.modification = "prohibited"
    meta.allow_redistribution = vrm0.meta.license_name != "Redistribution_Prohibited"
    meta.other_license_url = vrm0.meta.other_license_url


def fill_expression(target, group) -> None:
    """Copy one VRM 0.x blendShapeGroup into a VRM 1.0 expression."""
    target.is_binary = group.is_binary

    for bind in group.binds:
        if not bind.mesh or not bind.mesh.mesh_object_name:
            continue
        morph_bind = target.morph_target_binds.add()
        morph_bind.node.mesh_object_name = bind.mesh.mesh_object_name
        morph_bind.index = bind.index
        morph_bind.weight = min(max(bind.weight, 0.0), 1.0)

    for material_value in group.material_values:
        material = material_value.material
        if not material or not material.name:
            continue
        property_name = material_value.property_name
        values = [item.value for item in material_value.target_value]
        values = (values + [0.0] * 4)[:4]

        if property_name == "_MainTex_ST":
            texture_bind = target.texture_transform_binds.add()
            texture_bind.material = material
            texture_bind.scale = (values[0], values[1])
            texture_bind.offset = (values[2], values[3])
            continue

        color_type = MATERIAL_COLOR_TYPE_MAP.get(property_name)
        if color_type is None:
            _log(
                f"  ! skipping unsupported material bind '{property_name}'"
                f" on material '{material.name}'"
            )
            continue
        color_bind = target.material_color_binds.add()
        color_bind.material = material
        color_bind.type = color_type
        color_bind.target_value = values


def convert_expressions(vrm0, expressions) -> int:
    """VRM 0.x blendShapeMaster -> VRM 1.0 expressions. Returns count."""
    converted = 0
    used_presets: set[str] = set()

    # The add-on's auto expression assignment may already have added binds
    # while importing (it pattern-matches shape key names). Wipe them so the
    # faithful VRM 0.x data below is the only source of truth.
    for expression in expressions.all_name_to_expression_dict().values():
        expression.morph_target_binds.clear()
        expression.material_color_binds.clear()
        expression.texture_transform_binds.clear()
    expressions.custom.clear()

    for group in vrm0.blend_shape_master.blend_shape_groups:
        preset = group.preset_name
        vrm1_preset = PRESET_MAP.get(preset)
        if vrm1_preset and vrm1_preset not in used_presets:
            target = getattr(expressions.preset, vrm1_preset)
            used_presets.add(vrm1_preset)
        else:
            target = expressions.custom.add()
            custom_name = group.name.strip() or f"custom{len(expressions.custom) + 1}"
            target.custom_name = custom_name
            try:
                target.name = custom_name
            except Exception:
                pass
        fill_expression(target, group)
        converted += 1

    # VRM 1.0 recommends preset expressions block each other's categories
    # (UniVRM's migration does the same).
    for preset_name in used_presets:
        expression = getattr(expressions.preset, preset_name)
        if preset_name in BLINK_PRESETS:
            expression.override_blink = "block"
        elif preset_name in LOOK_PRESETS:
            expression.override_look_at = "block"
        elif preset_name in MOUTH_PRESETS:
            expression.override_mouth = "block"

    try:
        expressions.fill_missing_expression_names()
    except Exception:
        pass

    return converted


def convert_first_person_and_look_at(vrm0, vrm1) -> None:
    first_person0 = vrm0.first_person
    first_person1 = vrm1.first_person

    for annotation in first_person0.mesh_annotations:
        mesh_annotation = first_person1.mesh_annotations.add()
        mesh_annotation.node.mesh_object_name = annotation.mesh.mesh_object_name
        mesh_annotation.type = FIRST_PERSON_FLAG_MAP.get(
            annotation.first_person_flag, "auto"
        )

    look_at = vrm1.look_at
    offset = first_person0.first_person_bone_offset
    # VRM 1.0 defines offsetFromHeadBone in the head node's local space. When
    # the head's rest rotation cancels out along the chain (typical for VRM
    # models) this equals a world-axis y-up offset, which is what the VRM 0.x
    # firstPersonBoneOffset stores (after its y-up -> Blender z-up swap).
    # The add-on exporter writes the property verbatim, so convert z-up -> y-up.
    look_at.offset_from_head_bone = (offset[0], offset[2], -offset[1])
    look_at.type = {
        "Bone": "bone",
        "BlendShape": "expression",
    }.get(first_person0.look_at_type_name, "bone")

    for degree_map, range_map in (
        (first_person0.look_at_horizontal_inner, look_at.range_map_horizontal_inner),
        (first_person0.look_at_horizontal_outer, look_at.range_map_horizontal_outer),
        (first_person0.look_at_vertical_down, look_at.range_map_vertical_down),
        (first_person0.look_at_vertical_up, look_at.range_map_vertical_up),
    ):
        x_range = float(degree_map.x_range)
        y_range = float(degree_map.y_range)
        if x_range <= 1e-6:
            continue  # no data in the source file; keep VRM1 defaults
        range_map.input_max_value = x_range
        # VRM 1.0 outputScale is the value reached at inputMaxValue (degrees
        # for bone lookAt, weight for expression lookAt) — same role as the
        # VRM 0.x degreeMap yRange.
        range_map.output_scale = y_range


def _clean_spring_bone_names(spring_bone1) -> None:
    """Give springs and collider groups clean, spec-friendly names.

    The add-on's auto assignment names entries after the source bone plus a
    hex uuid (e.g. "Hips-<uuid>"); strip the uuid suffix.
    """
    uuid_suffix = re.compile(r"^(?P<base>.+)-[0-9a-f]{32}$")
    seen_names: set[str] = set()
    for fallback, entries in (
        ("ColliderGroup", spring_bone1.collider_groups),
        ("Spring", spring_bone1.springs),
    ):
        for index, entry in enumerate(entries):
            match = uuid_suffix.match(entry.vrm_name or "")
            base = match.group("base") if match else (entry.vrm_name or "").strip()
            if not base:
                base = f"{fallback}{index + 1}"
            if base in seen_names:
                base = f"{base}{index + 1}"
            entry.vrm_name = base
            seen_names.add(base)


def convert_spring_bones(context, armature, extension) -> tuple[int, int, int]:
    """Ensure VRMC_springBone data exists for the imported VRM 0.x model.

    Importing a VRM 0.x file makes the add-on copy its secondaryAnimation into
    the VRM1 spring bone structures automatically (collider offsets/radii and
    per-joint stiffness/gravity/drag are preserved; springs are split per bone
    chain as VRM 1.0 expects). If that did not happen (older add-on versions),
    invoke the add-on's own operator instead of hand-rolling the conversion.
    """
    spring_bone1 = extension.spring_bone1
    if not (spring_bone1.colliders or spring_bone1.springs):
        try:
            bpy.ops.vrm.assign_spring_bone1_automatically(
                "EXEC_DEFAULT", armature_object_name=armature.name
            )
        except Exception as error:  # noqa: BLE001
            _log(f"  ! automatic spring bone assignment failed: {error}")

    _clean_spring_bone_names(spring_bone1)

    return (
        len(spring_bone1.collider_groups),
        len(spring_bone1.colliders),
        len(spring_bone1.springs),
    )


def convert_armature(armature, context) -> dict:
    armature_data = armature.data
    extension = armature_data.vrm_addon_extension
    vrm0 = extension.vrm0
    vrm1 = extension.vrm1

    convert_meta(vrm0, vrm1.meta)
    expression_count = convert_expressions(vrm0, vrm1.expressions)
    convert_first_person_and_look_at(vrm0, vrm1)
    collider_groups, colliders, springs = convert_spring_bones(
        context, armature, extension
    )

    # Prevent the add-on from auto-filling (and possibly overwriting) the data
    # we just transferred.
    try:
        vrm1.humanoid.human_bones.initial_automatic_bone_assignment = False
        vrm1.expressions.initial_automatic_expression_assignment = False
        extension.spring_bone1.initial_automatic_spring_bone_assignment = False
    except Exception:
        pass

    extension.spec_version = extension.SPEC_VERSION_VRM1

    return {
        "expressions": expression_count,
        "collider_groups": collider_groups,
        "colliders": colliders,
        "springs": springs,
        "mesh_annotations": len(vrm1.first_person.mesh_annotations),
    }


# ---------------------------------------------------------------------------
# Per-file pipeline
# ---------------------------------------------------------------------------


def find_vrm_armature() -> bpy.types.Object:
    candidates = [obj for obj in bpy.data.objects if obj.type == "ARMATURE"]
    if not candidates:
        raise RuntimeError("no armature found after import")
    for armature in candidates:
        try:
            extension = armature.data.vrm_addon_extension
        except AttributeError:
            continue
        if extension.vrm0.meta.title or len(extension.vrm0.humanoid.human_bones):
            return armature
    return candidates[0]


def reset_scene() -> None:
    try:
        bpy.ops.wm.read_homefile(use_empty=True)
    except Exception:
        for mesh in list(bpy.data.meshes):
            bpy.data.meshes.remove(mesh)
        for armature in list(bpy.data.armatures):
            bpy.data.armatures.remove(armature)
        for block in list(bpy.data.objects):
            bpy.data.objects.remove(block)


def convert_file(source: Path, output: Path, auto_springbone: bool = False) -> dict:
    _log(f"converting: {source}")
    reset_scene()
    ensure_addons()

    spec = detect_vrm_spec_version(source)
    if spec is not None and not spec.startswith("0"):
        raise RuntimeError(f"input is already VRM {spec}; nothing to convert")

    result = bpy.ops.import_scene.vrm(filepath=str(source))
    if result != {"FINISHED"}:
        raise RuntimeError(f"import failed: {result}")

    armature = find_vrm_armature()
    summary = convert_armature(armature, bpy.context)

    output.parent.mkdir(parents=True, exist_ok=True)
    export_result = bpy.ops.export_scene.vrm(
        filepath=str(output),
        armature_object_name=armature.name,
        use_addon_preferences=False,
        export_invisibles=True,
        export_only_selections=False,
        ignore_warning=True,
    )
    if export_result != {"FINISHED"}:
        raise RuntimeError(f"export failed: {export_result}")
    if not output.is_file():
        raise RuntimeError("export produced no file")

    verification = verify_output(output)

    # Models whose source had no physics (empty secondaryAnimation) come out
    # rigid. Fill in spring bones on demand. The decision is based purely on
    # whether the OUTPUT has springs - nothing model-specific.
    if auto_springbone:
        filled = fill_spring_bones_if_missing(output)
        if filled is not None:
            verification["springBonesFilled"] = filled

    summary["verification"] = verification
    return summary


def fill_spring_bones_if_missing(path: Path) -> dict | None:
    """Add spring bones when the output has none. Returns None if already present."""
    json_dict = read_glb_json(path)
    springs = (
        json_dict.get("extensions", {})
        .get("VRMC_springBone", {})
        .get("springs", [])
    )
    if springs:
        return None
    try:
        import gen_springbone
    except Exception as error:  # noqa: BLE001
        _log(f"    WARNING: cannot import gen_springbone, skipping spring bones: {error}")
        return None
    stats = gen_springbone.generate(str(path), force=True, verbose=False)
    if stats:
        _log(
            "    springbone: added %d springs / %d joints / %d colliders"
            % (stats["springs"], stats["joints"], stats["colliders"])
        )
    return stats


def verify_output(path: Path) -> dict:
    json_dict = read_glb_json(path)
    extensions = json_dict.get("extensions", {})
    vrm1 = extensions.get("VRMC_vrm")
    if not isinstance(vrm1, dict):
        raise RuntimeError("exported file has no VRMC_vrm extension")
    if str(vrm1.get("specVersion")) != "1.0":
        raise RuntimeError(f"specVersion is {vrm1.get('specVersion')!r}, expected 1.0")

    meta = vrm1.get("meta", {})
    expressions = vrm1.get("expressions", {})
    preset = expressions.get("preset", {})
    custom = expressions.get("custom", {})
    spring_bone = extensions.get("VRMC_springBone", {})
    springs = spring_bone.get("springs", [])
    joints = sum(len(spring.get("joints", [])) for spring in springs)
    colliders = sum(
        len(group.get("colliders", []))
        for group in spring_bone.get("colliderGroups", [])
    )
    humanoid_bones = len(
        vrm1.get("humanoid", {}).get("humanBones", [])
    )
    mtoon_count = sum(
        1
        for material in json_dict.get("materials", [])
        if "VRMC_materials_mtoon" in material.get("extensions", {})
    )

    return {
        "specVersion": vrm1.get("specVersion"),
        "title": meta.get("name") or meta.get("title"),
        "authors": meta.get("authors", []),
        "avatarPermission": meta.get("avatarPermission"),
        "humanoidBones": humanoid_bones,
        "presetExpressions": {
            name: len(expression.get("morphTargetBinds", []))
            for name, expression in preset.items()
            if expression.get("morphTargetBinds")
        },
        "customExpressions": list(custom.keys()),
        "springJoints": joints,
        "springColliders": colliders,
        "mtoonMaterials": mtoon_count,
        "extensionsUsed": json_dict.get("extensionsUsed", []),
    }


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Convert VRM 0.x models to VRM 1.0 using VRM Add-on for Blender."
    )
    parser.add_argument("inputs", nargs="+", help=".vrm files and/or directories")
    parser.add_argument(
        "-r", "--recursive", action="store_true", help="recurse into directories"
    )
    parser.add_argument(
        "-o",
        "--output-dir",
        default="",
        help="directory for converted files (default: next to each source)",
    )
    parser.add_argument(
        "-s",
        "--suffix",
        default="_vrm1",
        help="filename suffix for converted files (default: _vrm1)",
    )
    parser.add_argument(
        "--auto-springbone",
        action="store_true",
        help="add VRMC_springBone when the output has none"
             " (for models whose source had empty secondaryAnimation; models with springs are untouched)",
    )
    return parser.parse_args(argv)


def collect_inputs(inputs: list[str], recursive: bool) -> list[Path]:
    files: list[Path] = []
    for raw in inputs:
        path = Path(raw)
        if path.is_dir():
            pattern = "**/*.vrm" if recursive else "*.vrm"
            files.extend(sorted(path.glob(pattern)))
        elif path.is_file():
            files.append(path)
        else:
            _log(f"WARNING: no such file or directory: {path}")

    unique: list[Path] = []
    seen: set[Path] = set()
    for path in files:
        resolved = path.resolve()
        if resolved not in seen:
            seen.add(resolved)
            unique.append(resolved)
    return unique


def main() -> int:
    argv = sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else []
    args = parse_args(argv)

    files = collect_inputs(args.inputs, args.recursive)
    if not files:
        _log("no input files")
        return 1

    output_dir = Path(args.output_dir) if args.output_dir else None
    successes = 0
    failures: list[tuple[Path, str]] = []

    for source in files:
        try:
            target_dir = output_dir or source.parent
            output = target_dir / f"{source.stem}{args.suffix}.vrm"
            summary = convert_file(source, output, args.auto_springbone)
            successes += 1
            _log(f"OK: {output}")
            _log(f"    {json.dumps(summary['verification'], ensure_ascii=False)}")
        except Exception as error:  # noqa: BLE001 - keep batch going
            failures.append((source, str(error)))
            _log(f"FAILED: {source}")
            _log(f"    {error}")

    _log(f"done: {successes} converted, {len(failures)} failed")
    for source, error in failures:
        _log(f"  FAILED {source.name}: {error}")
    return 0 if not failures else 1


if __name__ == "__main__":
    sys.exit(main())
