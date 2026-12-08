"""
uasset.py - a minimal but complete read-only UE5 .uasset parser

Binary layout follows the UE5 source (UE6 == UE5 here):
  Engine/Source/Runtime/CoreUObject/Private/UObject/PackageFileSummary.cpp
  Engine/Source/Runtime/CoreUObject/Private/UObject/ObjectResource.cpp
  Engine/Source/Runtime/CoreUObject/Private/UObject/PropertyTag.cpp
  Engine/Source/Runtime/Core/Public/UObject/ObjectVersion.h

UE5 only (FileVersionUE5 >= 1000). The target assets here are UE5.0 (1004).
"""

import struct

PACKAGE_FILE_TAG = 0x9E2A83C1

# key EUnrealEngineObjectCurrentVersion milestones
V_INITIAL_VERSION = 1000
V_NAMES_REFERENCED_FROM_EXPORT_DATA = 1001
V_PAYLOAD_TOC = 1002
V_OPTIONAL_RESOURCES = 1003
V_LARGE_WORLD_COORDINATES = 1004
V_REMOVE_OBJECT_EXPORT_PACKAGE_GUID = 1005
V_TRACK_OBJECT_EXPORT_IS_INHERITED = 1006
V_FSOFTOBJECTPATH_REMOVE_ASSET_PATH_FNAMES = 1007
V_ADD_SOFTOBJECTPATH_LIST = 1008
V_DATA_RESOURCES = 1009
V_SCRIPT_SERIALIZATION_OFFSET = 1010
V_PROPERTY_TAG_EXTENSION = 1011
V_PROPERTY_TAG_COMPLETE_TYPE_NAME = 1012

# UE4 version milestones (only a few are needed)
UE4_ADDED_PACKAGE_SUMMARY_LOCALIZATION_ID = 516
UE4_SERIALIZE_TEXT_IN_PACKAGES = 459
UE4_64BIT_EXPORTMAP_SERIALSIZES = 511
UE4_NON_OUTER_PACKAGE_IMPORT = 520
UE4_PROPERTY_GUID_IN_PROPERTY_TAG = 503
UE4_STRUCT_GUID_IN_PROPERTY_TAG = 441
UE4_PROPERTY_TAG_SET_MAP_SUPPORT = 500
UE4_ARRAY_PROPERTY_INNER_TAGS = 282
UE4_LOAD_FOR_EDITOR_GAME = 365
UE4_COOKED_ASSETS_IN_EDITOR_SUPPORT = 485

PKG_FilterEditorOnly = 0x80000000


class Reader:
    __slots__ = ("buf", "pos", "end")

    def __init__(self, data, pos=0, end=None):
        self.buf = data
        self.pos = pos
        self.end = len(data) if end is None else end

    def seek(self, pos):
        self.pos = pos

    def tell(self):
        return self.pos

    def read(self, n):
        p = self.pos
        if p + n > self.end:
            raise EOFError("read past end: need %d at %d (end %d)" % (n, p, self.end))
        self.pos = p + n
        return self.buf[p:p + n]

    def i8(self):
        return struct.unpack_from("<b", self.buf, self._adv(1))[0]

    def u8(self):
        return struct.unpack_from("<B", self.buf, self._adv(1))[0]

    def i16(self):
        return struct.unpack_from("<h", self.buf, self._adv(2))[0]

    def u16(self):
        return struct.unpack_from("<H", self.buf, self._adv(2))[0]

    def i32(self):
        return struct.unpack_from("<i", self.buf, self._adv(4))[0]

    def u32(self):
        return struct.unpack_from("<I", self.buf, self._adv(4))[0]

    def i64(self):
        return struct.unpack_from("<q", self.buf, self._adv(8))[0]

    def u64(self):
        return struct.unpack_from("<Q", self.buf, self._adv(8))[0]

    def f32(self):
        return struct.unpack_from("<f", self.buf, self._adv(4))[0]

    def f64(self):
        return struct.unpack_from("<d", self.buf, self._adv(8))[0]

    def _adv(self, n):
        p = self.pos
        if p + n > self.end:
            raise EOFError("read past end: need %d at %d (end %d)" % (n, p, self.end))
        self.pos = p + n
        return p

    def guid(self):
        b = self.read(16)
        a, c, d = struct.unpack_from("<III", b, 0)
        return (a, c, d, b[12:16].hex())

    def fstring(self):
        n = self.i32()
        if n == 0:
            return ""
        if n > 0:
            raw = self.read(n)
            return raw.rstrip(b"\x00").decode("utf-8", "replace")
        raw = self.read(-n * 2)
        return raw.rstrip(b"\x00").decode("utf-16-le", "replace")

    def fname(self):
        return (self.i32(), self.i32())


class Import:
    __slots__ = ("class_package", "class_name", "outer", "name", "package")

    def __repr__(self):
        return "<Import %s.%s>" % (self.class_name, self.name)


class Export:
    __slots__ = ("cls", "super", "template", "outer", "name", "flags",
                 "serial_size", "serial_offset", "package_flags")


class Package:
    def __init__(self, path):
        with open(path, "rb") as f:
            self.data = f.read()
        self.path = path
        self.names = []
        self.imports = []
        self.exports = []
        self._parse()

    # ---------- package summary ----------
    def _parse(self):
        r = Reader(self.data)
        if r.u32() != PACKAGE_FILE_TAG:
            raise ValueError("not a valid uasset (magic tag mismatch): %s" % self.path)
        legacy = r.i32()
        if legacy != -4:
            r.i32()  # LegacyUE3Version
        self.ver_ue4 = r.i32()
        self.ver_ue5 = r.i32() if legacy <= -8 else 0
        r.i32()  # FileVersionLicenseeUE4
        if legacy <= -2:
            n = r.i32()
            for _ in range(n):
                r.guid()
                r.i32()
        if self.ver_ue5 >= V_PROPERTY_TAG_COMPLETE_TYPE_NAME - 4:  # PACKAGE_SAVED_HASH=1016
            pass
        r.i32()  # TotalHeaderSize
        r.fstring()  # PackageName (formerly FolderName)
        self.package_flags = r.u32()
        name_count = r.i32()
        name_offset = r.i32()
        if self.ver_ue5 >= V_ADD_SOFTOBJECTPATH_LIST:
            r.i32()
            r.i32()
        if not (self.package_flags & PKG_FilterEditorOnly) and \
                self.ver_ue4 >= UE4_ADDED_PACKAGE_SUMMARY_LOCALIZATION_ID:
            r.fstring()  # LocalizationId
        if self.ver_ue4 >= UE4_SERIALIZE_TEXT_IN_PACKAGES:
            r.i32()  # GatherableTextDataCount
            r.i32()  # GatherableTextDataOffset
        export_count = r.i32()
        export_offset = r.i32()
        import_count = r.i32()
        import_offset = r.i32()

        self._parse_names(name_offset, name_count)
        self._parse_imports(import_offset, import_count)
        self._parse_exports(export_offset, export_count)

    def _parse_names(self, offset, count):
        for skip in (4, 0):
            try:
                r = Reader(self.data, offset)
                names = []
                for _ in range(count):
                    s = r.fstring()
                    if skip:
                        r.read(skip)
                    names.append(s)
                if all(_printable(n) for n in names):
                    self.names = names
                    self.name_hash_bytes = skip
                    return
            except Exception:
                continue
        raise ValueError("failed to parse the name table")

    def _parse_imports(self, offset, count):
        r = Reader(self.data, offset)
        for _ in range(count):
            im = Import()
            im.class_package = self.fname_str(r.fname())
            im.class_name = self.fname_str(r.fname())
            im.outer = r.i32()
            im.name = self.fname_str(r.fname())
            im.package = self.fname_str(r.fname()) if self.ver_ue4 >= UE4_NON_OUTER_PACKAGE_IMPORT else ""
            if self.ver_ue5 >= V_OPTIONAL_RESOURCES:
                r.u32()  # bImportOptional (bools are serialised as 32-bit UBOOL)
            self.imports.append(im)

    def _parse_exports(self, offset, count):
        r = Reader(self.data, offset)
        for _ in range(count):
            e = Export()
            e.cls = r.i32()
            e.super = r.i32()
            e.template = r.i32()
            e.outer = r.i32()
            e.name = self.fname_str(r.fname())
            e.flags = r.u32()
            if self.ver_ue4 < UE4_64BIT_EXPORTMAP_SERIALSIZES:
                e.serial_size = r.i32()
                e.serial_offset = r.i32()
            else:
                e.serial_size = r.i64()
                e.serial_offset = r.i64()
            r.u32()  # bForcedExport
            r.u32()  # bNotForClient
            r.u32()  # bNotForServer
            if self.ver_ue5 < V_REMOVE_OBJECT_EXPORT_PACKAGE_GUID:
                r.guid()
            if self.ver_ue5 >= V_TRACK_OBJECT_EXPORT_IS_INHERITED:
                r.u32()
            e.package_flags = r.u32()
            if self.ver_ue4 >= UE4_LOAD_FOR_EDITOR_GAME:
                r.u32()
            if self.ver_ue4 >= UE4_COOKED_ASSETS_IN_EDITOR_SUPPORT:
                r.u32()
            if self.ver_ue5 >= V_OPTIONAL_RESOURCES:
                r.u32()
            if self.ver_ue4 >= 510:  # VER_UE4_PRELOAD_DEPENDENCIES_IN_COOKED_EXPORTS
                for _ in range(5):
                    r.i32()
            self.exports.append(e)

    # ---------- helpers ----------
    def fname_str(self, fn):
        idx, num = fn
        base = self.names[idx] if 0 <= idx < len(self.names) else "<bad:%d>" % idx
        return base if num == 0 else "%s_%d" % (base, num - 1)

    def import_class(self, index):
        """index<0 means the import table; returns (class name, object name)."""
        if index < 0:
            im = self.imports[-index - 1]
            return im.class_name, im.name
        return None, None

    def export_class_name(self, e):
        if e.cls < 0:
            # ClassIndex points at the class object itself in the import table; take its name
            return self.imports[-e.cls - 1].name
        if e.cls > 0:
            return self.exports[e.cls - 1].name
        return None

    def reader_for(self, e):
        return Reader(self.data, e.serial_offset, e.serial_offset + e.serial_size)

    # ---------- properties ----------
    def read_properties(self, r, stop_at_none=True):
        """Read a run of FPropertyTag entries and their values; returns an ordered dict."""
        props = {}
        while True:
            tag = self._read_tag(r)
            if tag is None:
                break
            if tag["size"] > 0 or tag["type"] in ("BoolProperty",):
                start = r.tell()
                try:
                    val = self._read_value(r, tag)
                except Exception:
                    # an unsupported struct must not break the following properties: skip its declared size
                    val = None
                consumed = r.tell() - start
                if consumed != tag["size"] and tag["type"] != "BoolProperty":
                    r.seek(start + tag["size"])
                props[tag["name"]] = val
            else:
                props[tag["name"]] = None
            if stop_at_none and tag["name"] == "None":
                break
        return props

    def _read_tag(self, r):
        # order follows PropertyTag.cpp: LoadPropertyTagNoFullType()
        #   Name -> Type -> Size -> ArrayIndex -> type-specific extras -> HasPropertyGuid
        name = self.fname_str(r.fname())
        if name == "None":
            return None
        tag = {"name": name, "type": None, "struct": None, "enum": None,
               "inner": None, "value_type": None, "bool": None}
        tag["type"] = self.fname_str(r.fname())
        t = tag["type"]
        tag["size"] = r.i32()
        tag["array_index"] = r.i32()
        if t == "StructProperty":
            tag["struct"] = self.fname_str(r.fname())
            if self.ver_ue4 >= UE4_STRUCT_GUID_IN_PROPERTY_TAG:
                r.guid()  # StructGuid: always 16 bytes
        elif t == "BoolProperty":
            tag["bool"] = r.u8()
        elif t in ("ByteProperty", "EnumProperty"):
            tag["enum"] = self.fname_str(r.fname())
        elif t in ("ArrayProperty", "SetProperty", "OptionalProperty"):
            tag["inner"] = self.fname_str(r.fname())
        elif t == "MapProperty":
            tag["inner"] = self.fname_str(r.fname())
            tag["value_type"] = self.fname_str(r.fname())
        if self.ver_ue4 >= UE4_PROPERTY_GUID_IN_PROPERTY_TAG:
            if r.u8():
                r.guid()
        return tag

    def _read_value(self, r, tag):
        t = tag["type"]
        if t == "StructProperty":
            return self._read_struct(r, tag["struct"], tag["size"])
        if t == "ArrayProperty":
            return self._read_array(r, tag)
        if t == "IntProperty" or t == "Int32Property":
            return r.i32()
        if t == "Int64Property":
            return r.i64()
        if t == "UInt32Property":
            return r.u32()
        if t == "FloatProperty":
            return r.f32()
        if t == "DoubleProperty":
            return r.f64()
        if t == "NameProperty":
            return self.fname_str(r.fname())
        if t == "ObjectProperty" or t == "ClassProperty" or t == "InterfaceProperty":
            return r.i32()
        if t == "StrProperty":
            return r.fstring()
        if t == "BoolProperty":
            return bool(tag["bool"])
        if t == "ByteProperty":
            return r.u8() if tag["size"] == 1 else self.fname_str(r.fname())
        if t == "EnumProperty":
            return self.fname_str(r.fname())
        if t == "TextProperty":
            return None
        if t == "MapProperty":
            return self._read_map(r, tag["inner"], tag["value_type"], tag["size"])
        if t == "SetProperty":
            return self._read_array(r, tag)
        # unknown type: return the raw bytes
        return r.read(tag["size"])

    def _read_struct(self, r, struct_name, size):
        if struct_name in _NATIVE_STRUCTS:
            return _NATIVE_STRUCTS[struct_name](self, r)
        return self.read_properties(r)

    def _read_array(self, r, tag):
        """Array value.

        Struct arrays are encoded in two layers: an int32 element count, then a
        wrapper StructProperty tag (49 bytes) with the same name as the property,
        whose Size is the real payload length. If the payload matches a known
        native struct (Vector3f=12 / Quat4f=16 / Vector=24 / Quat=32) it is parsed
        as binary, otherwise it is read as a list of tagged properties.
        """
        size = tag.get("size", 0)
        end = r.tell() + size
        count = r.i32()
        inner = tag.get("inner")
        if inner != "StructProperty":
            return [self._read_value(r, {"type": inner, "struct": None, "enum": None,
                                         "inner": None, "size": 0}) for _ in range(count)]
        if count <= 0:
            return []
        payload = end - r.tell()
        wrapped = self._peek_wrapper(r, tag.get("name"))
        if wrapped is not None:
            payload, header = wrapped
            r.seek(r.tell() + header)
        if payload > 0 and payload % count == 0:
            elem = payload // count
            native = _NATIVE_BY_SIZE.get(elem)
            if native is not None and _plausible(r, count, elem, native):
                return [native(self, r) for _ in range(count)]
        return [self.read_properties(r) for _ in range(count)]

    def _peek_wrapper(self, r, prop_name):
        """Probe the wrapper tag of a struct array; returns (payload length, header length) or None."""
        pos = r.tell()
        try:
            name = self.fname_str(r.fname())
            typ = self.fname_str(r.fname())
            if typ != "StructProperty" or name != prop_name:
                return None
            size = r.i32()
            r.i32()      # ArrayIndex
            r.fname()    # StructName
            r.read(16)   # StructGuid
            r.u8()       # HasPropertyGuid
            return size, 49
        except Exception:
            return None
        finally:
            r.seek(pos)

    def _read_map(self, r, key_type, val_type, size):
        # the count is twice the number of key/value pairs
        n = r.i32()
        n //= 2
        out = []
        for _ in range(n):
            k = self._read_value(r, {"type": key_type, "struct": None, "enum": None,
                                     "inner": None, "size": 0})
            v = self._read_value(r, {"type": val_type, "struct": None, "enum": None,
                                     "inner": None, "size": 0})
            out.append((k, v))
        return out


def _printable(s):
    # drop control characters only: asset names may contain non-ASCII
    return all(ord(c) >= 32 and ord(c) != 127 for c in s)


# ---------- native (binary-serialised) structs ----------
def _fvector(pkg, r):
    return (r.f64(), r.f64(), r.f64())


def _fquat(pkg, r):
    return (r.f64(), r.f64(), r.f64(), r.f64())


def _frotator(pkg, r):
    return (r.f64(), r.f64(), r.f64())


def _ftransform(pkg, r):
    rot = _fquat(pkg, r)
    trans = _fvector(pkg, r)
    scale = _fvector(pkg, r)
    return {"rot": rot, "trans": trans, "scale": scale}


def _fguid(pkg, r):
    return r.guid()


def _fvector2d(pkg, r):
    return (r.f64(), r.f64())


_NATIVE_STRUCTS = {
    "Vector": _fvector,
    "Vector3f": lambda p, r: (r.f32(), r.f32(), r.f32()),
    "Vector2D": _fvector2d,
    "Quat": _fquat,
    "Quat4f": lambda p, r: (r.f32(), r.f32(), r.f32(), r.f32()),
    "Rotator": _frotator,
    "Transform": _ftransform,
    "Guid": _fguid,
    "Box": lambda p, r: None,
    "Color": lambda p, r: r.read(4),
}

# native structs inferred from the element byte size
_NATIVE_BY_SIZE = {
    12: lambda p, r: (r.f32(), r.f32(), r.f32()),
    16: lambda p, r: (r.f32(), r.f32(), r.f32(), r.f32()),
    24: _fvector,
    32: _fquat,
}


def _plausible(r, count, elem, native):
    """Decide whether a byte range looks like a valid native struct array without unpacking it."""
    import math
    if elem not in (12, 16, 24, 32):
        return False
    if r.tell() + count * elem > r.end:
        return False
    fcount = elem // 4
    vals = struct.unpack_from("<%df" % (count * fcount), r.buf, r.tell())
    for v in vals:
        if not math.isfinite(v) or abs(v) > 1e6:
            return False
    if fcount == 4:  # a quaternion should be unit length
        for i in range(0, len(vals), 4):
            n = math.sqrt(sum(x * x for x in vals[i:i + 4]))
            if abs(n - 1.0) > 0.05:
                return False
    return True
