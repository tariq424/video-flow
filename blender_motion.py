"""
blender_motion.py - motion-from-stills renderer using Blender (headless).

SHOT-LIST renderer: every scene gets a DESIGNED SHOT - establishing wide,
dolly-in to close-up, tracking pan, true telephoto zoom (FOV animation),
top view, low-angle look-up, crane-down, hero push - not ambient drift.
The camera is a real perspective camera over the still as a textured plane,
so pans show parallax (near edges sweep faster than the far edge) and the
dolly moves have true depth.

FRAMING CONTRACT: the plane IS the image (same aspect, no overscan).
zdist(f) places the camera so the frame spans f of the full-fit framing:
1.00 = the whole picture, 0.60 = a close-up. Every start/end keyframe goes
through safe(), which projects the real frame corners (lens + tilt + yaw)
onto the plane and pulls the camera in until no edge can show. Each shot's
actual coverage is logged as "blender: framing ...".

(Before 2026-11-14 the plane's half-width was mistaken for its width and
the texture was stretched over a 1.42x "overscan" plane, so a "98%" wide
shot really showed ~35% of the picture at ~4x blow-up.)

Sharpness: Flow stills are ~1376x768, below 1080p. Upscaling (lanczos +
light sharpen) adds no detail - a 60% close-up is a ~2.3x blow-up of the
source. Use Flow's 2K download for sharper close-ups.

    render_blender_storyboard(scenes, timeline_out, width, height, fps)
        scenes: [{"image": abs_path, "duration": seconds}]
        writes timeline_out (concat of the per-scene mp4s)

Blender exe: FLOW_BLENDER env or the default install paths.
"""

import os
import sys
import json
import glob
import math
import subprocess
import shutil
import threading
from concurrent.futures import ThreadPoolExecutor

math_ceil = math.ceil


BLENDER_CANDIDATES = [
    os.environ.get("FLOW_BLENDER") or "",
    r"C:\Users\Tarri\AppData\Local\Programs\Blender Foundation\blender-5.2.3-windows-x64\blender.exe",
    r"C:\Program Files\Blender Foundation\Blender 5.2\blender.exe",
    r"C:\Program Files\Blender Foundation\Blender 4.2\blender.exe",
]

# the shot list - cycled per SUB-SHOT; long scenes are cut into several
# sub-shots with HARD CUTS between them (a 47s scene with one slow move
# reads as "a zoomed image drifting" - cuts are what make shots visible)
SHOTS = ["establishing", "dolly-close", "tracking-pan", "zoom-tele",
         "top-view", "low-angle", "crane-down", "hero-push"]

SUB_SHOT_MAX_S = 14      # one designed shot lasts at most this long
UPSCALE_WIDTH = 2880
BLENDER_WORKERS = max(1, int(os.environ.get("BLENDER_WORKERS", "3")))   # Blenders drawing shots side by side


def _split_shots(shots, n):
    """Shots -> at most n lists with about the same number of frames each (longest first, onto the lightest list)."""
    n = max(1, min(n, len(shots)))
    bins = [[] for _ in range(n)]
    load = [0] * n
    for sc in sorted(shots, key=lambda x: -x["frames"]):
        k = load.index(min(load))
        bins[k].append(sc)
        load[k] += sc["frames"]
    return [b for b in bins if b]

BPY_TEMPLATE = r'''
import bpy, json, sys, os, math

argv = sys.argv[sys.argv.index("--") + 1:]
cfg = json.load(open(argv[0], encoding="utf-8"))

bpy.ops.wm.read_homefile(use_empty=True)
scene = bpy.context.scene
scene.render.resolution_x = cfg["width"]
scene.render.resolution_y = cfg["height"]
scene.render.fps = int(cfg["fps"])
scene.render.image_settings.file_format = "JPEG"
scene.render.image_settings.quality = 96
scene.render.use_file_extension = True

# workbench TEXTURE shading: the still shown unlit, exactly as generated
scene.render.engine = "BLENDER_WORKBENCH"
scene.display.shading.color_type = "TEXTURE"
scene.display.shading.light = "FLAT"   # studio light MODULATES textures (-15% luma); flat = 1:1
# Blender 4+/5 default view transform is AgX - it mutes color and darkens
# mids. 'Standard' shows the still 1:1, no film curve.
scene.view_settings.view_transform = "Standard"
scene.view_settings.look = "None"

cam_data = bpy.data.cameras.new("cam")
cam_data.lens = 50
cam = bpy.data.objects.new("cam", cam_data)
scene.collection.objects.link(cam)
scene.camera = cam

from mathutils import Euler, Vector

ASPECT = cfg["width"] / cfg["height"]
SENSOR_W = 36.0                   # Blender default; sensor_fit AUTO = horizontal for 16:9
cam_data.sensor_width = SENSOR_W
cam_data.sensor_fit = "HORIZONTAL"
HW = 0.8                          # plane half-width; the plane IS the image, no overscan

def footprint(loc, rot, lens):
    """the 4 frame corners projected onto the image plane (z=0)"""
    m = Euler(rot, "XYZ").to_matrix()
    sw, sh = SENSOR_W / 2.0, SENSOR_W / ASPECT / 2.0
    pts = []
    for dx, dy in ((-sw, -sh), (sw, -sh), (sw, sh), (-sw, sh)):
        d = m @ Vector((dx, dy, -lens))
        if d.z >= -1e-6:
            return None           # ray never hits the plane
        t = -loc[2] / d.z
        pts.append((loc[0] + t * d.x, loc[1] + t * d.y))
    return pts

def inside(loc, rot, lens):
    pts = footprint(loc, rot, lens)
    return pts is not None and all(abs(x) <= HW + 1e-6 and abs(y) <= HH + 1e-6
                                   for x, y in pts)

def safe(loc, rot, lens):
    """pull the camera toward centre / down until the frame stays on the image"""
    x, y, z = loc
    for _ in range(400):
        if inside((x, y, z), rot, lens):
            return (x, y, z)
        x, y, z = x * 0.95, y * 0.95, z * 0.99
    return (0.0, 0.0, z)

# faces (2026-12-07, Gemini judge on the Apollo render: zooms cut off the crew's heads): sc["faces"] is the union of
# every head in the still as image fractions (x0, y0, x1, y1; y0 = top). Every keyframed framing must contain it.
def _quad_has(pts, x, y):
    sign = 0
    for i in range(4):
        ax, ay = pts[i]; bx, by = pts[(i + 1) % 4]
        c = (bx - ax) * (y - ay) - (by - ay) * (x - ax)
        if abs(c) < 1e-12: continue
        if sign == 0: sign = 1 if c > 0 else -1
        elif (c > 0) != (sign > 0): return False
    return True

def contains(loc, rot, lens):
    if not FB: return True
    pts = footprint(loc, rot, lens)
    return pts is not None and all(_quad_has(pts, x, y) for x in (FB[0], FB[2]) for y in (FB[1], FB[3]))

def keep(loc, rot, lens):
    """move toward the heads and pull back until every head is in frame (and the frame stays on the image)"""
    if contains(loc, rot, lens): return loc
    cx, cy = (FB[0] + FB[2]) / 2, (FB[1] + FB[3]) / 2
    x, y, z = loc
    zmax = zdist(1.0, lens)
    # slide toward the heads at this distance first, and pull back only if they still do not fit - pulling back first
    # sent every keyframe of a shot to the same widest framing and the shot stood still (scenes 2 and 9, 2026-12-07)
    for _ in range(40):
        x += (cx - x) * 0.15; y += (cy - y) * 0.15
        p = safe((x, y, z), rot, lens)
        if contains(p, rot, lens): return p
    for _ in range(200):
        z = min(z * 1.02, zmax)
        p = safe((cx, cy, z), rot, lens)
        if contains(p, rot, lens): return p
    return safe((cx, cy, zmax), rot, lens)

def coverage(loc, rot, lens):
    """fraction of the image WIDTH the frame spans (for the log)"""
    pts = footprint(loc, rot, lens) or [(0, 0)]
    xs = [p[0] for p in pts]
    return (max(xs) - min(xs)) / (2 * HW)

OUT = cfg["out_dir"]
for k, sc in enumerate(cfg["scenes"], 1):
    img = bpy.data.images.load(sc["image"])
    iw, ih = img.size

    HH = HW * ih / iw                         # plane keeps the image's own aspect
    IMG_W, IMG_H = 2 * HW, 2 * HH
    FIT_W = min(IMG_W, IMG_H * ASPECT)        # widest frame that stays on the image

    def zdist(frac, lens=50.0):
        """camera height showing `frac` of the full-fit framing (1.0 = whole picture)"""
        return FIT_W * frac * lens / SENSOR_W

    pw, ph = HW, HH
    mesh = bpy.data.meshes.new("plane%02d" % k)
    mesh.from_pydata([(-pw, -ph, 0), (pw, -ph, 0), (pw, ph, 0), (-pw, ph, 0)],
                     [], [(0, 1, 2, 3)])
    mesh.update()
    mesh.uv_layers.new()
    uvs = mesh.uv_layers[0].data
    for loop_id, uv in enumerate(uvs):
        uv.uv = [(0, 0), (1, 0), (1, 1), (0, 1)][loop_id]
    obj = bpy.data.objects.new("plane%02d" % k, mesh)
    scene.collection.objects.link(obj)

    mat = bpy.data.materials.new("mat%02d" % k)
    mat.use_nodes = True
    nt = mat.node_tree
    tex = nt.nodes.new("ShaderNodeTexImage")
    tex.image = img
    nt.links.new(tex.outputs["Color"], nt.nodes["Principled BSDF"].inputs["Base Color"])
    obj.data.materials.append(mat)

    FB = None
    if sc.get("faces"):
        # image fractions -> plane coordinates (image top = +y); a head touching the picture's edge is held 1% inside it,
        # or the frame could only contain it exactly on the edge and every keyframe collapsed to one framing
        a = [max(0.01, sc["faces"][0]), max(0.01, sc["faces"][1]), min(0.99, sc["faces"][2]), min(0.99, sc["faces"][3])]
        FB = ((a[0] - 0.5) * IMG_W, (0.5 - a[3]) * IMG_H, (a[2] - 0.5) * IMG_W, (0.5 - a[1]) * IMG_H)

    f0, f1 = 1, sc["frames"]
    shot = sc["shot"]

    # the camera is shared by every shot: drop the previous shot's keyframes,
    # or its lens zoom / tilt fcurves silently override this shot's values
    cam.animation_data_clear()
    cam_data.animation_data_clear()
    cam_data.lens = 50
    cam.location = (0.0, 0.0, zdist(0.95))
    cam.rotation_euler = (0.0, 0.0, 0.0)
    f_end_loc = None
    f_end_rot = None
    f_end_lens = None

    # every offset is a fraction of the IMAGE half-size; every distance a
    # fraction of the full-fit framing. safe() then guarantees no edge shows.
    if shot == "establishing":
        # the whole picture, slow push to settle the framing
        cam.location = (0.0, 0.0, zdist(1.00)); f_end_loc = (0.0, 0.0, zdist(0.85))
    elif shot == "dolly-close":
        # wide three-quarter start -> close-up on a region (60% of the frame)
        cam.location = (-HW * 0.06, HH * 0.04, zdist(0.95))
        f_end_loc = (HW * 0.25, -HH * 0.20, zdist(0.60))
    elif shot == "tracking-pan":
        # lateral track edge to edge at 70% framing
        xmax = HW * (1 - 0.70)
        cam.location = (-xmax, 0.0, zdist(0.70)); f_end_loc = (xmax, 0.0, zdist(0.70))
    elif shot == "zoom-tele":
        # TRUE zoom: optics change, camera does not move (whole frame -> 60%)
        cam_data.lens = 38
        cam.location = (HW * 0.05, -HH * 0.05, zdist(1.00, 38))
        f_end_lens = 38 / 0.60
    elif shot == "top-view":
        # flat, head-on: the still as-is, slow settle
        cam.location = (0.0, 0.0, zdist(1.00)); f_end_loc = (0.0, 0.0, zdist(0.92))
    elif shot == "low-angle":
        # camera low, pitched up: keystone perspective, "billboard from below"
        cam.location = (HW * 0.05, -HH * 0.45, zdist(0.70))
        cam.rotation_euler = (math.radians(10.0), 0.0, 0.0)
        f_end_loc = (-HW * 0.05, -HH * 0.15, zdist(0.70))
        f_end_rot = (math.radians(3.0), 0.0, 0.0)
    elif shot == "crane-down":
        # vertical move top -> bottom at 70% framing
        ym = HH * (1 - 0.70)
        cam.location = (0.0, ym, zdist(0.70)); f_end_loc = (0.0, -ym, zdist(0.70))
    elif shot == "hero-push":
        # low three-quarter hero: offset, pitched, yawed, pushing in
        cam.location = (HW * 0.06, -HH * 0.10, zdist(0.72))
        cam.rotation_euler = (math.radians(5.0), 0.0, math.radians(-2.5))
        f_end_loc = (HW * 0.05, -HH * 0.05, zdist(0.50))
        f_end_rot = (math.radians(2.0), 0.0, math.radians(-1.0))
    else:
        cam.location = (0.0, 0.0, zdist(0.95)); f_end_loc = (0.0, 0.0, zdist(0.80))

    lens0 = cam_data.lens
    lens1 = f_end_lens if f_end_lens is not None else lens0
    rot0 = tuple(cam.rotation_euler)
    rot1 = f_end_rot if f_end_rot is not None else rot0
    cam.location = keep(safe(tuple(cam.location), rot0, lens0), rot0, lens0)
    if f_end_loc is not None:
        f_end_loc = keep(safe(f_end_loc, rot1, lens1), rot1, lens1)
    if FB and f_end_loc is not None and f_end_lens is None and             sum((a - b) ** 2 for a, b in zip(f_end_loc, tuple(cam.location))) ** 0.5 < 0.02 * cam.location[2]:
        s0 = tuple(cam.location)
        for f in (0.90, 0.94, 0.97):   # the heads left no room for the designed move: push in as far as they allow
            e = keep(safe((s0[0], s0[1], s0[2] * f), rot1, lens1), rot1, lens1)   # slides to stay on the heads
            if contains(e, rot1, lens1) and e[2] < s0[2] * 0.99: f_end_loc = e; break
        else:
            st = keep(safe((s0[0], s0[1], s0[2] * 1.08), rot0, lens0), rot0, lens0)   # or start a little wider
            if contains(st, rot0, lens0) and abs(st[2] - s0[2]) > 0.01 * s0[2]: cam.location = st
    end_for_log = f_end_loc if f_end_loc is not None else tuple(cam.location)
    if f_end_loc is None and f_end_lens is not None:
        if not inside(end_for_log, rot1, lens1):     # lens change alone can't leave the image
            lens1 = f_end_lens = lens0
        while lens1 > lens0 and not contains(end_for_log, rot1, lens1):   # zoom only as far as the heads allow
            lens1 = f_end_lens = max(lens0, lens1 * 0.97)
    if FB:
        print("BLENDER_FACES %d heads kept: start=%s end=%s" % (k, contains(tuple(cam.location), rot0, lens0),
                                                               contains(end_for_log, rot1, lens1)), flush=True)
    print("BLENDER_FRAMING %d %s start=%.0f%% end=%.0f%% of image width"
          % (k, shot, 100 * coverage(tuple(cam.location), rot0, lens0),
             100 * coverage(end_for_log, rot1, lens1)), flush=True)

    cam.keyframe_insert(data_path="location", frame=f0)
    if f_end_loc is not None:
        cam.location = f_end_loc
        cam.keyframe_insert(data_path="location", frame=f1)
    if f_end_rot is not None:
        cam.keyframe_insert(data_path="rotation_euler", frame=f0)
        cam.rotation_euler = f_end_rot
        cam.keyframe_insert(data_path="rotation_euler", frame=f1)
    if f_end_lens is not None:
        cam_data.keyframe_insert(data_path="lens", frame=f0)
        cam_data.lens = f_end_lens
        cam_data.keyframe_insert(data_path="lens", frame=f1)

    scene.frame_start = f0
    scene.frame_end = f1
    # named by the shot's TIMELINE number (sc["n"]), which is what the encoder
    # looks for - not k, which skips spliced clips / orbits
    frames_dir = os.path.join(OUT, "frames_%02d" % sc["n"])
    os.makedirs(frames_dir, exist_ok=True)
    scene.render.filepath = os.path.join(frames_dir, "frame_")
    print("BLENDER_SCENE_START %d (%s)" % (sc["n"], shot), flush=True)   # the shot's own number (several Blenders)
    bpy.ops.render.render(animation=True)
    print("BLENDER_SCENE_DONE %d frames=%d dir=%s"
          % (sc["n"], f1 - f0 + 1, frames_dir), flush=True)
    # this shot's plane must not overlap (z-fight with) the next shot's
    bpy.data.objects.remove(obj, do_unlink=True)

json.dump({"ok": True}, open(os.path.join(OUT, "blender_done.json"), "w"))
print("BLENDER_ALL_DONE", flush=True)
'''


YUNET = os.environ.get("FLOW_YUNET") or "F:/code/video-studio-test/models/face_detection_yunet_2023mar.onnx"


def head_box(image, min_frac=0.05):
    """The union of every head in a still as image fractions (x0, y0, x1, y1; y0 = top), with room above the face for
    hair / a helmet and below for the chin - or None (no face, no detector). Crowd faces under min_frac of the
    picture height are ignored (a beach of spectators must not pin the camera to the full frame)."""
    try:
        import cv2
        if not os.path.isfile(YUNET):
            return None
        img0 = cv2.imread(str(image))
        if img0 is None:
            return None
        H0, W0 = img0.shape[:2]
        boxes = []
        # YuNet finds big faces best near 800 px wide and small ones near 1600: look at both sizes. A helmet visor or a
        # face in shadow scores lower (Aldrin's visor: 0.64-0.8): a second, looser pass for big faces only.
        for thr, least in ((0.8, min_frac), (0.6, max(min_frac, 0.06))):
            for tw in (800, 1600):
                img = cv2.resize(img0, (tw, max(1, round(H0 * tw / W0)))) if W0 > tw else img0
                h, w = img.shape[:2]
                det = cv2.FaceDetectorYN.create(YUNET, "", (w, h), thr, 0.3, 50)
                _, found = det.detect(img)
                boxes += [((f[0] - 0.3 * f[2]) / w, (f[1] - 0.6 * f[3]) / h, (f[0] + 1.3 * f[2]) / w, (f[1] + 1.3 * f[3]) / h)
                          for f in (found if found is not None else []) if f[3] / h >= least]
            if boxes:
                break
        if not boxes:
            return None
        return [float(max(0.0, min(b[0] for b in boxes))), float(max(0.0, min(b[1] for b in boxes))),
                float(min(1.0, max(b[2] for b in boxes))), float(min(1.0, max(b[3] for b in boxes)))]
    except Exception:
        return None


def content_box(image, max_share=0.92):
    """A still padded onto a plain or blurred canvas (a diagram on white, a photo over its own blurred fill): the box of
    the real picture inside it, as image fractions - or None when the picture fills the frame. The camera then keeps the
    whole picture in shot instead of pushing into the padding's edge (2026-12-07: a splashdown photo's balloons and a
    NASA diagram's title were cut by the close shot)."""
    try:
        import cv2
        import numpy as np
        img = cv2.imread(str(image), cv2.IMREAD_GRAYSCALE)
        if img is None:
            return None
        h0, w0 = img.shape[:2]
        img = cv2.resize(img, (640, max(1, round(h0 * 640 / w0))))
        h, w = img.shape[:2]
        edge = np.abs(cv2.Laplacian(img, cv2.CV_32F))
        rows, cols = edge.mean(axis=1), edge.mean(axis=0)
        thr_r, thr_c = 0.15 * np.percentile(rows, 90), 0.15 * np.percentile(cols, 90)
        ys, xs = np.where(rows > thr_r)[0], np.where(cols > thr_c)[0]
        if not len(ys) or not len(xs):
            return None
        box = [xs[0] / w, ys[0] / h, (xs[-1] + 1) / w, (ys[-1] + 1) / h]
        if (box[2] - box[0]) * (box[3] - box[1]) > max_share:
            return None
        if not ((box[0] > 0.02 and box[2] < 0.98) or (box[1] > 0.02 and box[3] < 0.98)):
            return None   # padding sits on both sides of a padded still; a dark sky over a landscape is not padding
        pad = 0.01
        return [float(max(0.0, box[0] - pad)), float(max(0.0, box[1] - pad)), float(min(1.0, box[2] + pad)), float(min(1.0, box[3] + pad))]
    except Exception:
        return None


def _probe_duration(path):
    """Seconds of a media file (0.0 when ffprobe can't read it)."""
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                        "-of", "default=nw=1:nk=1", path], capture_output=True, text=True)
    try:
        return float(r.stdout.strip())
    except ValueError:
        return 0.0


def find_blender():
    for cand in BLENDER_CANDIDATES:
        if cand and os.path.isfile(cand):
            return cand
    hits = glob.glob(r"C:\Users\Tarri\AppData\Local\Programs\Blender Foundation\*\blender.exe")
    if hits:
        return sorted(hits)[-1]
    hits = glob.glob(r"C:\Program Files\Blender Foundation\*\blender.exe")
    return sorted(hits)[-1] if hits else None


def render_blender_storyboard(scenes, timeline_out, width=1920, height=1080, fps=30):
    """scenes: [{"image", "duration", "mode"?, "video"?}] -> per-scene clips
    concatenated into timeline_out.

    Modes:
      blender (default) - the still is cut into SUB-SHOTS of <= SUB_SHOT_MAX_S
        with HARD CUTS between designed shots (wide -> dolly -> tele ...),
        so the camera language is visible even on long scenes
      3d_orbit - the still goes through Hunyuan3D -> Blender orbit composited
        over the static still; ANY failure falls back to the blender path
      video - scenes["video"] (scene_NN.mp4) is normalized and spliced as-is

    Raises RuntimeError with the failure reason when Blender is missing or a
    mandatory stage fails."""
    blender = find_blender()
    if not blender:
        raise RuntimeError("blender.exe not found - set FLOW_BLENDER")
    t_start = __import__("time").time()

    out_dir = os.path.join(os.path.dirname(timeline_out), "blender_work")
    os.makedirs(out_dir, exist_ok=True)
    for old in glob.glob(os.path.join(out_dir, "motion_scene_*.mp4")):
        os.remove(old)

    # upscale pool: every unique still once
    upscaled_map, big_ups = {}, []
    for i, s in enumerate(scenes, 1):
        # a scene's own still plus any extra stills ([VIDEO] scenes)
        for k, raw in enumerate([s["image"]] + list(s.get("extras") or [])):
            src = os.path.abspath(raw)
            if src in upscaled_map:
                continue
            up = os.path.join(out_dir, f"up_{i:02d}{'' if k == 0 else chr(97 + k)}.jpg")
            r = subprocess.run(
                ["ffmpeg", "-y", "-loglevel", "error", "-i", src,
                 "-vf", f"scale={UPSCALE_WIDTH}:-2:flags=lanczos,"
                        f"unsharp=5:5:0.4:3:3:0.0",
                 "-q:v", "2", up],
                capture_output=True, text=True)
            upscaled_map[src] = up if (r.returncode == 0 and os.path.isfile(up)) else src
            try:   # Grok Bot 2026-12-16: small media is used, not rejected - log every still upscaled more than 2x
                from PIL import Image
                with Image.open(src) as im:
                    w0 = im.size[0]
                if w0 and UPSCALE_WIDTH / w0 > 2:
                    big_ups.append(f"{os.path.basename(src)} {w0}px x{UPSCALE_WIDTH / w0:.1f}")
            except Exception:
                pass
    print(f"blender: {len(upscaled_map)} still(s) upscaled to "
          f"{UPSCALE_WIDTH}px (sharpened)")
    if big_ups:
        print(f"blender: {len(big_ups)} still(s) upscaled more than 2x: " + "; ".join(big_ups))

    # plan: (kind, payload) per output part, in timeline order
    plan = []            # [("shots", cfg_scene), ("file", path)]
    shot_cursor = 0
    for i, s in enumerate(scenes, 1):
        frames = max(int(round(float(s["duration"]) * fps)), fps // 2)
        mode = (s.get("mode") or "blender").lower()
        image = upscaled_map.get(os.path.abspath(s["image"]),
                                 os.path.abspath(s["image"]))

        if mode == "3d_orbit":
            print(f"scene {i:02d}: [3D_ORBIT] {frames} frames "
                  f"({frames / fps:.1f}s)")
            try:
                from hunyuan3d_client import image_to_mesh, describe_backend
                glb = os.path.join(out_dir, f"mesh_{i:02d}.glb")
                image_to_mesh(s["image"], glb, timeout_s=int(
                    os.environ.get("FLOW_3D_TIMEOUT", "1200")))
                from blender_3d import render_3d_orbit
                part = os.path.join(out_dir, f"motion_scene_{i:02d}.mp4")
                render_3d_orbit(glb, image, part, frames / fps,
                                width=width, height=height, fps=fps)
                plan.append(("file", part))
                continue
            except Exception as e:
                print(f"scene {i:02d}: 3D ORBIT FAILED ({str(e)[:160]}) - "
                      f"falling back to the 2.5D shot list", flush=True)

        continue_from_clip = False
        if mode == "video":
            vp = s.get("video")
            if vp and os.path.isfile(vp):
                part = os.path.join(out_dir, f"motion_scene_{i:02d}.mp4")
                clip_frames = int(_probe_duration(vp) * fps)
                rem = frames - clip_frames
                # a clip at most 2s short: hold its last frame to fill the slot;
                # much shorter: play it whole, then continue with camera shots
                # over its last frame (scene_NN.jpg); longer: trim
                hold = rem > 0 and rem <= 2 * fps
                use = frames if (hold or rem <= 0) else clip_frames
                vf = (f"scale={width}:{height}:force_original_aspect_ratio="
                      f"decrease,pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,fps={fps}")
                if hold:
                    vf += f",tpad=stop_mode=clone:stop={rem + fps}"
                r = subprocess.run(
                    ["ffmpeg", "-y", "-loglevel", "error", "-i", vp, "-vf", vf,
                     "-frames:v", str(use), "-an",       # narration is the only audio
                     "-c:v", "libx264", "-preset", "slow", "-crf", "17",
                     "-pix_fmt", "yuv420p", part],
                    capture_output=True, text=True)
                if r.returncode == 0 and os.path.isfile(part) and clip_frames > 0:
                    plan.append(("file", part))
                    if use >= frames:
                        how = (f"last frame held {rem / fps:.1f}s" if hold
                               else "trimmed to its slot" if rem < 0 else "exact fit")
                        print(f"scene {i:02d}: [VIDEO] spliced {os.path.basename(vp)} "
                              f"({clip_frames / fps:.1f}s clip, {how})")
                        continue
                    n_extra = len(s.get("extras") or [])
                    print(f"scene {i:02d}: [VIDEO] spliced {os.path.basename(vp)} "
                          f"({clip_frames / fps:.1f}s), then {rem / fps:.1f}s of camera "
                          f"shots over " + (f"{n_extra} extra still(s)" if n_extra
                                            else "its last frame"))
                    frames = rem
                    continue_from_clip = True
                else:
                    print(f"scene {i:02d}: video splice failed ({r.stderr[:120]}) "
                          "- falling back to the 2.5D shot list")
            else:
                print(f"scene {i:02d}: [VIDEO] tag but no scene_{i:02d}.mp4 "
                      "found - falling back to the 2.5D shot list")

        # after a clip, the time left is covered by the scene's extra stills
        # (one or more shots each, hard cuts between them); without extras,
        # by camera shots over the clip's last frame
        extras_up = [upscaled_map.get(os.path.abspath(e), os.path.abspath(e))
                     for e in (s.get("extras") or [])] if continue_from_clip else []

        # blender sub-shots: hard cuts every <= SUB_SHOT_MAX_S
        n_sub = max(1, math_ceil(frames / (SUB_SHOT_MAX_S * fps)), len(extras_up))
        n_sub = min(n_sub, max(1, frames // max(1, fps)))   # no shot under ~1s
        base = frames // n_sub
        extra = frames - base * n_sub
        print(f"scene {i:02d}: [BLENDER] {n_sub} shot(s) x ~"
              f"{base / fps:.1f}s")
        for j in range(n_sub):
            f = base + (1 if j < extra else 0)
            shot_image = extras_up[j % len(extras_up)] if extras_up else image
            if continue_from_clip and j == 0 and not extras_up:
                shot = "establishing"     # starts on the full frame = the clip's end
            else:
                shot = SHOTS[shot_cursor % len(SHOTS)]
                shot_cursor += 1
            plan.append(("shots", {"image": shot_image, "frames": f,
                                   "shot": shot, "n": len(plan) + 1}))

    # render every "shots" part via one Blender pass
    cfg_scenes = [p[1] for p in plan if p[0] == "shots"]
    heads = {}
    for c in cfg_scenes:   # every shot keeps the still's heads (or a padded still's whole picture) in frame
        if c["image"] not in heads:
            heads[c["image"]] = head_box(c["image"]) or content_box(c["image"])
        if heads[c["image"]]:
            c["faces"] = heads[c["image"]]
    if cfg_scenes:
        cfg_path = os.path.join(out_dir, "blender_cfg.json")
        with open(cfg_path, "w", encoding="utf-8") as f:
            json.dump({"scenes": cfg_scenes, "out_dir": out_dir,
                       "width": width, "height": height, "fps": fps}, f, indent=1)
        bpy_path = os.path.join(out_dir, "blender_build.py")
        with open(bpy_path, "w", encoding="utf-8") as f:
            f.write(BPY_TEMPLATE)

        total_frames = sum(s["frames"] for s in cfg_scenes)
        print(f"blender: {blender}")
        print("blender: shot plan -> " +
              ", ".join(f"{s['n']}:{s['shot']}" for s in cfg_scenes))
        print(f"blender: {len(cfg_scenes)} sub-shot(s), {total_frames} frames "
              f"@ {fps}fps ({total_frames / fps:.2f}s)")
        import interlock   # the shared GPU lock (Video Studio's) for this render only; Blender's exit frees the VRAM
        # Grok Bot's review 2026-12-15: one Blender drew 6347 frames one after another (~0.1 s each, ~11 min). The shots
        # are independent (own frames_NN folder each), so BLENDER_WORKERS Blenders draw them side by side, same output.
        chunks = _split_shots(cfg_scenes, BLENDER_WORKERS)
        gpu = interlock.gpu("Blender render, %d shot(s)" % len(cfg_scenes), log=lambda m: print("blender: " + m, flush=True))
        done = [0]
        lock = threading.Lock()
        with gpu:
            procs = []
            try:
                for w, chunk in enumerate(chunks):
                    cp = cfg_path if len(chunks) == 1 else os.path.join(out_dir, f"blender_cfg_{w}.json")
                    if cp != cfg_path:
                        with open(cp, "w", encoding="utf-8") as f:
                            json.dump({"scenes": chunk, "out_dir": out_dir,
                                       "width": width, "height": height, "fps": fps}, f, indent=1)
                    procs.append(subprocess.Popen(
                        [blender, "-b", "--python", bpy_path, "--", cp],
                        stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                        cwd=out_dir, text=True, encoding="utf-8", errors="replace"))
                if len(procs) > 1:
                    print(f"blender: {len(procs)} Blender processes side by side", flush=True)

                def follow(proc):
                    for line in proc.stdout:
                        line = line.rstrip()
                        if line.startswith("BLENDER_SCENE_DONE"):
                            with lock:
                                done[0] += 1
                                print(f"blender: shot {line.split()[1]} rendered "
                                      f"({done[0]}/{len(cfg_scenes)})", flush=True)
                        elif line.startswith("BLENDER_FRAMING"):
                            print("blender: framing " + line.split(" ", 2)[2], flush=True)
                    proc.wait()

                readers = [threading.Thread(target=follow, args=(pr,), daemon=True) for pr in procs]
                for th in readers:
                    th.start()
                for th in readers:
                    th.join()
            finally:
                for proc in procs:   # never release the GPU while one of our Blenders still runs on it
                    if proc.poll() is None:
                        proc.kill()
                        proc.wait()
        bad = [pr.returncode for pr in procs if pr.returncode != 0]
        if bad and len(procs) > 1:
            # Grok Bot's review: side-by-side Blenders can run out of VRAM on heavy shots - redo only the shots whose
            # frames are missing, in ONE Blender, before giving up
            redo = [sc for sc in cfg_scenes if len(glob.glob(os.path.join(out_dir, "frames_%02d" % sc["n"], "frame_*.jpg")))
                    < sc["frames"] - 1]
            print(f"blender: {len(bad)} of {len(procs)} Blender(s) failed (exit {bad[0]}) - redrawing "
                  f"{len(redo)} shot(s) in one Blender", flush=True)
            bad = []
            if redo:
                for sc in redo:
                    shutil.rmtree(os.path.join(out_dir, "frames_%02d" % sc["n"]), ignore_errors=True)
                cp = os.path.join(out_dir, "blender_cfg_redo.json")
                with open(cp, "w", encoding="utf-8") as f:
                    json.dump({"scenes": redo, "out_dir": out_dir, "width": width, "height": height, "fps": fps}, f, indent=1)
                with interlock.gpu("Blender redo, %d shot(s)" % len(redo), log=lambda m: print("blender: " + m, flush=True)):
                    r = subprocess.run([blender, "-b", "--python", bpy_path, "--", cp], cwd=out_dir,
                                       capture_output=True, text=True, encoding="utf-8", errors="replace")
                if r.returncode != 0:
                    bad = [r.returncode]
        if bad:
            raise RuntimeError(f"blender exited {bad[0]} "
                               f"({done[0]}/{len(cfg_scenes)} shots rendered)")

        # encode each sub-shot's JPEG sequence, then clean the frames away (a few at a time)
        def encode(sc):
            k = sc["n"]
            frames_dir = os.path.join(out_dir, "frames_%02d" % k)
            seq = sorted(glob.glob(os.path.join(frames_dir, "frame_*.jpg")))
            if len(seq) < sc["frames"] - 1:
                raise RuntimeError(f"shot {k}: blender produced {len(seq)} of "
                                   f"{sc['frames']} frames")
            part = os.path.join(out_dir, f"motion_shot_{k:02d}.mp4")
            r = subprocess.run(["ffmpeg", "-y", "-loglevel", "error",
                                "-framerate", str(fps),
                                "-i", os.path.join(frames_dir, "frame_%04d.jpg"),
                                # Blender 5.2's new OCIO config darkens ~15%
                                # (out ~= in^1.15) even under the Standard view
                                # transform; ffmpeg eq gamma brightens as
                                # ^(1/g), so 1.15 restores the source luma
                                "-vf", "eq=gamma=1.15",
                                "-c:v", "libx264", "-preset", "slow", "-crf", "17",
                                "-pix_fmt", "yuv420p", part],
                               capture_output=True, text=True)
            if r.returncode != 0 or not os.path.isfile(part):
                raise RuntimeError(f"shot {k} encode failed: {r.stderr[:300]}")
            shutil.rmtree(frames_dir, ignore_errors=True)

        with ThreadPoolExecutor(max_workers=3) as ex:
            list(ex.map(encode, cfg_scenes))   # the first failed encode raises here

    # assemble the timeline in PLAN order: sub-shot clips and spliced
    # files/orbits interleaved exactly as planned
    ordered = []
    for kind, payload in plan:
        if kind == "file":
            ordered.append(payload)
        else:
            ordered.append(os.path.join(out_dir,
                                        f"motion_shot_{payload['n']:02d}.mp4"))
    missing = [p for p in ordered if not os.path.isfile(p)]
    if missing:
        raise RuntimeError(f"{len(missing)} timeline part(s) missing: "
                           f"{[os.path.basename(m) for m in missing][:5]}")
    list_path = os.path.join(out_dir, "concat_motion.txt")
    with open(list_path, "w", encoding="utf-8") as f:
        for p in ordered:
            f.write("file '" + p.replace("\\", "/") + "'\n")
    r = subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "concat",
                        "-safe", "0", "-i", list_path, "-c", "copy", timeline_out],
                       capture_output=True, text=True)
    if r.returncode != 0 or not os.path.exists(timeline_out):
        raise RuntimeError(f"ffmpeg concat failed: {r.stderr[:300]}")
    print(f"blender: timeline written -> {timeline_out} "
          f"({os.path.getsize(timeline_out) // (1024 * 1024)} MB)")
    if len(scenes) > 1:   # a whole build (not the beat editor's one scene): its time goes into the job's report
        try:
            import job_timing
            job_timing.add_stage(os.path.dirname(os.path.abspath(timeline_out)), "blender_s",
                                 __import__("time").time() - t_start, scenes=len(scenes), upscaled_over_2x=len(big_ups))
        except Exception as e:
            print(f"blender: timing not added ({type(e).__name__}: {str(e)[:80]})")
    return timeline_out


if __name__ == "__main__":
    # standalone smoke test: ONE short scene with a given shot
    img, out, shot = sys.argv[1], sys.argv[2], (sys.argv[3] if len(sys.argv) > 3 else "dolly-close")
    import tempfile
    work = tempfile.mkdtemp(prefix="bm_")
    import json as _json
    # inline single-scene run through the same pipeline
    scenes = [{"image": os.path.abspath(img), "duration": 4}]
    globals()["SHOTS"] = [shot]
    render_blender_storyboard(scenes, out, width=1280, height=720, fps=30)
