"""Render a .blend's animation to a video with its sound.

The frames are rendered one still at a time (resumable), in the background or in a window; then the frames and the
scene's sound are encoded to MP4. Run one Blender at a time: two or more instances rendering EEVEE at once fought
over the GPU and crashed (in texture loading and in the light probes).

    # 1. frames (opens a window, closes when done; run again to resume where it stopped)
    python scripts/dev_blender.py --no-build -- build/models/mimic/mimic_show_redo.blend \
        --python scripts/render_show_video.py -- --frames-dir dist/show_redo/frames [--samples 32] [--percent 100]
    # 2. video
    python scripts/dev_blender.py --no-build -- --background build/models/mimic/mimic_show_redo.blend \
        --python scripts/render_show_video.py -- --frames-dir dist/show_redo/frames --encode dist/show_redo/show.mp4

Appends to ``<frames-dir>/render.log``. The .blend is never saved.
"""

from __future__ import annotations

import argparse
import sys
import time
import traceback
from pathlib import Path

import bpy

argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
ap = argparse.ArgumentParser()
ap.add_argument("--frames-dir", required=True)
ap.add_argument("--encode", default="", help="encode the frames and the scene's sound to this .mp4 (background)")
ap.add_argument("--samples", type=int, default=32)
ap.add_argument("--percent", type=int, default=100)
ap.add_argument("--range", default="", help="start,end (default: the scene's range)")
args = ap.parse_args(argv)
ROOT = Path(__file__).resolve().parents[1]


def absolute(p: str) -> Path:
    q = Path(p)
    return q if q.is_absolute() else ROOT / q


frames_dir = absolute(args.frames_dir)
frames_dir.mkdir(parents=True, exist_ok=True)
log = open(frames_dir / "render.log", "a", encoding="utf-8")


def say(msg: str) -> None:
    log.write(f"{time.strftime('%H:%M:%S')} {msg}\n")
    log.flush()


def frame_range(sc) -> tuple[int, int]:
    if args.range:
        a, b = (int(x) for x in args.range.split(","))
        return a, b
    return sc.frame_start, sc.frame_end


def render_frames():
    try:
        sc = bpy.context.scene
        r = sc.render
        r.engine = "BLENDER_EEVEE"
        try:
            sc.eevee.taa_render_samples = args.samples
        except AttributeError:
            pass
        r.resolution_percentage = args.percent
        if hasattr(r.image_settings, "media_type"):
            r.image_settings.media_type = "IMAGE"
        r.image_settings.file_format = "PNG"
        a, b = frame_range(sc)
        say(f"frames {a}-{b} {r.resolution_x}x{r.resolution_y}@{args.percent}% samples {args.samples}")
        t0 = time.time()
        done = 0
        for f in range(a, b + 1):
            path = frames_dir / f"f{f:04d}.png"
            if path.exists():  # resume
                continue
            sc.frame_set(f)
            r.filepath = str(path)
            bpy.ops.render.render(write_still=True)
            done += 1
            if done % 10 == 0:
                say(f"frame {f} ({done} rendered, {(time.time() - t0) / done:.1f} s/frame)")
        say(f"frames done ({done} rendered) in {time.time() - t0:.0f} s")
    except Exception:
        say(traceback.format_exc())
    if not bpy.app.background:
        bpy.ops.wm.quit_blender()
    return None


def encode() -> None:
    sc = bpy.context.scene
    a, b = frame_range(sc)
    out = absolute(args.encode)
    out.parent.mkdir(parents=True, exist_ok=True)
    sounds = [s for s in (sc.sequence_editor.strips_all if sc.sequence_editor else []) if s.type == "SOUND"]
    files = [f for f in sorted(frames_dir.glob("f*.png")) if a <= int(f.stem[1:]) <= b]
    if not files:
        raise SystemExit("no frames to encode")
    # a scene of its own: the frames as an image strip and the same sound, nothing of the 3D scene
    vs = bpy.data.scenes.new("MB_video")
    vs.render.fps, vs.render.fps_base = sc.render.fps, sc.render.fps_base
    vs.render.resolution_x = int(sc.render.resolution_x * args.percent / 100)
    vs.render.resolution_y = int(sc.render.resolution_y * args.percent / 100)
    vs.render.resolution_percentage = 100
    vs.frame_start, vs.frame_end = 1, len(files)
    ed = vs.sequence_editor_create()
    strip = ed.strips.new_image("frames", str(files[0]), channel=1, frame_start=1)
    for f in files[1:]:
        strip.elements.append(f.name)
    if sounds:
        s0 = sounds[0]
        ed.strips.new_sound("music", bpy.path.abspath(s0.sound.filepath), channel=2,
                            frame_start=int(s0.frame_start - a + 1))
    r = vs.render
    if hasattr(r.image_settings, "media_type"):
        r.image_settings.media_type = "VIDEO"
    r.image_settings.file_format = "FFMPEG"
    r.ffmpeg.format = "MPEG4"
    r.ffmpeg.codec = "H264"
    r.ffmpeg.constant_rate_factor = "HIGH"
    r.ffmpeg.ffmpeg_preset = "GOOD"
    r.ffmpeg.audio_codec = "AAC"
    r.ffmpeg.audio_bitrate = 192
    r.use_sequencer = True
    r.filepath = str(out)
    bpy.ops.render.render(animation=True, scene=vs.name)
    say(f"encoded {len(files)} frames with {'sound' if sounds else 'no sound'} -> {out}")
    print("MB-VIDEO", out)


if args.encode:
    encode()
elif bpy.app.background:
    render_frames()
else:
    bpy.app.timers.register(render_frames, first_interval=3.0)
