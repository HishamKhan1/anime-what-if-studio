"""One-time v0.3 migration: new cast and chapter outline, Chapter 1 moods, compiled chapters. No network, nothing deleted."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import studio as s
import whatif_story as st

OUT = ROOT/'Pilot'
BK = OUT/'backups'/'pre_v030_20261125'
STORY = OUT/'story'

legacy = {}
for n in (1, 2):
    for x in s.load(BK/'chapters'/f'{n:02d}.json')['scenes']:
        legacy[f'{n}.{x["number"]}'] = {'visual': x['visual'], 'characters': x['characters'], 'art': 1}
s.save(STORY/'legacy_prompts.json', legacy)

# ---- cast. Designs whose artwork already exists must stay byte-identical.
plan = s.load(BK/'plan.json')
lib = {x['id']: x for x in plan['characters']}
KEEP = ['naruto_infant', 'naruto_toddler', 'naruto_child', 'minato', 'kushina', 'jiraiya', 'sasuke_child', 'sakura_child', 'hiruzen']
N = 'spiky blond hair, bright blue eyes, three whisker-like marks on each cheek'
NEW = {
    'naruto_genin': ('Naruto Uzumaki', f'Early-teen boy about twelve, {N}, round cheerful face, bright orange and blue zip ninja jacket with white collar, orange trousers, dark sandals, blue forehead protector with plain metal plate. Youthful proportions.'),
    'naruto_rampage': ('Naruto in a lost-control state', 'Small early-teen figure hunched on all fours, completely covered in a smooth dense dark violet chakra shell that keeps the silhouette of spiky hair, blank white glowing eyes, no visible mouth, three flowing shadow tails of violet energy. Eerie rather than gory.'),
    'naruto_teen': ('Naruto Uzumaki', f'Sixteen-year-old young man, {N}, athletic build, orange and black zip jacket, orange trousers, black sandals, black forehead protector with plain metal plate and long ties.'),
    'naruto_ten_state': ('Naruto in his controlled Ten-Tails form', f'Same sixteen-year-old face and {N}, hair glowing softly at the tips, long open luminous white coat fading to violet at the hem over black clothing, nine thin golden thread lines flowing across the coat, ten long ribbon-like tails of white-violet light fanned out behind him, small floating light particles, calm kind expression.'),
    'naruto_adult': ('Naruto Uzumaki', f'Young adult man in his mid twenties, {N} cut slightly shorter, mature warm face, tall, orange and black shinobi jacket with navy trousers, forehead protector.'),
    'sasuke_genin': ('Sasuke Uchiha', 'Early-teen boy about twelve, spiky black hair with longer bangs, dark eyes, navy blue high-collared short-sleeve shirt, white shorts, white arm warmers, blue forehead protector with plain metal plate. Serious cool expression.'),
    'sasuke_teen': ('Sasuke Uchiha', 'Sixteen-year-old young man, spiky black hair with long bangs, dark eyes that glow red with the Sharingan in battle, tall and lean, light grey high-neck shirt, dark navy trousers with a purple rope belt, straight sword at his waist.'),
    'sakura_genin': ('Sakura Haruno', 'Early-teen girl about twelve, long straight pink hair, green eyes, forehead protector worn as a red hair ribbon, red sleeveless tunic dress with white trim over dark shorts, blue sandals.'),
    'sakura_teen': ('Sakura Haruno', 'Sixteen-year-old young woman, short chin-length pink hair, green eyes, red sleeveless top, black gloves, pale pink apron skirt over dark shorts, red forehead protector ribbon, confident stance, small medical pouch.'),
    'kushina_fading': ('Kushina Uzumaki', 'The same woman as Kushina, warm expressive face and violet-grey eyes, now frail and pale, very long hair that is mostly snow white with strands of deep red, soft cream kimono robe and knitted shawl, gentle stubborn smile.'),
    'kakashi': ('Kakashi Hatake', 'Tall relaxed man in his late twenties, gravity-defying silver hair swept to one side, dark navy mask covering nose and mouth, dark forehead protector tilted down over his left eye, one sleepy dark eye visible, green flak vest over navy uniform, fingerless gloves.'),
    'zabuza': ('Zabuza Momochi', 'Very tall muscular swordsman, short spiky black hair, narrow dark eyes, white bandages wrapped over nose, mouth and neck, forehead protector worn sideways, bare arms with grey striped arm warmers and leg warmers, gigantic flat cleaver-like sword with a round hole in the blade.'),
    'haku': ('Haku', 'Slender graceful young teenager, long straight black hair with two front locks in white bindings, soft gentle brown eyes, pale skin, teal kimono robe with white trim over a brown turtleneck, sometimes wearing a smooth plain white oval mask.'),
    'gaara_genin': ('Gaara', 'Short twelve-year-old boy, messy short brick-red hair, pale skin, pale teal eyes with thick dark rings around them and no eyebrows, dark bodysuit with white cloth sash across one shoulder, large tan sand gourd on his back.'),
    'gaara_teen': ('Gaara', 'Sixteen-year-old young man, messy brick-red hair, pale skin, pale teal eyes with dark rings, long crimson coat with high collar, grey holster vest, large sand gourd, calm dignified expression.'),
    'orochimaru': ('Orochimaru', 'Pale serpentine man, very long straight black hair, golden slit-pupil eyes with purple markings around them, thin unsettling smile, loose beige tunic with thick purple rope belt, dark trousers.'),
    'kisame': ('Kisame Hoshigaki', 'Huge broad swordsman with pale blue-grey skin, gill-like marks under small round white eyes, spiky dark blue hair, sharp-toothed grin, black high-collared cloak with red clouds, gigantic bandage-wrapped sword.'),
    'itachi_teen': ('Itachi Uchiha', 'Slender serious thirteen-year-old, long black hair tied low with bangs framing the face, dark tired eyes with faint lines beneath them, black sleeveless shirt under a light grey armoured vest, forearm guards.'),
    'itachi': ('Itachi Uchiha', 'Young man in his early twenties, long black hair tied low with bangs framing a calm gentle face, lines beneath tired eyes, Sharingan eyes glowing red in action, long black high-collared cloak with red clouds.'),
    'fugaku': ('Fugaku Uchiha', 'Stern middle-aged man, shoulder-length dark brown hair, dark eyes, strong frown lines, plain dark traditional robe.'),
    'kurama': ('Kurama the Nine-Tailed Fox', 'Colossal fox the size of a mountain, burnt-orange fur, long rabbit-like ears, black markings around fierce red slit eyes, powerful human-like hands, nine long sweeping tails.'),
    'kizuna': ('Kizuna, the little Ten-Tails', 'Tiny cute creature the size of a puppy, smooth rounded dark slate-grey fur body, one single enormous round violet eye with gentle glowing ripple rings, no visible mouth except a tiny smile line, small stubby paws, ten tiny fluffy stub tails. Innocent and vulnerable.'),
    'killer_bee': ('Killer Bee', 'Muscular dark-skinned man, white-blond slicked-back cornrow hair and goatee, oval dark sunglasses, white forehead protector, white one-strap flak vest, long red rope belt, seven swords on his back, flashy confident pose.'),
    'obito_masked': ('The masked man', 'Tall man with short spiky black hair, orange mask with a swirling spiral pattern converging on a single eye hole on the right side, black high-collared cloak with red clouds, black gloves. Face never visible.'),
    'obito': ('Obito Uchiha', 'Tall man around thirty, short spiky black hair, the right half of his face marked by old wrinkled swirl-shaped scars, one red Sharingan eye, tired sorrowful expression, plain dark purple high-collared robe.'),
    'madara': ('Madara Uchiha', 'Tall imposing warrior, extremely long wild spiky black hair falling past his waist and covering one eye, cold dark eyes that glow red, layered crimson plate armour over a black robe, large gourd-shaped war fan on his back.'),
    'white_zetsu': ('White plant soldier', 'Identical pale white humanoid soldiers with short spiky green hair, round yellow eyes, wide flat grins and faint plant-like spiral texture on one side of the body.'),
    'tsunade': ('Tsunade', 'Strong confident woman, blonde hair in two low pigtails, brown eyes, small violet diamond mark on her forehead, grey kimono-style blouse, dark trousers, long green haori coat.'),
}
plan['characters'] = [lib[i] for i in KEEP] + [{'id': i, 'name': a, 'appearance': b, 'role': 'Original alternate-timeline role; see chapter scripts.'} for i, (a, b) in NEW.items()]
plan['story_bible']['rules'] = 'Naruto holds the heart of the Ten-Tails, a frightened child born the same night. Grabbing its power by force drains Kushina through the seal and can make him lose control; asking gently costs little. No power is free. The answer is nine tailed beasts each giving one thread by choice, so nobody pays alone.'
plan['story_bible']['ending'] = 'Naruto names the Ten-Tails Kizuna, asks for help, and the nine beasts form a new seal. Madara falls, Obito dies saving Kakashi, Jiraiya is lost, Itachi comes home blind, Kushina survives without chakra. Naruto becomes a teacher first and Hokage after.'
for n in range(2, 11):
    _, ledger = st.parse(st.load_text(STORY/f'{n:02d}.txt'))
    plan['chapters'][n-1].update(events=ledger['events'], end_state=ledger['character_states'] + ' Open: ' + ledger['open_threads'])
c = s.load(ROOT/'project.json')
s.plan_validate(plan, c)
s.save(OUT/'plan.json', plan)

# ---- Chapter 1: approved words untouched, moods added, two off-story pictures replaced.
MOOD1 = ('warm warm tension dread mystery|impact dread|boom tension|heartbeat mystery warm|shimmer wonder|riser '
         'wonder dread|boom tension|impact dread|riser battle|whoosh triumph|impact battle|whoosh triumph dread|heartbeat tension '
         'tension|shimmer wonder|riser battle|boom sorrow sorrow|heartbeat quiet|cut triumph|bell sorrow tension quiet '
         'warm warm warm wonder|shimmer playful|impact warm playful playful playful|shimmer warm '
         'playful sorrow|heartbeat tension|whoosh warm dread|boom dread warm triumph|bell').split()
assert len(MOOD1) == 48, len(MOOD1)
fix = {5: 'Ancient underground vault with towering shelves of old scrolls, a dark jagged crystal floating above a stone pedestal inside three glowing golden sealing rings, violet light pulsing from within the crystal, drifting dust and deep shadows, mysterious, completely empty of people.',
       12: 'Symbolic vision in a dark starry void, a colossal ten-tailed beast silhouette with one faint closed eye curled behind a small cracked glowing crystal, ten shadowy tails spreading like wings, tiny floating sparks in nine colours, completely empty of people.'}
lines = ['# Chapter 1 - A Different Beginning (approved narration, do not reword)', '']
old = s.load(BK/'chapters'/'01.json')
for x, m in zip(old['scenes'], MOOD1):
    mood, _, fx = m.partition('|')
    k = x['number']
    lines += [f'[{k}] {"" if k in fix else ",".join(x["characters"])} | {mood} | {fx}', 'N: ' + x['narration'], 'V: ' + (fix[k] if k in fix else f'=1.{k}')]
lines += ['', 'CONTINUITY'] + [f'{k}: {old["continuity"][k]}' for k in st.LEDGER]
(STORY/'01.txt').write_text('\n'.join(lines) + '\n', encoding='utf-8')

s.compile_story(c, OUT, plan, range(1, 11))
new = s.load(OUT/'chapters'/'01.json')
assert [x['narration'] for x in new['scenes']] == [x['narration'] for x in old['scenes']]
print('Chapter 1 narration identical. Cast:', len(plan['characters']))
