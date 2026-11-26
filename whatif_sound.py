"""Original cinematic score and sound accents, synthesized locally. No samples, no network, no licences.

The narration is always the loudest thing. Music follows each shot's mood, ducks under speech,
and accents land on the cuts marked in the story file.
"""
import hashlib
import subprocess
import wave
from pathlib import Path

import numpy as np

VERSION = 'score-3'
SR = 48000
NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
F = np.float32


# ---------------------------------------------------------------- basic building blocks

def hz(midi):
    return 440.0 * 2 ** ((midi - 69) / 12)


def tt(n):
    return np.arange(n, dtype=np.float64) / SR


def fade(n, a, r):
    """Attack/release shape in seconds with smooth curves."""
    e = np.ones(n)
    na, nr = min(n, int(a * SR)), min(n, int(r * SR))
    if na:
        e[:na] *= .5 - .5 * np.cos(np.pi * np.arange(na) / na)
    if nr:
        e[n-nr:] *= .5 + .5 * np.cos(np.pi * np.arange(nr) / nr)
    return e


def shaped_noise(n, rng, shape):
    """Noise with a spectrum given by shape(freqs)."""
    m = 1 << int(np.ceil(np.log2(max(n, 2))))
    spec = np.fft.rfft(rng.standard_normal(m))
    f = np.fft.rfftfreq(m, 1 / SR)
    x = np.fft.irfft(spec * shape(np.maximum(f, 1)), m)[:n]
    return x / (np.max(np.abs(x)) + 1e-9)


def band(lo, hi, steep=2):
    return lambda f: 1 / (1 + (lo / f) ** (2 * steep)) / (1 + (f / hi) ** (2 * steep))


_cache = {}


def cached(fn):
    def wrap(*a):
        k = (fn.__name__,) + a
        if k not in _cache:
            _cache[k] = fn(*a).astype(F)
        return _cache[k]
    return wrap


def seeded(*a):
    return np.random.default_rng(int.from_bytes(hashlib.sha256(repr(a).encode()).digest()[:8], 'little'))


# ---------------------------------------------------------------- instruments (mono unless noted)

@cached
def koto(m, dur):
    n = int(dur * SR)
    t = tt(n)
    f = hz(m)
    x = np.zeros(n)
    for k in range(1, 13):
        fk = f * k * np.sqrt(1 + .00035 * k * k)
        if fk > 12000:
            break
        x += np.sin(np.pi * k * .13) / k ** .9 * np.exp(-t * (1.6 + .75 * k)) * np.sin(2 * np.pi * fk * t + .3 * k)
    x += shaped_noise(n, seeded('koto', m), band(1500, 6000)) * np.exp(-t * 130) * .25
    return x * fade(n, .001, .05) * .55


@cached
def pizz(m, dur):
    n = int(dur * SR)
    t = tt(n)
    f = hz(m)
    x = sum(1 / k ** 1.3 * np.exp(-t * (7 + 3 * k)) * np.sin(2 * np.pi * f * k * t) for k in range(1, 9) if f * k < 9000)
    return x * fade(n, .002, .03) * .6


@cached
def piano(m, dur):
    n = int(dur * SR)
    t = tt(n)
    f = hz(m)
    x = np.zeros(n)
    for k in range(1, 9):
        fk = f * k * np.sqrt(1 + .0002 * k * k)
        if fk > 9000:
            break
        a = np.exp(-.62 * (k - 1))
        x += a * np.exp(-t * (.55 + .42 * k + f / 900)) * (np.sin(2 * np.pi * fk * t) + .6 * np.sin(2 * np.pi * fk * 1.0012 * t + .7))
    x += shaped_noise(n, seeded('felt', m), band(200, 1400)) * np.exp(-t * 55) * .06
    return x * fade(n, .006, .25) * .4


def _stereo_additive(m, dur, partials, rolloff, detunes, attack, release, vib=0., vib_rate=5.2, bright=None):
    n = int(dur * SR)
    t = tt(n)
    f = hz(m)
    rng = seeded('add', m, partials, rolloff)
    out = np.zeros((n, 2))
    vibr = vib * np.sin(2 * np.pi * vib_rate * t + rng.uniform(0, 6)) * np.minimum(1, t / .6) if vib else 0
    for i, d in enumerate(detunes):
        v = np.zeros(n)
        phase = 2 * np.pi * f * d * t + vibr
        for k in range(1, partials + 1):
            if f * k > 8000:
                break
            amp = 1 / k ** rolloff
            if bright is not None:
                amp = amp * np.minimum(1, bright(t) * (partials + 1 - k) / partials + .15)
            v += amp * np.sin(k * phase + rng.uniform(0, 6.28))
        lfo = 1 + .12 * np.sin(2 * np.pi * rng.uniform(.08, .23) * t + rng.uniform(0, 6))
        pan = .5 if len(detunes) == 1 else i / (len(detunes) - 1)
        out[:, 0] += v * lfo * np.cos(pan * np.pi / 2)
        out[:, 1] += v * lfo * np.sin(pan * np.pi / 2)
    return out * fade(n, attack, release)[:, None] / max(1, len(detunes)) ** .6


@cached
def pad(m, dur):
    return _stereo_additive(m, dur, 6, 1.75, (.9965, 1.0, 1.0038), min(1.4, dur * .35), min(1.8, dur * .4)) * .30


@cached
def choir(m, dur):
    n = int(dur * SR)
    x = _stereo_additive(m, dur, 9, 1.15, (.997, 1.0, 1.0031), min(1.2, dur * .3), min(1.6, dur * .35), vib=.12, vib_rate=4.6)
    t = tt(n)
    return x * (1 + .1 * np.sin(2 * np.pi * .3 * t))[:, None] * .16


@cached
def strings(m, dur):
    return _stereo_additive(m, dur, 10, 1.25, (.9975, 1.0, 1.0026), min(.22, dur * .3), min(.5, dur * .4), vib=.18) * .22


@cached
def spicc(m, dur):
    n = int(dur * SR)
    t = tt(n)
    f = hz(m)
    x = sum(1 / k ** 1.15 * np.sin(2 * np.pi * f * k * t + k) for k in range(1, 11) if f * k < 7000)
    return x * np.exp(-t * 9) * fade(n, .008, .04) * .28


@cached
def brass(m, dur):
    return _stereo_additive(m, dur, 9, 1.05, (.998, 1.0, 1.002), .06, min(.6, dur * .5), vib=.05, bright=lambda t: np.minimum(1, t / .18) * np.exp(-np.maximum(0, t - .18) * .7) + .25) * .20


@cached
def flute(m, dur):
    n = int(dur * SR)
    t = tt(n)
    f = hz(m)
    vib = .10 * np.sin(2 * np.pi * 4.8 * t) * np.clip((t - .35) / .5, 0, 1)
    ph = 2 * np.pi * f * t + vib
    x = np.sin(ph) + .32 * np.sin(2 * ph) + .10 * np.sin(3 * ph) + .05 * np.sin(4 * ph)
    x += shaped_noise(n, seeded('flute', m), band(f * .9, f * 3)) * .16
    return x * fade(n, .12, min(.5, dur * .4)) * .22


@cached
def bass(m, dur):
    n = int(dur * SR)
    t = tt(n)
    f = hz(m)
    x = np.sin(2 * np.pi * f * t) + .35 * np.sin(4 * np.pi * f * t) + .12 * np.sin(6 * np.pi * f * t)
    return x * np.exp(-t * .9) * fade(n, .012, .08) * .42


@cached
def drone(m, dur):
    return _stereo_additive(m, dur, 5, 1.5, (.998, 1.0, 1.0023), min(2, dur * .3), min(2, dur * .3)) * .4


@cached
def taiko(size):
    f0 = (104, 78, 58)[size]
    n = int((.55, .8, 1.15)[size] * SR)
    t = tt(n)
    ph = 2 * np.pi * np.cumsum(f0 * (.62 + .55 * np.exp(-t * 26))) / SR
    x = np.sin(ph) * np.exp(-t * (7.5, 5.2, 3.6)[size]) + .35 * np.sin(1.6 * ph) * np.exp(-t * 16)
    x += shaped_noise(n, seeded('taiko', size), band(120, 1500)) * np.exp(-t * 42) * .5
    return x * fade(n, .001, .05) * .8


@cached
def tick(kind):
    n = int(.09 * SR)
    t = tt(n)
    if kind == 'wood':
        x = (np.sin(2 * np.pi * 820 * t) + .5 * np.sin(2 * np.pi * 1370 * t)) * np.exp(-t * 70)
    else:
        x = shaped_noise(n, seeded('tick'), band(5000, 12000)) * np.exp(-t * 65)
    return x * .35


@cached
def bell(m, dur):
    n = int(dur * SR)
    t = tt(n)
    f = hz(m)
    x = np.zeros(n)
    for r, a, d in ((.5, .35, .5), (1, 1, .8), (1.19, .5, 1.2), (2.0, .55, 1.6), (2.74, .3, 2.4), (4.07, .2, 3.6), (5.4, .1, 5)):
        if f * r < 14000:
            x += a * np.exp(-t * d * 1.7) * np.sin(2 * np.pi * f * r * t)
    return x * fade(n, .002, .3) * .30


# ---------------------------------------------------------------- accents (stereo, peak about 1.0)

def _st(x, width=0.0, seed=0):
    if x.ndim == 2:
        return x
    if not width:
        return np.stack([x, x], 1)
    d = int(.011 * SR)
    r = np.concatenate([np.zeros(d), x[:-d]]) if len(x) > d else x
    return np.stack([x, (1 - width) * x + width * r], 1)


def _norm(x):
    return x / (np.max(np.abs(x)) + 1e-9)


@cached
def accent(kind):
    rng = seeded('fx', kind)
    if kind == 'impact':
        n = int(1.1 * SR)
        t = tt(n)
        ph = 2 * np.pi * np.cumsum(46 + 70 * np.exp(-t * 30)) / SR
        x = np.sin(ph) * np.exp(-t * 6.5) + shaped_noise(n, rng, band(90, 2600)) * np.exp(-t * 24) * .55
        return _norm(_st(x * fade(n, .001, .2), .5))
    if kind == 'boom':
        n = int(2.8 * SR)
        t = tt(n)
        ph = 2 * np.pi * np.cumsum(33 + 62 * np.exp(-t * 15)) / SR
        x = np.sin(ph) * np.exp(-t * 2.1) + shaped_noise(n, rng, band(40, 900)) * np.exp(-t * 5) * .45 + shaped_noise(n, rng, band(300, 3500)) * np.exp(-t * 30) * .5
        return _norm(_st(x * fade(n, .001, .9), .6))
    if kind == 'whoosh':
        n = int(.75 * SR)
        t = tt(n)
        x = np.zeros(n)
        for c, p in ((500, .28), (1200, .38), (2600, .46)):
            x += shaped_noise(n, rng, band(c * .6, c * 1.7)) * np.exp(-((t - p) / .13) ** 2)
        pan = np.clip(t / .75, 0, 1)
        return _norm(np.stack([x * np.cos(pan * np.pi / 2), x * np.sin(pan * np.pi / 2)], 1) * fade(n, .05, .15)[:, None])
    if kind == 'riser':
        n = int(2.6 * SR)
        t = tt(n)
        u = t / t[-1]
        x = np.zeros(n)
        for i, c in enumerate((350, 800, 1700, 3600)):
            x += shaped_noise(n, rng, band(c * .6, c * 1.8)) * np.clip(u * 4 - i * .8, 0, 1) ** 2
        ph = 2 * np.pi * np.cumsum(140 * 2 ** (u * 2.1)) / SR
        x = x * .5 + .35 * np.sin(ph) * u ** 2 + .22 * np.sin(ph * 1.5) * u ** 3
        return _norm(_st(x * u ** 1.6 * fade(n, .2, .03), .7))
    if kind == 'shimmer':
        n = int(2.6 * SR)
        out = np.zeros((n, 2))
        for i, m in enumerate((86, 90, 93, 97, 98, 102, 105)):
            b = bell(m, 1.6)
            s = int(i * .075 * SR)
            e = min(n, s + len(b))
            p = rng.uniform(.15, .85)
            out[s:e, 0] += b[:e-s] * np.cos(p * np.pi / 2)
            out[s:e, 1] += b[:e-s] * np.sin(p * np.pi / 2)
        return _norm(out)
    if kind == 'heartbeat':
        n = int(2.3 * SR)
        t = tt(n)
        x = np.zeros(n)
        for s in (0, .30, 1.05, 1.35):
            u = np.maximum(0, t - s)
            on = (t >= s)
            x += on * np.sin(2 * np.pi * np.cumsum(on * (44 + 30 * np.exp(-u * 35))) / SR) * np.exp(-u * 13) * (1 if s in (0, 1.05) else .7)
        return _norm(_st(x))
    if kind == 'thunder':
        n = int(3.0 * SR)
        t = tt(n)
        roll = np.interp(t, np.linspace(0, 3, 40), rng.uniform(.25, 1, 40))
        x = shaped_noise(n, rng, band(35, 420, 1)) * roll * np.exp(-t * 1.25) + shaped_noise(n, rng, band(500, 6000)) * np.exp(-t * 22) * .55
        return _norm(_st(x * fade(n, .002, .9), .8))
    if kind == 'bell':
        n = int(4.0 * SR)
        b = bell(50, 4.0) + .6 * bell(62, 4.0)
        return _norm(_st(b[:n], .5))
    raise ValueError(kind)


ACCENT_DB = {'impact': -11, 'boom': -8.5, 'whoosh': -17, 'riser': -19, 'shimmer': -19, 'heartbeat': -11, 'thunder': -12, 'bell': -16}


# ---------------------------------------------------------------- arranger

class Canvas:
    def __init__(self, seconds):
        self.n = int(seconds * SR)
        self.x = np.zeros((self.n, 2), F)

    def put(self, note, at, gain=1.0, pan=.5):
        s = int(at * SR)
        if s >= self.n or s < 0:
            return
        e = min(self.n, s + len(note))
        seg = note[:e-s]
        if seg.ndim == 1:
            self.x[s:e, 0] += seg * F(gain * np.cos(pan * np.pi / 2) * 1.414)
            self.x[s:e, 1] += seg * F(gain * np.sin(pan * np.pi / 2) * 1.414)
        else:
            self.x[s:e] += seg * F(gain)


# chords as MIDI notes around D
DM, BB, FM, CM, AM7, GM, EB, DMADD = (50, 57, 62, 65, 69), (46, 53, 58, 62, 65), (53, 57, 60, 65, 69), (48, 55, 60, 64, 67), (45, 52, 57, 61, 67), (43, 50, 58, 62, 67), (51, 55, 58, 63, 67), (50, 57, 62, 64, 69)
D, BMI, G, A, EM, ASUS = (50, 57, 62, 66, 69), (47, 54, 59, 62, 66), (43, 50, 59, 62, 66), (45, 52, 57, 61, 64), (52, 55, 59, 64, 67), (45, 52, 57, 62, 64)
E_D = (50, 56, 59, 64, 68)


def arrange(mood, seconds, seed):
    rng = seeded('arr', mood, seed)
    c = Canvas(seconds + 4)
    end = seconds + 2

    def bars(bpm, beats=4):
        b = 60 / bpm
        i, t = 0, 0.0
        while t < end:
            yield i, t, b
            i += 1
            t += b * beats

    if mood == 'warm':
        prog = (D, BMI, G, ASUS)
        mel = (74, 78, 76, 81, 78, 74, 73, 69)
        for i, t, b in bars(74):
            ch = prog[i % 4]
            for m in ch[1:4]:
                c.put(pad(m, b * 4 + 1.2), t, .55)
            c.put(bass(ch[0] - 12 if ch[0] > 47 else ch[0], b * 3.5), t, .35)
            for k in range(8):
                c.put(piano(ch[(1, 2, 3, 4, 3, 2, 3, 2)[k]] + 12, 1.8), t + k * b / 2 + rng.uniform(0, .012), .42 + .1 * (k == 0), .35 + .3 * rng.random())
            if i % 2 == 1:
                c.put(flute(mel[i % 8], b * 3), t + b, .45, .6)
    elif mood == 'playful':
        prog = (D, G, EM, A)
        for i, t, b in bars(116):
            ch = prog[i % 4]
            for k in range(8):
                if k in (0, 3, 4, 6) or rng.random() < .25:
                    c.put(pizz(ch[(0, 2, 4, 1, 2, 3, 4, 2)[k]] + 12, .5), t + k * b / 2, .75, .3 + .4 * (k % 2))
            c.put(pizz(ch[0] - (12 if ch[0] > 48 else 0), .6), t, .9)
            c.put(pizz(ch[1], .5), t + 2 * b, .7)
            for k in (1, 3):
                c.put(tick('wood'), t + k * b, .40, .65)
            if i % 4 == 3:
                for k, m in enumerate((81, 78, 76, 74)):
                    c.put(koto(m, 1.0), t + b * (2 + k * .5), .5, .6)
    elif mood == 'mystery':
        scale = (62, 63, 67, 69, 70, 74, 75, 79)
        for i, t, b in bars(64):
            c.put(drone(38, b * 4 + 2), t, .40)
            if i % 2 == 0:
                for m in (50, 57, 64):
                    c.put(pad(m, b * 8 + 1), t, .40)
            for k in range(3):
                if rng.random() < .8:
                    c.put(koto(int(rng.choice(scale)), 2.4), t + (k * 1.5 + rng.choice((0, .5))) * b, .50, rng.uniform(.2, .8))
            if rng.random() < .4:
                c.put(bell(int(rng.choice((86, 87, 91))), 2.2), t + b * 3, .18, rng.uniform(.2, .8))
    elif mood == 'tension':
        prog = (DM, BB, EB, AM7)
        for i, t, b in bars(104):
            ch = prog[(i // 2) % 4]
            for k in range(8):
                c.put(spicc(38 + (0, 0, 0, 3, 0, 0, 1, 0)[k] + (0 if ch is not EB else 1), .45), t + k * b / 2, .75 if k % 4 == 0 else .55, .4)
                c.put(tick('hat'), t + k * b / 2 + b / 4, .10, .7)
            if i % 2 == 0:
                for m in ch[1:4]:
                    c.put(strings(m, b * 8 + .4), t, .55)
            c.put(taiko(2), t, .32)
            if i % 4 == 3:
                c.put(taiko(1), t + 3 * b, .28)
                c.put(taiko(1), t + 3.5 * b, .34)
    elif mood == 'battle':
        prog = (DM, BB, CM, AM7)
        for i, t, b in bars(146):
            ch = prog[(i // 2) % 4]
            hits = ((0, 2, 1.0), (1.5, 1, .65), (2, 2, .8), (3, 1, .7), (3.5, 0, .6)) if i % 4 != 3 else ((0, 2, 1.0), (1, 1, .7), (2, 1, .7), (2.5, 1, .75), (3, 1, .8), (3.25, 0, .7), (3.5, 0, .8), (3.75, 0, .9))
            for p, z, g in hits:
                c.put(taiko(z), t + p * b, .55 * g, .4 + .2 * (z == 0))
            for k in range(8):
                c.put(spicc(ch[(1, 1, 2, 1, 3, 1, 2, 1)[k]], .4), t + k * b / 2, .85, .35)
                c.put(bass(ch[0] - (12 if ch[0] > 45 else 0), .3), t + k * b / 2, .16)
            if i % 2 == 0:
                for m in ch[1:]:
                    c.put(brass(m, b * 5), t, .60)
            for m in ch[2:4]:
                c.put(strings(m + 12, b * 4), t, .40)
    elif mood == 'dread':
        for i, t, b in bars(54):
            c.put(drone(26 + 12, b * 4 + 2), t, .55)
            for m in ((50, 51, 56), (49, 50, 57))[i % 2]:
                c.put(pad(m, b * 4 + 1.5), t, .50)
            c.put(taiko(2), t, .50)
            if i % 2 == 1:
                c.put(taiko(2), t + b * .5, .26)
                c.put(choir(62, b * 3), t + b, .35)
            if rng.random() < .5:
                c.put(bell(int(rng.choice((61, 62, 68))), 3), t + b * 2, .16, rng.uniform(.2, .8))
    elif mood == 'sorrow':
        prog = (DM, BB, FM, CM)
        mel = (69, 72, 74, 77, 76, 72, 74, 69)
        for i, t, b in bars(60):
            ch = prog[i % 4]
            for k, j in enumerate((0, 2, 3, 4, 3, 2)):
                c.put(piano(ch[j] + (0 if j == 0 else 12), 3.0), t + k * b * 4 / 6 + rng.uniform(0, .015), .60 if k == 0 else .44, .4 + .2 * rng.random())
            for m in ch[1:4]:
                c.put(strings(m, b * 4 + .8), t, .30)
            if i % 2 == 0:
                c.put(flute(mel[i % 8], b * 3.4), t + b * .5, .40, .55)
    elif mood == 'wonder':
        prog = (D, E_D, G, A)
        for i, t, b in bars(78):
            ch = prog[i % 4]
            for m in ch[1:]:
                c.put(choir(m, b * 4 + 1.2), t, .60)
            c.put(pad(ch[0], b * 4 + 1), t, .6)
            for k in range(8):
                c.put(koto(ch[k % 5] + 12 + 12 * (k // 5), 1.6), t + k * b / 2, .34, .2 + .6 * (k / 7))
            if i % 2 == 0:
                c.put(bell(86, 2.5), t, .16, .7)
    elif mood == 'triumph':
        prog = (D, A, BMI, G)
        for i, t, b in bars(122):
            ch = prog[(i // 2) % 4]
            for p, z, g in ((0, 2, 1), (2, 1, .7), (3, 1, .6), (3.5, 0, .6)):
                c.put(taiko(z), t + p * b, .42 * g)
            for k in range(8):
                c.put(spicc(ch[(1, 2, 3, 2, 4, 3, 2, 3)[k]] + 12, .4), t + k * b / 2, .46, .35)
            if i % 2 == 0:
                for m in ch[1:]:
                    c.put(brass(m, b * 7), t, .44)
                    c.put(strings(m + 12, b * 8), t, .26)
                c.put(bass(ch[0] - (12 if ch[0] > 45 else 0), b * 6), t, .5)
            c.put(flute((74, 78, 81, 83)[i % 4], b * 3), t + b, .22, .6)
    else:  # quiet
        for i, t, b in bars(58):
            for m in (50, 57, 64):
                c.put(pad(m, b * 4 + 1.5), t, .32)
            for k in (0, 1.5, 3):
                if rng.random() < .75:
                    c.put(piano(int(rng.choice((69, 74, 76, 78 if i % 2 else 77, 81))), 3.0), t + k * b, .42, rng.uniform(.35, .65))
    x = c.x[:int(seconds * SR)]
    rms = np.sqrt(np.mean(x.astype(np.float64) ** 2)) + 1e-9
    return x * F(10 ** (-23 / 20) / rms)


LEVEL_DB = {'warm': -11.5, 'playful': -11.5, 'mystery': -12, 'tension': -11, 'battle': -9.5, 'dread': -11.5, 'sorrow': -11.5, 'wonder': -10.5, 'triumph': -9.5, 'quiet': -14}

FAMILY = {'warm': 0, 'playful': 0, 'triumph': 0, 'wonder': 0, 'mystery': 1, 'quiet': 1, 'sorrow': 1, 'tension': 2, 'battle': 2, 'dread': 2}
CLOSE = {frozenset(x) for x in (('wonder', 'mystery'), ('quiet', 'warm'), ('dread', 'mystery'), ('sorrow', 'warm'), ('battle', 'triumph'))}


def mismatch(a, b):
    if a == b:
        return 0.0
    if frozenset((a, b)) in CLOSE or FAMILY[a] == FAMILY[b]:
        return .55
    return 1.0


def cues(moods, lengths, switch_cost=5.0):
    """Turn per-shot moods into musical cues that do not flip every few seconds."""
    labels = sorted(set(moods))
    cost, back = {l: mismatch(moods[0], l) * lengths[0] for l in labels}, []
    for m, d in zip(moods[1:], lengths[1:]):
        new, bp = {}, {}
        for l in labels:
            prev = min(labels, key=lambda q: cost[q] + (0 if q == l else switch_cost))
            new[l] = cost[prev] + (0 if prev == l else switch_cost) + mismatch(m, l) * d
            bp[l] = prev
        back.append(bp)
        cost = new
    l = min(labels, key=cost.get)
    seq = [l]
    for bp in reversed(back):
        l = bp[l]
        seq.append(l)
    seq.reverse()
    out, start = [], 0.0
    for lab, d in zip(seq, lengths):
        if out and out[-1][0] == lab:
            out[-1][2] += d
        else:
            out.append([lab, start, d])
        start += d
    return out


def reverb(x, seconds=2.2, wet=.20):
    rng = seeded('ir')
    n = int(seconds * SR)
    t = tt(n)
    ir = np.stack([shaped_noise(n, rng, band(180, 5200, 1)) for _ in range(2)], 1) * np.exp(-t * 3.0)[:, None]
    ir[:int(.018 * SR)] = 0
    ir /= np.sqrt(np.sum(ir ** 2, 0))
    out = np.zeros((len(x) + n, 2), np.float64)
    block = 1 << 18
    size = 1 << int(np.ceil(np.log2(block + n)))
    H = np.fft.rfft(ir, size, axis=0)
    for s in range(0, len(x), block):
        seg = x[s:s+block]
        y = np.fft.irfft(np.fft.rfft(seg, size, axis=0) * H, size, axis=0)
        e = min(len(out), s + size)
        out[s:e] += y[:e-s]
    return (x + out[:len(x)] * wet).astype(F)


def decode(path):
    """Any audio file to mono float at 48 kHz."""
    import shutil
    raw = subprocess.check_output([shutil.which('ffmpeg'), '-v', 'error', '-i', str(path), '-ac', '1', '-ar', str(SR), '-f', 'f32le', '-'], creationflags=NO_WINDOW)
    return np.frombuffer(raw, F).copy()


def write_wav(path, x):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    y = (np.clip(x, -1, 1) * 32767).astype('<i2')
    tmp = path.with_suffix('.tmp')
    with wave.open(str(tmp), 'wb') as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(y.tobytes())
    tmp.replace(path)


def smooth(x, up, down):
    """Fast block envelope follower."""
    out = np.empty_like(x)
    y = 0.0
    for i, v in enumerate(x):
        y += (v - y) * (up if v > y else down)
        out[i] = y
    return out


def voice_track(path, samples):
    v = decode(path)
    v = v[:samples] if len(v) >= samples else np.concatenate([v, np.zeros(samples - len(v), F)])
    active = np.abs(v) > .02
    rms = np.sqrt(np.mean(v[active].astype(np.float64) ** 2)) if active.any() else 1
    return v * F(10 ** (-19 / 20) / rms)


def speech_activity(v, hop=480):
    n = len(v) // hop
    e = np.sqrt(np.mean(v[:n*hop].reshape(n, hop).astype(np.float64) ** 2, 1) + 1e-12)
    return smooth((e > .012).astype(np.float64), .35, .045)


def mix(voice_path, frames, moods, fx, music_db=0.0, fps=60):
    """Return (mixed stereo float array, report). Length is exactly the video length."""
    spf = SR // fps
    total = sum(frames) * spf
    starts = np.cumsum([0] + [f * spf for f in frames[:-1]])
    lengths = [f / fps for f in frames]
    v = voice_track(voice_path, total)
    music = np.zeros((total, 2), F)
    plan = cues(list(moods), lengths)
    for i, (mood, t0, d) in enumerate(plan):
        pre, post = (.0 if i == 0 else .5), (1.6 if i < len(plan) - 1 else 0)
        seg = arrange(mood, d + pre + post, i) * F(10 ** (LEVEL_DB[mood] / 20))
        n = len(seg)
        seg *= fade(n, 1.1 if i else 2.0, 1.8 if post else 2.5)[:, None].astype(F)
        s = max(0, int((t0 - pre) * SR))
        e = min(total, s + n)
        music[s:e] += seg[:e-s]
    music = reverb(music)
    hop = 480
    act = speech_activity(v)
    gain = 10 ** (-5.5 * act / 20)
    k = np.ones(len(gain))
    for s, f in zip(starts, fx):
        if f == 'cut':          # let a line land in near silence
            a = int(s / hop)
            k[max(0, a-12):a+260] *= np.concatenate([np.linspace(1, .04, 12), np.full(190, .04), np.linspace(.04, 1, 70)])[:max(0, min(len(k), a+260) - max(0, a-12))]
    g = np.interp(np.arange(total), np.arange(len(gain)) * hop, gain * k) * 10 ** (music_db / 20)
    music *= g[:, None].astype(F)
    fxbus = np.zeros((total, 2), F)
    for i, (s, f) in enumerate(zip(starts, fx)):
        if not f or f == 'cut':
            continue
        a = accent(f)
        at = int(s)
        if f == 'riser':        # end on the next cut
            nxt = int(starts[i+1]) if i + 1 < len(starts) else total
            at = max(int(s), nxt - len(a))
        e = min(total, at + len(a))
        fxbus[at:e] += a[:e-at] * F(10 ** (ACCENT_DB[f] / 20))
    fxbus = reverb(fxbus, 2.6, .16)
    out = music + fxbus
    out[:, 0] += v
    out[:, 1] += v
    bed = music + fxbus
    mask = np.repeat(act > .5, hop)[:total]
    mask = np.concatenate([mask, np.zeros(total - len(mask), bool)])
    vr = np.sqrt(np.mean(v[mask].astype(np.float64) ** 2)) if mask.any() else 1
    br = np.sqrt(np.mean(bed[mask].astype(np.float64) ** 2)) + 1e-9
    report = {'engine': VERSION, 'seconds': total / SR, 'cues': [[m, round(t, 1), round(d, 1)] for m, t, d in plan], 'voice_over_music_db': round(20 * np.log10(vr / br), 1), 'peak_before_master': round(float(np.max(np.abs(out))), 3)}
    peak = float(np.max(np.abs(out)))
    if peak > .98:               # soft knee, only touches rare stacked hits
        th = .80
        over = np.abs(out) > th
        out[over] = np.sign(out[over]) * (th + (1 - th) * np.tanh((np.abs(out[over]) - th) / (1 - th)))
    return out, report


def voice_only(voice_path, frames, fps=60):
    total = sum(frames) * (SR // fps)
    v = voice_track(voice_path, total)
    return np.stack([v, v], 1), {'engine': VERSION, 'seconds': total / SR, 'cues': [], 'voice_over_music_db': None}
