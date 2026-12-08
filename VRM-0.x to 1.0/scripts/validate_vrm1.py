# SPDX-License-Identifier: MIT
"""Validate VRM 1.0 files against the official vrm-c JSON schemas plus the
semantic rules from the specification that JSON Schema cannot express.

    blender is NOT required:
    python validate_vrm1.py [--schema-dir DIR] <file.vrm> ...

Schemas are loaded from the local vrm-c/vrm-specification clone
(default: "vrm-specification" beside this script or in the project root).
"""

from __future__ import annotations

import argparse
import json
import struct
import sys
from pathlib import Path
from urllib.parse import urljoin

import jsonschema


def _default_schema_root() -> Path:
    """Locate the vrm-c spec clone's specification/ folder.

    Checks beside this script and in the project root.
    """
    script_dir = Path(__file__).resolve().parent
    for base in (script_dir, script_dir.parent):
        candidate = base / "vrm-specification" / "specification"
        if candidate.is_dir():
            return candidate
    return script_dir / "vrm-specification" / "specification"


DEFAULT_SCHEMA_ROOT = _default_schema_root()

# Minimal stand-ins for the glTF 2.0 core schemas referenced by the VRM
# schemas but not shipped in the vrm-c repository.
GLTF_STUBS = {
    "glTFProperty.schema.json": {
        "type": "object",
        "properties": {"extensions": {"type": "object"}, "extras": {}},
    },
    "glTFChildOfRootProperty.schema.json": {
        "type": "object",
        "properties": {
            "name": {"type": "string"},
            "extensions": {"type": "object"},
            "extras": {},
        },
    },
    "glTFid.schema.json": {"type": "integer", "minimum": 0},
    "textureInfo.schema.json": {
        "type": "object",
        "properties": {"index": {"type": "integer", "minimum": 0}},
        "required": ["index"],
    },
}

EXTENSION_SCHEMAS = {
    "VRMC_vrm": "VRMC_vrm-1.0/schema/VRMC_vrm.schema.json",
    "VRMC_springBone": "VRMC_springBone-1.0/schema/VRMC_springBone.schema.json",
    "VRMC_materials_mtoon": "VRMC_materials_mtoon-1.0/schema/VRMC_materials_mtoon.schema.json",
}


def read_glb_json(path: Path) -> dict:
    data = path.read_bytes()
    if data[:4] != b"glTF":
        raise ValueError("not a GLB file")
    json_length, json_type = struct.unpack_from("<II", data, 12)
    if json_type != 0x4E4F534A:
        raise ValueError("first GLB chunk is not JSON")
    return json.loads(data[20 : 20 + json_length])


def make_validator(schema_path: Path) -> jsonschema.protocols.Validator:
    schema = json.loads(schema_path.read_text(encoding="utf-8"))
    base_uri = schema_path.parent.as_uri() + "/"
    store = dict(GLTF_STUBS)
    for name, stub in GLTF_STUBS.items():
        store[urljoin(base_uri, name)] = stub
    resolver = jsonschema.RefResolver(
        base_uri=base_uri,
        referrer=schema,
        store=store,
    )
    validator_class = jsonschema.validators.validator_for(schema)
    validator_class.check_schema(schema)
    return validator_class(schema, resolver=resolver)


def build_parent_map(nodes: list) -> dict[int, int]:
    parents: dict[int, int] = {}
    for index, node in enumerate(nodes):
        for child in node.get("children", []):
            parents[child] = index
    return parents


def check_spring_bone_semantics(spring_bone: dict, json_dict: dict) -> list[str]:
    nodes = json_dict.get("nodes", [])
    parent_of = build_parent_map(nodes)
    errors: list[str] = []
    node_to_springs: dict[int, list[int]] = {}

    def is_ancestor_or_self(node_index: int, candidate: int) -> bool:
        seen = set()
        while candidate is not None and candidate not in seen:
            if candidate == node_index:
                return True
            seen.add(candidate)
            candidate = parent_of.get(candidate)
        return False

    for spring_index, spring in enumerate(spring_bone.get("springs", [])):
        joints = spring.get("joints", [])
        for position, joint in enumerate(joints):
            node = joint.get("node")
            node_to_springs.setdefault(node, []).append(spring_index)
            if position and not is_ancestor_or_self(
                joints[position - 1].get("node"), joint.get("node")
            ):
                errors.append(
                    f"springs[{spring_index}].joints[{position}]: node {joints[position - 1].get('node')}"
                    f" is not an ancestor of node {node} (spec: joints[n] must be"
                    " a parent or ancestor of joints[n+1])"
                )

        center = spring.get("center")
        if center is not None and joints:
            first = joints[0].get("node")
            if not is_ancestor_or_self(center, first):
                errors.append(
                    f"springs[{spring_index}].center: node {center} is not the first"
                    f" joint ({first}) or its ancestor"
                )

    for node, spring_indices in sorted(node_to_springs.items()):
        if len(spring_indices) > 1:
            errors.append(
                f"node {node} belongs to multiple springs {spring_indices}"
                " (spec: a SpringJoint must not be duplicated in multiple SpringChains)"
            )
    return errors


def validate_file(path: Path, schema_root: Path) -> tuple[list[str], list[str]]:
    json_dict = read_glb_json(path)
    extensions = json_dict.get("extensions", {})
    schema_errors: list[str] = []
    semantic_errors: list[str] = []

    vrm = extensions.get("VRMC_vrm")
    if not isinstance(vrm, dict):
        raise ValueError("no VRMC_vrm extension; not a VRM 1.0 file")
    if str(vrm.get("specVersion")) != "1.0":
        raise ValueError(f"VRMC_vrm.specVersion is {vrm.get('specVersion')!r}")

    for name, relative_schema in EXTENSION_SCHEMAS.items():
        if name == "VRMC_materials_mtoon":
            instances = [
                material.get("extensions", {}).get(name)
                for material in json_dict.get("materials", [])
            ]
            instances = [instance for instance in instances if instance]
        else:
            instance = extensions.get(name)
            instances = [instance] if instance is not None else []
        if not instances:
            continue
        validator = make_validator(schema_root / relative_schema)
        for position, instance in enumerate(instances):
            for error in validator.iter_errors(instance):
                location = f"{name}[{position}]"
                schema_errors.append(f"{location}: {error.message}")

    spring_bone = extensions.get("VRMC_springBone")
    if isinstance(spring_bone, dict):
        semantic_errors.extend(check_spring_bone_semantics(spring_bone, json_dict))

    return schema_errors, semantic_errors


def main() -> int:
    argv = sys.argv[1:]
    parser = argparse.ArgumentParser(description="Validate VRM 1.0 files.")
    parser.add_argument("inputs", nargs="+")
    parser.add_argument("--schema-dir", default=str(DEFAULT_SCHEMA_ROOT))
    args = parser.parse_args(argv)
    schema_root = Path(args.schema_dir)

    failed = False
    for raw in args.inputs:
        path = Path(raw)
        try:
            schema_errors, semantic_errors = validate_file(path, schema_root)
        except Exception as error:  # noqa: BLE001
            print(f"INVALID {path.name}: {error}")
            failed = True
            continue
        for error in schema_errors + semantic_errors:
            print(f"SCHEMA FAIL {path.name}: {error}")
        if schema_errors or semantic_errors:
            failed = True
            print(f"FAIL {path.name}: {len(schema_errors)} schema,"
                  f" {len(semantic_errors)} semantic error(s)")
        else:
            print(f"PASS {path.name} (official schema + spring bone semantics)")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
