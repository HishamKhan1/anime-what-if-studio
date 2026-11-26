"""Automatic checks on artwork, chapters and the final episode. Local, free, changes nothing."""
import re
import subprocess
from pathlib import Path

from PIL import Image

import studio as s

NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)


def gutters(path):
    """Find straight flat lines that split a picture into comic panels. Returns a list of descriptions."""
    import numpy as np
    with Image.open(path) as im:
        g = np.asarray(im.convert('L').resize((768, 512), Image.Resampling.BILINEAR), dtype=np.float32)
    found = []
    for axis, name, size in ((1, 'horizontal', 512), (0, 'vertical', 768)):
        spread = np.percentile(g, 96, axis=axis) - np.percentile(g, 4, axis=axis)
        level = np.median(g, axis=axis)
        lo, hi = int(size * .12), int(size * .88)
        flat = (spread < 9) & ((level < 26) | (level > 228))
        runs, start = [], None
        for i in range(lo, hi + 1):
            on = i < hi and flat[i]
            if on and start is None:
                start = i
            elif not on and start is not None:
                runs.append((start, i))
                start = None
        for a, b in runs:
            if b - a <= size * .03:          # thin line, not a dark sky
                above, below = g[max(0, a-14):max(1, a-4)] if axis == 1 else g[:, max(0, a-14):max(1, a-4)].T, g[b+4:b+14] if axis == 1 else g[:, b+4:b+14].T
                if above.size and below.size and np.percentile(above, 90) - np.percentile(above, 10) > 24 and np.percentile(below, 90) - np.percentile(below, 10) > 24:
                    found.append(f'{name} panel line at {round(100 * a / size)}%')
    return found


def fingerprint(path):
    import numpy as np
    with Image.open(path) as im:
        g = np.asarray(im.convert('L').resize((17, 16), Image.Resampling.BILINEAR), dtype=np.int16)
    return (g[:, 1:] > g[:, :-1]).ravel()


def artwork(c, out, n):
    issues, last = [], None
    d = s.load(out/'chapters'/f'{n:02d}.json')
    for sc in d['scenes']:
        f = s.scene_path(out, n, sc)
        if not f.exists():
            last = None
            continue
        for x in gutters(f):
            issues.append((f'{n}.{sc["number"]}', 'looks like a multi-panel collage: ' + x))
        fp = fingerprint(f)
        if last is not None and (fp != last).mean() < .10:
            issues.append((f'{n}.{sc["number"]}', 'almost identical to the previous picture'))
        last = fp
    return issues


def ff(args):
    return subprocess.run([s.ffmpeg(), '-hide_banner', '-nostats'] + args + ['-f', 'null', '-'], capture_output=True, text=True, encoding='utf-8', errors='replace', creationflags=NO_WINDOW).stderr


def media(path, frames=None, fps=60, quiet_seconds=2.6):
    """Technical checks on one video file."""
    import json
    issues = []
    info = json.loads(subprocess.check_output([s.ffprobe(), '-v', 'error', '-show_streams', '-show_format', '-of', 'json', str(path)], text=True, creationflags=NO_WINDOW))
    v = next((x for x in info['streams'] if x['codec_type'] == 'video'), None)
    a = next((x for x in info['streams'] if x['codec_type'] == 'audio'), None)
    if not v or not a:
        return ['missing video or audio stream'], {}
    if (v['width'], v['height'], v['r_frame_rate']) != (1920, 1080, f'{fps}/1'):
        issues.append(f'unexpected format {v["width"]}x{v["height"]} {v["r_frame_rate"]}')
    if frames and int(v.get('nb_frames', 0)) != frames:
        issues.append(f'{v.get("nb_frames")} frames, expected {frames}')
    gap = abs(float(v.get('duration', 0)) - float(a.get('duration', 0)))
    if gap > .12:
        issues.append(f'sound and picture lengths differ by {gap:.2f}s')
    err = ff(['-i', str(path), '-vf', 'scale=320:-2,blackdetect=d=0.45:pix_th=0.06', '-af', f'silencedetect=n=-48dB:d={quiet_seconds},ebur128=framelog=quiet'])
    for m in re.finditer(r'black_start:([\d.]+) black_end:([\d.]+)', err):
        issues.append(f'black picture {float(m[1]):.1f}s to {float(m[2]):.1f}s')
    for m in re.finditer(r'silence_end: ([\d.]+) \| silence_duration: ([\d.]+)', err):
        issues.append(f'{float(m[2]):.1f}s of silence ending at {float(m[1]):.1f}s')
    lu = re.findall(r'I:\s+(-?[\d.]+) LUFS', err)
    return issues, {'lufs': float(lu[-1]) if lu else None, 'seconds': float(info['format']['duration'])}


def report(c, out, p):
    """Write review/qa_report.txt and return the number of problems."""
    import whatif_story
    lines, problems = [f'QA report for {c["title"]}', ''], 0
    for n in range(1, c['chapters'] + 1):
        f = out/'chapters'/f'{n:02d}.json'
        if not f.exists():
            continue
        d = s.load(f)
        head = f'Chapter {n}: watchability {whatif_story.score(d["scenes"])}'
        items = [f'art {a}: {m}' for a, m in artwork(c, out, n)]
        video = s.render_path(out, n, len(d['scenes']))
        if video.exists():
            iss, info = media(video)
            items += ['video: ' + x for x in iss]
            head += f', {info.get("seconds", 0)/60:.1f} min'
            pac = video.with_suffix('.pacing.json')
            if pac.exists():
                pc = s.load(pac)
                head += f', average shot {pc["average_seconds"]}s, longest {pc["max_seconds"]}s'
                if pc['over_10_seconds']:
                    items.append(f'shots over 10 seconds: {pc["over_10_seconds"]}')
        else:
            head += ', no video yet'
        problems += len(items)
        lines += [head] + (['   ' + x for x in items] or ['   no problems found']) + ['']
    full = out/'renders'/'FULL_EPISODE.mp4'
    if full.exists():
        info = s.load(full.with_suffix('.json'))
        iss, m = media(full, info['frames'])
        if m.get('lufs') is not None and not -16 <= m['lufs'] <= -12.5:
            iss.append(f'loudness {m["lufs"]} LUFS, expected about -14')
        problems += len(iss)
        lines += [f'Full episode: {m.get("seconds", 0)/60:.2f} min, {m.get("lufs")} LUFS'] + (['   ' + x for x in iss] or ['   no problems found'])
    lines += ['', f'{problems} items to look at. Automatic checks cannot judge whether a picture matches its line; use the contact sheets in review/ for that.']
    s.atomic(out/'review'/'qa_report.txt', '\n'.join(lines).encode('utf-8'))
    print('\n'.join(lines), flush=True)
    s.emit('qa', problems=problems)
    return problems
