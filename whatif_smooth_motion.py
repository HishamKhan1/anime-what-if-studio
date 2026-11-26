"""Native C-style continuous chapter encoder. No network access.

frame_at() is the approved "Preview C" camera and must never change. v0.3 only computes
the same frames on several CPU threads and keeps them in order, so output is identical.
"""
import json
import os
import shutil
import subprocess
import tempfile
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from PIL import Image, ImageOps

VERSION = 'exact-c-continuous-v022'
NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)


class Stopped(RuntimeError):
    pass


def frame_at(base, w, h, t, moving):
    # A single continuous zoom, no integer cropping or per-frame crop rounding.
    # Lanczos resize performs anti-alias filtering as it samples the fractional box.
    # Unlike direct affine sampling from a 2x master, it filters for the downscale.
    t = min(1.0, max(0.0, t))
    ease = t*t*(3.0-2.0*t)
    z = 1.0 + 0.032*ease if moving else 1.0
    W,H = base.size
    cw,ch = W/z,H/z
    left,top = (W-cw)/2,(H-ch)/2
    return base.resize((w,h), Image.Resampling.LANCZOS,
                       box=(left,top,left+cw,top+ch))


def load_base(image, w, h):
    with Image.open(image) as im:
        return ImageOps.fit(ImageOps.exif_transpose(im).convert('RGB'), (w*2, h*2), method=Image.Resampling.LANCZOS)


def scene_frames(base, w, h, count, pool, window):
    """Yield raw RGB bytes for every frame of one scene, in order."""
    def one(i):
        return frame_at(base, w, h, i/count, True).tobytes()
    pending = deque()
    for i in range(count):
        pending.append(pool.submit(one, i))
        if len(pending) >= window:
            yield pending.popleft().result()
    while pending:
        yield pending.popleft().result()


def encoder(ffmpeg, w, h, fps, dest, total=None):
    cmd = [str(ffmpeg), '-hide_banner', '-loglevel', 'error', '-y', '-f', 'rawvideo',
           '-pixel_format', 'rgb24', '-video_size', f'{w}x{h}', '-framerate', str(fps),
           '-i', 'pipe:0', '-an']
    if total:
        cmd += ['-frames:v', str(total)]
    return cmd + ['-c:v', 'libx264', '-preset', 'veryfast', '-crf', '18', '-pix_fmt', 'yuv420p', '-r', str(fps),
                  '-video_track_timescale', '60000', '-threads', '4', str(dest)]


def encode_stream(chunks, cmd):
    """Feed raw frames to ffmpeg, surfacing its error text on failure."""
    with tempfile.TemporaryFile() as err:
        proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=err, creationflags=NO_WINDOW)
        try:
            for chunk in chunks:
                proc.stdin.write(chunk)
            proc.stdin.close()
            if proc.wait():
                err.seek(0)
                raise RuntimeError(err.read().decode(errors='replace'))
        except BaseException:
            if proc.poll() is None:
                proc.kill()
            try:
                proc.stdin.close()
            except OSError:
                pass
            proc.wait()
            err.seek(0)
            msg = err.read().decode(errors='replace')
            if msg:
                print(msg)
            raise


def verify_timing(path, total, fps, ffprobe):
    info = json.loads(subprocess.check_output(
        [ffprobe, '-v', 'error', '-select_streams', 'v:0', '-show_entries',
         'packet=pts_time:stream=r_frame_rate,avg_frame_rate,width,height', '-of', 'json', str(path)],
        text=True, creationflags=NO_WINDOW))
    times = sorted(float(f['pts_time']) for f in info['packets'])
    start = times[0] if times else 0
    err = max((abs(t-start-i/fps) for i, t in enumerate(times)), default=999)
    if len(times) != total or err > 0.0001 or info['streams'][0]['r_frame_rate'] != f'{fps}/1':
        raise RuntimeError(f'C60 final timing check failed: {len(times)}/{total}; max error {err}')
    return err


def render_continuous(images, frames, audio, dest, w, h, fps, ffmpeg, workers=None, should_stop=None, progress=None):
    if fps != 60 or w%2 or h%2 or len(images)!=len(frames) or not frames or min(frames)<1:
        raise ValueError('Expected 60 FPS and valid scene geometry')
    ffprobe = shutil.which('ffprobe')
    if not ffprobe:
        raise RuntimeError('ffprobe missing')
    total = sum(frames)
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    workers = workers or max(2, min(10, (os.cpu_count() or 4) - 3))
    t0 = time.time()
    with tempfile.TemporaryDirectory(dir=dest.parent) as td, ThreadPoolExecutor(workers) as pool, ThreadPoolExecutor(1) as loader:
        silent = Path(td)/'silent.mp4'
        muxed = Path(td)/'muxed.mp4'

        def chunks():
            done = 0
            nxt = loader.submit(load_base, images[0], w, h)
            for j, count in enumerate(frames, 1):
                if should_stop and should_stop():
                    raise Stopped('Stopped by user during render')
                base = nxt.result()
                if j < len(images):
                    nxt = loader.submit(load_base, images[j], w, h)
                print(f'C60 scene {j}/{len(frames)}: {count} frames', flush=True)
                yield from scene_frames(base, w, h, count, pool, workers*3)
                done += count
                if progress:
                    progress(done, total)

        encode_stream(chunks(), encoder(ffmpeg, w, h, fps, silent, total))
        subprocess.run([str(ffmpeg), '-hide_banner', '-loglevel', 'error', '-y', '-i', str(silent), '-i', str(audio),
                        '-map', '0:v:0', '-map', '1:a:0', '-c:v', 'copy', '-c:a', 'aac', '-b:a', '192k',
                        '-t', f'{total/fps:.9f}', '-movflags', '+faststart', str(muxed)], check=True, creationflags=NO_WINDOW)
        # Check timestamps after mux, not just the encoder rate metadata.
        err = verify_timing(muxed, total, fps, ffprobe)
        muxed.replace(dest)
    secs = time.time()-t0
    print(f'C60 PASS: {total} frames, max timestamp error {err:.8f}s, {total/max(secs, .01):.0f} frames/s', flush=True)
    return {'renderer': VERSION, 'fps': fps, 'total_frames': total, 'max_timestamp_error_seconds': err, 'render_seconds': round(secs, 1)}
