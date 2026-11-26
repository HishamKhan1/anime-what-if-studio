"""Builds the app logo and icon set from vector art using the installed Edge browser (offline)."""
import math, subprocess, tempfile
from pathlib import Path
from PIL import Image
HERE = Path(__file__).resolve().parent
EDGE = r'C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe'

def rays(cx, cy, r0, r1, n):
    out = []
    for i in range(n):
        a = 2 * math.pi * (i + .5 * ((i * 7) % 3) / 3) / n
        w = .012 + .018 * ((i * 5) % 4) / 4
        k = r0 + 60 * ((i * 11) % 5) / 5
        out.append(f'M{cx+k*math.cos(a):.1f} {cy+k*math.sin(a):.1f}L{cx+r1*math.cos(a-w):.1f} {cy+r1*math.sin(a-w):.1f}L{cx+r1*math.cos(a+w):.1f} {cy+r1*math.sin(a+w):.1f}Z')
    return ''.join(out)

def star(cx, cy, r, k=.17):
    p = [f'M{cx} {cy-r}']
    for dx, dy, ex, ey in ((k, -k, 1, 0), (k, k, 0, 1), (-k, k, -1, 0), (-k, -k, 0, -1)):
        p.append(f'Q{cx+dx*r} {cy+dy*r} {cx+ex*r} {cy+ey*r}')
    return ''.join(p) + 'Z'

def svg(simple=False):
    sw = 112 if simple else 92
    detail = '' if simple else f'''
  <g clip-path="url(#sq)"><path d="{rays(512, 420, 330, 900, 46)}" fill="#fff" opacity=".055"/></g>
  <circle cx="512" cy="410" r="300" fill="none" stroke="url(#ring)" stroke-width="5" opacity=".55"/>
  <path d="M 600 548 C 676 596 716 664 726 748" fill="none" stroke="url(#alt)" stroke-width="34" stroke-linecap="round" opacity=".85"/>
  <circle cx="729" cy="792" r="19" fill="#8B5CFF"/>
  <path d="{star(792, 236, 46)}" fill="#fff" opacity=".9"/><path d="{star(238, 610, 30)}" fill="#FF9AD0" opacity=".85"/><path d="{star(836, 560, 22)}" fill="#FFD98A" opacity=".8"/>'''
    glow = '' if simple else '<path d="M 340 418 A 174 174 0 1 1 600 548 C 538 588 512 622 512 690" fill="none" stroke="url(#main)" stroke-width="120" stroke-linecap="round" opacity=".55" filter="url(#blur)"/>'
    return f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1024 1024" width="1024" height="1024"><defs>
  <linearGradient id="bg" x1=".1" y1="0" x2=".9" y2="1"><stop offset="0" stop-color="#3A1B86"/><stop offset=".5" stop-color="#1C0D47"/><stop offset="1" stop-color="#0A0519"/></linearGradient>
  <radialGradient id="halo" cx=".5" cy=".41" r=".5"><stop offset="0" stop-color="#9B5CFF" stop-opacity=".75"/><stop offset=".55" stop-color="#6A2BE0" stop-opacity=".22"/><stop offset="1" stop-color="#6A2BE0" stop-opacity="0"/></radialGradient>
  <linearGradient id="main" x1="330" y1="240" x2="640" y2="700" gradientUnits="userSpaceOnUse"><stop offset="0" stop-color="#FFD36B"/><stop offset=".42" stop-color="#FF7A7A"/><stop offset=".72" stop-color="#F04FC0"/><stop offset="1" stop-color="#A96BFF"/></linearGradient>
  <linearGradient id="alt" x1="600" y1="548" x2="726" y2="760" gradientUnits="userSpaceOnUse"><stop offset="0" stop-color="#F04FC0"/><stop offset="1" stop-color="#8B5CFF"/></linearGradient>
  <linearGradient id="ring" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#FFD36B"/><stop offset=".5" stop-color="#B57BFF" stop-opacity=".2"/><stop offset="1" stop-color="#F04FC0"/></linearGradient>
  <linearGradient id="edge" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#C9A6FF" stop-opacity=".8"/><stop offset=".5" stop-color="#7C3AED" stop-opacity=".25"/><stop offset="1" stop-color="#FF7AC6" stop-opacity=".5"/></linearGradient>
  <filter id="blur" x="-40%" y="-40%" width="180%" height="180%"><feGaussianBlur stdDeviation="34"/></filter>
  <filter id="soft" x="-80%" y="-80%" width="260%" height="260%"><feGaussianBlur stdDeviation="22"/></filter>
  <clipPath id="sq"><rect x="24" y="24" width="976" height="976" rx="228"/></clipPath></defs>
  <rect x="24" y="24" width="976" height="976" rx="228" fill="url(#bg)"/><rect x="24" y="24" width="976" height="976" rx="228" fill="url(#halo)"/>{detail}
  <rect x="30" y="30" width="964" height="964" rx="222" fill="none" stroke="url(#edge)" stroke-width="{22 if simple else 12}"/>
  {glow}
  <path d="M 340 418 A 174 174 0 1 1 600 548 C 538 588 512 622 512 690" fill="none" stroke="url(#main)" stroke-width="{sw}" stroke-linecap="round"/>
  {'' if simple else '<path d="M 350 382 A 166 166 0 0 1 520 252" fill="none" stroke="#fff" stroke-width="14" stroke-linecap="round" opacity=".55"/>'}
  <path d="M 472 346 L 472 474 Q 472 490 486 482 L 590 420 Q 602 412 590 404 L 486 338 Q 472 330 472 346 Z" fill="#fff" transform="translate(-9 0)"/>
  <path d="{star(512, 836, 104 if simple else 92, .2)}" fill="#FFC65A" opacity=".8" filter="url(#soft)"/><path d="{star(512, 836, 104 if simple else 88, .2)}" fill="#FFF1CC"/></svg>'''

def shoot(text, size, dest):
    with tempfile.TemporaryDirectory() as td:
        h = Path(td)/'l.html'
        h.write_text(f'<html><body style="margin:0;background:transparent">{text.replace("width=" + chr(34) + "1024", "width=" + chr(34) + str(size)).replace("height=" + chr(34) + "1024", "height=" + chr(34) + str(size))}</body></html>', encoding='utf-8')
        out = Path(td)/'o.png'
        subprocess.run([EDGE, '--headless=new', '--disable-gpu', '--hide-scrollbars', '--default-background-color=00000000', f'--user-data-dir={td}/p', f'--window-size={size},{size}', f'--screenshot={out}', h.as_uri()], check=True, capture_output=True, timeout=90)
        im = Image.open(out).convert('RGBA'); im.load()
    im.save(dest); return im

(HERE/'logo.svg').write_text(svg(), encoding='utf-8')
big = shoot(svg(), 1024, HERE/'logo_1024.png'); small = shoot(svg(True), 1024, HERE/'logo_small.png')
frames = [(small if s <= 40 else big).resize((s, s), Image.Resampling.LANCZOS) for s in (16, 20, 24, 32, 40, 48, 64, 128, 256)]
frames[-1].save(HERE/'studio.ico', format='ICO', sizes=[f.size for f in frames], append_images=frames[:-1])
for s in (64, 128, 256): big.resize((s, s), Image.Resampling.LANCZOS).save(HERE/f'logo_{s}.png')
sheet = Image.new('RGBA', (1180, 560), (36, 36, 40, 255)); sheet.alpha_composite(big.resize((512, 512), Image.Resampling.LANCZOS), (20, 24)); x = 560
for f in frames[::-1]:
    if f.width <= 128: sheet.alpha_composite(f, (x, 60)); sheet.alpha_composite(f, (x, 300)); x += f.width + 18
sheet.save(HERE/'_preview.png'); print('ok', Image.open(HERE/'studio.ico').info.get('sizes'))
