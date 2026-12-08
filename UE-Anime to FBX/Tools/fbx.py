"""
fbx.py - a pure-Python FBX 7.4 ASCII writer (skeleton + animation)

Coordinate frames:
  UE   : left-handed, X forward / Y right / Z up; this asset pack actually faces
         +Y with its left side at +X
  FBX  : right-handed, +Y up, +Z forward, +X right (FrontAxisSign = 1 in
         GlobalSettings)
  map  : not hard-coded - up / left / forward are measured from the skeleton and
             M = [ right , up , forward ]   (rows = FBX x/y/z in UE components)
         so p_fbx = M * p_ue and R_fbx = M * R_ue * M^T.
         For this pack M = [[-1,0,0],[0,0,1],[0,1,0]], det = +1, i.e. a pure
         rotation that does not mirror left and right.

Note: array properties in FBX ASCII MUST carry the `a:` label
      KeyTime: *2 { a: 0,46186158000 }
      without `a:` three.js / FBXLoader crashes at KeyTime.a.map()
      （Cannot read properties of undefined (reading 'map')）。
"""

import math

KTIME_ONE_SEC = 46186158000  # FBX time units per second

_CN_NAME = {"Lcl Translation": "T", "Lcl Rotation": "R", "Lcl Scaling": "S"}

_ARRAY_PER_LINE = 16        # elements per array line (the last line has no trailing comma)


# ---------- quaternions / matrices ----------
def qmul(a, b):
    ax, ay, az, aw = a
    bx, by, bz, bw = b
    return (aw * bx + ax * bw + ay * bz - az * by,
            aw * by - ax * bz + ay * bw + az * bx,
            aw * bz + ax * by - ay * bx + az * bw,
            aw * bw - ax * bx - ay * by - az * bz)


def qnorm(q):
    n = math.sqrt(sum(c * c for c in q))
    if n < 1e-12:
        return (0.0, 0.0, 0.0, 1.0)
    return tuple(c / n for c in q)


def q_to_matrix(q):
    x, y, z, w = qnorm(q)
    xx, yy, zz = x * x, y * y, z * z
    xy, xz, yz = x * y, x * z, y * z
    wx, wy, wz = w * x, w * y, w * z
    return [[1 - 2 * (yy + zz), 2 * (xy - wz), 2 * (xz + wy)],
            [2 * (xy + wz), 1 - 2 * (xx + zz), 2 * (yz - wx)],
            [2 * (xz - wy), 2 * (yz + wx), 1 - 2 * (xx + yy)]]


def mat_mul(a, b):
    return [[sum(a[i][k] * b[k][j] for k in range(3)) for j in range(3)] for i in range(3)]


def mat_mul_vec(m, v):
    return tuple(sum(m[i][k] * v[k] for k in range(3)) for i in range(3))


def mat_transpose(m):
    return [[m[j][i] for j in range(3)] for i in range(3)]


def matrix_to_euler_xyz(m):
    """R = Rz(z) · Ry(y) · Rx(x)

    FBX RotationOrder 0 (eEulerXYZ) is mapped by three.js / FBXLoader to the
    Euler order 'ZYX' (source getEulerOrder: 'ZYX', // -> XYZ extrinsic), i.e.
    rotate about fixed X, then fixed Y, then fixed Z, composed as Rz*Ry*Rx.
    Blender's 'XYZ' Euler follows the same convention.
    """
    sy = math.sqrt(m[0][0] * m[0][0] + m[1][0] * m[1][0])
    if sy > 1e-6:
        x = math.atan2(m[2][1], m[2][2])
        y = math.atan2(-m[2][0], sy)
        z = math.atan2(m[1][0], m[0][0])
    else:  # gimbal lock
        x = math.atan2(-m[1][2], m[1][1])
        y = math.atan2(-m[2][0], sy)
        z = 0.0
    return (math.degrees(x), math.degrees(y), math.degrees(z))


# ---------- coordinate frames ----------
def axes_to_matrix(axes):
    """Rows of M: the FBX x/y/z axes expressed in UE components.

    FBX is right-handed, +Y up, +Z forward. In a right-handed frame the facing F
    and the up U satisfy R = F x U, so facing +Z with +Y up gives
    right = (0,0,1)x(0,1,0) = -X, i.e. **+X is the character's left** (same as
    glTF, whose spec literally says "-X right").

    UE is left-handed, R = U x F. For this pack F=+Y, U=+Z, so R=-X and L=+X.

    Therefore FBX_x takes the component along the character's LEFT side, so the
    first row is +left, not -left (using -left would mirror the model).
    det(M) = -1, which is unavoidable when mapping a left-handed frame onto a
    right-handed one while preserving physical directions; it does not break
    rotations, since R' = M*R*M^T is still a valid rotation matrix.
    """
    return [list(axes["left"]), list(axes["up"]), list(axes["forward"])]


_M_DEFAULT = [[-1.0, 0.0, 0.0], [0.0, 0.0, 1.0], [0.0, 1.0, 0.0]]
_MT_DEFAULT = mat_transpose(_M_DEFAULT)


def convert_vec(v, M=None):
    """UE vector -> FBX vector."""
    return mat_mul_vec(M if M is not None else _M_DEFAULT, v)


def convert_quat(q, M=None, MT=None):
    """Rotation matrix of q_fbx = M * R(q) * M^T."""
    m = M if M is not None else _M_DEFAULT
    mt = MT if MT is not None else _MT_DEFAULT
    return mat_mul(mat_mul(m, q_to_matrix(q)), mt)


def convert_scale(s, M=None):
    """M is a signed permutation: FBX axis i takes its scale from UE axis k."""
    m = M if M is not None else _M_DEFAULT
    out = []
    for i in range(3):
        k = max(range(3), key=lambda j: abs(m[i][j]))
        out.append(s[k])
    return tuple(out)


def unwrap(prev, cur):
    """Pull Euler angles back to the representation closest to the previous frame to avoid +-180 deg jumps."""
    if prev is None:
        return cur
    out = []
    for p, c in zip(prev, cur):
        while c - p > 180.0:
            c -= 360.0
        while c - p < -180.0:
            c += 360.0
        out.append(c)
    return tuple(out)


def _is_constant(comps, default, eps=1e-4):
    """Skip the channel entirely when every frame matches the bind pose."""
    for c in comps:
        for a, b in zip(c, default):
            if abs(a - b) > eps:
                return False
    return True


# ---------- FBX text ----------
def _f(v):
    if abs(v) < 1e-9:
        return "0"
    s = "%.6f" % v
    s = s.rstrip("0").rstrip(".")
    return s if s not in ("", "-0") else "0"


def _sanitize(name):
    out = []
    for ch in name:
        out.append(ch if (ch.isalnum() or ch in "_-. ") else "_")
    s = "".join(out).strip() or "Bone"
    return s


class FbxSkeletonWriter:
    def __init__(self, bones, refpose, anim_name="Take 001", axes=None):
        """bones: [(name, parent_index)]; refpose: [(quat, trans, scale)] local bind pose."""
        self.bones = bones
        self.refpose = refpose
        self.anim_name = anim_name
        self.names = self._unique_names()
        if axes is None:
            self.M = _M_DEFAULT
            self.MT = _MT_DEFAULT
        else:
            self.M = axes_to_matrix(axes)
            self.MT = mat_transpose(self.M)
        self.id_model = 100000000
        self.id_stack = 200000000
        self.id_layer = 200000001
        self.id_curve_node = 300000000
        self.id_curve = 400000000

    def _euler(self, q):
        return matrix_to_euler_xyz(convert_quat(q, self.M, self.MT))

    def _unique_names(self):
        seen = {}
        out = []
        for i, (nm, _p) in enumerate(self.bones):
            base = _sanitize(nm)
            n = seen.get(base, 0)
            seen[base] = n + 1
            out.append(base if n == 0 else "%s_%d" % (base, n))
        return out

    # ---------- sections ----------
    def _header(self, stop_ticks):
        return (
            "; FBX 7.4.0 project file\n"
            "; Generated by UE Anim -> FBX\n"
            "; ----------------------------------------------------\n"
            "\n"
            "FBXHeaderExtension:  {\n"
            "\tFBXHeaderVersion: 1003\n"
            "\tFBXVersion: 7400\n"
            "\tCreationTimeStamp:  {\n"
            "\t\tVersion: 1000\n"
            "\t\tYear: 2024\n\t\tMonth: 1\n\t\tDay: 1\n"
            "\t\tHour: 0\n\t\tMinute: 0\n\t\tSecond: 0\n\t\tMillisecond: 0\n"
            "\t}\n"
            "\tCreator: \"UE Anim -> FBX\"\n"
            "}\n"
            "GlobalSettings:  {\n"
            "\tVersion: 1000\n"
            "\tProperties70:  {\n"
            "\t\tP: \"UpAxis\", \"int\", \"Integer\", \"\",1\n"
            "\t\tP: \"UpAxisSign\", \"int\", \"Integer\", \"\",1\n"
            "\t\tP: \"FrontAxis\", \"int\", \"Integer\", \"\",2\n"
            "\t\tP: \"FrontAxisSign\", \"int\", \"Integer\", \"\",1\n"
            "\t\tP: \"CoordAxis\", \"int\", \"Integer\", \"\",0\n"
            "\t\tP: \"CoordAxisSign\", \"int\", \"Integer\", \"\",1\n"
            "\t\tP: \"OriginalUpAxis\", \"int\", \"Integer\", \"\",1\n"
            "\t\tP: \"OriginalUpAxisSign\", \"int\", \"Integer\", \"\",1\n"
            "\t\tP: \"UnitScaleFactor\", \"double\", \"Number\", \"\",1\n"
            "\t\tP: \"OriginalUnitScaleFactor\", \"double\", \"Number\", \"\",1\n"
            "\t\tP: \"AmbientColor\", \"ColorRGB\", \"Color\", \"\",0,0,0\n"
            "\t\tP: \"DefaultCamera\", \"KString\", \"\", \"\", \"Producer Perspective\"\n"
            "\t\tP: \"TimeMode\", \"enum\", \"\", \"\",0\n"
            "\t\tP: \"TimeSpanStart\", \"KTime\", \"Time\", \"\",0\n"
            "\t\tP: \"TimeSpanStop\", \"KTime\", \"Time\", \"\",%d\n"
            "\t\tP: \"CustomFrameRate\", \"double\", \"Number\", \"\",-1\n"
            "\t}\n"
            "}\n" % stop_ticks
        )

    def _definitions(self, n_models, n_cnodes, n_curves):
        total = 1 + n_models + 1 + 1 + n_cnodes + n_curves
        return (
            "Definitions:  {\n"
            "\tVersion: 100\n"
            "\tCount: %d\n"
            "\tObjectType: \"GlobalSettings\" {\n\t\tCount: 1\n\t}\n"
            "\tObjectType: \"Model\" {\n\t\tCount: %d\n\t}\n"
            "\tObjectType: \"AnimationStack\" {\n\t\tCount: 1\n"
            "\t\tPropertyTemplate: \"FbxAnimStack\" {\n"
            "\t\t\tProperties70:  {\n"
            "\t\t\t\tP: \"Description\", \"KString\", \"\", \"\", \"\"\n"
            "\t\t\t\tP: \"LocalStart\", \"KTime\", \"Time\", \"\",0\n"
            "\t\t\t\tP: \"LocalStop\", \"KTime\", \"Time\", \"\",0\n"
            "\t\t\t\tP: \"ReferenceStart\", \"KTime\", \"Time\", \"\",0\n"
            "\t\t\t\tP: \"ReferenceStop\", \"KTime\", \"Time\", \"\",0\n"
            "\t\t\t}\n\t\t}\n\t}\n"
            "\tObjectType: \"AnimationLayer\" {\n\t\tCount: 1\n"
            "\t\tPropertyTemplate: \"FbxAnimLayer\" {\n"
            "\t\t\tProperties70:  {\n"
            "\t\t\t\tP: \"Weight\", \"Number\", \"\", \"A\",100\n"
            "\t\t\t\tP: \"Mute\", \"bool\", \"\", \"\",0\n"
            "\t\t\t\tP: \"Solo\", \"bool\", \"\", \"\",0\n"
            "\t\t\t\tP: \"Lock\", \"bool\", \"\", \"\",0\n"
            "\t\t\t\tP: \"Color\", \"ColorRGB\", \"Color\", \"\",0.8,0.8,0.8\n"
            "\t\t\t\tP: \"BlendMode\", \"enum\", \"\", \"\",0\n"
            "\t\t\t\tP: \"RotationAccumulationMode\", \"enum\", \"\", \"\",0\n"
            "\t\t\t\tP: \"ScaleAccumulationMode\", \"enum\", \"\", \"\",0\n"
            "\t\t\t\tP: \"BlendModeBypass\", \"ULongLong\", \"\", \"\",0\n"
            "\t\t\t}\n\t\t}\n\t}\n"
            "\tObjectType: \"AnimationCurveNode\" {\n\t\tCount: %d\n\t}\n"
            "\tObjectType: \"AnimationCurve\" {\n\t\tCount: %d\n\t}\n"
            "}\n" % (total, n_models, n_cnodes, n_curves)
        )

    def _models(self):
        out = []
        for i, (nm, _p) in enumerate(self.bones):
            quat, trans, scale = self.refpose[i]
            t = convert_vec(trans, self.M)
            r = self._euler(quat)
            s = convert_scale(scale, self.M)
            out.append(
                "\tModel: %d, \"Model::%s\", \"LimbNode\" {\n"
                "\t\tVersion: 232\n"
                "\t\tProperties70:  {\n"
                "\t\t\tP: \"RotationOrder\", \"enum\", \"\", \"\",0\n"
                "\t\t\tP: \"RotationActive\", \"bool\", \"\", \"\",1\n"
                "\t\t\tP: \"InheritType\", \"enum\", \"\", \"\",1\n"
                "\t\t\tP: \"ScalingMax\", \"Vector3D\", \"Vector\", \"\",0,0,0\n"
                "\t\t\tP: \"DefaultAttributeIndex\", \"int\", \"Integer\", \"\",0\n"
                "\t\t\tP: \"Lcl Translation\", \"Lcl Translation\", \"\", \"A\",%s,%s,%s\n"
                "\t\t\tP: \"Lcl Rotation\", \"Lcl Rotation\", \"\", \"A\",%s,%s,%s\n"
                "\t\t\tP: \"Lcl Scaling\", \"Lcl Scaling\", \"\", \"A\",%s,%s,%s\n"
                "\t\t}\n"
                "\t\tShading: T\n"
                "\t\tCulling: \"CullingOff\"\n"
                "\t}\n" % (
                    self.id_model + i, self.names[i],
                    _f(t[0]), _f(t[1]), _f(t[2]),
                    _f(r[0]), _f(r[1]), _f(r[2]),
                    _f(s[0]), _f(s[1]), _f(s[2]))
            )
        return "".join(out)

    @staticmethod
    def _array_block(name, values, per_line=_ARRAY_PER_LINE):
        """FBX ASCII array: name: *N { a: v0,v1,... }

        Two hard format requirements (otherwise three.js / FBXLoader crashes
        at KeyTime.a.map):
          1) the `a:` label is mandatory - bare numbers are parsed as a string;
          2) when a long array wraps, continuation lines must start at column 0
             (no leading tab) and end with a comma, because the parser detects
             a continuation line with /^[^\\s\\t}]/.

        """
        n = len(values)
        lines = []
        for i in range(0, n, per_line):
            chunk = values[i:i + per_line]
            tail = "," if i + per_line < n else ""
            body = ",".join(chunk) + tail
            lines.append("\t\t\ta: " + body if i == 0 else body)
        return "\t\t%s: *%d {\n%s\n\t\t}\n" % (name, n, "\n".join(lines))

    def _curve(self, cid, times, values):
        n = len(times)
        return (
            "\tAnimationCurve: %d, \"AnimCurve::\", \"\" {\n"
            "\t\tDefault: 0\n"
            "\t\tKeyVer: 4009\n"
            "%s"
            "%s"
            "\t\tKeyAttrFlags: *1 {\n\t\t\ta: 24840\n\t\t}\n"
            "\t\tKeyAttrDataFloat: *4 {\n\t\t\ta: 0,0,218434821,0\n\t\t}\n"
            "\t\tKeyAttrRefCount: *1 {\n\t\t\ta: %d\n\t\t}\n"
            "\t}\n" % (
                cid,
                self._array_block("KeyTime", [str(t) for t in times]),
                self._array_block("KeyValueFloat", [_f(v) for v in values]),
                n)
        )

    def build(self, anim):
        """anim: dict(name, fps, num_keys, tracks={bone_idx: (pos, rot, scale)})"""
        fps = anim["fps"]
        num_keys = anim["num_keys"]

        times = [int(round(i * KTIME_ONE_SEC / fps)) for i in range(num_keys)]
        stop_ticks = times[-1]

        tracks = anim["tracks"]
        bone_ids = sorted(tracks.keys())

        # build the curve data per channel, dropping constant channels equal to the bind pose
        channels = []      # (bone_idx, prop, [comps])
        for bi in bone_ids:
            pos, rot, scale = tracks[bi]
            eulers = []
            prev = None
            for q in rot:
                e = self._euler(q)
                e = unwrap(prev, e)
                prev = e
                eulers.append(e)

            quat0, trans0, scale0 = self.refpose[bi]
            default_e = self._euler(quat0)
            default_t = convert_vec(trans0, self.M)
            default_s = convert_scale(scale0, self.M)

            for prop, comps, default in (
                    ("Lcl Translation", [convert_vec(p, self.M) for p in pos], default_t),
                    ("Lcl Rotation", eulers, default_e),
                    ("Lcl Scaling", [convert_scale(s, self.M) for s in scale], default_s)):
                if _is_constant(comps, default):
                    continue
                channels.append((bi, prop, comps))

        n_models = len(self.bones)
        n_cnodes = len(channels)
        n_curves = n_cnodes * 3

        body = []
        body.append(self._header(stop_ticks))
        body.append(self._definitions(n_models, n_cnodes, n_curves))
        body.append("Objects:  {\n")
        body.append(self._models())

        # animation stack
        body.append(
            "\tAnimationStack: %d, \"AnimStack::%s\", \"\" {\n"
            "\t\tProperties70:  {\n"
            "\t\t\tP: \"LocalStart\", \"KTime\", \"Time\", \"\",0\n"
            "\t\t\tP: \"LocalStop\", \"KTime\", \"Time\", \"\",%d\n"
            "\t\t\tP: \"ReferenceStart\", \"KTime\", \"Time\", \"\",0\n"
            "\t\t\tP: \"ReferenceStop\", \"KTime\", \"Time\", \"\",%d\n"
            "\t\t}\n\t}\n" % (self.id_stack, self.anim_name, stop_ticks, stop_ticks))
        body.append("\tAnimationLayer: %d, \"AnimLayer1\", \"\" {\n\t}\n" % self.id_layer)

        cn_entries = []
        curve_text = []
        cid = self.id_curve
        cnid = self.id_curve_node

        for bi, prop, comps in channels:
            body.append(
                "\tAnimationCurveNode: %d, \"AnimCurveNode::%s\", \"\" {\n"
                "\t\tProperties70:  {\n"
                "\t\t\tP: \"d|X\", \"Number\", \"\", \"A\",%s\n"
                "\t\t\tP: \"d|Y\", \"Number\", \"\", \"A\",%s\n"
                "\t\t\tP: \"d|Z\", \"Number\", \"\", \"A\",%s\n"
                "\t\t}\n\t}\n" % (
                    cnid, _CN_NAME[prop],
                    _f(comps[0][0]), _f(comps[0][1]), _f(comps[0][2])))
            ids = []
            for axis in range(3):
                vals = [c[axis] for c in comps]
                curve_text.append(self._curve(cid, times, vals))
                ids.append(cid)
                cid += 1
            cn_entries.append((cnid, bi, prop, ids))
            cnid += 1

        body.append("".join(curve_text))
        body.append("}\n")

        # connections
        conns = ["Connections:  {\n"]
        for i, (_nm, parent) in enumerate(self.bones):
            if parent is None or parent < 0:
                conns.append("\tC: \"OO\",%d,0\n" % (self.id_model + i))
            else:
                conns.append("\tC: \"OO\",%d,%d\n" % (self.id_model + i, self.id_model + parent))
        conns.append("\tC: \"OO\",%d,%d\n" % (self.id_layer, self.id_stack))
        for cn_id, bi, prop, ids in cn_entries:
            # curve nodes must be connected to the animation layer (OO), otherwise FBXLoader finds no tracks
            conns.append("\tC: \"OO\",%d,%d\n" % (cn_id, self.id_layer))
            conns.append("\tC: \"OP\",%d,%d, \"%s\"\n" % (cn_id, self.id_model + bi, prop))
            for axis, cv in zip(("X", "Y", "Z"), ids):
                conns.append("\tC: \"OP\",%d,%d, \"d|%s\"\n" % (cv, cn_id, axis))
        conns.append("}\n")

        takes = (
            "Takes:  {\n"
            "\tCurrent: \"%s\"\n"
            "\tTake: \"%s\" {\n"
            "\t\tFileName: \"%s.tak\"\n"
            "\t\tLocalTime: 0,%d\n"
            "\t\tReferenceTime: 0,%d\n"
            "\t}\n"
            "}\n" % (self.anim_name, self.anim_name, self.anim_name.replace(" ", "_"),
                     stop_ticks, stop_ticks)
        )

        return "".join(body) + "".join(conns) + takes

    def save(self, path, anim):
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            f.write(self.build(anim))
