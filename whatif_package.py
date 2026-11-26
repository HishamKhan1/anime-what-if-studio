"""Everything after the chapter videos exist: sound, title cards, final join, captions, thumbnails, Shorts,
contact sheets and the upload package. Local and free; never uploads anything."""
import json
import math
import re
import shutil
import subprocess
import tempfile
import time
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont, ImageOps

import studio as s
import whatif_smooth_motion as motion

NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
CARD_SECONDS, END_SECONDS = 2.6, 14.0
VIOLET, GOLD = (168, 104, 255), (255, 196, 92)


def font(size, kind='display'):
    names = {'display': ('impact.ttf', 'ariblk.ttf', 'arialbd.ttf'), 'clean': ('bahnschrift.ttf', 'segoeuib.ttf', 'arialbd.ttf'), 'serif': ('georgiab.ttf', 'cambriab.ttf', 'timesbd.ttf')}[kind]
    for n in names:
        try:
            return ImageFont.truetype(n, size)
        except OSError:
            continue
    return ImageFont.load_default(size)


def spaced(draw, xy, text, fnt, fill, gap, anchor_mid=True):
    """Draw letter-spaced text centred on xy."""
    widths = [draw.textlength(ch, font=fnt) for ch in text]
    total = sum(widths) + gap * (len(text) - 1)
    x = xy[0] - total / 2 if anchor_mid else xy[0]
    for ch, w in zip(text, widths):
        draw.text((x, xy[1]), ch, font=fnt, fill=fill, anchor='lm')
        x += w + gap
    return total


def cover(path, w, h):
    with Image.open(path) as im:
        return ImageOps.fit(ImageOps.exif_transpose(im).convert('RGB'), (w, h), method=Image.Resampling.LANCZOS)


def chapter_scenes(out, n):
    return s.load(out/'chapters'/f'{n:02d}.json')['scenes']


def hero_shot(out, n, prefer=('boom', 'riser', 'shimmer')):
    """The most dramatic finished picture of a chapter, for cards and thumbnails."""
    scenes = chapter_scenes(out, n)
    for fx in prefer:
        for sc in scenes:
            if sc.get('fx') == fx and sc['number'] <= 44 and s.scene_path(out, n, sc).exists():
                return s.scene_path(out, n, sc)
    for sc in scenes:
        if s.scene_path(out, n, sc).exists():
            return s.scene_path(out, n, sc)
    return None


# ---------------------------------------------------------------- sound

def chapter_frames(c, out, n, scenes):
    f, a, _ = s.speech_paths(out, n, scenes)
    return s.timings(scenes, s.load(a), s.duration(f), c['fps'])


def chapter_mix(c, out, n, voice_only=False):
    """Mixed chapter audio as WAV, cached by everything that affects it."""
    import whatif_sound as snd
    scenes = chapter_scenes(out, n)
    f, _, _ = s.speech_paths(out, n, scenes)
    frames = chapter_frames(c, out, n, scenes)
    db = 0.0 if voice_only else float(s.settings().get('music_level_db', 0))
    sig = s.digest([snd.VERSION, s.filehash(snd.__file__), s.filehash(f), frames, None if voice_only else [[x.get('mood', 'quiet'), x.get('fx', '')] for x in scenes], db])
    dest = out/'mix'/f'{n:02d}_{"voice" if voice_only else "cinematic"}.wav'
    meta = dest.with_suffix('.json')
    if dest.exists() and meta.exists() and s.load(meta).get('signature') == sig:
        return dest, frames
    if voice_only:
        x, rep = snd.voice_only(f, frames, c['fps'])
    else:
        x, rep = snd.mix(f, frames, [x.get('mood', 'quiet') for x in scenes], [x.get('fx', '') for x in scenes], db, c['fps'])
    snd.write_wav(dest, x)
    s.save(meta, {'signature': sig, **rep})
    print(f'Sound: chapter {n}, {len(rep["cues"])} music cues, voice {rep["voice_over_music_db"]} dB above the score', flush=True)
    return dest, frames


def loudnorm(src, dest, lufs=-14.0, tp=-1.5):
    """Two-pass loudness for YouTube, encoded once to AAC."""
    ff = s.ffmpeg()
    r = subprocess.run([ff, '-hide_banner', '-nostats', '-i', str(src), '-af', f'loudnorm=I={lufs}:TP={tp}:LRA=13:print_format=json', '-f', 'null', '-'], capture_output=True, text=True, encoding='utf-8', errors='replace', creationflags=NO_WINDOW)
    m = re.findall(r'\{[^{}]+\}', r.stderr)
    s.must(m, 'Could not measure loudness')
    d = json.loads(m[-1])
    s.must(float(d['input_i']) > -70, 'The audio is silent')
    gain = lufs - float(d['input_i'])
    # A fixed gain plus a limiter keeps the mix exactly as balanced; no pumping.
    s.run([ff, '-hide_banner', '-loglevel', 'error', '-y', '-i', src, '-af', f'volume={gain:.3f}dB,alimiter=limit={10 ** (tp / 20):.4f}:attack=3:release=60:level=false,aresample=48000', '-c:a', 'aac', '-b:a', '256k', '-ar', '48000', '-ac', '2', dest])
    return {'input_lufs': float(d['input_i']), 'gain_db': round(gain, 2), 'target_lufs': lufs}


def chapter_preview(c, out, p, n, voice_only=False):
    """A finished chapter with its final sound, for review."""
    scenes = chapter_scenes(out, n)
    video = s.render_path(out, n, len(scenes))
    s.must(video.exists(), f'Chapter {n} has no video yet.')
    wav, frames = chapter_mix(c, out, n, voice_only)
    with tempfile.TemporaryDirectory(dir=video.parent) as td:
        m4a, tmp = Path(td)/'a.m4a', Path(td)/'v.mp4'
        info = loudnorm(wav, m4a)
        s.run([s.ffmpeg(), '-hide_banner', '-loglevel', 'error', '-y', '-i', video, '-i', m4a, '-map', '0:v:0', '-map', '1:a:0', '-c', 'copy', '-t', f'{sum(frames)/c["fps"]:.6f}', '-movflags', '+faststart', tmp])
        dest = video.with_name(f'{n:02d}_{"voice" if voice_only else "cinematic"}.mp4')
        tmp.replace(dest)
    print(f'Preview: {dest} (loudness {info["target_lufs"]} LUFS)', flush=True)
    s.emit('sound', chapter=n)
    return dest


# ---------------------------------------------------------------- title and end cards

def ease(x):
    x = min(1.0, max(0.0, x))
    return x * x * (3 - 2 * x)


def card_base(img, w, h):
    b = cover(img, w, h).filter(ImageFilter.GaussianBlur(w / 120))
    b = ImageEnhance.Color(b).enhance(1.05)
    b = Image.blend(b, Image.new('RGB', (w, h), (74, 30, 140)), .16)
    dark = Image.new('RGB', (w, h), (9, 5, 20))
    b = Image.blend(b, dark, .58)
    vign = Image.new('L', (w // 8, h // 8), 0)
    ImageDraw.Draw(vign).ellipse((-w // 40, -h // 30, w // 8 + w // 40, h // 8 + h // 30), fill=255)
    vign = vign.filter(ImageFilter.GaussianBlur(w / 110)).resize((w, h))
    return Image.composite(b, dark, vign)


def fit_font(draw, text, kind, size, maxw):
    f = font(size, kind)
    while draw.textlength(text, font=f) > maxw and size > 24:
        size -= 4
        f = font(size, kind)
    return f


def card_layer(w, h, top, title):
    """Transparent text layer: small line, rule, big title."""
    k = h / 1080
    im = Image.new('RGBA', (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    f2 = fit_font(d, title, 'serif', int(104 * k), w * .84)
    glow = Image.new('RGBA', (w, h), (0, 0, 0, 0))
    ImageDraw.Draw(glow).text((w / 2, h * .535), title, font=f2, fill=VIOLET + (190,), anchor='mm')
    im.alpha_composite(glow.filter(ImageFilter.GaussianBlur(26 * k)))
    d = ImageDraw.Draw(im)
    spaced(d, (w / 2, h * .405), top, font(int(36 * k), 'clean'), GOLD + (255,), 15 * k)
    d.text((w / 2, h * .535), title, font=f2, fill=(255, 255, 255, 255), anchor='mm')
    return im


def card_frames(img, top, title, w, h, fps, seconds):
    base = card_base(img, w * 2, h * 2)
    layer = card_layer(w, h, top, title)
    n = int(round(seconds * fps))
    for i in range(n):
        t = i / fps
        f = motion.frame_at(base, w, h, i / n, True)
        a = ease((t - .12) / .55) * ease((seconds - .18 - t) / .45)
        lay = layer.copy()
        lay.putalpha(lay.getchannel('A').point(lambda v, a=a: int(v * a)))
        f = f.convert('RGBA')
        f.alpha_composite(lay)
        half = int(w * .16 * ease((t - .1) / .8))
        if half > 1 and a > 0:
            ln = Image.new('RGBA', (half * 2, max(2, h // 360)), GOLD + (int(230 * a),))
            f.alpha_composite(ln, (w // 2 - half, int(h * .452)))
        f = f.convert('RGB')
        g = ease(t / .22) * ease((seconds - t) / .22)
        if g < 1:
            f = Image.blend(Image.new('RGB', (w, h)), f, g)
        yield f.tobytes()


def end_frames(img, w, h, fps, seconds):
    base = card_base(img, w * 2, h * 2)
    k = h / 1080
    im = Image.new('RGBA', (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    spaced(d, (w / 2, h * .12), 'THANK YOU FOR WATCHING', font(int(32 * k), 'clean'), GOLD + (255,), 12 * k)
    d.text((w / 2, h * .215), 'Which What If should we do next?', font=fit_font(d, 'Which What If should we do next?', 'serif', int(80 * k), w * .85), fill=(255, 255, 255, 255), anchor='mm')
    for x in (.085, .535):        # room for two YouTube end-screen videos
        d.rounded_rectangle((w * x, h * .36, w * (x + .38), h * .36 + w * .38 * 9 / 16), int(18 * k), outline=VIOLET + (150,), width=max(2, int(3 * k)), fill=(255, 255, 255, 10))
    n = int(round(seconds * fps))
    for i in range(n):
        t = i / fps
        f = motion.frame_at(base, w, h, i / n, True).convert('RGBA')
        a = ease(t / .9)
        lay = im if a >= 1 else im.copy()
        if a < 1:
            lay.putalpha(lay.getchannel('A').point(lambda v, a=a: int(v * a)))
        f.alpha_composite(lay)
        f = f.convert('RGB')
        g = ease(t / .4) * ease((seconds - t) / 1.2)
        yield (Image.blend(Image.new('RGB', (w, h)), f, g) if g < 1 else f).tobytes()


def make_card(c, out, p, kind, n=0):
    """Returns (silent video path, wav path, frame count). Cached."""
    import numpy as np
    import whatif_sound as snd
    w, h, fps = c['width'], c['height'], c['fps']
    if kind == 'chapter':
        img, top, title, secs = hero_shot(out, n), f'CHAPTER {n}', p['chapters'][n-1]['title'], CARD_SECONDS
        name = f'card_{n:02d}'
    else:
        img, top, title, secs = hero_shot(out, c['chapters'], ('shimmer', 'boom')), '', '', END_SECONDS
        name = 'card_end'
    s.must(img, 'No artwork for the title card yet.')
    sig = s.digest(['cards-3', name, top, title, secs, s.filehash(img), w, h, fps, snd.VERSION])
    d = out/'mix'
    mp4, wav, meta = d/f'{name}.mp4', d/f'{name}.wav', d/f'{name}.json'
    frames = int(round(secs * fps))
    if mp4.exists() and wav.exists() and meta.exists() and s.load(meta).get('signature') == sig:
        return mp4, wav, frames
    d.mkdir(parents=True, exist_ok=True)
    gen = card_frames(img, top, title, w, h, fps, secs) if kind == 'chapter' else end_frames(img, w, h, fps, secs)
    tmp = d/f'{name}.tmp.mp4'
    motion.encode_stream(gen, motion.encoder(s.ffmpeg(), w, h, fps, tmp, frames))
    tmp.replace(mp4)
    total = frames * (snd.SR // fps)
    x = np.zeros((total, 2), np.float32)
    if kind == 'chapter':
        a = snd.accent('boom')
        m = min(total, len(a))
        x[:m] += a[:m] * .34
        b = snd.accent('bell')
        m = min(total, len(b))
        x[:m] += b[:m] * .16
        x = snd.reverb(x, 2.6, .22) * snd.fade(total, .0, .5)[:, None].astype(np.float32)
    else:
        x = snd.reverb(snd.arrange('warm', secs, 99) * np.float32(10 ** (-4 / 20))) * snd.fade(total, 1.0, 3.0)[:, None].astype(np.float32)
    snd.write_wav(wav, x)
    s.save(meta, {'signature': sig})
    print(f'Card: {title or "end screen"}', flush=True)
    return mp4, wav, frames


# ---------------------------------------------------------------- final join

def segments(c, out, p, voice_only):
    st = s.settings()
    segs = []
    for n in range(1, c['chapters'] + 1):
        scenes = chapter_scenes(out, n)
        video = s.render_path(out, n, len(scenes))
        if n > 1 and st.get('title_cards', True):
            mp4, wav, fr = make_card(c, out, p, 'chapter', n)
            segs.append({'kind': 'card', 'chapter': n, 'video': mp4, 'wav': wav, 'frames': fr})
        wav, frames = chapter_mix(c, out, n, voice_only)
        segs.append({'kind': 'chapter', 'chapter': n, 'video': video, 'wav': wav, 'frames': sum(frames)})
    if st.get('end_card', True):
        mp4, wav, fr = make_card(c, out, p, 'end')
        segs.append({'kind': 'end', 'chapter': 0, 'video': mp4, 'wav': wav, 'frames': fr})
    return segs


def ready(c, out, p):
    """Names of everything that still blocks the final episode."""
    assets = s.Assets(out)
    missing = []
    for n in range(1, c['chapters'] + 1):
        f = out/'chapters'/f'{n:02d}.json'
        if not f.exists():
            missing.append(f'chapter {n} script')
            continue
        sc = s.load(f)['scenes']
        x = s.asset_preflight(c, out, p, n, sc, assets)
        if x['missing_shots'] or x['missing_references']:
            missing.append(f'chapter {n}: {x["max_image_calls_needed"]} pictures')
        if x['tts_calls_needed']:
            missing.append(f'chapter {n}: narration')
        if not x['missing_shots'] and not x['tts_calls_needed'] and not s.render_current(c, out, n, sc):
            missing.append(f'chapter {n}: video')
    return missing


def final_join(c, out, p, voice_only=None):
    import wave
    if not voice_only:
        voice_only = s.settings().get('sound') == 'voice'
    miss = ready(c, out, p)
    s.must(not miss, 'The episode is not ready. Still needed: ' + '; '.join(miss))
    fps = c['fps']
    segs = segments(c, out, p, voice_only)
    total = sum(x['frames'] for x in segs)
    dest = out/'renders'/'FULL_EPISODE.mp4'
    with tempfile.TemporaryDirectory(dir=out/'renders') as td:
        td = Path(td)
        parts = []
        for i, x in enumerate(segs):
            # Video-only copies have exact lengths, so nothing drifts over an hour.
            part = td/f'{i:03d}.mp4'
            s.run([s.ffmpeg(), '-hide_banner', '-loglevel', 'error', '-y', '-i', x['video'], '-map', '0:v:0', '-an', '-c', 'copy', '-video_track_timescale', '60000', part])
            parts.append(part)
        lst = td/'list.txt'
        s.concat_list(lst, parts)
        silent = td/'silent.mp4'
        s.run([s.ffmpeg(), '-hide_banner', '-loglevel', 'error', '-y', '-f', 'concat', '-safe', '0', '-i', lst, '-c', 'copy', '-video_track_timescale', '60000', silent])
        full = td/'full.wav'
        with wave.open(str(full), 'wb') as w:
            w.setnchannels(2)
            w.setsampwidth(2)
            w.setframerate(48000)
            for x in segs:
                with wave.open(str(x['wav']), 'rb') as r:
                    s.must(r.getnframes() == x['frames'] * (48000 // fps), f'Audio length mismatch in {x["wav"].name}')
                    while True:
                        b = r.readframes(1 << 18)
                        if not b:
                            break
                        w.writeframes(b)
        m4a = td/'full.m4a'
        loud = loudnorm(full, m4a)
        tmp = td/'joined.mp4'
        s.run([s.ffmpeg(), '-hide_banner', '-loglevel', 'error', '-y', '-i', silent, '-i', m4a, '-map', '0:v:0', '-map', '1:a:0', '-c', 'copy', '-movflags', '+faststart', tmp])
        err = motion.verify_timing(tmp, total, fps, s.ffprobe())
        tmp.replace(dest)
    t, marks = 0, []
    for x in segs:
        if x['kind'] == 'card':
            x['start'] = t
            marks.append((x['chapter'], t / fps))
        elif x['kind'] == 'chapter':
            if not marks or marks[-1][0] != x['chapter']:
                marks.append((x['chapter'], t / fps))
        x['start'] = t
        t += x['frames']
    s.save(dest.with_suffix('.json'), {'seconds': total / fps, 'frames': total, 'max_timestamp_error_seconds': err, 'voice_only': bool(voice_only), 'loudness': loud, 'chapter_marks': marks,
                                       'segments': [{'kind': x['kind'], 'chapter': x['chapter'], 'start_frame': x['start'], 'frames': x['frames']} for x in segs], 'built': time.strftime('%Y-%m-%d %H:%M')})
    print(f'Full episode: {dest} ({total/fps/60:.2f} minutes, exact 60 FPS, {loud["target_lufs"]} LUFS)', flush=True)
    print('Review the final video before publishing.', flush=True)
    s.emit('joined', minutes=round(total / fps / 60, 2))
    return dest


# ---------------------------------------------------------------- captions

def stamp(t, comma=True):
    ms = int(round(max(0, t) * 1000))
    return f'{ms//3600000:02d}:{ms//60000%60:02d}:{ms//1000%60:02d}{"," if comma else "."}{ms%1000:03d}'


def beat_words(scenes, align):
    """[(scene_index, word, start, end)] from the character alignment."""
    txt = s.spoken(scenes)
    st, en = align['character_start_times_seconds'], align['character_end_times_seconds']
    res, pos = [], 0
    for i, sc in enumerate(scenes):
        line = sc['narration'].strip()
        for m in re.finditer(r'\S+', line):
            a, b = pos + m.start(), pos + m.end() - 1
            res.append((i, m.group(), float(st[a]), float(en[b])))
        pos += len(line) + 2
    s.must(pos - 2 == len(txt), 'Caption alignment mismatch')
    return res


def captions_for(scenes, align, offset):
    cues, cur = [], []

    def flush():
        if cur:
            cues.append([cur[0][2] + offset, cur[-1][3] + offset, ' '.join(w[1] for w in cur)])
            cur.clear()
    for w in beat_words(scenes, align):
        text = ' '.join(x[1] for x in cur + [w])
        if cur and (len(text) > 74 or w[0] != cur[-1][0] or w[3] - cur[0][2] > 5.5):
            flush()
        cur.append(w)
        if re.search(r'[.!?]["\']?$', w[1]) and len(' '.join(x[1] for x in cur)) > 34:
            flush()
    flush()
    for a, b in zip(cues, cues[1:]):
        a[1] = min(max(a[1] + .12, a[0] + .7), b[0] - .02)
    return cues


def two_lines(t):
    if len(t) <= 42:
        return t
    mid = len(t) // 2
    sp = min((m.start() for m in re.finditer(' ', t)), key=lambda x: abs(x - mid), default=None)
    return t if sp is None else t[:sp] + '\n' + t[sp+1:]


def captions(c, out, info):
    cues = []
    for seg in info['segments']:
        if seg['kind'] == 'chapter':
            sc = chapter_scenes(out, seg['chapter'])
            _, a, _ = s.speech_paths(out, seg['chapter'], sc)
            cues += captions_for(sc, s.load(a), seg['start_frame'] / c['fps'])
    srt = '\n'.join(f'{i}\n{stamp(a)} --> {stamp(b)}\n{two_lines(t)}\n' for i, (a, b, t) in enumerate(cues, 1))
    d = out/'package'
    s.atomic(d/'captions.srt', srt.encode('utf-8'))
    return len(cues)


# ---------------------------------------------------------------- thumbnails

def thumbnail(img, dest, line1, line2, side='left', accent=GOLD):
    W, H = 1280, 720
    im = cover(img, W, H)
    im = ImageEnhance.Contrast(ImageEnhance.Color(im).enhance(1.28)).enhance(1.10)
    shade = Image.linear_gradient('L').rotate(90 if side == 'left' else 270, expand=True).resize((W, H))
    shade = shade.point(lambda v: int(min(225, max(0, (v - 70) * 1.75))))
    if side == 'left':
        shade = ImageOps.mirror(shade) if shade.getpixel((10, H // 2)) < shade.getpixel((W - 10, H // 2)) else shade
    else:
        shade = ImageOps.mirror(shade) if shade.getpixel((10, H // 2)) > shade.getpixel((W - 10, H // 2)) else shade
    im = Image.composite(Image.new('RGB', (W, H), (8, 3, 20)), im, shade)
    d = ImageDraw.Draw(im)
    x = 54 if side == 'left' else W - 54
    anchor = 'lm' if side == 'left' else 'rm'
    f1, f2 = fit_font(d, line1, 'display', 150, W * .60), fit_font(d, line2, 'display', 186, W * .64)
    glow = Image.new('RGBA', (W, H), (0, 0, 0, 0))
    g = ImageDraw.Draw(glow)
    g.text((x, 300), line1, font=f1, fill=(0, 0, 0, 255), anchor=anchor, stroke_width=12, stroke_fill=(0, 0, 0, 255))
    g.text((x, 478), line2, font=f2, fill=accent + (255,), anchor=anchor, stroke_width=14, stroke_fill=accent + (150,))
    im = im.convert('RGBA')
    im.alpha_composite(glow.filter(ImageFilter.GaussianBlur(20)))
    d = ImageDraw.Draw(im)
    d.text((x, 300), line1, font=f1, fill=(255, 255, 255, 255), anchor=anchor, stroke_width=9, stroke_fill=(10, 4, 24, 255))
    d.text((x, 478), line2, font=f2, fill=accent + (255,), anchor=anchor, stroke_width=10, stroke_fill=(10, 4, 24, 255))
    tag = font(44, 'clean')
    tw = d.textlength('WHAT IF', font=tag) + 44
    tx = x if side == 'left' else x - tw
    d.rounded_rectangle((tx, 150, tx + tw, 214), 12, fill=(124, 58, 237, 255))
    d.text((tx + tw / 2, 182), 'WHAT IF', font=tag, fill='white', anchor='mm')
    dest.parent.mkdir(parents=True, exist_ok=True)
    im.convert('RGB').save(dest, quality=93)
    s.must(dest.stat().st_size < 2_000_000, 'Thumbnail is over 2 MB')
    return dest


def shot_image(out, ref):
    n, k = (int(x) for x in ref.split('.'))
    f = out/'images'/f'{n:02d}_{k:02d}.png'
    return f if f.exists() else None


def youtube_config(c, out, p):
    f = out/'story'/'youtube.json'
    if f.exists():
        return s.load(f)
    t = c['title']
    short = re.sub(r'^what if\s+', '', t.rstrip('?'), flags=re.I)
    return {'titles': [t, f'{t} (Full Movie)'], 'hook': c['premise'], 'tags': [c['anime'], f'what if {c["anime"]}', 'anime what if', 'alternate timeline', short], 'hashtags': ['#anime', '#whatif'],
            'thumbnails': [{'shots': [f'{n}.{k}' for n in (c['chapters'] - 1, 1) for k in (35, 12, 1)], 'line1': short.split(' ')[0].upper(), 'line2': 'WHAT IF?!', 'side': 'left'}], 'shorts': []}


def thumbnails(c, out, p):
    made = []
    for i, t in enumerate(youtube_config(c, out, p)['thumbnails'], 1):
        img = next((x for x in (shot_image(out, r) for r in t['shots']) if x), None)
        if img:
            made.append(thumbnail(img, out/'package'/f'thumbnail_{i}.jpg', t['line1'], t['line2'], t.get('side', 'left'), tuple(t.get('color', GOLD))))
    return made


def clock(t):
    t = int(t)
    return f'{t//3600}:{t//60%60:02d}:{t%60:02d}' if t >= 3600 else f'{t//60}:{t%60:02d}'


def package(c, out, p):
    """Upload-ready folder. Nothing is uploaded."""
    info_f = out/'renders'/'FULL_EPISODE.json'
    s.must(info_f.exists(), 'Join the full episode first.')
    info = s.load(info_f)
    y = youtube_config(c, out, p)
    d = out/'package'
    d.mkdir(parents=True, exist_ok=True)
    marks = [(0, 'Intro: ' + p['chapters'][0]['title'])] + [(t, p['chapters'][n-1]['title']) for n, t in info['chapter_marks'] if n > 1]
    desc = [y['hook'], '', 'CHAPTERS'] + [f'{clock(t)} {name}' for t, name in marks] + ['', y.get('question', 'Which What If should we do next? Tell us in the comments.'), '',
            f'This is an unofficial fan-made alternate story. {c["anime"]} and its characters belong to their original creators and rights holders. Story, narration and music were made for this channel; the artwork and narration voice are AI-generated.', '', ' '.join(y['hashtags'])]
    s.atomic(d/'description.txt', '\n'.join(desc).encode('utf-8'))
    s.atomic(d/'titles.txt', '\n'.join(y['titles']).encode('utf-8'))
    s.atomic(d/'tags.txt', ', '.join(y['tags']).encode('utf-8'))
    s.atomic(d/'pinned_comment.txt', y.get('pinned_comment', y.get('question', '')).encode('utf-8'))
    ncap = captions(c, out, info)
    th = thumbnails(c, out, p)
    check = ['BEFORE YOU UPLOAD', '', f'[ ] Watch renders/FULL_EPISODE.mp4 ({clock(info["seconds"])})', '[ ] Pick a title from titles.txt and one thumbnail (Test & Compare accepts three)', '[ ] Paste description.txt, tags.txt, pinned_comment.txt',
             '[ ] Upload captions.srt as English captions', '[ ] In "Altered content", answer Yes for AI-generated content where YouTube asks', '[ ] Add two end-screen videos and Subscribe over the empty frames in the last 14 seconds', '[ ] Fan-made content can still receive copyright or reused-content reviews. Read the current YouTube policies before monetizing.']
    s.atomic(d/'CHECKLIST.txt', '\n'.join(check).encode('utf-8'))
    print(f'Package: {d} ({ncap} captions, {len(th)} thumbnails)', flush=True)
    s.emit('packaged', thumbnails=len(th))
    return d


# ---------------------------------------------------------------- Shorts

def short_video(c, out, p, spec, dest, headline=True):
    """Vertical clip cut on story beats, same smooth camera. No burned-in subtitles."""
    import numpy as np
    import whatif_sound as snd
    n, a, b = spec['chapter'], spec['from'], spec['to']
    scenes = chapter_scenes(out, n)
    frames = chapter_frames(c, out, n, scenes)
    fps = c['fps']
    W, H, ph = 1080, 1920, 1350
    imgs = [s.scene_path(out, n, x) for x in scenes[a-1:b]]
    s.must(all(x.exists() for x in imgs), f'Chapter {n} pictures are missing for this Short')
    use = frames[a-1:b]
    total = sum(use)
    s.must(10 * fps <= total <= 179 * fps, f'Short is {total/fps:.0f}s; keep it between 10 and 179 seconds')
    wav, _ = chapter_mix(c, out, n)
    import wave
    with wave.open(str(wav), 'rb') as r:
        r.setpos(sum(frames[:a-1]) * (48000 // fps))
        x = np.frombuffer(r.readframes(total * (48000 // fps)), '<i2').reshape(-1, 2).astype(np.float32) / 32768
    x = x * snd.fade(len(x), .05, .5)[:, None].astype(np.float32)
    head = Image.new('RGBA', (W, H), (0, 0, 0, 0))
    if headline and spec.get('headline'):
        d = ImageDraw.Draw(head)
        lines, cur, f = [], '', font(74, 'display')
        for word in spec['headline'].upper().split():
            if d.textlength((cur + ' ' + word).strip(), font=f) > W * .88 and cur:
                lines.append(cur)
                cur = word
            else:
                cur = (cur + ' ' + word).strip()
        lines.append(cur)
        y0 = 150 - 42 * (len(lines) - 1)
        for i, ln in enumerate(lines):
            d.text((W / 2, y0 + i * 86), ln, font=f, fill=(255, 255, 255, 255) if i % 2 == 0 else GOLD + (255,), anchor='mm', stroke_width=6, stroke_fill=(8, 3, 20, 255))
    workers = 8

    def gen():
        with ThreadPoolExecutor(workers) as pool:
            for img, count in zip(imgs, use):
                bg = ImageEnhance.Brightness(cover(img, W, H).filter(ImageFilter.GaussianBlur(38))).enhance(.45)
                bg.paste(head, (0, 0), head)
                base = cover(img, W * 2, ph * 2)

                def one(i, base=base, bg=bg, count=count):
                    f = bg.copy()
                    f.paste(motion.frame_at(base, W, ph, i / count, True), (0, (H - ph) // 2 + 20))
                    return f.tobytes()
                for k in range(0, count, workers * 3):
                    yield from pool.map(one, range(k, min(count, k + workers * 3)))
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dest.parent) as td:
        td = Path(td)
        silent, w, m4a, tmp = td/'v.mp4', td/'a.wav', td/'a.m4a', td/'o.mp4'
        motion.encode_stream(gen(), motion.encoder(s.ffmpeg(), W, H, fps, silent, total))
        snd.write_wav(w, x)
        loudnorm(w, m4a)
        s.run([s.ffmpeg(), '-hide_banner', '-loglevel', 'error', '-y', '-i', silent, '-i', m4a, '-map', '0:v:0', '-map', '1:a:0', '-c', 'copy', '-t', f'{total/fps:.6f}', '-movflags', '+faststart', tmp])
        tmp.replace(dest)
    print(f'Short: {dest.name} ({total/fps:.1f}s)', flush=True)
    return dest


def shorts(c, out, p):
    y = youtube_config(c, out, p)
    made = []
    for i, spec in enumerate(y.get('shorts', []), 1):
        slug = re.sub(r'[^a-z0-9]+', '_', spec['headline'].lower()).strip('_')[:40]
        dest = out/'shorts'/f'{i:02d}_{slug}.mp4'
        meta = dest.with_suffix('.json')
        sc = chapter_scenes(out, spec['chapter'])
        imgs = [s.scene_path(out, spec['chapter'], x) for x in sc[spec['from']-1:spec['to']]]
        voice = s.speech_paths(out, spec['chapter'], sc)[0]
        if not all(x.exists() for x in imgs) or not s.speech_hit(c, out, spec['chapter'], sc):
            print(f'Short {i} waits for chapter {spec["chapter"]} artwork and narration', flush=True)
            continue
        sig = s.digest([spec, [s.filehash(x) for x in imgs], s.filehash(voice), 'shorts-2'])
        if dest.exists() and meta.exists() and s.load(meta).get('signature') == sig:
            made.append(dest)
            continue
        short_video(c, out, p, spec, dest, s.settings().get('shorts_headline', True))
        s.save(meta, {'signature': sig, 'title': spec.get('title', spec['headline']), 'description': spec.get('description', '')})
        s.emit('short', done=i)
        made.append(dest)
    return made


# ---------------------------------------------------------------- review helpers

def contact_sheet(c, out, p, n):
    scenes = chapter_scenes(out, n)
    tw, th, cols, pad = 384, 216, 6, 6
    rows = math.ceil(len(scenes) / cols)
    cap = 54
    sh = Image.new('RGB', (cols * (tw + pad) + pad, rows * (th + cap + pad) + pad + 40), (17, 13, 27))
    d = ImageDraw.Draw(sh)
    d.text((pad + 4, 8), f'Chapter {n}: {p["chapters"][n-1]["title"]}', font=font(24, 'clean'), fill=GOLD)
    small = font(13, 'clean')
    for i, sc in enumerate(scenes):
        x, y = pad + (i % cols) * (tw + pad), 40 + pad + (i // cols) * (th + cap + pad)
        f = s.scene_path(out, n, sc)
        if f.exists():
            sh.paste(cover(f, tw, th), (x, y))
        else:
            d.rectangle((x, y, x + tw, y + th), fill=(38, 30, 58))
            d.text((x + tw / 2, y + th / 2), 'not made yet', font=small, fill=(150, 140, 170), anchor='mm')
        d.text((x + 6, y + 4), str(sc['number']), font=font(20, 'clean'), fill=GOLD, stroke_width=2, stroke_fill='black')
        line, lines = '', []
        for word in sc['narration'].split():
            if d.textlength(line + ' ' + word, font=small) > tw - 8:
                lines.append(line)
                line = word
            else:
                line = (line + ' ' + word).strip()
        lines.append(line)
        for k, ln in enumerate(lines[:3]):
            d.text((x + 3, y + th + 3 + k * 16), ln, font=small, fill=(215, 208, 230))
    dest = out/'review'/f'chapter_{n:02d}.jpg'
    dest.parent.mkdir(parents=True, exist_ok=True)
    sh.save(dest, quality=86)
    print('Contact sheet:', dest, flush=True)
    return dest


def finish(c, out, p, voice_only=False):
    """One click after all chapters are rendered: join, package, Shorts, sheets, QA."""
    final_join(c, out, p, voice_only)
    package(c, out, p)
    shorts(c, out, p)
    for n in range(1, c['chapters'] + 1):
        contact_sheet(c, out, p, n)
    import whatif_qa
    whatif_qa.report(c, out, p)
