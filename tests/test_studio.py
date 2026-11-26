"""Offline tests. No network and no paid calls: every API is replaced by a fake.

Run:  runtime\\python.exe tests\\test_studio.py
"""
import base64
import contextlib
import io
import json
import shutil
import sys
import tempfile
import threading
import unittest
from email.message import Message
from pathlib import Path
from types import SimpleNamespace
from urllib.error import HTTPError, URLError

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import studio as s
import whatif_story as st

ROOT = s.ROOT


def http(code, body, **headers):
    m = Message()
    for k, v in headers.items():
        m[k.replace('_', '-')] = v
    return HTTPError('https://x', code, 'x', m, io.BytesIO(json.dumps(body).encode()))


class Reply:
    def __init__(self, obj):
        self.b = json.dumps(obj).encode()

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def read(self, *a):
        b, self.b = self.b, b''
        return b


def script(*steps):
    calls = []

    def opener(req, timeout=None):
        calls.append(req)
        x = steps[len(calls) - 1]
        if isinstance(x, Exception):
            raise x
        return Reply(x)
    return opener, calls


def args(**k):
    return SimpleNamespace(**{**dict(approve_paid=True, max_text=5, max_image=99, max_tts=9, max_tts_chars=99999, max_usd=0, workers=2), **k})


class Retries(unittest.TestCase):
    def go(self, *steps):
        op, calls = script(*steps)
        waits = []
        try:
            return s.request('https://x', {}, b'{}', 'test', waits.append, op), len(calls), waits
        except Exception as e:
            return e, len(calls), waits

    def test_500_then_success(self):
        r, n, w = self.go(http(500, {'error': {'code': 'server_error'}}), http(503, {}), {'ok': 1})
        self.assertEqual((r, n, len(w)), ({'ok': 1}, 3, 2))

    def test_bounded(self):
        r, n, w = self.go(*[http(500, {}) for _ in range(9)])
        self.assertIsInstance(r, s.ApiError)
        self.assertEqual(n, s.MAX_ATTEMPTS)

    def test_400_never_retried(self):
        r, n, w = self.go(http(400, {'error': {'code': 'bad', 'message': 'no'}}), {'ok': 1})
        self.assertIsInstance(r, s.ApiError)
        self.assertEqual((n, w), (1, []))

    def test_quota_is_fatal_even_as_429(self):
        r, n, w = self.go(http(429, {'error': {'code': 'insufficient_quota'}}), {'ok': 1})
        self.assertTrue(r.fatal)
        self.assertEqual(n, 1)

    def test_retry_after_respected(self):
        r, n, w = self.go(http(429, {'error': {'code': 'rate_limit_exceeded'}}, retry_after='17'), {'ok': 1})
        self.assertEqual(r, {'ok': 1})
        self.assertGreaterEqual(w[0], 17)

    def test_timeout_is_not_retried(self):
        r, n, w = self.go(TimeoutError('read'), {'ok': 1})
        self.assertTrue(r.ambiguous)
        self.assertEqual(n, 1)

    def test_no_connection_is_retried(self):
        import socket
        r, n, w = self.go(URLError(socket.gaierror('dns')), {'ok': 1})
        self.assertEqual((r, n), ({'ok': 1}, 2))

    def test_moderation_is_blocked(self):
        r, n, w = self.go(http(400, {'error': {'code': 'moderation_blocked', 'message': 'safety system'}}))
        self.assertIsInstance(r, s.Blocked)

    def test_request_id_is_kept(self):
        r, n, w = self.go(http(400, {'error': {'code': 'bad'}}, x_request_id='req_1'))
        self.assertIn('req_1', str(r))


class Caps(unittest.TestCase):
    def test_caps_hold_under_threads(self):
        with tempfile.TemporaryDirectory() as td:
            b = s.Budget(args(max_image=10), Path(td))
            ok = []

            def one():
                with contextlib.suppress(ValueError):
                    b.spend('image', 'x')
                    ok.append(1)
            ts = [threading.Thread(target=one) for _ in range(60)]
            with contextlib.redirect_stdout(io.StringIO()):
                [t.start() for t in ts]
                [t.join() for t in ts]
            self.assertEqual(len(ok), 10)

    def test_no_approval_no_spend(self):
        with tempfile.TemporaryDirectory() as td, self.assertRaises(ValueError):
            s.Budget(args(approve_paid=False), Path(td)).spend('tts', 'x', 10)

    def test_dollar_cap(self):
        with tempfile.TemporaryDirectory() as td, contextlib.redirect_stdout(io.StringIO()):
            b = s.Budget(args(max_usd=.12), Path(td))
            b.spend('image', 'a')
            b.spend('image', 'b')
            with self.assertRaises(ValueError):
                b.spend('image', 'c')


class Story(unittest.TestCase):
    def test_lint_rejects_old_style(self):
        bad = [{'number': 1, 'narration': 'Wide courtyard shot: children stream past while naruto_teen watches the resonant anchors hum quietly today.'}]
        msgs = ' '.join(m for _, _, m in st.lint(bad, 15))
        self.assertIn('stage direction', msgs)
        self.assertIn('internal character ID', msgs)
        self.assertIn('jargon', msgs)

    def test_real_chapters_are_valid(self):
        c = s.load(ROOT/'project.json')
        p = s.load(ROOT/'Pilot'/'plan.json')
        for n in range(1, 11):
            d = s.load(ROOT/'Pilot'/'chapters'/f'{n:02d}.json')
            s.chapter_validate(d, c, p, n)
            self.assertFalse([x for x in st.lint(d['scenes']) if x[0] == 'error'], n)
            self.assertLessEqual(max(len(x['characters']) for x in d['scenes']), 4)

    def test_chapter_one_words_untouched(self):
        old = s.load(ROOT/'Pilot'/'backups'/'pre_v030_20261125'/'chapters'/'01.json')
        new = s.load(ROOT/'Pilot'/'chapters'/'01.json')
        self.assertEqual(s.spoken(old['scenes']), s.spoken(new['scenes']))

    def test_no_names_before_reveal(self):
        for n in (2, 3, 4, 5, 6):
            t = s.spoken(s.load(ROOT/'Pilot'/'chapters'/f'{n:02d}.json')['scenes'])
            self.assertNotIn('Obito', t)
            self.assertNotIn('Kizuna', t)


WORDS = ['Naruto ran through the long village street because something was terribly wrong there.', 'Then a giant clone waved at everybody and the whole ceiling came down.', 'He said he was sorry, and for once the teacher had no answer.']


class FakeStudio(unittest.TestCase):
    """A complete two-chapter episode with fake providers."""

    def setUp(self):
        self.td = Path(tempfile.mkdtemp(prefix='whatif_test_', dir=ROOT/'Pilot'))
        self.out = self.td/'work'
        (self.out/'chapters').mkdir(parents=True)
        self.c = {**s.load(ROOT/'project.json'), 'chapters': 2, 'minutes': 1, 'words_per_minute': 78, 'scenes_per_chapter': 3, 'width': 640, 'height': 360, 'voice_id': 'fake'}
        self.p = {'story_bible': {'a': 'b'}, 'characters': [{'id': 'hero', 'name': 'Hero', 'appearance': 'blue', 'role': 'x'}, {'id': 'rival', 'name': 'Rival', 'appearance': 'red', 'role': 'x'}],
                  'chapters': [{'number': n, 'title': f'Part {n}', 'events': 'x', 'end_state': 'y'} for n in (1, 2)]}
        s.save(self.out/'plan.json', self.p)
        for n in (1, 2):
            s.save(self.out/'chapters'/f'{n:02d}.json', {'number': n, 'continuity': {'events': 'x'}, 'scenes': [{'number': i, 'narration': w, 'visual': f'picture {n}.{i}', 'characters': ['hero'] if i < 3 else ['hero', 'rival'], 'mood': ('warm', 'battle', 'sorrow')[i-1], 'fx': ('', 'boom', 'cut')[i-1], 'art': 2} for i, w in enumerate(WORDS, 1)]})
        self.made, self.spoken, self.fail = [], [], {}
        self.real = (s.image_api, s.post, s.key, s.ERROR_LOG)
        s.ERROR_LOG = self.out/'api_errors.jsonl'
        s.key = lambda name: 'fake'
        s.image_api, s.post = self.image, self.voice
        self.lock = threading.Lock()
        self.sink = contextlib.redirect_stdout(io.StringIO())
        self.sink.__enter__()

    def tearDown(self):
        self.sink.__exit__(None, None, None)
        s.image_api, s.post, s.key, s.ERROR_LOG = self.real
        shutil.rmtree(self.td, ignore_errors=True)

    def image(self, c, b, prompt, refs, detail):
        from PIL import Image, ImageDraw
        with self.lock:
            err = self.fail.pop(detail, None)
        b.spend('image', detail, refs=len(refs))
        if err:
            raise err
        h = int(s.digest([prompt, len(self.made)])[:6], 16)
        im = Image.new('RGB', (768, 512), (h >> 16, (h >> 8) & 255, h & 255))
        d = ImageDraw.Draw(im)
        for k in range(12):
            d.ellipse((k * 60, (h >> k) % 400, k * 60 + 90, (h >> k) % 400 + 90), fill=((h * (k + 3)) % 255, (h >> 4) % 255, (k * 20) % 255))
        o = io.BytesIO()
        im.save(o, 'PNG')
        with self.lock:
            self.made.append(detail)
        return o.getvalue()

    def voice(self, url, headers, payload, label=''):
        self.assertIn('eleven', url)
        self.assertEqual(payload['model_id'], 'eleven_v4')
        txt = payload['text']
        self.spoken.append(label)
        secs = len(txt) * .055
        f = self.td/'v.mp3'
        s.run([s.ffmpeg(), '-v', 'error', '-y', '-f', 'lavfi', '-i', f'sine=frequency=220:duration={secs}', '-af', 'volume=0.3', '-c:a', 'libmp3lame', f])
        real = s.duration(f)
        t = [i / len(txt) * real * .98 for i in range(len(txt))]
        return {'audio_base64': base64.b64encode(f.read_bytes()).decode(), 'alignment': {'characters': list(txt), 'character_start_times_seconds': t, 'character_end_times_seconds': [x + .04 for x in t]}}

    def run_batch(self, **k):
        t = s.totals(self.c, self.out, self.p, [1, 2])['total']
        a = args(max_image=t['image_cap'], max_tts=t['tts'], max_tts_chars=t['tts_chars'], **k)
        s.batch(self.c, s.Budget(a, self.out), self.out, self.p, [1, 2], 2)
        return t

    def test_full_episode(self):
        import whatif_package as pk
        t = s.totals(self.c, self.out, self.p, [1, 2])['total']
        self.assertEqual((t['image'], t['tts']), (8, 2))        # 6 shots + 2 shared character designs
        with self.assertRaises(ValueError):                    # below the needed cap: nothing may be bought
            s.batch(self.c, s.Budget(args(max_image=7, max_tts=2), self.out), self.out, self.p, [1, 2], 2)
        self.assertEqual(self.made, [])
        self.run_batch()
        self.assertEqual(len(self.made), 8)
        self.assertEqual(len(self.spoken), 2)
        self.run_batch(approve_paid=False)                     # second run is free
        self.assertEqual(len(self.made), 8)
        self.assertEqual(pk.ready(self.c, self.out, self.p), [])
        full = pk.final_join(self.c, self.out, self.p)
        info = s.load(full.with_suffix('.json'))
        self.assertAlmostEqual(s.duration(full), info['seconds'], delta=.1)
        self.assertEqual([x['kind'] for x in info['segments']], ['chapter', 'card', 'chapter', 'end'])
        pk.package(self.c, self.out, self.p)
        srt = (self.out/'package'/'captions.srt').read_text(encoding='utf-8')
        self.assertIn('giant clone', srt.replace('\n', ' '))
        self.assertIn('0:00 Intro', (self.out/'package'/'description.txt').read_text(encoding='utf-8'))
        s.save(self.out/'story'/'youtube.json', {**pk.youtube_config(self.c, self.out, self.p), 'shorts': [{'chapter': 2, 'from': 1, 'to': 3, 'headline': 'Test headline here'}]})
        made = pk.shorts(self.c, self.out, self.p)
        self.assertEqual(len(made), 1)
        # Change one line: only the voice and that chapter's video become stale, every picture is kept.
        d = s.load(self.out/'chapters'/'02.json')
        d['scenes'][0]['narration'] = WORDS[0].replace('terribly', 'badly')
        s.save(self.out/'chapters'/'02.json', d)
        t = s.totals(self.c, self.out, self.p, [1, 2])
        self.assertEqual((t['total']['image'], t['total']['tts']), (0, 1))
        self.assertEqual([x['rendered'] for x in t['chapters']], [True, False])
        self.assertTrue(pk.ready(self.c, self.out, self.p))

    def test_one_bad_picture_keeps_the_rest_and_resumes(self):
        self.fail['scene 1.2'] = s.ApiError('API HTTP 500', 500)
        with self.assertRaises(RuntimeError):
            self.run_batch()
        self.assertEqual(len(self.made), 7)
        t = self.run_batch()
        self.assertEqual((t['image'], t['tts']), (1, 0))
        self.assertEqual(len(self.made), 8)

    def test_refused_picture_gets_one_milder_try(self):
        self.fail['scene 2.1'] = s.Blocked('refused', 400, 'moderation_blocked')
        self.run_batch()
        self.assertIn('scene 2.1 (milder)', self.made)
        self.assertEqual(s.totals(self.c, self.out, self.p, [1, 2])['total']['image'], 0)

    def test_billing_problem_stops_everything(self):
        self.fail['scene 1.1'] = s.ApiError('quota', 429, 'insufficient_quota', fatal=True)
        with self.assertRaises(s.Abort):
            s.batch(self.c, s.Budget(args(), self.out), self.out, self.p, [1, 2], 1)
        self.assertLess(len(self.made), 5)

    def test_stop_and_resume(self):
        real = self.image
        def slow(*a):
            r = real(*a)
            if len(self.made) == 3:
                s.stop_file(self.out).write_text('x')
            return r
        s.image_api = slow
        with self.assertRaises(s.Stopped):
            s.batch(self.c, s.Budget(args(), self.out), self.out, self.p, [1, 2], 1)
        self.assertLess(len(self.made), 8)
        s.image_api = real
        self.run_batch()
        self.assertEqual(len(self.made), 8)

    def test_redo_keeps_old_picture_and_redraws_once(self):
        self.run_batch()
        s.redo(self.out, ['1.3'])
        self.assertEqual(len(list((self.out/'image_rejected').glob('*.png'))), 1)
        self.assertEqual(s.totals(self.c, self.out, self.p, [1, 2])['total']['image'], 1)
        self.run_batch()
        self.assertEqual(len(self.made), 9)

    def test_moved_shot_reuses_its_picture(self):
        self.run_batch()
        d = s.load(self.out/'chapters'/'01.json')
        a, b = d['scenes'][0], d['scenes'][1]
        a['visual'], b['visual'] = b['visual'], a['visual']
        s.save(self.out/'chapters'/'01.json', d)
        self.assertEqual(s.totals(self.c, self.out, self.p, [1, 2])['total']['image'], 0)
        s.settle(self.c, self.out, self.p, [1, 2])
        self.assertEqual(s.totals(self.c, self.out, self.p, [1, 2])['total']['image'], 0)
        self.assertTrue(all(s.scene_path(self.out, 1, x).exists() for x in d['scenes']))


class Motion(unittest.TestCase):
    def test_parallel_frames_match_the_approved_camera(self):
        from concurrent.futures import ThreadPoolExecutor
        import whatif_smooth_motion as m
        img = next((ROOT/'Pilot'/'images').glob('01_*.png'))
        base = m.load_base(img, 320, 180)
        with ThreadPoolExecutor(6) as pool:
            got = list(m.scene_frames(base, 320, 180, 90, pool, 18))
        self.assertEqual(got, [m.frame_at(base, 320, 180, i / 90, True).tobytes() for i in range(90)])


if __name__ == '__main__':
    unittest.main(verbosity=1)
