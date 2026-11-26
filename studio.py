"""Anime What If Studio v0.3: resumable, review-first production engine and CLI.

Paid API calls happen only with --approve-paid and explicit caps. Everything is cached by content.
"""
import argparse
import base64
import contextlib
import hashlib
import http.client
import json
import math
import os
import random
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

VERSION = '0.3.0'
ROOT = Path(__file__).resolve().parent
NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)

# ---------------------------------------------------------------- small helpers


def load(p):
    return json.loads(Path(p).read_text(encoding='utf-8'))


def atomic(p, b):
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(f'{p.name}.{uuid.uuid4().hex[:8]}.tmp')
    tmp.write_bytes(b)
    for i in range(6):
        try:
            os.replace(tmp, p)
            return
        except PermissionError:      # antivirus or a preview window briefly holding the file
            if i == 5:
                raise
            time.sleep(.25 * (i + 1))


def save(p, obj):
    atomic(Path(p), json.dumps(obj, ensure_ascii=False, indent=2).encode('utf-8'))


def digest(x):
    return hashlib.sha256(json.dumps(x, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def filehash(p):
    h = hashlib.sha256()
    with Path(p).open('rb') as f:
        for chunk in iter(lambda: f.read(1048576), b''):
            h.update(chunk)
    return h.hexdigest()


_HASHES, _HASH_LOCK = {}, threading.RLock()


def cached_hash(p):
    """filehash remembered by path, size and modification time (kept on disk between runs)."""
    p = Path(p)
    st = p.stat()
    k = f'{p}|{st.st_size}|{st.st_mtime_ns}'
    with _HASH_LOCK:
        h = _HASHES.get(k)
    if h is None:
        h = filehash(p)
        with _HASH_LOCK:
            _HASHES[k] = h
    return h


def load_hash_cache(out):
    with contextlib.suppress(OSError, ValueError):
        with _HASH_LOCK:
            _HASHES.update(load(out/'cache'/'hashes.json'))


def save_hash_cache(out):
    with contextlib.suppress(OSError):
        with _HASH_LOCK:
            data = dict(_HASHES)
        save(out/'cache'/'hashes.json', data)


def words(s):
    return len(s.split())


def must(ok, msg):
    if not ok:
        raise ValueError(msg)


def envfile():
    p = ROOT/'.env'
    if p.exists():
        for line in p.read_text(encoding='utf-8-sig').splitlines():
            if '=' in line and not line.lstrip().startswith('#'):
                k, v = line.split('=', 1)
                os.environ.setdefault(k.strip(), v.strip().strip('"\''))


def key(name):
    v = os.getenv(name, '').strip()
    must(v and not v.startswith('YOUR_'), f'Set {name} in .env or your environment. Never share your key.')
    return v


EVENTS = False


def emit(event, /, **data):
    """Machine-readable progress for the desktop app. Plain text stays readable in a console."""
    if EVENTS:
        print('@@EVT ' + json.dumps({'event': event, **data}, ensure_ascii=False), flush=True)


DEFAULT_SETTINGS = {
    'image_workers': 3,
    'sound': 'cinematic',            # cinematic | voice
    'title_cards': True,
    'end_card': True,
    'music_level_db': 0.0,
    'prices': {                      # estimates only; your real bill is on the provider dashboards
        'image': 0.05,               # gpt-image-1.5 medium 1536x1024 output
        'image_reference': 0.013,    # each reference picture sent along with a scene
        'image_prompt': 0.004,
        'tts_per_1k_chars': 0.08,    # eleven_v4
        'text_call': 0.02,
    },
}


def settings():
    s = json.loads(json.dumps(DEFAULT_SETTINGS))
    p = ROOT/'studio_settings.json'
    if p.exists():
        try:
            u = load(p)
            s['prices'].update(u.pop('prices', {}))
            s.update(u)
        except (OSError, ValueError):
            print('studio_settings.json is unreadable; using defaults.')
    return s


# ---------------------------------------------------------------- stop control

class Stopped(RuntimeError):
    pass


def stop_file(out):
    return out/'STOP'


def check_stop(out):
    if stop_file(out).exists():
        raise Stopped('Stopped by user. Everything finished so far is saved; start again to resume.')


# ---------------------------------------------------------------- HTTP with bounded, honest retries

TRANSIENT = {429, 500, 502, 503, 504}
MAX_ATTEMPTS = 5
FATAL_CODES = {'insufficient_quota', 'billing_hard_limit_reached', 'invalid_api_key', 'quota_exceeded', 'account_deactivated'}


class ApiError(RuntimeError):
    def __init__(self, msg, status=None, code=None, request_id=None, fatal=False, ambiguous=False):
        super().__init__(msg)
        self.status, self.code, self.request_id, self.fatal, self.ambiguous = status, code, request_id, fatal, ambiguous


class Blocked(ApiError):
    """The image provider refused this picture (content rules). Not billed, never retried as-is."""


ERROR_LOG = None
_log_lock = threading.Lock()


def log_api(**row):
    if ERROR_LOG is None:
        return
    with _log_lock:
        ERROR_LOG.parent.mkdir(parents=True, exist_ok=True)
        with ERROR_LOG.open('a', encoding='utf-8') as f:
            f.write(json.dumps({'time': time.strftime('%Y-%m-%d %H:%M:%S'), **row}, ensure_ascii=False) + '\n')


def retry_delay(attempt, headers):
    ra = None
    for h in ('retry-after-ms', 'retry-after'):
        v = headers.get(h) if headers else None
        if v:
            with contextlib.suppress(ValueError):
                ra = float(v) / (1000 if h.endswith('ms') else 1)
                break
    base = min(90.0, 4.0 * 2 ** (attempt - 1))
    wait = base * random.uniform(.7, 1.3)
    if ra is not None:
        wait = max(wait if attempt > 1 else 0, min(ra, 180.0) + random.uniform(.2, 1.5))
    return wait


def parse_error(body):
    try:
        e = json.loads(body)
    except ValueError:
        return None, body[:300]
    err = e.get('error', e.get('detail', e))
    if isinstance(err, dict):
        return err.get('code') or err.get('status') or err.get('type'), str(err.get('message') or err)[:400]
    return None, str(err)[:400]


def request(url, headers, data, label='', sleep=time.sleep, opener=urlopen):
    """POST with bounded exponential backoff for 429/5xx only.

    4xx errors are never retried. A timeout or dropped connection after sending is not
    retried either, because the provider may already have billed it; resume later instead.
    """
    for attempt in range(1, MAX_ATTEMPTS + 1):
        req = Request(url, data=data, headers=headers, method='POST')
        try:
            with opener(req, timeout=600) as r:
                return json.load(r)
        except HTTPError as e:
            body = e.read(4000).decode(errors='replace')
            rid = e.headers.get('x-request-id') or e.headers.get('request-id') if e.headers else None
            code, msg = parse_error(body)
            fatal = e.code in (401, 403) or str(code) in FATAL_CODES
            log_api(label=label, status=e.code, code=code, request_id=rid, attempt=attempt, message=msg)
            if e.code in TRANSIENT and not fatal and attempt < MAX_ATTEMPTS:
                wait = retry_delay(attempt, e.headers)
                print(f'  {label or "request"}: HTTP {e.code}, waiting {wait:.0f}s (try {attempt}/{MAX_ATTEMPTS}, request {rid})', flush=True)
                emit('retry', label=label, status=e.code, wait=round(wait), attempt=attempt)
                sleep(wait)
                continue
            cls = Blocked if e.code == 400 and ('moderation' in str(code) or 'safety' in msg.lower()) else ApiError
            raise cls(f'API HTTP {e.code} {code or ""}: {msg} (request {rid})', e.code, code, rid, fatal) from None
        except (URLError, socket.timeout, TimeoutError, ConnectionError, http.client.HTTPException) as e:
            reason = getattr(e, 'reason', e)
            never_sent = isinstance(reason, (socket.gaierror, ConnectionRefusedError))
            log_api(label=label, status=None, code=type(reason).__name__, request_id=None, attempt=attempt, message=str(reason)[:300])
            if never_sent and attempt < MAX_ATTEMPTS:
                wait = retry_delay(attempt, None)
                print(f'  {label or "request"}: no connection, waiting {wait:.0f}s', flush=True)
                sleep(wait)
                continue
            raise ApiError(f'Connection problem: {reason}', ambiguous=not never_sent) from None


def post(url, headers, payload, label=''):
    return request(url, {**headers, 'Content-Type': 'application/json'}, json.dumps(payload).encode(), label)


class Budget:
    """Hard caps on paid calls. Checked before every request, thread safe."""

    def __init__(self, args, out):
        self.a, self.out = args, out
        self.counts = {'text': 0, 'image': 0, 'tts': 0, 'tts_chars': 0}
        self.usd = 0.0
        self.lock = threading.RLock()

    def spend(self, kind, detail, chars=0, refs=0):
        with self.lock:
            must(self.a.approve_paid, 'Paid calls disabled. Add --approve-paid only after reviewing the run limits.')
            cap = getattr(self.a, 'max_' + kind)
            must(self.counts[kind] < cap, f'{kind} request limit reached ({cap}). Resume with a new approved run.')
            if kind == 'tts':
                must(self.counts['tts_chars'] + chars <= self.a.max_tts_chars, 'TTS character limit reached.')
            cost = unit_cost(kind, chars, refs)
            max_usd = getattr(self.a, 'max_usd', None)
            if max_usd:
                must(self.usd + cost <= max_usd + 1e-9, f'Estimated spend limit reached (${max_usd:.2f}). Resume with a new approved run.')
            self.counts[kind] += 1
            self.counts['tts_chars'] += chars
            self.usd += cost
            self.out.mkdir(parents=True, exist_ok=True)
            with (self.out/'api_attempts.jsonl').open('a', encoding='utf-8') as f:
                f.write(json.dumps({'kind': kind, 'detail': detail, 'characters': chars}) + '\n')
            print(f'API attempt: {kind} {self.counts[kind]}/{cap}: {detail}', flush=True)
            emit('spend', kind=kind, detail=detail, count=self.counts[kind], cap=cap, usd=round(self.usd, 2))


def unit_cost(kind, chars=0, refs=0):
    p = settings()['prices']
    if kind == 'image':
        return p['image'] + p['image_prompt'] + refs * p['image_reference']
    if kind == 'tts':
        return chars / 1000 * p['tts_per_1k_chars']
    return p['text_call']


# ---------------------------------------------------------------- story writing through the OpenAI API (optional)

def schema_from_example(x):
    # Every object has explicit required keys. Example strings are field descriptions.
    if isinstance(x, dict):
        return {'type': 'object', 'properties': {k: schema_from_example(v) for k, v in x.items()}, 'required': list(x), 'additionalProperties': False}
    if isinstance(x, list):
        return {'type': 'array', 'items': schema_from_example(x[0])}
    if isinstance(x, str):
        return {'type': 'string', 'description': x}
    if isinstance(x, int):
        return {'type': 'integer'}
    raise ValueError('Unsupported schema example')


def text_json(c, b, instructions, payload, detail):
    import whatif_story
    token = key('OPENAI_API_KEY')
    schema = schema_from_example(payload['output'])
    if detail.startswith('chapter '):
        item = schema['properties']['scenes']['items']['properties']
        schema['properties']['number']['enum'] = [payload['chapter_number']]
        item['characters']['items']['enum'] = [x['id'] for x in payload['plan']['characters']]
        item['mood']['enum'] = list(whatif_story.MOODS)
        item['fx']['enum'] = list(whatif_story.SOUNDS)
        instructions += '\n' + whatif_story.RULES + f" Return exactly {payload['scene_count']} scenes numbered sequentially from 1 through {payload['scene_count']}; chapter total around {payload['target_words']} spoken words. Continue directly from the previous chapter and do not borrow later events. Never use an ID outside the supplied roster. Character arrays can be empty for environmental shots."
    context = {k: v for k, v in payload.items() if k != 'output'}
    if detail.startswith('chapter '):
        n = payload['chapter_number']
        chapters = payload['plan']['chapters']
        context['current_chapter_scope'] = chapters[n-1]
        context['later_chapter_boundaries'] = [{'number': x['number'], 'title': x['title'], 'events': x['events']} for x in chapters[n:]]
        context['boundary_instruction'] = 'Write ONLY the current chapter. Later chapter events are reserved. The previous chapter is already narrated; continue from its ending without restaging earlier events.'
        context['spoken_style_example'] = 'Naruto told them to give it back. The biggest one shoved him into the wall. He remembered rule two. He really tried to think. Then the boy stepped on the ribbon and laughed. Naruto swung. He missed completely. But the stone wall behind them didn\'t survive.'
    name = 'story_plan' if detail == 'master story plan' else 'story_chapter'
    body = {'model': c['text_model'], 'instructions': instructions + ' Return the required fields directly at the root of the JSON object, not inside an output wrapper. Fill all fields with substantive content. Respect the specified counts.',
            'input': 'Generate the requested JSON object from this context:\n' + json.dumps(context, ensure_ascii=False),
            'text': {'format': {'type': 'json_schema', 'name': name, 'strict': True, 'schema': schema}}, 'max_output_tokens': 24000, 'store': False}
    b.spend('text', detail)
    r = post('https://api.openai.com/v1/responses', {'Authorization': 'Bearer ' + token}, body, detail)
    # Preserve completed and incomplete responses locally before any validation.
    log = b.out/'diagnostics'/(re.sub(r'[^a-z0-9]+', '_', detail.lower()).strip('_') + '_' + uuid.uuid4().hex + '.json')
    save(log, r)
    print('Response saved:', log, flush=True)
    must(r.get('status') == 'completed', f'Incomplete model response: {r.get("status")}; {r.get("incomplete_details")}. See {log}')
    content = [t for o in r.get('output', []) for t in (o.get('content') or [])]
    must(not any(t.get('type') == 'refusal' for t in content), f'Model declined request. See {log}')
    s = ''.join(t.get('text', '') for t in content if t.get('type') == 'output_text')
    must(s, f'No text output. See {log}')
    result = json.loads(s)
    must(isinstance(result, dict) and set(result) == set(schema['required']), f'Unexpected response keys. See {log}')
    return result


def normalize_plan_ids(p):
    """Deterministic safe character IDs."""
    import unicodedata
    must(isinstance(p, dict), 'Plan must be an object')
    roster = p.get('characters')
    must(isinstance(roster, list) and roster, 'Missing character library')
    used = set()
    changes = []
    reserved = {'con', 'prn', 'aux', 'nul', 'conin', 'conout'} | {f'{prefix}{i}' for prefix in ('com', 'lpt') for i in range(1, 10)}
    for i, x in enumerate(roster, 1):
        must(isinstance(x, dict), f'Character {i}: expected an object')
        for field in ('name', 'appearance'):
            must(isinstance(x.get(field), str) and x[field].strip(), f'Character {i} ({x.get("name", "unknown")}): missing or empty {field}')
        old = x.get('id')
        source = old if isinstance(old, str) and old.strip() else x['name']
        slug = unicodedata.normalize('NFKD', source).encode('ascii', 'ignore').decode().lower()
        slug = re.sub(r'[^a-z0-9_]+', '_', slug).strip('_')[:80].rstrip('_') or f'character_{i}'
        if slug in reserved:
            slug = 'character_' + slug
        candidate = slug
        suffix = 2
        while candidate in used:
            candidate = f'{slug}_{suffix}'
            suffix += 1
        used.add(candidate)
        x['id'] = candidate
        if old != candidate:
            changes.append({'index': i, 'name': x['name'], 'old_id': old, 'new_id': candidate})
    return changes


def plan_validate(p, c):
    must(isinstance(p, dict), 'Plan must be an object')
    must(isinstance(p.get('story_bible'), dict) and p['story_bible'], 'Missing story bible')
    must(isinstance(p.get('characters'), list) and p['characters'], 'Missing character library')
    ids = []
    for i, x in enumerate(p['characters'], 1):
        must(isinstance(x, dict), f'Character {i}: expected an object')
        cid = x.get('id')
        label = f'Character {i} ({x.get("name", "unknown")!r}, ID {cid!r})'
        must(isinstance(cid, str) and re.fullmatch(r'[a-z0-9_]+', cid), f'{label}: invalid ID')
        for field in ('name', 'appearance'):
            must(isinstance(x.get(field), str) and x[field].strip(), f'{label}: missing {field}')
        must(cid not in ids, f'{label}: duplicate ID')
        ids.append(cid)
    chapters = p.get('chapters')
    must(isinstance(chapters, list) and len(chapters) == c['chapters'], f'Wrong chapter count: expected {c["chapters"]}, got {len(chapters) if isinstance(chapters, list) else "invalid"}')
    for i, ch in enumerate(chapters, 1):
        must(isinstance(ch, dict), f'Chapter {i}: expected object')
        must(ch.get('number') == i, f'Chapter {i}: unexpected chapter number {ch.get("number")!r}')
        for field in ('title', 'events', 'end_state'):
            must(isinstance(ch.get(field), str) and ch[field].strip(), f'Chapter {i}: missing {field}')


def plan(c, b, out):
    p = out/'plan.json'
    if p.exists():
        result = load(p)
        plan_validate(result, c)
        return result
    result = text_json(c, b, 'You are a long-form alternate-timeline anime story architect. Return JSON only. Distinguish established canon from invented premise. Do not quote canon dialogue or reproduce source episodes. Make divergent events causal and emotional, give the hero one clear want and one painful cost, plant details that pay off later, keep power scaling bounded, maintain age and design continuity, use a wide cast of fan favourites changed by the divergence, and resolve the central story. Make one design variant per age or form. Each appearance must describe hair, face, clothes and colours precisely enough to draw.',
                       {'project': c, 'output': {'story_bible': {'canon_baseline': 'facts to verify', 'divergence': 'specific causal mechanism', 'rules': 'powers, limits and their cost', 'ending': 'resolution', 'uncertainties': 'uncertain facts'},
                                                 'characters': [{'id': 'unique lowercase ascii slug, one per age/design variant', 'name': 'name', 'appearance': 'hair, face, clothing, age, palette, distinguishing traits', 'role': 'motivations, powers, timeline role'}],
                                                 'chapters': [{'number': 1, 'title': 'chapter title', 'events': 'specific causal events, the fight and its tactics, the twist', 'end_state': 'what changes, what remains unresolved, the cliffhanger'}]}, 'chapter_count': c['chapters']}, 'master story plan')
    changes = normalize_plan_ids(result)
    plan_validate(result, c)
    save(p, result)
    save(out/'diagnostics'/'plan_id_normalization.json', changes)
    print('Review plan.json before continuing.')
    return result


def chapter_validate(d, c, p, n):
    must(d.get('number') == n and isinstance(d.get('continuity'), dict) and d['continuity'], 'Missing chapter number/continuity ledger')
    scenes = d.get('scenes', [])
    must(len(scenes) == c['scenes_per_chapter'], f'Incorrect scene count: {len(scenes)}')
    ids = {x['id'] for x in p['characters']}
    total = 0
    for i, s in enumerate(scenes, 1):
        must(s.get('number') == i and isinstance(s.get('narration'), str) and isinstance(s.get('visual'), str) and s['visual'].strip(), f'Invalid scene {i}')
        w = words(s['narration'])
        must(10 <= w <= 25, f'Scene {i} narration has {w} words (allowed 10–25)')
        total += w
        must(isinstance(s.get('characters'), list), f'Scene {i}: missing character list')
        bad = [x for x in s['characters'] if x not in ids]
        must(not bad, f'Scene {i}: unknown character variant {", ".join(bad)}')
        must(len(s['characters']) == len(set(s['characters'])), f'Duplicate character in scene {i}')
    target = c['minutes'] * c['words_per_minute'] / c['chapters']
    must(target * .94 <= total <= target * 1.05, f'Chapter {n} words {total}, expected ~{target:.0f}')


def chapter_text(p, n, d):
    return ('Chapter ' + str(n) + ' — ' + p['chapters'][n-1]['title'] + '\n\n' + '\n\n'.join(x['narration'] for x in d['scenes'])).encode('utf-8')


def chapter(c, b, out, p, n):
    import whatif_story
    f = out/'chapters'/f'{n:02d}.json'
    if f.exists():
        d = load(f)
        chapter_validate(d, c, p, n)
        return d
    prior = []
    for i in range(1, n):
        prev = out/'chapters'/f'{i:02d}.json'
        must(prev.exists(), f'Generate chapter {i} first.')
        old = load(prev)
        chapter_validate(old, c, p, i)
        prior.append({'chapter': i, 'continuity': old['continuity'], 'ending': ' '.join(x['narration'] for x in old['scenes'][-4:]),
                      **({'full_previous_narration': '\n\n'.join(x['narration'] for x in old['scenes'])} if i == n-1 else {})})
    target = round(c['minutes'] * c['words_per_minute'] / c['chapters'])
    example = {'number': n, 'scenes': [{'number': 1, 'narration': 'spoken text only', 'visual': 'one specific cinematic moment: camera angle, action, expression, place, light', 'characters': ['existing character variant IDs visible in the shot'], 'mood': 'music mood', 'fx': 'sound accent or empty'}],
               'continuity': {'events': 'actual events written', 'powers': 'current powers and limits', 'character_states': 'location, health, knowledge, relationships and status of all relevant characters', 'open_threads': 'unresolved threads', 'timeline': 'current point in time'}}
    ask = {'project': c, 'plan': p, 'prior_continuity': prior, 'chapter_number': n, 'scene_count': c['scenes_per_chapter'], 'target_words': target, 'output': example}
    how = 'Write original alternate-timeline anime narration, not a summary of the actual anime. Return JSON only. Each narration line directly continues the previous one with no labels or directions. The visual must show exactly what is spoken. The first chapter opens by asking the What If question and answering it with action; later chapters start in motion.'
    d = text_json(c, b, how, ask, f'chapter {n}')
    for attempt in range(2):
        for s in d['scenes']:
            s['art'] = 2
        save(out/'diagnostics'/f'chapter_{n:02d}_candidate.json', {'plan_digest': digest(p), 'chapter': d})
        problems = [f'shot {i}: {m}' if i else m for sev, i, m in whatif_story.lint(d['scenes'], target)]
        if not problems or attempt or b.counts['text'] >= b.a.max_text:
            break
        print(f'Chapter {n}: revising {len(problems)} writing problems', flush=True)
        d = text_json(c, b, how + ' Fix every problem in the draft you are given. Keep what already works.', {**ask, 'draft': d, 'problems_to_fix': problems}, f'chapter {n} revision')
    chapter_validate(d, c, p, n)
    save(f, d)
    atomic(f.with_suffix('.txt'), chapter_text(p, n, d))
    return d


# ---------------------------------------------------------------- content-addressed artwork

class Assets:
    """Finds paid images by what they depict, wherever they sit, so nothing is ever bought twice."""

    def __init__(self, out):
        self.out = out
        self.lock = threading.RLock()
        self.index = {}
        for folder in ('images', 'references', 'image_pool'):
            d = out/folder
            if d.is_dir():
                for meta in d.glob('*.png.json'):
                    self._add(meta.with_suffix(''), meta)

    def _add(self, png, meta):
        with contextlib.suppress(OSError, ValueError, KeyError):
            m = load(meta)
            if png.is_file():
                self.index.setdefault(m['signature'], []).append(png)

    def hash(self, p):
        return cached_hash(p)

    def valid(self, png, sig):
        meta = png.with_suffix(png.suffix + '.json')
        try:
            m = load(meta)
            return m.get('signature') == sig and m.get('sha256') == self.hash(png)
        except (OSError, ValueError, KeyError):
            return False

    def find(self, sig):
        with self.lock:
            for png in self.index.get(sig, []):
                if png.exists() and self.valid(png, sig):
                    return png
        return None

    def archive(self, png, rejected=False):
        """Move an image out of its slot without ever deleting it."""
        meta = png.with_suffix(png.suffix + '.json')
        with self.lock:
            if not png.exists():
                return
            sig = 'unknown'
            with contextlib.suppress(OSError, ValueError):
                sig = load(meta).get('signature', 'unknown')
            folder = self.out/('image_rejected' if rejected else 'image_pool')
            folder.mkdir(parents=True, exist_ok=True)
            target = folder/f'{sig[:20]}_{self.hash(png)[:10]}.png'
            if target.exists():
                png.unlink()
                meta.unlink(missing_ok=True)
            else:
                shutil.move(str(png), str(target))
                if meta.exists():
                    shutil.move(str(meta), str(target.with_suffix('.png.json')))
            if sig in self.index:
                self.index[sig] = [x for x in self.index[sig] if x != png]
            if not rejected:
                self.index.setdefault(sig, []).append(target)

    def ensure(self, path, signature, maker):
        sig = digest(signature)
        with self.lock:
            if path.exists() and self.valid(path, sig):
                return path
            found = self.find(sig)
            if found:
                data = found.read_bytes()
                return self._store(path, sig, data)
        data = maker()
        return self._store(path, sig, data)

    def _store(self, path, sig, data):
        with self.lock:
            if path.exists():
                self.archive(path)
            atomic(path, data)
            save(path.with_suffix(path.suffix + '.json'), {'signature': sig, 'sha256': filehash(path)})
            self.index.setdefault(sig, []).insert(0, path)
            return path


ART_GUARD = ('Single full-frame illustration of one continuous moment filling the whole canvas edge to edge. Never use panels, split screens, insets, collages, borders, speech bubbles, captions or readable text. '
             'Setting: a feudal-fantasy ninja world of wooden buildings, tiled roofs, forests and stone; no medieval European armour or castles, no modern vehicles, screens or power lines. '
             'Feature-film anime key art: strong silhouettes, dramatic lighting, rich colour contrast, depth and atmosphere, dynamic camera angle, clear readable action and expressive faces. '
             'Only the characters listed for this shot may be recognizable; any extras are anonymous background people. Tasteful and non-graphic.')

# Used once, only when the provider refuses a picture. It makes the picture milder; it never disguises it.
SOFTEN = [('explod', 'burst'), ('blast', 'burst of light'), ('slamming', 'meeting'), ('attack', 'challenge'), ('kick', 'leap'), ('punch', 'strike pose'), ('battle', 'standoff'), ('spear', 'beam of light'),
          ('blood', 'light'), ('hurling', 'sending'), ('terrif', 'awe-inspir'), ('terror', 'awe'), ('dead', 'still'), ('crash', 'landing'), ('enemy', 'opposing'), ('enemies', 'opponents'), ('weapon', 'tool')]


def soften(text):
    for a, b in SOFTEN:
        text = re.sub(a, b, text, flags=re.I)
    return 'Family-friendly, calm and non-violent depiction suitable for all ages: ' + text


def reference_prompt(c, x):
    return c['style'] + ' Single character reference: ' + x['name'] + '; ' + x['appearance'] + '. Neutral background, full body, no writing. This is a design reference, not a scene.'


def scene_prompt(c, s, descriptions):
    if s.get('art', 1) < 2:
        return c['style'] + ' Story scene: ' + s['visual'] + '. Character designs: ' + json.dumps(descriptions, ensure_ascii=False) + '. Match supplied references, not their background or pose. Keep important subjects in central 16:9 safe area.'
    if descriptions:
        who = 'Characters in this shot, matching the supplied reference pictures exactly (not their background or pose): ' + ' '.join(f'({i}) {x["name"]}: {x["appearance"]}' for i, x in enumerate(descriptions, 1))
    else:
        who = 'No recognizable main characters appear in this shot.'
    return c['style'] + ' ' + ART_GUARD + ' SHOT: ' + s['visual'] + ' ' + who + ' Keep important subjects in the central 16:9 safe area.'


def image_settings(c):
    return [c['image_model'], c['image_quality'], c['image_size']]


def image_api(c, b, prompt, refs, detail):
    token = key('OPENAI_API_KEY')
    b.spend('image', detail, refs=len(refs))
    fields = {'model': c['image_model'], 'prompt': prompt, 'size': c['image_size'], 'quality': c['image_quality'], 'n': 1, 'output_format': 'png'}
    headers = {'Authorization': 'Bearer ' + token}
    if not refs:
        r = post('https://api.openai.com/v1/images/generations', headers, fields, detail)
    else:
        boundary = uuid.uuid4().hex
        parts = []
        for k, v in fields.items():
            parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode())
        for f in refs:
            parts.extend([f'--{boundary}\r\nContent-Disposition: form-data; name="image[]"; filename="{f.name}"\r\nContent-Type: image/png\r\n\r\n'.encode(), f.read_bytes(), b'\r\n'])
        parts.append(f'--{boundary}--\r\n'.encode())
        r = request('https://api.openai.com/v1/images/edits', {**headers, 'Content-Type': 'multipart/form-data; boundary=' + boundary}, b''.join(parts), detail)
    data = base64.b64decode(r['data'][0]['b64_json'], validate=True)
    must(data.startswith(b'\x89PNG\r\n\x1a\n'), 'Image was not PNG')
    return data


def image_or_soften(c, b, prompt, refs, detail, soft_prompt):
    try:
        return image_api(c, b, prompt, refs, detail)
    except Blocked as e:
        print(f'  {detail}: the image provider refused this picture. Trying one milder version.', flush=True)
        log_api(label=detail, status='softened', code=e.code, request_id=e.request_id, attempt=1, message=str(e)[:200])
        return image_api(c, b, soft_prompt, refs, detail + ' (milder)')


def reference(c, b, out, assets, x):
    prompt = reference_prompt(c, x)
    return assets.ensure(out/'references'/(x['id'] + '.png'), {'prompt': prompt, 'settings': image_settings(c)},
                         lambda: image_or_soften(c, b, prompt, [], f'reference {x["id"]}', soften(prompt)))


def scene_path(out, n, s):
    return out/'images'/f'{n:02d}_{s["number"]:02d}.png'


def scene_signature(c, s, chars, ref_hashes):
    signature = {'prompt': scene_prompt(c, s, chars), 'references': ref_hashes, 'settings': image_settings(c)}
    if s.get('take', 1) > 1:
        signature['take'] = s['take']
    return signature


def find_reference(c, out, assets, x):
    """The finished reference picture for a design, or None. Never spends."""
    f = out/'references'/(x['id'] + '.png')
    sig = digest({'prompt': reference_prompt(c, x), 'settings': image_settings(c)})
    return f if f.exists() and assets.valid(f, sig) else assets.find(sig)


def find_scene(c, out, p, n, s, assets):
    """The finished picture for a shot, wherever it is stored, or None. Never spends."""
    library = {x['id']: x for x in p['characters']}
    chars = [library[cid] for cid in s['characters']]
    refs = [find_reference(c, out, assets, x) for x in chars]
    if not all(refs):
        return None
    sig = digest(scene_signature(c, s, chars, [assets.hash(x) for x in refs]))
    f = scene_path(out, n, s)
    return f if f.exists() and assets.valid(f, sig) else assets.find(sig)


def visual(c, b, out, p, n, s, assets=None):
    assets = assets or Assets(out)
    library = {x['id']: x for x in p['characters']}
    chars = [library[cid] for cid in s['characters']]
    refs = [reference(c, b, out, assets, x) for x in chars]
    prompt = scene_prompt(c, s, chars)
    soft = scene_prompt(c, {**s, 'visual': soften(s['visual'])}, chars)
    return assets.ensure(scene_path(out, n, s), scene_signature(c, s, chars, [assets.hash(x) for x in refs]), lambda: image_or_soften(c, b, prompt, refs, f'scene {n}.{s["number"]}', soft))


def settle(c, out, p, numbers):
    """Free: put every finished picture in its slot and move pictures that no longer match any line into image_pool."""
    assets = Assets(out)
    placed = archived = 0
    todo = []
    for n in numbers:
        f = out/'chapters'/f'{n:02d}.json'
        if f.exists():
            todo += [(n, s, find_scene(c, out, p, n, s, assets)) for s in load(f)['scenes']]
    stale = [scene_path(out, n, s) for n, s, found in todo if scene_path(out, n, s).exists() and found != scene_path(out, n, s)]
    for f in stale:
        assets.archive(f)
        archived += 1
    for n, s, _ in todo:
        found = find_scene(c, out, p, n, s, assets)
        f = scene_path(out, n, s)
        if found and found != f:
            assets._store(f, load(found.with_suffix('.png.json'))['signature'], found.read_bytes())
            placed += 1
    if placed or archived:
        print(f'Artwork settled: {placed} reused, {archived} outdated pictures archived (nothing deleted)', flush=True)
    return placed, archived


# ---------------------------------------------------------------- narration

def spoken(scenes):
    return '\n\n'.join(s['narration'].strip() for s in scenes)


def voice_id(c):
    return os.getenv('ELEVENLABS_VOICE_ID') or c['voice_id']


def speech_paths(out, n, scenes):
    f = out/'audio'/f'{n:02d}_{len(scenes):02d}.mp3'
    return f, f.with_suffix('.alignment.json'), f.with_suffix('.cache.json')


def speech_hit(c, out, n, scenes):
    f, a, m = speech_paths(out, n, scenes)
    voice = voice_id(c)
    try:
        return bool(voice and f.is_file() and a.is_file() and m.is_file()
                    and load(m) == {'signature': digest([voice, c['tts_model'], spoken(scenes)]), 'audio': cached_hash(f), 'alignment': cached_hash(a)})
    except (OSError, ValueError, KeyError):
        return False


def speech(c, b, out, n, scenes):
    voice = voice_id(c)
    must(voice, 'Set ELEVENLABS_VOICE_ID in .env or project.json.')
    txt = spoken(scenes)
    f, a, m = speech_paths(out, n, scenes)
    if speech_hit(c, out, n, scenes):
        return f, load(a)
    token = key('ELEVENLABS_API_KEY')
    b.spend('tts', f'chapter {n}, {len(scenes)} scenes', len(txt))
    r = post(f'https://api.elevenlabs.io/v1/text-to-speech/{voice}/with-timestamps?output_format=mp3_44100_128', {'xi-api-key': token}, {'text': txt, 'model_id': c['tts_model']}, f'narration {n}')
    data = base64.b64decode(r['audio_base64'], validate=True)
    must(data, 'Empty narration')
    alignment = r['alignment']
    if ''.join(alignment['characters']) != txt:
        # Keep what was paid for, but never use it unaligned.
        atomic(out/'diagnostics'/f'narration_{n:02d}_unaligned.mp3', data)
        save(out/'diagnostics'/f'narration_{n:02d}_unaligned.json', alignment)
        raise ValueError('TTS original character alignment did not match input; stop for review.')
    if f.exists():
        keep = out/'audio_archive'/time.strftime('%Y%m%d_%H%M%S')
        keep.mkdir(parents=True, exist_ok=True)
        for x in (f, a, m):
            if x.exists():
                shutil.copy2(x, keep/x.name)
    atomic(f, data)
    save(a, alignment)
    save(m, {'signature': digest([voice, c['tts_model'], txt]), 'audio': filehash(f), 'alignment': filehash(a)})
    return f, alignment


# ---------------------------------------------------------------- media tools

def run(cmd):
    subprocess.run([str(x) for x in cmd], check=True, creationflags=NO_WINDOW)


def find_tools():
    """Make FFmpeg reachable even when the app was started with a short PATH."""
    if shutil.which('ffmpeg') and shutil.which('ffprobe'):
        return
    places = [ROOT/'ffmpeg'/'bin', Path('C:/ffmpeg/bin')]
    with contextlib.suppress(OSError):
        places += list((Path(os.environ.get('LOCALAPPDATA', 'C:/'))/'Microsoft'/'WinGet'/'Packages').glob('Gyan.FFmpeg*/*/bin'))
    for d in places:
        if (d/'ffmpeg.exe').exists():
            os.environ['PATH'] = str(d) + os.pathsep + os.environ.get('PATH', '')
            return


def ffmpeg():
    find_tools()
    exe = shutil.which('ffmpeg')
    must(exe, 'FFmpeg not found in PATH. Install it or add it to PATH.')
    return exe


def ffprobe():
    find_tools()
    exe = shutil.which('ffprobe')
    must(exe, 'ffprobe not found in PATH.')
    return exe


def duration(p):
    return float(subprocess.check_output([ffprobe(), '-v', 'error', '-show_entries', 'format=duration', '-of', 'default=noprint_wrappers=1:nokey=1', str(p)], text=True, creationflags=NO_WINDOW).strip())


def timings(scenes, align, seconds, fps):
    txt = spoken(scenes)
    must(''.join(align['characters']) == txt, 'Alignment text mismatch')
    starts = align['character_start_times_seconds']
    must(len(starts) == len(txt), 'Invalid alignment length')
    boundaries = [0]
    cursor = 0
    for s in scenes[:-1]:
        cursor += len(s['narration'].strip()) + 2
        boundaries.append(round(float(starts[cursor]) * fps))
    boundaries.append(math.ceil(seconds * fps))
    frames = [b - a for a, b in zip(boundaries, boundaries[1:])]
    must(all(n > 0 for n in frames), 'Invalid scene timing')
    return frames


def concat_list(path, files):
    # Only internal fixed filenames, no user-provided path interpolation in shell.
    content = ''.join("file '" + str(f.resolve()).replace('\\', '/').replace("'", "'\\''") + "'\n" for f in files)
    atomic(path, content.encode())


def render_path(out, n, count):
    return out/'renders'/f'{n:02d}_{count:02d}.mp4'


def render(c, out, n, scenes, images, audio, alignment):
    from whatif_smooth_motion import render_continuous
    import whatif_smooth_motion as motion
    fps, w, h = c['fps'], c['width'], c['height']
    secs = duration(audio)
    frames = timings(scenes, alignment, secs, fps)
    dest = render_path(out, n, len(scenes))
    last = [0.0]

    def progress(done, total):
        if time.time() - last[0] > 1:
            last[0] = time.time()
            emit('render', chapter=n, done=done, total=total)
    try:
        proof = render_continuous(images, frames, audio, dest, w, h, fps, ffmpeg(), should_stop=lambda: stop_file(out).exists(), progress=progress)
    except motion.Stopped as e:
        raise Stopped(str(e)) from None
    save(dest.with_suffix('.json'), {'narration_seconds': secs, 'video_seconds': duration(dest), 'frames_per_scene': frames, 'audio_sha256': filehash(audio), 'scene_count': len(scenes), 'sources': [filehash(x) for x in images], **proof})
    holds = [round(x/fps, 2) for x in frames]
    save(dest.with_suffix('.pacing.json'), {'shot_seconds': holds, 'average_seconds': round(sum(holds)/len(holds), 2), 'max_seconds': max(holds), 'over_10_seconds': [i+1 for i, x in enumerate(holds) if x > 10]})
    print(f'PACING: avg {sum(holds)/len(holds):.2f}s, max {max(holds):.2f}s, {sum(x > 10 for x in holds)} shots over 10 seconds', flush=True)
    print('Rendered:', dest, flush=True)
    return dest


def render_inputs(c, out, n, scenes):
    """Everything that decides how a chapter video looks and sounds. None while assets are missing."""
    f, a, _ = speech_paths(out, n, scenes)
    imgs = [scene_path(out, n, s) for s in scenes]
    if not f.exists() or not a.exists() or not all(x.exists() for x in imgs):
        return None
    return digest({'narration': spoken(scenes), 'audio': cached_hash(f), 'alignment': cached_hash(a), 'images': [cached_hash(x) for x in imgs], 'geometry': [c['width'], c['height'], c['fps']]})


def render_current(c, out, n, scenes):
    dest = render_path(out, n, len(scenes))
    proof = dest.with_suffix('.proof.json')
    if not dest.exists() or not proof.exists():
        return False
    try:
        pr = load(proof)
        if pr.get('sha256') != cached_hash(dest):
            return False
        if 'inputs' in pr:
            return pr['inputs'] == render_inputs(c, out, n, scenes)
        # v0.2 proofs: accept when every source picture and the voice file are unchanged.
        info = load(dest.with_suffix('.json'))
        imgs = [scene_path(out, n, s) for s in scenes]
        return (all(x.exists() for x in imgs) and info.get('sources') == [cached_hash(x) for x in imgs]
                and info.get('audio_sha256') == filehash(speech_paths(out, n, scenes)[0]) and speech_hit(c, out, n, scenes))
    except (OSError, ValueError, KeyError):
        return False


# ---------------------------------------------------------------- budget preflight

def asset_preflight(c, out, p, n, scenes, assets=None):
    assets = assets or Assets(out)
    library = {x['id']: x for x in p['characters']}
    seen = set()
    missing_refs, missing_scenes, ref_links = [], [], 0
    for s in scenes:
        for cid in s['characters']:
            if cid not in seen:
                seen.add(cid)
                if not find_reference(c, out, assets, library[cid]):
                    missing_refs.append(cid)
        if not find_scene(c, out, p, n, s, assets):
            missing_scenes.append(s['number'])
            ref_links += len(s['characters'])
    txt = spoken(scenes)
    audio = speech_hit(c, out, n, scenes)
    images = len(missing_refs) + len(missing_scenes)
    pr = settings()['prices']
    usd = images * (pr['image'] + pr['image_prompt']) + ref_links * pr['image_reference'] + (0 if audio else len(txt) / 1000 * pr['tts_per_1k_chars'])
    return {'shots': len(scenes), 'words': sum(words(s['narration']) for s in scenes), 'narration_characters': len(txt), 'missing_references': missing_refs, 'missing_shots': missing_scenes,
            'max_image_calls_needed': images, 'tts_calls_needed': 0 if audio else 1, 'tts_characters_needed': 0 if audio else len(txt), 'estimated_usd': round(usd, 2)}


def totals(c, out, p, numbers):
    """Preflight several chapters together. References shared by chapters are only counted once."""
    assets = Assets(out)
    seen, rows = set(), []
    agg = {'image': 0, 'tts': 0, 'tts_chars': 0, 'usd': 0.0, 'references': [], 'shots': 0}
    pr = settings()['prices']
    for n in numbers:
        d = load(out/'chapters'/f'{n:02d}.json')
        chapter_validate(d, c, p, n)
        x = asset_preflight(c, out, p, n, d['scenes'], assets)
        dup = [r for r in x['missing_references'] if r in seen]
        seen.update(x['missing_references'])
        agg['references'] += [r for r in x['missing_references'] if r not in agg['references']]
        x['max_image_calls_needed'] -= len(dup)
        x['estimated_usd'] = round(x['estimated_usd'] - len(dup) * (pr['image'] + pr['image_prompt']), 2)
        x['rendered'] = not x['missing_shots'] and x['tts_calls_needed'] == 0 and render_current(c, out, n, d['scenes'])
        agg['image'] += x['max_image_calls_needed']
        agg['tts'] += x['tts_calls_needed']
        agg['tts_chars'] += x['tts_characters_needed']
        agg['usd'] += x['estimated_usd']
        agg['shots'] += len(x['missing_shots'])
        rows.append({'chapter': n, **x})
    agg['usd'] = round(agg['usd'], 2)
    # A refused picture may be tried once more in a milder form.
    agg['image_cap'] = agg['image'] + (max(4, math.ceil(agg['image'] * .06)) if agg['image'] else 0)
    agg['usd_cap'] = round(agg['usd'] * 1.12 + .25, 2) if agg['image'] or agg['tts'] else 0
    return {'chapters': rows, 'total': agg}


def check_asset_budget(c, b, out, p, n, scenes):
    cost = asset_preflight(c, out, p, n, scenes)
    print('PREFLIGHT:', json.dumps(cost, ensure_ascii=False), flush=True)
    for kind, need in [('image', cost['max_image_calls_needed']), ('tts', cost['tts_calls_needed']), ('tts_chars', cost['tts_characters_needed'])]:
        if need:
            must(b.a.approve_paid, 'Preflight: uncached assets require explicit approval; no paid requests made.')
            arg = 'max_tts_chars' if kind == 'tts_chars' else 'max_' + kind
            must(need + b.counts[kind] <= getattr(b.a, arg), f'Preflight: {kind} needs up to {need}; remaining cap {getattr(b.a, arg) - b.counts[kind]}. No paid requests made.')
    return cost


# ---------------------------------------------------------------- production

class Abort(RuntimeError):
    """Something that will fail for every remaining picture (billing, key, limits). Stop the whole run."""


def make_images(c, b, out, p, n, scenes, assets, workers):
    """Create all missing pictures of a chapter in parallel. One failed picture never loses the others."""
    library = {x['id']: x for x in p['characters']}
    need_refs = []
    for s in scenes:
        for cid in s['characters']:
            if cid not in need_refs:
                need_refs.append(cid)
    failures, done = [], [0]
    total = len(scenes)

    def guarded(fn, label):
        check_stop(out)
        try:
            return fn()
        except (Stopped, Abort):
            raise
        except ApiError as e:
            if e.fatal:
                raise Abort(str(e)) from None
            failures.append((label, str(e)))
            print(f'  FAILED {label}: {e}', flush=True)
            emit('failed', label=label, message=str(e)[:200])
        except ValueError as e:
            if 'limit reached' in str(e) or 'disabled' in str(e):
                raise Abort(str(e)) from None
            failures.append((label, str(e)))
            print(f'  FAILED {label}: {e}', flush=True)
        return None

    def everything(jobs):
        with ThreadPoolExecutor(max(1, workers)) as ex:
            futs = [ex.submit(guarded, fn, label) for fn, label in jobs]
            err = None
            for f in as_completed(futs):
                e = None if f.cancelled() else f.exception()
                if e and err is None:
                    err = e
                    for x in futs:
                        x.cancel()
            if err:
                raise err

    everything([(lambda x=library[cid]: reference(c, b, out, assets, x), f'reference {cid}') for cid in need_refs])
    if failures:
        bad = {f[0].split()[-1] for f in failures}
        scenes = [s for s in scenes if not bad & set(s['characters'])]

    def one(s):
        path = visual(c, b, out, p, n, s, assets)
        done[0] += 1
        emit('image', chapter=n, done=done[0], total=total, shot=s['number'])
        return path
    everything([(lambda s=s: one(s), f'scene {n}.{s["number"]}') for s in scenes])
    return failures


def finish_chapter(c, out, n, scenes):
    """Render a chapter whose paid assets all exist. Free, local, skipped when already current."""
    check_stop(out)
    if render_current(c, out, n, scenes):
        print(f'Chapter {n}: render is already current.', flush=True)
        return render_path(out, n, len(scenes))
    f, a, _ = speech_paths(out, n, scenes)
    result = render(c, out, n, scenes, [scene_path(out, n, s) for s in scenes], f, load(a))
    save(result.with_suffix('.proof.json'), {'inputs': render_inputs(c, out, n, scenes), 'sha256': filehash(result), 'scene_count': len(scenes)})
    emit('rendered', chapter=n)
    return result


def produce(c, b, out, p, n, limit):
    d = chapter(c, b, out, p, n)
    scenes = d['scenes'][:limit] if limit else d['scenes']
    must(scenes, 'No scenes')
    if b.a.approve_paid:
        key('OPENAI_API_KEY')
        key('ELEVENLABS_API_KEY')
        must(voice_id(c), 'Set ELEVENLABS_VOICE_ID before generating images.')
    check_asset_budget(c, b, out, p, n, scenes)
    settle(c, out, p, [n])
    assets = Assets(out)
    failures = make_images(c, b, out, p, n, scenes, assets, getattr(b.a, 'workers', 1) or 1)
    speech(c, b, out, n, scenes)
    must(not failures, f'{len(failures)} pictures could not be made: ' + '; '.join(x[0] for x in failures) + '. Everything else is saved; run again to retry only those.')
    return finish_chapter(c, out, n, scenes)


def batch(c, b, out, p, numbers, workers):
    """Make several chapters hands-off: pictures and voice are paid and capped, rendering is free."""
    stop_file(out).unlink(missing_ok=True)
    t = totals(c, out, p, numbers)
    need = t['total']
    print('BATCH PREFLIGHT:', json.dumps(need, ensure_ascii=False), flush=True)
    emit('preflight', **need)
    if need['image'] or need['tts']:
        must(b.a.approve_paid, 'Preflight: uncached assets require explicit approval; no paid requests made.')
        key('OPENAI_API_KEY')
        key('ELEVENLABS_API_KEY')
        must(voice_id(c), 'Set ELEVENLABS_VOICE_ID before generating.')
        for kind, cap in (('image', b.a.max_image), ('tts', b.a.max_tts), ('tts_chars', b.a.max_tts_chars)):
            must(need[kind] <= cap, f'Preflight: {kind} needs {need[kind]} but the approved cap is {cap}. No paid requests made.')
        if b.a.max_usd:
            must(need['usd'] <= b.a.max_usd, f'Preflight: estimated ${need["usd"]:.2f} is above the approved ${b.a.max_usd:.2f}. No paid requests made.')
    settle(c, out, p, numbers)
    assets = Assets(out)
    problems, renders = [], []
    state = {'started': time.time(), 'numbers': numbers}
    save(out/'progress.json', state)
    with ThreadPoolExecutor(1) as voice_pool, ThreadPoolExecutor(1) as render_pool:
        try:
            for n in numbers:
                check_stop(out)
                scenes = load(out/'chapters'/f'{n:02d}.json')['scenes']
                emit('chapter', chapter=n, stage='pictures and voice')
                print(f'=== Chapter {n}: {p["chapters"][n-1]["title"]}', flush=True)
                voice = voice_pool.submit(speech, c, b, out, n, scenes)
                failures = make_images(c, b, out, p, n, scenes, assets, workers)
                try:
                    voice.result()
                except ApiError as e:
                    if e.fatal:
                        raise Abort(str(e)) from None
                    failures.append((f'narration {n}', str(e)))
                    print(f'  FAILED narration {n}: {e}', flush=True)
                if failures:
                    problems += failures
                    print(f'Chapter {n}: {len(failures)} items still missing; moving on.', flush=True)
                    continue
                emit('chapter', chapter=n, stage='waiting to render')
                renders.append((n, render_pool.submit(finish_chapter, c, out, n, scenes)))
        finally:
            for n, f in renders:
                try:
                    f.result()
                except Stopped:
                    pass
                except Exception as e:
                    problems.append((f'render {n}', str(e)))
                    print(f'  FAILED render {n}: {e}', flush=True)
            save(out/'progress.json', {**state, 'ended': time.time(), 'spent_calls': b.counts, 'estimated_usd': round(b.usd, 2), 'problems': problems})
    emit('batch_done', problems=[x[0] for x in problems], usd=round(b.usd, 2))
    if problems:
        raise RuntimeError(f'{len(problems)} items still missing: ' + '; '.join(x[0] for x in problems) + '. Everything else is saved. Run again to retry only those.')
    print('Batch complete. Nothing missing.', flush=True)


def redo(out, items):
    """Mark pictures for replacement. The old picture is kept in image_rejected; nothing is spent here."""
    assets = Assets(out)
    for it in items:
        n, k = (int(x) for x in it.split('.'))
        f = out/'chapters'/f'{n:02d}.json'
        d = load(f)
        s = d['scenes'][k-1]
        s['take'] = s.get('take', 1) + 1
        save(f, d)
        assets.archive(scene_path(out, n, s), rejected=True)
        print(f'Shot {n}.{k} will be redrawn in the next approved run.')


def adopt_plan(c, out):
    """Use a plan.json written outside the studio (for example by Claude) and placed in the story folder."""
    src = out/'story'/'plan.json'
    if not (out/'plan.json').exists() and src.exists():
        p = load(src)
        normalize_plan_ids(p)
        plan_validate(p, c)
        save(out/'plan.json', p)
        print('Story plan adopted from the story folder.')


def compile_story(c, out, p, numbers, force=False):
    import whatif_story as st
    numbers = list(numbers)
    legacy_file = out/'story'/'legacy_prompts.json'
    legacy = load(legacy_file) if legacy_file.exists() else {}
    for n in numbers:
        src = out/'story'/f'{n:02d}.txt'
        if not src.exists() and len(numbers) > 1:
            continue
        must(src.exists(), f'No story source {src.name}')
        d = st.compile_chapter(n, st.load_text(src), legacy)
        f = out/'chapters'/f'{n:02d}.json'
        old = load(f) if f.exists() else None
        if old:
            # A redrawn shot keeps its take number while its picture description is unchanged.
            for s in d['scenes']:
                for o in old['scenes']:
                    if o['visual'] == s['visual'] and o.get('take', 1) > 1:
                        s['take'] = o['take']
        chapter_validate(d, c, p, n)
        errors = [x for x in st.lint(d['scenes'], c['minutes'] * c['words_per_minute'] / c['chapters']) if x[0] == 'error']
        must(force or not errors, f'Chapter {n}: ' + '; '.join(f'shot {i}: {m}' for _, i, m in errors))
        if old == d:
            print(f'Chapter {n}: unchanged')
            continue
        if old:
            keep = out/'backups'/'chapters'/f'{n:02d}_{time.strftime("%Y%m%d_%H%M%S")}.json'
            save(keep, old)
        save(f, d)
        atomic(f.with_suffix('.txt'), chapter_text(p, n, d))
        print(f'Chapter {n}: compiled, {sum(words(s["narration"]) for s in d["scenes"])} words, watchability {st.score(d["scenes"])}')
    settle(c, out, p, numbers)


def status_data(c, out, deep=True):
    import whatif_story
    cdir = out/'chapters'
    N = c['scenes_per_chapter']
    rows = []
    p = load(out/'plan.json') if (out/'plan.json').exists() else None
    load_hash_cache(out)
    assets = Assets(out) if deep else None
    for n in range(1, c['chapters'] + 1):
        f = cdir/f'{n:02d}.json'
        row = {'chapter': n, 'title': p['chapters'][n-1]['title'] if p else f'Chapter {n}', 'script': f.exists(), 'words': 0, 'score': None, 'images': 0, 'shots': N, 'voice': False, 'video': False, 'final': False}
        if f.exists():
            d = load(f)
            row['words'] = sum(words(s['narration']) for s in d['scenes'])
            row['score'] = whatif_story.score(d['scenes'])
            if deep and p:
                try:
                    x = asset_preflight(c, out, p, n, d['scenes'], assets)
                    row['images'] = len(d['scenes']) - len(x['missing_shots'])
                    row['voice'] = x['tts_calls_needed'] == 0
                    row['needs_images'] = x['max_image_calls_needed']
                    row['needs_chars'] = x['tts_characters_needed']
                    row['usd'] = x['estimated_usd']
                    row['missing_references'] = x['missing_references']
                    row['video'] = not x['missing_shots'] and row['voice'] and render_current(c, out, n, d['scenes'])
                except (KeyError, ValueError) as e:
                    row['error'] = str(e)
        rows.append(row)
    full = out/'renders'/'FULL_EPISODE.mp4'
    save_hash_cache(out)
    done = sum((.10 if r['script'] else 0) + .50 * r['images'] / max(1, r['shots']) + (.15 if r['voice'] else 0) + (.20 if r['video'] else 0) for r in rows) / c['chapters']
    done += .05 if full.exists() else 0
    refs = {r for x in rows for r in x.get('missing_references', [])}
    pr = settings()['prices']
    dup = sum(len(x.get('missing_references', [])) for x in rows) - len(refs)
    needs = {'images': sum(x.get('needs_images', 0) for x in rows) - dup, 'chars': sum(x.get('needs_chars', 0) for x in rows), 'usd': round(sum(x.get('usd', 0) for x in rows) - dup * (pr['image'] + pr['image_prompt']), 2)}
    return {'title': c['title'], 'plan': p is not None, 'chapters': rows, 'needs': needs, 'final': full.exists(), 'percent': round(done * 100, 1)}


def status(c, out):
    d = status_data(c, out)
    r = d['chapters']
    print(f'Plan: {"ready" if d["plan"] else "not generated"}')
    print(f'Chapters: {sum(x["script"] for x in r)}/{c["chapters"]}')
    print(f'Script: {sum(x["words"] for x in r)}/{c["minutes"] * c["words_per_minute"]} target words')
    print(f'Scene images: {sum(x["images"] for x in r)}/{c["chapters"] * c["scenes_per_chapter"]}')
    print(f'Character references: {len(list((out/"references").glob("*.png")))}')
    print(f'Narration: {sum(x["voice"] for x in r)}/{c["chapters"]}')
    print(f'Full chapter renders: {sum(x["video"] for x in r)}/{c["chapters"]}')
    print(f'Final episode: {"present" if d["final"] else "not rendered"}')
    print(f'Overall: {d["percent"]}%')
    print(f'Folder: {out}')


def check_keys():
    """Free check that keys are present and accepted. Never prints a key."""
    res = {}
    for name, url, header in (('OPENAI_API_KEY', 'https://api.openai.com/v1/models', lambda k: {'Authorization': 'Bearer ' + k}),
                              ('ELEVENLABS_API_KEY', 'https://api.elevenlabs.io/v1/user/subscription', lambda k: {'xi-api-key': k})):
        try:
            k = key(name)
        except ValueError:
            res[name] = 'missing'
            continue
        try:
            with urlopen(Request(url, headers=header(k)), timeout=30) as r:
                body = json.load(r)
            res[name] = 'ok'
            if 'character_limit' in body:
                res['elevenlabs_credits_left'] = body['character_limit'] - body['character_count']
        except HTTPError as e:
            res[name] = 'ok (limited permissions)' if e.code == 401 and 'missing_permissions' in e.read(2000).decode(errors='replace') else f'rejected (HTTP {e.code})'
        except (URLError, OSError) as e:
            res[name] = f'no connection ({getattr(e, "reason", e)})'
    res['ELEVENLABS_VOICE_ID'] = 'ok' if os.getenv('ELEVENLABS_VOICE_ID') else 'missing'
    return res


def main(argv=None):
    global EVENTS, ERROR_LOG
    envfile()
    ap = argparse.ArgumentParser()
    ap.add_argument('command', choices=['status', 'plan', 'write', 'preview', 'render', 'join', 'preflight', 'batch', 'estimate', 'compile', 'redo', 'sound', 'package', 'shorts', 'qa', 'sheets', 'keys', 'finish', 'settle'])
    ap.add_argument('items', nargs='*')
    ap.add_argument('--project', default=str(ROOT/'project.json'))
    ap.add_argument('--output', default=str(ROOT/'Pilot'))
    ap.add_argument('--chapter', type=int, default=1)
    ap.add_argument('--through', type=int)
    ap.add_argument('--scenes', type=int, default=4)
    ap.add_argument('--approve-paid', action='store_true')
    ap.add_argument('--max-text', type=int, default=1)
    ap.add_argument('--max-image', type=int, default=0)
    ap.add_argument('--max-tts', type=int, default=0)
    ap.add_argument('--max-tts-chars', type=int, default=0)
    ap.add_argument('--max-usd', type=float, default=0)
    ap.add_argument('--workers', type=int, default=0)
    ap.add_argument('--events', action='store_true')
    ap.add_argument('--json', action='store_true')
    ap.add_argument('--force', action='store_true')
    ap.add_argument('--voice-only', action='store_true')
    a = ap.parse_args(argv)
    EVENTS = a.events
    a.workers = a.workers or settings()['image_workers']
    c = load(Path(a.project))
    out = Path(a.output).resolve()
    out.mkdir(parents=True, exist_ok=True)
    ERROR_LOG = out/'api_errors.jsonl'
    b = Budget(a, out)
    if a.command == 'keys':
        print(json.dumps(check_keys(), indent=2))
        return
    must(1 <= a.chapter <= c['chapters'], 'Invalid chapter number')
    must(a.through is None or a.chapter <= a.through <= c['chapters'], 'Invalid chapter range')
    must(1 <= a.scenes <= c['scenes_per_chapter'], 'Invalid scene count')
    numbers = list(range(a.chapter, (a.through or a.chapter) + 1))
    manifest = out/'project_snapshot.json'
    # Prevent mixing scripts from different premises/settings. Voice and render settings may change only in a new output folder.
    if manifest.exists():
        must(load(manifest) == c, 'Project configuration changed. Use a new --output folder to avoid stale assets.')
    else:
        save(manifest, c)
    if a.command == 'status':
        if a.json:
            print(json.dumps(status_data(c, out), ensure_ascii=False))
        else:
            status(c, out)
        return
    if a.command == 'plan':
        plan(c, b, out)
        return
    if a.command == 'compile':
        adopt_plan(c, out)
    must((out/'plan.json').exists(), 'Generate and review plan first.')
    p = plan(c, b, out)
    if a.command == 'compile':
        compile_story(c, out, p, numbers, a.force)
        return
    if a.command == 'settle':
        settle(c, out, p, range(1, c['chapters'] + 1))
        return
    if a.command == 'redo':
        redo(out, a.items)
        return
    if a.command == 'preflight':
        f = out/'chapters'/f'{a.chapter:02d}.json'
        must(f.exists(), 'Write chapter first.')
        d = load(f)
        chapter_validate(d, c, p, a.chapter)
        print(json.dumps(asset_preflight(c, out, p, a.chapter, d['scenes'][:a.scenes]), indent=2))
        return
    if a.command == 'estimate':
        print(json.dumps(totals(c, out, p, numbers if a.through else list(range(1, c['chapters'] + 1))), indent=None if a.json else 2))
        return
    if a.command == 'write':
        for n in numbers:
            chapter(c, b, out, p, n)
            print(f'Chapter {n} ready.', flush=True)
        status(c, out)
        return
    ffmpeg()
    ffprobe()
    if a.command == 'batch':
        batch(c, b, out, p, numbers, a.workers)
    elif a.command in ('sound', 'join', 'package', 'shorts', 'qa', 'sheets', 'finish'):
        import whatif_package as pk
        if a.command == 'finish':
            pk.finish(c, out, p, voice_only=a.voice_only)
        elif a.command == 'sound':
            for n in numbers:
                pk.chapter_preview(c, out, p, n, voice_only=a.voice_only)
        elif a.command == 'join':
            pk.final_join(c, out, p, voice_only=a.voice_only)
        elif a.command == 'package':
            pk.package(c, out, p)
        elif a.command == 'shorts':
            pk.shorts(c, out, p)
        elif a.command == 'sheets':
            for n in numbers:
                pk.contact_sheet(c, out, p, n)
        elif a.command == 'qa':
            import whatif_qa
            whatif_qa.report(c, out, p)
        return
    else:
        must((out/'chapters'/f'{a.chapter:02d}.json').exists(), 'Write and review chapter before rendering.')
        produce(c, b, out, p, a.chapter, a.scenes if a.command == 'preview' else None)
    status(c, out)


if __name__ == '__main__':
    with contextlib.suppress(AttributeError):
        sys.stdout.reconfigure(encoding='utf-8', errors='replace')
        sys.stderr.reconfigure(encoding='utf-8', errors='replace')
    try:
        main()
    except (Stopped, Abort) as e:
        emit('stopped', message=str(e))
        print('STOP:', e, file=sys.stderr)
        sys.exit(3 if isinstance(e, Stopped) else 1)
    except KeyboardInterrupt:
        sys.exit(3)
    except Exception as e:
        emit('error', message=str(e))
        print('STOP:', e, file=sys.stderr)
        sys.exit(1)
