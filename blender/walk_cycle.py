"""Blender 캐릭터 걷기 사이클 — 키프레임 자동 생성 + 렌더.

blender-skills `animation` 스킬 기준:
  Contact → Down → Pass → Up × 2, 32프레임 @ 30fps, 액션 이름 AN_[Char]_[Action]_[Variant],
  stepped(Constant)로 블로킹 → Bezier 스플라인, 루프 이음새 검사, 뼈 scale 키 없음.
  루트 모션: root 뼈가 앞으로 이동(Cycles 'Repeat with Offset'). 디딤발 미끄러짐이 적게
  보폭을 실제로 재서 이동 속도를 맞춘다. 골반 높이는 발이 땅에 닿도록 프레임마다 계산.

실행 (PC마다 blender 위치가 다르므로 인자로 넘긴다):
  blender -b -P blender/walk_cycle.py -- --out videos/캐릭터_걷기_사이클.mp4 --blend blender/walk_cycle.blend
  --loops 4     렌더할 사이클 수 (기본 4 = 약 4.3초)
  --engine eevee|workbench   (기본 eevee, 안 되면 workbench로 내려감)
"""
import argparse
import math
import sys

import bpy
from mathutils import Matrix, Vector

argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
ap = argparse.ArgumentParser()
ap.add_argument("--out", default="")
ap.add_argument("--blend", default="")
ap.add_argument("--loops", type=int, default=4)
ap.add_argument("--engine", default="eevee")
ap.add_argument("--res", default="1280x720")
ap.add_argument("--still", type=int, default=0, help="이 프레임 한 장만 PNG로 렌더 (확인용)")
args = ap.parse_args(argv)

FPS = 30
CYCLE = 32          # 프레임 (스킬 권장 24–32, 32 = 보통 걸음 ~1.6m/s)
Q = CYCLE // 8      # 키 포즈 간격 (Contact→Down→Pass→Up)
HALF = CYCLE // 2
START = 1
ACTION_NAME = "AN_Hero_Walk_Basic"

# ── 장면 비우기 ─────────────────────────────────────────────
bpy.ops.wm.read_factory_settings(use_empty=True)
scene = bpy.context.scene
scene.render.fps = FPS
scene.frame_start = START
scene.frame_end = START + CYCLE * args.loops - 1


def material(name, rgb, rough=0.6):
    m = bpy.data.materials.new(name)
    m.diffuse_color = (*rgb, 1.0)          # Workbench용
    try:
        m.use_nodes = True                  # 5.x에선 항상 켜져 있음
    except Exception:
        pass
    bsdf = m.node_tree.nodes.get("Principled BSDF") if m.node_tree else None
    if bsdf:
        bsdf.inputs["Base Color"].default_value = (*rgb, 1.0)
        bsdf.inputs["Roughness"].default_value = rough
    return m


M_BODY = material("M_Body", (0.95, 0.45, 0.12))
M_LIMB = material("M_Limb", (0.18, 0.32, 0.75))
M_SKIN = material("M_Skin", (0.96, 0.80, 0.66))
M_SHOE = material("M_Shoe", (0.12, 0.12, 0.14))
M_TILE_A = material("M_TileA", (0.82, 0.84, 0.88), 0.9)
M_TILE_B = material("M_TileB", (0.62, 0.66, 0.72), 0.9)

# ── 리그 (humanoid-rig.md의 최소 골격) ───────────────────────
arm_data = bpy.data.armatures.new("RIG_Hero")
rig = bpy.data.objects.new("RIG_Hero", arm_data)
scene.collection.objects.link(rig)
bpy.context.view_layer.objects.active = rig
bpy.ops.object.mode_set(mode="EDIT")

# 캐릭터는 -Y를 본다. 왼쪽(.L) = +X
BONES = {
    # name: (head, tail, parent)
    "root": ((0, 0, 0), (0, 0.4, 0), None),
    "pelvis": ((0, 0, 0.95), (0, 0, 1.05), "root"),
    "spine": ((0, 0, 1.05), (0, 0, 1.33), "pelvis"),
    "chest": ((0, 0, 1.33), (0, 0, 1.50), "spine"),
    "neck": ((0, 0, 1.50), (0, 0, 1.58), "chest"),
    "head": ((0, 0, 1.58), (0, 0, 1.84), "neck"),
}
for s, x in (("L", 1), ("R", -1)):
    BONES.update({
        f"thigh.{s}": ((0.10 * x, 0, 0.95), (0.10 * x, -0.01, 0.52), "pelvis"),
        f"shin.{s}": ((0.10 * x, -0.01, 0.52), (0.10 * x, 0, 0.10), f"thigh.{s}"),
        f"foot.{s}": ((0.10 * x, 0, 0.10), (0.10 * x, -0.15, 0.03), f"shin.{s}"),
        f"upper_arm.{s}": ((0.24 * x, 0, 1.46), (0.26 * x, 0, 1.17), "chest"),
        f"forearm.{s}": ((0.26 * x, 0, 1.17), (0.27 * x, -0.01, 0.92), f"upper_arm.{s}"),
    })
for name, (h, t, p) in BONES.items():
    eb = arm_data.edit_bones.new(name)
    eb.head, eb.tail, eb.roll = Vector(h), Vector(t), 0.0
for name, (h, t, p) in BONES.items():
    if p:
        eb = arm_data.edit_bones[name]
        eb.parent = arm_data.edit_bones[p]
        eb.use_connect = (Vector(arm_data.edit_bones[p].tail) - Vector(h)).length < 1e-4 and name not in ("pelvis",)
bpy.ops.object.mode_set(mode="POSE")
for pb in rig.pose.bones:
    pb.rotation_mode = "XYZ"
bpy.ops.object.mode_set(mode="OBJECT")


def bone_parent(obj, bone):
    """obj를 뼈에 붙인다(rest 자세의 현재 위치 유지)."""
    pb = rig.pose.bones[bone]
    obj.parent = rig
    obj.parent_type = "BONE"
    obj.parent_bone = bone
    tail_m = rig.matrix_world @ pb.bone.matrix_local @ Matrix.Translation((0, pb.bone.length, 0))
    obj.matrix_parent_inverse = tail_m.inverted()


def capsule(name, a, b, r, mat, bone, squash=1.0):
    a, b = Vector(a), Vector(b)
    d = b - a
    bpy.ops.mesh.primitive_uv_sphere_add(segments=24, ring_count=12, radius=1)
    o = bpy.context.active_object
    o.name = name
    o.scale = (r, r * squash, d.length / 2 + r * 0.6)
    o.location = (a + b) / 2
    o.rotation_mode = "QUATERNION"
    o.rotation_quaternion = Vector((0, 0, 1)).rotation_difference(d.normalized())
    bpy.ops.object.shade_smooth()
    o.data.materials.append(mat)
    bpy.context.view_layer.update()
    mw = o.matrix_world.copy()
    bone_parent(o, bone)
    o.matrix_world = mw
    return o


def box(name, center, size, mat, bone):
    bpy.ops.mesh.primitive_cube_add(size=1, location=center)
    o = bpy.context.active_object
    o.name = name
    o.scale = size
    bv = o.modifiers.new("Bevel", "BEVEL")
    bv.width, bv.segments = 0.02, 3
    o.data.materials.append(mat)
    bpy.context.view_layer.update()
    mw = o.matrix_world.copy()
    bone_parent(o, bone)
    o.matrix_world = mw
    return o


capsule("GEO_Pelvis", (0, 0, 0.93), (0, 0, 1.06), 0.17, M_LIMB, "pelvis", 0.75)
capsule("GEO_Torso", (0, 0, 1.12), (0, 0, 1.42), 0.19, M_BODY, "chest", 0.7)
capsule("GEO_Neck", (0, 0, 1.50), (0, 0, 1.58), 0.05, M_SKIN, "neck")
bpy.ops.mesh.primitive_uv_sphere_add(segments=32, ring_count=16, radius=0.14, location=(0, 0, 1.72))
head = bpy.context.active_object
head.name = "GEO_Head"
bpy.ops.object.shade_smooth()
head.data.materials.append(M_SKIN)
bpy.context.view_layer.update()
mw = head.matrix_world.copy()
bone_parent(head, "head")
head.matrix_world = mw
for s, x in (("L", 1), ("R", -1)):
    # 눈 (진행 방향 확인용)
    bpy.ops.mesh.primitive_uv_sphere_add(segments=12, ring_count=6, radius=0.022,
                                         location=(0.05 * x, -0.128, 1.75))
    e = bpy.context.active_object
    e.name = f"GEO_Eye.{s}"
    e.data.materials.append(M_SHOE)
    bpy.context.view_layer.update()
    mw = e.matrix_world.copy()
    bone_parent(e, "head")
    e.matrix_world = mw
    capsule(f"GEO_Thigh.{s}", (0.10 * x, -0.01, 0.92), (0.10 * x, -0.01, 0.55), 0.075, M_LIMB, f"thigh.{s}")
    capsule(f"GEO_Shin.{s}", (0.10 * x, -0.01, 0.50), (0.10 * x, 0, 0.13), 0.06, M_LIMB, f"shin.{s}")
    box(f"GEO_Foot.{s}", (0.10 * x, -0.05, 0.045), (0.10, 0.24, 0.09), M_SHOE, f"foot.{s}")
    capsule(f"GEO_UpperArm.{s}", (0.25 * x, 0, 1.43), (0.26 * x, 0, 1.19), 0.05, M_BODY, f"upper_arm.{s}")
    capsule(f"GEO_Forearm.{s}", (0.26 * x, 0, 1.15), (0.27 * x, -0.01, 0.95), 0.045, M_SKIN, f"forearm.{s}")
    # 땅 닿는 점: 뒤꿈치 · 발끝 (골반 높이 계산용)
    for tag, loc in (("heel", (0.10 * x, 0.07, 0.0)), ("toe", (0.10 * x, -0.17, 0.0))):
        em = bpy.data.objects.new(f"PT_{tag}.{s}", None)
        scene.collection.objects.link(em)
        em.location = loc
        bpy.context.view_layer.update()
        mw = em.matrix_world.copy()
        bone_parent(em, f"foot.{s}")
        em.matrix_world = mw
CONTACT_PTS = [bpy.data.objects[f"PT_{t}.{s}"] for t in ("heel", "toe") for s in ("L", "R")]

# ── 회전 방향을 실제로 재서 부호 정하기 ─────────────────────────
dg = bpy.context.evaluated_depsgraph_get()


def tail_world(bone):
    pb = rig.pose.bones[bone]
    return rig.matrix_world @ pb.tail


SIGN = {}
for name in BONES:
    if name.split(".")[0] in ("thigh", "shin", "foot", "upper_arm", "forearm"):
        pb = rig.pose.bones[name]
        before = tail_world(name).copy()
        pb.rotation_euler.x = 0.3
        bpy.context.view_layer.update()
        after = tail_world(name)
        pb.rotation_euler.x = 0.0
        bpy.context.view_layer.update()
        if name.startswith("foot"):
            SIGN[name] = 1 if after.z > before.z else -1   # +면 발끝이 들림
        else:
            SIGN[name] = 1 if after.y < before.y else -1   # +면 앞으로(-Y) 감

# ── 키 포즈 (도) — walk-cycle.md: Contact / Down / Pass / Up ───────
# 앞다리(F)와 뒷다리(B) 기준. 반 사이클(12프레임) 뒤엔 좌우를 바꾼다.
POSES = [
    # (frame offset, name, F:(thigh, shin, foot), B:(thigh, shin, foot), arm swing, chest twist)
    (0, "Contact", (26, -4, 14), (-22, -12, -18), 22, 1.0),
    (3, "Down", (18, -22, 0), (-12, -48, -28), 16, 0.7),
    (6, "Pass", (2, -6, 0), (12, -62, 6), 0, 0.0),
    (9, "Up", (-14, -2, -14), (28, -34, 10), -12, -0.6),
]
# 반 사이클 뒤 거울: F↔B 를 다리 단위로 맞바꿈
# B다리(뒤)가 Pass에서 앞으로 나와 Contact(12)에서 앞다리가 되는 흐름.


def pose_at(off, side_front):
    """off(0~11) 포즈를 side_front('R' 또는 'L')가 앞다리인 상태로 건다."""
    name_back = "L" if side_front == "R" else "R"
    for po in POSES:
        if po[0] == off:
            _, _, F, B, armsw, tw = po
    for side, (th, sh, ft) in ((side_front, F), (name_back, B)):
        rig.pose.bones[f"thigh.{side}"].rotation_euler.x = math.radians(th) * SIGN[f"thigh.{side}"]
        rig.pose.bones[f"shin.{side}"].rotation_euler.x = math.radians(sh) * SIGN[f"shin.{side}"]
        rig.pose.bones[f"foot.{side}"].rotation_euler.x = math.radians(ft) * SIGN[f"foot.{side}"]
    # 팔은 다리와 반대: 앞다리 반대쪽 팔이 앞으로
    arm_fwd = name_back
    for side, sw in ((arm_fwd, armsw), (side_front, -armsw)):
        rig.pose.bones[f"upper_arm.{side}"].rotation_euler.x = math.radians(sw) * SIGN[f"upper_arm.{side}"]
        bend = 12 + max(sw, 0) * 0.8
        rig.pose.bones[f"forearm.{side}"].rotation_euler.x = math.radians(bend) * SIGN[f"forearm.{side}"]
    # 골반·가슴 비틀기 (앞다리 쪽 골반이 앞으로, 가슴은 반대)
    tw_sign = 1 if side_front == "R" else -1
    rig.pose.bones["pelvis"].rotation_euler.y = math.radians(6 * tw) * tw_sign
    rig.pose.bones["chest"].rotation_euler.y = math.radians(-9 * tw) * tw_sign
    rig.pose.bones["head"].rotation_euler.y = math.radians(4 * tw) * tw_sign
    # 골반 높이: 가장 낮은 발 점이 땅(z=0)에 닿게
    pel = rig.pose.bones["pelvis"]
    pel.location = (0, 0, 0)
    bpy.context.view_layer.update()
    low = min(p.matrix_world.translation.z for p in CONTACT_PTS)
    pel.location = (0, -low, 0)      # pelvis 뼈의 로컬 Y = 월드 +Z
    bpy.context.view_layer.update()


KEY_BONES = [b for b in BONES if b != "root"]


def key_all(frame):
    for b in KEY_BONES:
        pb = rig.pose.bones[b]
        pb.keyframe_insert("rotation_euler", frame=frame, group=b)
        if b == "pelvis":
            pb.keyframe_insert("location", frame=frame, group=b)


rig.animation_data_create()
action = bpy.data.actions.new(ACTION_NAME)
action.use_fake_user = True
rig.animation_data.action = action

for half, front in ((0, "R"), (HALF, "L")):
    for i, off in enumerate((0, 3, 6, 9)):
        pose_at(off, front)
        key_all(START + half + i * Q)
pose_at(0, "R")
key_all(START + CYCLE)                      # 루프: 마지막 = 처음

# 보폭 재기 → 루트 이동 속도 (디딤발이 땅에 붙어 있도록)
pose_at(0, "R")
heel_r0 = bpy.data.objects["PT_heel.R"].matrix_world.translation.y
pose_at(0, "L")
heel_r12 = bpy.data.objects["PT_heel.R"].matrix_world.translation.y
pose_at(0, "R")
stride = abs(heel_r12 - heel_r0)            # 반 사이클 동안 디딤발이 뒤로 가는 거리
travel = stride * 2                          # 한 사이클 이동 거리
root = rig.pose.bones["root"]               # root 뼈 로컬 Y = 월드 +Y
root.location = (0, 0, 0)
root.keyframe_insert("location", index=1, frame=START, group="root")
root.location = (0, -travel, 0)
root.keyframe_insert("location", index=1, frame=START + CYCLE, group="root")
root.location = (0, 0, 0)


def fcurves_of(act):
    try:
        from bpy_extras import anim_utils
        slot = rig.animation_data.action_slot
        cb = anim_utils.action_get_channelbag_for_slot(act, slot)
        if cb is not None:
            return list(cb.fcurves)
    except Exception:
        pass
    return list(act.fcurves)                 # 4.3 이하


# 블로킹(stepped) → 스플라인(Bezier) 순서: 스킬의 Graph Editor 워크플로
fcs = fcurves_of(action)
for fc in fcs:
    for kp in fc.keyframe_points:
        kp.interpolation = "CONSTANT"
for fc in fcs:
    is_root = 'pose.bones["root"]' in fc.data_path
    for kp in fc.keyframe_points:
        kp.interpolation = "LINEAR" if is_root else "BEZIER"
        kp.handle_left_type = kp.handle_right_type = "AUTO_CLAMPED"
    m = fc.modifiers.new("CYCLES")
    if is_root:
        m.mode_before = m.mode_after = "REPEAT_OFFSET"
    fc.update()

# 루프 이음새 검사 + scale 키 없음 검사
bad = []
for fc in fcs:
    if "scale" in fc.data_path:
        bad.append(f"scale key: {fc.data_path}")
    if 'pose.bones["root"]' in fc.data_path:
        continue
    a, b = fc.evaluate(START), fc.evaluate(START + CYCLE)
    if abs(a - b) > 1e-4:
        bad.append(f"seam: {fc.data_path}[{fc.array_index}] {a:.4f} vs {b:.4f}")
print(f"[walk] keys={sum(len(f.keyframe_points) for f in fcs)} fcurves={len(fcs)} "
      f"stride={stride:.3f}m travel/cycle={travel:.3f}m speed={travel / (CYCLE / FPS):.2f}m/s")
print("[walk] QA:", "OK" if not bad else bad)

# NLA 스트립으로도 등록(게임 내보내기용), 재생은 액션으로
track = rig.animation_data.nla_tracks.new()
track.name = "Walk"
strip = track.strips.new(ACTION_NAME, START, action)
strip.repeat = 1
track.mute = True                           # 렌더는 활성 액션 사용

# ── 바닥 · 카메라 · 조명 ──────────────────────────────────────
TILE = 0.5
nx, ny = 44, 60
verts, faces, mats = [], [], []
for j in range(ny + 1):
    for i in range(nx + 1):
        verts.append((-nx * TILE / 2 + i * TILE, 4 - j * TILE, 0))
for j in range(ny):
    for i in range(nx):
        a = j * (nx + 1) + i
        faces.append((a, a + 1, a + nx + 2, a + nx + 1))
        mats.append((i + j) % 2)
me = bpy.data.meshes.new("GEO_Floor")
me.from_pydata(verts, [], faces)
me.materials.append(M_TILE_A)
me.materials.append(M_TILE_B)
for p, mi in zip(me.polygons, mats):
    p.material_index = mi
floor = bpy.data.objects.new("GEO_Floor", me)
scene.collection.objects.link(floor)

target = bpy.data.objects.new("CAM_Target", None)
scene.collection.objects.link(target)
target.location = (0, -0.4, 0.85)
cam_data = bpy.data.cameras.new("CAM")
cam_data.lens = 40
cam = bpy.data.objects.new("CAM", cam_data)
scene.collection.objects.link(cam)
cam.location = (4.6, -3.0, 1.55)
bpy.context.view_layer.update()
for o in (target, cam):                     # 캐릭터와 같이 이동
    mw = o.matrix_world.copy()
    bone_parent(o, "root")
    o.matrix_world = mw
tt = cam.constraints.new("TRACK_TO")
tt.target = target
tt.track_axis, tt.up_axis = "TRACK_NEGATIVE_Z", "UP_Y"
scene.camera = cam

sun_d = bpy.data.lights.new("SUN", "SUN")
sun_d.energy = 3.5
sun_d.angle = math.radians(8)
sun = bpy.data.objects.new("SUN", sun_d)
sun.rotation_euler = (math.radians(50), 0, math.radians(35))
scene.collection.objects.link(sun)
world = bpy.data.worlds.new("World")
scene.world = world
world.color = (0.55, 0.62, 0.75)
try:
    world.use_nodes = True
except Exception:
    pass
bg = world.node_tree.nodes.get("Background") if world.node_tree else None
if bg:
    bg.inputs["Color"].default_value = (0.55, 0.62, 0.75, 1)
    bg.inputs["Strength"].default_value = 0.8

# ── 렌더 설정 ────────────────────────────────────────────────
w, h = (int(v) for v in args.res.lower().split("x"))
scene.render.resolution_x, scene.render.resolution_y = w, h
scene.render.resolution_percentage = 100
engine_ok = False
if args.engine == "eevee":
    for eid in ("BLENDER_EEVEE", "BLENDER_EEVEE_NEXT"):
        try:
            scene.render.engine = eid
            engine_ok = True
            break
        except Exception:
            pass
    if engine_ok:
        try:
            scene.eevee.taa_render_samples = 16
        except Exception:
            pass
if not engine_ok:
    scene.render.engine = "BLENDER_WORKBENCH"
    sh = scene.display.shading
    sh.light, sh.color_type = "STUDIO", "MATERIAL"
    sh.show_shadows, sh.show_cavity = True, True
try:
    scene.view_settings.view_transform = "AgX"
except Exception:
    pass
print("[walk] engine:", scene.render.engine)

if args.blend:
    scene.frame_set(START)
    bpy.ops.wm.save_as_mainfile(filepath=bpy.path.abspath(args.blend))
    print("[walk] saved", args.blend)

if args.still:
    scene.render.image_settings.file_format = "PNG"
    scene.frame_set(args.still)
    scene.render.filepath = args.out or "//still.png"
    bpy.ops.render.render(write_still=True)
elif args.out:
    im = scene.render.image_settings
    try:
        im.media_type = "VIDEO"              # 5.x
    except Exception:
        pass
    im.file_format = "FFMPEG"
    ff = scene.render.ffmpeg
    ff.format, ff.codec = "MPEG4", "H264"
    ff.constant_rate_factor = "HIGH"
    ff.audio_codec = "NONE"
    scene.render.filepath = args.out
    bpy.ops.render.render(animation=True)
    print("[walk] rendered", args.out)
