"""Story sources, compiler and quality linter. No network access.

A chapter is written as a plain text file (Pilot/story/NN.txt):

    [12] naruto_child,minato | playful | whoosh
    N: Narration for this shot, 10 to 25 spoken words.
    V: One clear visual moment.            (V: =2.12 reuses a paid image from the old cut)

    CONTINUITY
    events: ...

Compiling produces Pilot/chapters/NN.json, which is what the rest of the studio uses.
"""
import json
import re
import statistics
from pathlib import Path

MOODS = ('warm', 'playful', 'mystery', 'tension', 'battle', 'dread', 'sorrow', 'wonder', 'triumph', 'quiet')
SOUNDS = ('', 'impact', 'boom', 'whoosh', 'riser', 'shimmer', 'heartbeat', 'thunder', 'bell', 'cut')
LEDGER = ('events', 'powers', 'character_states', 'open_threads', 'timeline')

MIN_WORDS, MAX_WORDS = 10, 25


class StoryError(ValueError):
    pass


def words(s):
    return len(s.split())


def parse(text):
    """Return (scenes, continuity) from a story source. Raises StoryError with a line number."""
    scenes, ledger, cur, in_ledger = [], {}, None, False
    for ln, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith('#'):
            continue
        if line == 'CONTINUITY':
            in_ledger = True
            continue
        if in_ledger:
            k, sep, v = line.partition(':')
            if sep and k.strip() in LEDGER:
                ledger[k.strip()] = v.strip()
                continue
            raise StoryError(f'line {ln}: unknown continuity field: {line[:60]}')
        m = re.fullmatch(r'\[(\d+)\]\s*([^|]*)\|([^|]*)\|(.*)', line)
        if m:
            cur = {'number': int(m[1]), 'characters': [x.strip() for x in m[2].split(',') if x.strip()],
                   'mood': m[3].strip() or 'quiet', 'fx': m[4].strip()}
            scenes.append(cur)
            continue
        if cur is None:
            raise StoryError(f'line {ln}: expected a shot header like [1] naruto | warm |')
        if line.startswith('N:'):
            cur['narration'] = line[2:].strip()
        elif line.startswith('V:'):
            cur['visual'] = line[2:].strip()
        else:
            raise StoryError(f'line {ln}: expected N: or V:, got: {line[:60]}')
    for i, s in enumerate(scenes, 1):
        if s['number'] != i:
            raise StoryError(f'shot {i} is numbered {s["number"]}')
        for k in ('narration', 'visual'):
            if not s.get(k):
                raise StoryError(f'shot {i} is missing its {k}')
        if s['mood'] not in MOODS:
            raise StoryError(f'shot {i}: unknown mood {s["mood"]!r}. Use one of {", ".join(MOODS)}')
        if s['fx'] not in SOUNDS:
            raise StoryError(f'shot {i}: unknown sound {s["fx"]!r}. Use one of {", ".join(x for x in SOUNDS if x)}')
    missing = [k for k in LEDGER if not ledger.get(k)]
    if missing:
        raise StoryError('CONTINUITY is missing: ' + ', '.join(missing))
    return scenes, ledger


def compile_chapter(number, text, legacy=None):
    """legacy: {'2.4': scene} lookup used by V: =2.4 to keep the exact original prompt (and paid image)."""
    scenes, ledger = parse(text)
    legacy = legacy or {}
    out = []
    for s in scenes:
        s = dict(s)
        m = re.fullmatch(r'=(\d+\.\d+)', s['visual'])
        if m:
            old = legacy.get(m[1])
            if not old:
                raise StoryError(f'shot {s["number"]}: no original artwork prompt {m[1]}')
            s['visual'], s['characters'], s['art'] = old['visual'], list(old['characters']), old.get('art', 1)
        else:
            s['art'] = 2
        out.append({k: s[k] for k in ('number', 'narration', 'visual', 'characters', 'mood', 'fx', 'art')})
    return {'number': number, 'scenes': out, 'continuity': ledger}


# ---------------------------------------------------------------- quality linter
STAGE = re.compile(r'\b(wide (\w+ )?shot|(\w+ )?close[- ]?up|medium (\w+ )?shot|montage|camera|pan(s|ning)? (to|across)|cut to|over[- ]the[- ]shoulder|fade (in|out)|scene opens|we see|quick cut)\b', re.I)
PADDING = re.compile(r'\b(today|now|soon|quickly|quietly|slowly|again|tonight|suddenly|carefully|too|hard|fast|very|always|softly|swiftly|urgently)\s*[.!?]["\']?$', re.I)
JARGON = re.compile(r'\b(resonan(ce|t)|frequency|remnant|tether(ing)?|node|anchor(s|ing)?|loci|perimeter|protocols?|coalition forces|logistics|schematics?|stabilizers?|signature|framework|redistribut\w+|comms|radio|clipboard)\b', re.I)
MEETING = re.compile(r'\b(council (meets|convenes|debates)|briefs|convenes|charter|committee|policy|policies|formalize|political|delegat\w+)\b', re.I)
RAW_ID = re.compile(r'\b[a-z]+_[a-z_]+\b')


def lint(scenes, target=840):
    """Return a list of (severity, shot, message). Severity 'error' blocks; 'warn' is advice."""
    out = []
    counts = [words(s['narration']) for s in scenes]
    for s, w in zip(scenes, counts):
        n, t = s['number'], s['narration']
        if not MIN_WORDS <= w <= MAX_WORDS:
            out.append(('error', n, f'{w} words (allowed {MIN_WORDS}-{MAX_WORDS})'))
        for rx, msg in ((STAGE, 'reads a stage direction out loud'), (RAW_ID, 'reads an internal character ID out loud')):
            m = rx.search(t)
            if m:
                out.append(('error', n, f'{msg}: "{m[0]}"'))
        for rx, msg in ((JARGON, 'jargon'), (MEETING, 'meeting or politics talk')):
            m = rx.search(t)
            if m:
                out.append(('warn', n, f'{msg}: "{m[0]}"'))
    padded = [s['number'] for s in scenes if PADDING.search(s['narration'])]
    if len(padded) > max(3, len(scenes) * .12):
        out.append(('warn', 0, f'{len(padded)} shots end on a filler word ({", ".join(map(str, padded[:10]))}...)'))
    if len(counts) > 12 and statistics.pstdev(counts) < 1.6:
        out.append(('warn', 0, f'every line is almost the same length (spread {statistics.pstdev(counts):.1f}); pacing will feel robotic'))
    starts = {}
    for s in scenes:
        starts[s['narration'].split()[0]] = starts.get(s['narration'].split()[0], 0) + 1
    top = max(starts.items(), key=lambda x: x[1], default=('', 0))
    if top[1] > len(scenes) * .45:
        out.append(('warn', 0, f'{top[1]} shots start with "{top[0]}"'))
    if not any('"' in s['narration'] for s in scenes):
        out.append(('warn', 0, 'no spoken dialogue anywhere in the chapter'))
    total = sum(counts)
    if not target * .94 <= total <= target * 1.04:
        out.append(('error', 0, f'{total} words, expected about {target}'))
    return out


def score(scenes):
    """A simple 0-100 watchability score from things the linter can measure."""
    counts = [words(s['narration']) for s in scenes]
    issues = lint(scenes, sum(counts) or 1)
    pts = 100 - 6 * sum(1 for x in issues if x[0] == 'error') - 2 * sum(1 for x in issues if x[0] == 'warn')
    padded = sum(bool(PADDING.search(s['narration'])) for s in scenes)
    pts -= min(30, padded * 1.2)
    dialogue = sum('"' in s['narration'] for s in scenes)
    if dialogue < 5:
        pts -= 10
    if statistics.pstdev(counts) < 1.8:
        pts -= 10
    return max(0, round(pts))


# ---------------------------------------------------------------- rules used when an API writes a new story
RULES = '''You are the head writer of a hugely popular anime "What If" channel. Write for casual anime fans who will click away the moment they are bored.
VOICE: plain spoken English in past tense, like telling a friend the best episode they have never seen. Short sentences. Natural jokes. Short lines of dialogue in double quotes in at least 8 shots per chapter.
STORY: every chapter needs a clear want, an obstacle, one clever fight whose tactics are easy to follow, one laugh, one emotional hit, and a last line that makes it impossible to stop watching. Show butterfly effects: what changes from the story fans know, and why. Plant details early and pay them off later. Powers always cost something and are never free.
PACING: exactly the requested number of shots. Each shot is ONE visual moment with 10 to 25 spoken words. Vary the lengths on purpose: some shots 10 words, some 23. Never pad a line to reach a word count. Never end lines with filler such as "now", "today", "soon", "quickly", "again" or "quietly".
NEVER: stage directions or camera words in the narration; montage; council meetings, policies, charters or logistics; pseudo-science (resonance, frequency, nodes, anchors, tethers); abstract poetry; internal IDs such as naruto_teen; two shots in a row showing the same thing; summaries of feelings instead of events.
VISUALS: one single full-frame moment per shot in 25 to 45 words: camera angle, action, expression, place, light. Never panels, split screens, insets or readable text. Vary wide, low, overhead, close and reaction shots. List only the characters that are visible, at most three, using the supplied IDs that match their current age.
SOUND: give each shot a mood from this list: ''' + ', '.join(MOODS) + '''. Optionally give it one sound from: ''' + ', '.join(x for x in SOUNDS if x) + ''', used sparingly on real hits, reveals and silences; otherwise an empty string.'''


def writing_prompt_for_chat(project, number=None):
    """A ready-to-paste prompt so any chat assistant can write a story file for free."""
    which = f'chapter {number}' if number else f'all {project["chapters"]} chapters'
    return f'''Write {which} of an anime What If video called "{project['title']}".
Premise: {project['premise']}
Each chapter has exactly {project['scenes_per_chapter']} shots and about {round(project['minutes'] * project['words_per_minute'] / project['chapters'])} spoken words.

{RULES}

First return a file called plan.json:
{{"story_bible": {{"canon_baseline": "...", "divergence": "...", "rules": "...", "ending": "...", "uncertainties": "..."}},
 "characters": [{{"id": "lowercase_id_per_age_or_form", "name": "...", "appearance": "hair, face, clothes and colours precise enough to draw", "role": "..."}}],
 "chapters": [{{"number": 1, "title": "...", "events": "...", "end_state": "..."}}]}}

Then return each chapter as a plain text file (01.txt, 02.txt, ...) in exactly this format:

[1] character_id,character_id | mood | sound
N: narration, 10 to 25 words
V: one visual moment, 25 to 45 words
[2] ...

CONTINUITY
events: what happened
powers: current powers and limits
character_states: where everyone is
open_threads: what is unresolved
timeline: current point in time
'''


def load_text(p):
    return Path(p).read_text(encoding='utf-8-sig')


def main():
    import sys
    root = Path(__file__).resolve().parent / 'Pilot' / 'story'
    files = [Path(x) for x in sys.argv[1:]] or sorted(root.glob('[0-9][0-9].txt'))
    for f in files:
        scenes, _ = parse(load_text(f))
        counts = [words(s['narration']) for s in scenes]
        issues = lint(scenes)
        print(f'{f.name}: {len(scenes)} shots, {sum(counts)} words, {min(counts)}-{max(counts)} per shot, spread {statistics.pstdev(counts):.1f}, score {score(scenes)}')
        for sev, n, msg in issues:
            print(f'   {sev:5} shot {n}: {msg}')


if __name__ == '__main__':
    main()
