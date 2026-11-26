"""Anime What If Studio desktop app. Never spends money without the approval box on the Make page."""
import contextlib
import ctypes
import json
import os
import queue
import re
import subprocess
import sys
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import messagebox

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
APP_ID = 'AnimeWhatIfStudio.Desktop'
with contextlib.suppress(Exception):
    ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)

import customtkinter as ctk
from PIL import Image, ImageOps

import studio as engine
import whatif_story as story

NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
BG, SIDE, CARD, CARD2, LINE = '#0D0918', '#120C22', '#191129', '#22183A', '#33265A'
TEXT, MUTED = '#F1ECFC', '#A99CC8'
VIOLET, VIOLET_D, PINK, GOLD, GREEN, RED = '#8B5CFF', '#6D3FE0', '#F04FC0', '#FFC65A', '#4ADE80', '#FF7272'
ASSETS = ROOT/'assets'
TITLE = 'Anime What If Studio'


def F(size=13, weight='normal'):
    return ctk.CTkFont('Segoe UI', size, weight)


def python_exe():
    e = Path(sys.executable)
    c = e.with_name('python.exe')
    return str(c if c.exists() else e)


def open_path(p):
    try:
        os.startfile(str(p))
    except OSError as e:
        messagebox.showerror(TITLE, f'Windows could not open this file.\n\n{e}')


# ---------------------------------------------------------------- projects

REGISTRY = ROOT/'projects.json'


def projects():
    items = []
    if REGISTRY.exists():
        with contextlib.suppress(ValueError, OSError):
            items = engine.load(REGISTRY)
    if not any(x['output'] == 'Pilot' for x in items):
        items.insert(0, {'project': 'project.json', 'output': 'Pilot'})
    good = []
    for x in items:
        pf = ROOT/x['project']
        if pf.exists():
            good.append({**x, 'title': engine.load(pf)['title']})
    return good


class Project:
    def __init__(self, item):
        self.item = item
        self.project = ROOT/item['project']
        self.out = ROOT/item['output']
        self.c = engine.load(self.project)
        self.title = self.c['title']

    @property
    def plan(self):
        f = self.out/'plan.json'
        return engine.load(f) if f.exists() else None

    def args(self):
        return ['--project', str(self.project), '--output', str(self.out)]


# ---------------------------------------------------------------- small widgets

def card(parent, **kw):
    return ctk.CTkFrame(parent, fg_color=kw.pop('fg_color', CARD), corner_radius=16, border_width=1, border_color=LINE, **kw)


def label(parent, text='', size=13, color=TEXT, weight='normal', **kw):
    return ctk.CTkLabel(parent, text=text, font=F(size, weight), text_color=color, **kw)


def button(parent, text, command, kind='ghost', **kw):
    style = {'main': dict(fg_color=VIOLET, hover_color=VIOLET_D, text_color='#FFFFFF'),
             'gold': dict(fg_color=GOLD, hover_color='#E5AC3F', text_color='#1B1030'),
             'danger': dict(fg_color='#4A1F35', hover_color='#642848', text_color='#FFC9D6'),
             'ghost': dict(fg_color=CARD2, hover_color='#31234F', text_color=TEXT)}[kind]
    return ctk.CTkButton(parent, text=text, command=command, corner_radius=12, height=kw.pop('height', 40), font=F(kw.pop('size', 13), 'bold'), **style, **kw)


class Page(ctk.CTkFrame):
    title, subtitle = '', ''

    def __init__(self, app):
        super().__init__(app.body, fg_color=BG)
        self.app = app
        self.built = False

    def header(self, title, subtitle=''):
        h = ctk.CTkFrame(self, fg_color=BG, height=1)
        h.pack(fill='x', padx=30, pady=(24, 12))
        left = ctk.CTkFrame(h, fg_color=BG, height=1)
        left.pack(side='left', fill='x', expand=True)
        self.head = label(left, title, 25, weight='bold')
        self.head.pack(anchor='w')
        self.sub = label(left, subtitle, 13, MUTED)
        self.sub.pack(anchor='w')
        self.tools = ctk.CTkFrame(h, fg_color=BG, height=1, width=1)
        self.tools.pack(side='right')

    def build(self):
        pass

    def show(self):
        if not self.built:
            self.build()
            self.built = True
        self.refresh()

    def refresh(self):
        pass


# ---------------------------------------------------------------- pages

class Home(Page):
    def build(self):
        self.header('', '')
        top = ctk.CTkFrame(self, fg_color=BG)
        top.pack(fill='x', padx=30)
        top.grid_columnconfigure((0, 1, 2, 3, 4), weight=1, uniform='a')
        self.stats = {}
        for i, (k, name) in enumerate((('all', 'Overall'), ('script', 'Scripts'), ('art', 'Artwork'), ('voice', 'Narration'), ('video', 'Chapter videos'))):
            f = card(top)
            f.grid(row=0, column=i, sticky='nsew', padx=(0 if i == 0 else 8, 0 if i == 4 else 8), pady=4)
            label(f, name, 12, MUTED).pack(anchor='w', padx=18, pady=(14, 0))
            v = label(f, '…', 24, GOLD if i == 0 else TEXT, 'bold')
            v.pack(anchor='w', padx=18)
            b = ctk.CTkProgressBar(f, height=6, corner_radius=3, fg_color=CARD2, progress_color=GOLD if i == 0 else VIOLET)
            b.set(0)
            b.pack(fill='x', padx=18, pady=(4, 16))
            self.stats[k] = (v, b)
        self.next = card(self, fg_color='#241446')
        self.next.pack(fill='x', padx=30, pady=(14, 10))
        self.next_text = label(self.next, 'Checking the project…', 16, weight='bold', justify='left', anchor='w')
        self.next_text.pack(side='left', padx=22, pady=20)
        self.next_btn = button(self.next, '', lambda: None, 'gold', height=44, width=170, size=14)
        self.list = ctk.CTkScrollableFrame(self, fg_color=BG, scrollbar_button_color=LINE)
        self.list.pack(fill='both', expand=True, padx=(24, 18), pady=(0, 14))
        self.rows = []

    def refresh(self):
        self.head.configure(text=self.app.project.title)
        d = self.app.status
        if not d:
            self.sub.configure(text='Checking files…')
            return
        ch = d['chapters']
        n = max(1, len(ch))
        shots = sum(x['shots'] for x in ch) or 1
        imgs = sum(x['images'] for x in ch)
        vals = {'all': (f'{d["percent"]:.0f}%', d['percent'] / 100), 'script': (f'{sum(x["script"] for x in ch)} / {n}', sum(x['script'] for x in ch) / n),
                'art': (f'{imgs} / {shots}', imgs / shots), 'voice': (f'{sum(x["voice"] for x in ch)} / {n}', sum(x['voice'] for x in ch) / n), 'video': (f'{sum(x["video"] for x in ch)} / {n}', sum(x['video'] for x in ch) / n)}
        for k, (t, v) in vals.items():
            self.stats[k][0].configure(text=t)
            self.stats[k][1].set(v)
        self.sub.configure(text=f'{self.app.project.c["anime"]}  ·  {n} chapters  ·  {sum(x["words"] for x in ch):,} narrated words')
        usd, need, chars = d['needs']['usd'], d['needs']['images'], d['needs']['chars']
        if not d['plan'] or not all(x['script'] for x in ch):
            msg, txt, go = 'The story is not written yet.', 'Open story', 'Story'
        elif need or chars:
            msg, txt, go = f'Still to make: {need} pictures and {sum(1 for x in ch if not x["voice"])} narrations (about ${usd:.2f}).', 'Make it', 'Make'
        elif not all(x['video'] for x in ch):
            msg, txt, go = 'All art and voices are ready. Rendering the rest is free.', 'Render', 'Make'
        elif not d['final']:
            msg, txt, go = 'Every chapter is ready. Build the full episode.', 'Finish', 'Watch'
        else:
            msg, txt, go = 'The full episode is ready for your review.', 'Watch', 'Watch'
        if self.app.job:
            msg, txt, go = 'Working now. You can keep using the app.', 'See progress', 'Make'
        self.next_text.configure(text=msg)
        self.next_btn.configure(text=txt, command=lambda g=go: self.app.go(g))
        self.next_btn.pack(side='right', padx=20, pady=16)
        if len(self.rows) != len(ch):
            for w in self.list.winfo_children():
                w.destroy()
            self.rows = [self.row(x) for x in ch]
        for r, x in zip(self.rows, ch):
            r['title'].configure(text=x['title'])
            r['score'].configure(text='' if x['score'] is None else f'Script {x["score"]}', text_color=GREEN if (x['score'] or 0) >= 80 else GOLD if (x['score'] or 0) >= 60 else RED)
            r['bar'].set(x['images'] / max(1, x['shots']))
            r['img'].configure(text=f'{x["images"]}/{x["shots"]} pictures')
            for k in ('voice', 'video'):
                on = x[k]
                r[k].configure(text=('Voice' if k == 'voice' else 'Video'), text_color='#0E1F14' if on else MUTED, fg_color=GREEN if on else CARD2)

    def row(self, x):
        f = card(self.list)
        f.pack(fill='x', pady=4, padx=6)
        f.grid_columnconfigure(1, weight=1)
        label(f, f'{x["chapter"]}', 18, VIOLET, 'bold', width=44).grid(row=0, column=0, padx=(10, 0), pady=13)
        t = label(f, x['title'], 14, weight='bold', anchor='w')
        t.grid(row=0, column=1, sticky='w')
        s = label(f, '', 12, GREEN, width=80)
        s.grid(row=0, column=2, padx=8)
        b = ctk.CTkProgressBar(f, width=170, height=7, fg_color=CARD2, progress_color=VIOLET)
        b.grid(row=0, column=3, padx=8)
        i = label(f, '', 12, MUTED, width=104, anchor='w')
        i.grid(row=0, column=4, padx=4)
        pills = {}
        for k, key in enumerate(('voice', 'video')):
            p = ctk.CTkLabel(f, text='', font=F(11, 'bold'), corner_radius=9, width=62, height=26)
            p.grid(row=0, column=5 + k, padx=(4, 14 if k else 4))
            pills[key] = p
        return {'title': t, 'score': s, 'bar': b, 'img': i, **pills}


class StoryPage(Page):
    def build(self):
        self.header('Story', 'Read every line before it costs anything. Edit the text file, then press Apply edits.')
        button(self.tools, 'Edit in Notepad', self.edit, width=130).pack(side='left', padx=4)
        button(self.tools, 'Apply edits', self.compile, 'main', width=110).pack(side='left', padx=4)
        wrap = ctk.CTkFrame(self, fg_color=BG)
        wrap.pack(fill='both', expand=True, padx=30, pady=(0, 24))
        self.menu = ctk.CTkScrollableFrame(wrap, width=250, fg_color=CARD, corner_radius=16)
        self.menu.pack(side='left', fill='y', padx=(0, 14))
        right = ctk.CTkFrame(wrap, fg_color=BG)
        right.pack(side='left', fill='both', expand=True)
        self.info = label(right, '', 13, MUTED, anchor='w', justify='left')
        self.info.pack(fill='x', pady=(0, 8))
        self.text = ctk.CTkTextbox(right, fg_color=CARD, corner_radius=16, font=ctk.CTkFont('Georgia', 16), text_color=TEXT, wrap='word', spacing1=3, spacing3=9, border_width=1, border_color=LINE)
        self.text.pack(fill='both', expand=True)
        self.n = 1
        self.btns = []

    def refresh(self):
        for w in self.menu.winfo_children():
            w.destroy()
        p = self.app.project.plan
        self.btns = []
        if not p:
            self.info.configure(text='No story yet.')
            self.text.configure(state='normal')
            self.text.delete('1.0', 'end')
            self.text.insert('end', 'This project has no story yet. Use New What If to write one, or put plan.json and chapter files in the story folder and press Apply edits.')
            self.text.configure(state='disabled')
            return
        for ch in p['chapters']:
            n = ch['number']
            b = ctk.CTkButton(self.menu, text=f'{n}.  {ch["title"]}', anchor='w', height=38, corner_radius=10, font=F(13), fg_color=VIOLET if n == self.n else 'transparent', hover_color=CARD2, text_color=TEXT, command=lambda n=n: self.open(n))
            b.pack(fill='x', pady=2)
            self.btns.append(b)
        self.open(self.n)

    def open(self, n):
        self.n = n
        for i, b in enumerate(self.btns, 1):
            b.configure(fg_color=VIOLET if i == n else 'transparent')
        f = self.app.project.out/'chapters'/f'{n:02d}.json'
        self.text.configure(state='normal')
        self.text.delete('1.0', 'end')
        if not f.exists():
            self.info.configure(text='Not written yet.')
        else:
            sc = engine.load(f)['scenes']
            iss = story.lint(sc, self.app.project.c['minutes'] * self.app.project.c['words_per_minute'] / self.app.project.c['chapters'])
            w = sum(story.words(x['narration']) for x in sc)
            self.info.configure(text=f'Script score {story.score(sc)}   ·   {w} words   ·   {len(sc)} shots   ·   ' + (f'{len(iss)} writing notes' if iss else 'no writing problems'))
            self.text.tag_config('n', foreground=VIOLET)
            self.text.tag_config('m', foreground='#7C6FA3')
            for s in sc:
                self.text.insert('end', f'{s["number"]:>2}  ', 'n')
                self.text.insert('end', s['narration'])
                self.text.insert('end', f'   {s.get("mood", "")}{"  ·  " + s["fx"] if s.get("fx") else ""}\n', 'm')
        self.text.configure(state='disabled')

    def edit(self):
        f = self.app.project.out/'story'/f'{self.n:02d}.txt'
        if not f.exists():
            open_path(f.parent) if f.parent.exists() else messagebox.showinfo(TITLE, 'This chapter has no editable story file yet.')
            return
        subprocess.Popen(['notepad.exe', str(f)])

    def compile(self):
        self.app.quick(['compile', '--chapter', '1', '--through', str(self.app.project.c['chapters'])], 'Edits applied. Pictures for unchanged shots are kept.')


class Art(Page):
    COLS = 4

    def build(self):
        self.header('Artwork', 'Click a picture to see it large. Mark any you dislike; the next approved run redraws only those.')
        self.pick = ctk.CTkOptionMenu(self.tools, values=['Chapter 1'], command=self.choose, fg_color=CARD2, button_color=VIOLET, button_hover_color=VIOLET_D, font=F(13), width=230, corner_radius=12, height=40)
        self.pick.pack(side='left', padx=4)
        button(self.tools, 'Check artwork', self.qa, width=124).pack(side='left', padx=4)
        self.grid_ = ctk.CTkScrollableFrame(self, fg_color=BG, scrollbar_button_color=LINE)
        self.grid_.pack(fill='both', expand=True, padx=(24, 18), pady=(0, 14))
        for i in range(self.COLS):
            self.grid_.grid_columnconfigure(i, weight=1, uniform='c')
        self.n, self.token, self.cells = 1, 0, []

    def refresh(self):
        p = self.app.project.plan
        if p:
            vals = [f'{c["number"]}. {c["title"]}' for c in p['chapters']]
            self.pick.configure(values=vals)
            self.pick.set(vals[min(self.n, len(vals)) - 1])
            self.draw()

    def choose(self, v):
        self.n = int(v.split('.')[0])
        self.draw()

    def draw(self):
        self.token += 1
        tok = self.token
        for w in self.grid_.winfo_children():
            w.destroy()
        f = self.app.project.out/'chapters'/f'{self.n:02d}.json'
        if not f.exists():
            label(self.grid_, 'This chapter is not written yet.', 14, MUTED).grid(padx=20, pady=40)
            return
        self.cells = []
        for i, s in enumerate(engine.load(f)['scenes']):
            c = card(self.grid_)
            c.grid(row=i // self.COLS, column=i % self.COLS, sticky='nsew', padx=6, pady=6)
            pic = ctk.CTkLabel(c, text='not made yet', font=F(12), text_color=MUTED, fg_color=CARD2, corner_radius=12, height=128)
            pic.pack(fill='x', padx=8, pady=(8, 4))
            label(c, f'{s["number"]}.  {s["narration"]}', 11, MUTED, wraplength=210, justify='left', anchor='nw', height=54).pack(fill='x', padx=10, pady=(0, 8))
            self.cells.append((s, pic))
        threading.Thread(target=self.load_pics, args=(tok, list(self.cells), self.app.project), daemon=True).start()

    def load_pics(self, tok, cells, project):
        for s, pic in cells:
            if tok != self.token:
                return
            f = engine.scene_path(project.out, self.n, s)
            if f.exists():
                with contextlib.suppress(Exception):
                    im = self.app.thumb(f, (384, 216))
                    self.app.ui(lambda pic=pic, im=im, s=s, f=f: self.put(tok, pic, im, s, f))

    def put(self, tok, pic, im, s, f):
        if tok == self.token and pic.winfo_exists():
            pic.configure(image=ctk.CTkImage(im, size=(226, 127)), text='')
            pic.bind('<Button-1>', lambda e: self.big(s, f))

    def big(self, s, f):
        top = ctk.CTkToplevel(self, fg_color=BG)
        top.title(f'Shot {self.n}.{s["number"]}')
        top.transient(self.winfo_toplevel())
        top.geometry('1010x760')
        self.app.icon(top)
        ctk.CTkLabel(top, text='', image=ctk.CTkImage(self.app.thumb(f, (1440, 960)), size=(900, 600))).pack(padx=20, pady=(20, 10))
        label(top, s['narration'], 14, wraplength=880, justify='left').pack(padx=24)
        row = ctk.CTkFrame(top, fg_color=BG)
        row.pack(pady=14)

        def mark():
            if messagebox.askyesno(TITLE, 'Redraw this picture in the next approved run? The current one is kept in the image_rejected folder.', parent=top):
                top.destroy()
                self.app.quick(['redo', f'{self.n}.{s["number"]}'], f'Shot {self.n}.{s["number"]} will be redrawn next time.')
        button(row, 'Redraw this shot', mark, 'danger', width=160).pack(side='left', padx=6)
        button(row, 'Open file', lambda: open_path(f), width=110).pack(side='left', padx=6)
        button(row, 'Close', top.destroy, width=90).pack(side='left', padx=6)
        top.after(150, top.lift)

    def qa(self):
        n, project = self.n, self.app.project

        def work():
            import whatif_qa
            iss = whatif_qa.artwork(project.c, project.out, n)
            msg = 'No problems found in the finished pictures of this chapter.' if not iss else '\n'.join(f'Shot {a}: {m}' for a, m in iss)
            self.app.ui(lambda: messagebox.showinfo(TITLE, msg))
        threading.Thread(target=work, daemon=True).start()


class Make(Page):
    def build(self):
        self.header('Make', 'Pictures and narration use your OpenAI and ElevenLabs accounts. Rendering is free.')
        wrap = ctk.CTkScrollableFrame(self, fg_color=BG, scrollbar_button_color=LINE)
        wrap.pack(fill='both', expand=True, padx=(24, 18), pady=(0, 14))
        plan = card(wrap)
        plan.pack(fill='x', padx=6)
        r = ctk.CTkFrame(plan, fg_color='transparent')
        r.pack(fill='x', padx=22, pady=(18, 6))
        label(r, 'Chapters', 14, weight='bold').pack(side='left')
        self.a = self.spin(r)
        label(r, 'through', 13, MUTED).pack(side='left', padx=8)
        self.b = self.spin(r)
        button(r, 'Check cost', self.estimate, width=110, height=34).pack(side='left', padx=14)
        self.est = label(plan, 'Press Check cost. Nothing is spent by checking.', 14, MUTED, justify='left', anchor='w')
        self.est.pack(fill='x', padx=22, pady=(2, 8))
        self.ok = ctk.CTkCheckBox(plan, text='', font=F(14, 'bold'), text_color=GOLD, fg_color=VIOLET, hover_color=VIOLET_D, command=self.toggle, corner_radius=6)
        r2 = ctk.CTkFrame(plan, fg_color='transparent')
        r2.pack(fill='x', padx=22, pady=(4, 20), side='bottom')
        self.start_b = button(r2, 'Start', self.start, 'main', height=46, width=170, size=15, state='disabled')
        self.start_b.pack(side='left')
        self.stop_b = button(r2, 'Stop safely', self.stop, 'danger', height=46, width=130, state='disabled')
        self.stop_b.pack(side='left', padx=10)
        prog = card(wrap)
        prog.pack(fill='x', padx=6, pady=12)
        self.stage = label(prog, 'Nothing is running.', 15, weight='bold', anchor='w')
        self.stage.pack(fill='x', padx=22, pady=(18, 2))
        self.detail = label(prog, '', 12, MUTED, anchor='w')
        self.detail.pack(fill='x', padx=22)
        self.bar = ctk.CTkProgressBar(prog, height=12, corner_radius=6, fg_color=CARD2, progress_color=PINK)
        self.bar.set(0)
        self.bar.pack(fill='x', padx=22, pady=(8, 20))
        self.log = ctk.CTkTextbox(wrap, height=250, fg_color='#0A0714', font=ctk.CTkFont('Consolas', 12), text_color='#C9BEE6', corner_radius=16, border_width=1, border_color=LINE)
        self.log.pack(fill='x', padx=6, pady=(0, 10))
        self.log.configure(state='disabled')
        self.data = None

    def spin(self, parent):
        m = ctk.CTkOptionMenu(parent, values=['1'], width=74, height=34, fg_color=CARD2, button_color=VIOLET, button_hover_color=VIOLET_D, font=F(13), corner_radius=10, command=lambda _: self.reset())
        m.pack(side='left', padx=(12, 0))
        return m

    def reset(self):
        self.data = None
        self.ok.deselect()
        self.ok.pack_forget()
        self.start_b.configure(state='disabled')
        self.est.configure(text='Press Check cost. Nothing is spent by checking.', text_color=MUTED)

    def refresh(self):
        nums = [str(i) for i in range(1, self.app.project.c['chapters'] + 1)]
        for m, d in ((self.a, nums[0]), (self.b, nums[-1])):
            m.configure(values=nums)
            if not getattr(self, 'seen', None) == self.app.project.title:
                m.set(d)
        if getattr(self, 'seen', None) != self.app.project.title:
            self.seen = self.app.project.title
            self.reset()
        self.stop_b.configure(state='normal' if self.app.job else 'disabled')
        if self.app.job:
            self.start_b.configure(state='disabled')

    def estimate(self):
        a, b = int(self.a.get()), int(self.b.get())
        if a > b:
            messagebox.showinfo(TITLE, 'The first chapter must come before the last one.')
            return
        self.est.configure(text='Checking…', text_color=MUTED)
        project = self.app.project

        def work():
            try:
                d = engine.totals(project.c, project.out, project.plan, list(range(a, b + 1)))
                engine.save_hash_cache(project.out)
                self.app.ui(lambda: self.shown(d, a, b))
            except Exception as e:
                msg = str(e) or type(e).__name__
                self.app.ui(lambda: self.est.configure(text=f'Cannot check yet: {msg}', text_color=RED))
        threading.Thread(target=work, daemon=True).start()

    def shown(self, d, a, b):
        t = d['total']
        self.data = (d, a, b)
        renders = sum(not x['rendered'] for x in d['chapters'])
        self.start_b.configure(text='Start')
        if t['image'] or t['tts']:
            self.est.configure(text_color=TEXT, text=f'{t["image"]} pictures ({len(t["references"])} are character designs)   ·   {t["tts"]} narrations, {t["tts_chars"]:,} characters   ·   {renders} chapters to render\n'
                               f'Estimated cost about ${t["usd"]:.2f}. The run stops itself at {t["image_cap"]} picture requests, {t["tts_chars"]:,} voice characters, or ${t["usd_cap"]:.2f} estimated.')
            self.ok.configure(text=f'I approve spending up to ${t["usd_cap"]:.2f} for this run')
            self.ok.deselect()
            self.ok.pack(anchor='w', padx=22, pady=(4, 10))
            self.start_b.configure(state='disabled')
        else:
            self.ok.pack_forget()
            self.est.configure(text_color=GREEN if not renders else TEXT, text='Everything in this range is already made.' if not renders else f'Nothing to buy. {renders} chapters to render, free.')
            self.start_b.configure(state='normal' if renders and not self.app.job else 'disabled')

    def toggle(self):
        self.start_b.configure(state='normal' if self.ok.get() and not self.app.job and self.data else 'disabled')

    def start(self):
        if not self.data or self.app.job:
            return
        d, a, b = self.data
        t = d['total']
        args = ['batch', '--chapter', str(a), '--through', str(b), '--events']
        if t['image'] or t['tts']:
            if not self.ok.get():
                return
            args += ['--approve-paid', '--max-image', str(t['image_cap']), '--max-tts', str(t['tts']), '--max-tts-chars', str(t['tts_chars']), '--max-usd', str(t['usd_cap'])]
        self.work = {'images': t['image'], 'made': 0, 'tts': t['tts'], 'spoken': 0, 'renders': sum(not x['rendered'] for x in d['chapters']), 'rendered': 0, 'frac': 0.0, 't0': time.time(), 'usd': 0.0}
        self.clear()
        self.reset()
        self.app.run_job(args, self.event, self.done)
        self.stage.configure(text='Starting…')
        self.refresh()

    def stop(self):
        if self.app.job:
            self.app.stop_job()
            self.stage.configure(text='Stopping safely. Pictures already in progress will finish and be saved.')

    def clear(self):
        self.log.configure(state='normal')
        self.log.delete('1.0', 'end')
        self.log.configure(state='disabled')

    def write(self, line):
        self.log.configure(state='normal')
        self.log.insert('end', line + '\n')
        if int(self.log.index('end-1c').split('.')[0]) > 900:
            self.log.delete('1.0', '200.0')
        self.log.see('end')
        self.log.configure(state='disabled')

    def event(self, ev):
        if isinstance(ev, str):
            if not ev.startswith(('C60 scene', 'PREFLIGHT', 'BATCH PREFLIGHT')):
                self.write(ev)
            return
        w = getattr(self, 'work', None)
        if not w:
            return
        k = ev['event']
        if k == 'spend':
            w['usd'] = ev['usd']
            if ev['kind'] == 'image':
                w['made'] = ev['count']
                self.stage.configure(text=f'Drawing {ev["detail"]}')
            elif ev['kind'] == 'tts':
                w['spoken'] += 1
                self.stage.configure(text='Recording ' + ev['detail'])
        elif k == 'chapter':
            self.stage.configure(text=f'Chapter {ev["chapter"]}: {ev["stage"]}')
        elif k == 'render':
            w['frac'] = ev['done'] / max(1, ev['total'])
            if not w['images'] or w['made'] >= w['images']:
                self.stage.configure(text=f'Rendering chapter {ev["chapter"]}: {100 * w["frac"]:.0f}%')
        elif k == 'rendered':
            w['rendered'] += 1
            w['frac'] = 0
            self.app.reload()
        elif k == 'retry':
            self.detail.configure(text=f'The service is busy (HTTP {ev["status"]}). Trying again in {ev["wait"]} seconds.')
            return
        elif k in ('preflight',):
            return
        total = w['images'] * 1.0 + w['tts'] * 1.0 + w['renders'] * 22.0
        done = min(w['made'], w['images']) + w['spoken'] + (w['rendered'] + w['frac']) * 22.0
        x = min(1, done / total) if total else 1
        self.bar.set(x)
        el = time.time() - w['t0']
        eta = f'   ·   about {max(1, round(el * (1 - x) / x / 60))} min left' if x > .04 and el > 60 else ''
        self.detail.configure(text=f'{100 * x:.0f}%   ·   {w["made"]}/{w["images"]} pictures   ·   {w["spoken"]}/{w["tts"]} narrations   ·   {w["rendered"]}/{w["renders"]} videos   ·   about ${w["usd"]:.2f} used{eta}')

    def done(self, code, last):
        if code == 0:
            self.stage.configure(text='Finished. Review it on the Watch page.')
            self.bar.set(1)
        elif code == 3:
            self.stage.configure(text='Stopped. Everything so far is saved. Press Check cost to continue.')
        else:
            self.stage.configure(text='Stopped with a problem. Everything so far is saved.')
            self.detail.configure(text=last[:220])
        self.refresh()


class Watch(Page):
    def build(self):
        self.header('Watch', 'Review before anything is published. Nothing here uploads.')
        button(self.tools, 'Build full episode', self.finish, 'main', width=160).pack(side='left', padx=4)
        button(self.tools, 'Open folder', lambda: open_path(self.app.project.out/'renders'), width=110).pack(side='left', padx=4)
        self.msg = label(self, '', 13, MUTED, anchor='w')
        self.msg.pack(fill='x', padx=36)
        self.list = ctk.CTkScrollableFrame(self, fg_color=BG, scrollbar_button_color=LINE)
        self.list.pack(fill='both', expand=True, padx=(24, 18), pady=(6, 14))

    def refresh(self):
        for w in self.list.winfo_children():
            w.destroy()
        out, p = self.app.project.out, self.app.project.plan
        full = out/'renders'/'FULL_EPISODE.mp4'
        if full.exists():
            mins = ''
            with contextlib.suppress(OSError, ValueError, KeyError):
                mins = f'   ·   {engine.load(full.with_suffix(".json"))["seconds"] / 60:.1f} minutes'
            self.row('Full episode', f'Final sound, title cards and end screen{mins}', [('Play', full, 'gold')])
        st = {x['chapter']: x for x in (self.app.status or {'chapters': []})['chapters']}
        for ch in (p['chapters'] if p else []):
            n = ch['number']
            raw, cin = engine.render_path(out, n, self.app.project.c['scenes_per_chapter']), out/'renders'/f'{n:02d}_cinematic.mp4'
            btn = []
            if cin.exists():
                btn.append(('Play with score', cin, 'main'))
            if raw.exists():
                btn.append(('Play voice only', raw, 'ghost'))
            x = st.get(n, {})
            if not raw.exists():
                note = f'{x.get("images", 0)}/{x.get("shots", 0)} pictures ready'
            else:
                note = 'Current' if x.get('video') else 'Older cut. The script or pictures have changed since this render.'
            self.row(f'{n}. {ch["title"]}', note, btn, n if raw.exists() and x.get('video') else None)
        for f in sorted((out/'shorts').glob('*.mp4')) if (out/'shorts').exists() else []:
            self.row('Short: ' + f.stem[3:].replace('_', ' ').capitalize(), 'Vertical 1080 x 1920', [('Play', f, 'ghost')])

    def row(self, title, note, buttons, sound=None):
        f = card(self.list)
        f.pack(fill='x', pady=4, padx=6)
        t = ctk.CTkFrame(f, fg_color='transparent')
        t.pack(side='left', padx=20, pady=12)
        label(t, title, 15, weight='bold', anchor='w').pack(anchor='w')
        label(t, note, 12, MUTED, anchor='w').pack(anchor='w')
        for name, path, kind in reversed(buttons):
            button(f, name, lambda p=path: open_path(p), kind, width=130, height=36).pack(side='right', padx=(0, 12))
        if sound:
            button(f, 'Add score', lambda: self.sound(sound), width=100, height=36).pack(side='right', padx=(0, 12))

    def sound(self, n):
        self.msg.configure(text=f'Mixing music and sound for chapter {n}… about a minute.')
        self.app.run_job(['sound', '--chapter', str(n), '--events'], lambda e: None, lambda code, last: self.msg.configure(text=f'Chapter {n} with score is ready.' if code == 0 else last[:200]))

    def finish(self):
        self.msg.configure(text='Building the full episode, captions, thumbnails, Shorts and quality report…')

        def ev(e):
            if isinstance(e, str) and e.startswith(('Sound:', 'Card:', 'Full episode', 'Package', 'Short:')):
                self.msg.configure(text=e[:150])

        def done(code, last):
            self.msg.configure(text='Ready. Watch it, then open Publish.' if code == 0 else last[:260])
        self.app.run_job(['finish', '--events'], ev, done)


class Publish(Page):
    def build(self):
        self.header('Publish', 'Everything YouTube asks for, ready to copy. You press upload yourself.')
        button(self.tools, 'Open package folder', self.folder, 'main', width=170).pack(side='left', padx=4)
        self.list = ctk.CTkScrollableFrame(self, fg_color=BG, scrollbar_button_color=LINE)
        self.list.pack(fill='both', expand=True, padx=(24, 18), pady=(0, 14))

    def folder(self):
        d = self.app.project.out/'package'
        d.mkdir(parents=True, exist_ok=True)
        open_path(d)

    def copy(self, text):
        self.clipboard_clear()
        self.clipboard_append(text)
        self.app.toast('Copied')

    def refresh(self):
        for w in self.list.winfo_children():
            w.destroy()
        pr = self.app.project
        if not pr.plan:
            label(self.list, 'Write the story first.', 14, MUTED).pack(pady=40)
            return
        import whatif_package as pk
        y = pk.youtube_config(pr.c, pr.out, pr.plan)
        th = sorted((pr.out/'package').glob('thumbnail_*.jpg'))
        if th:
            f = card(self.list)
            f.pack(fill='x', padx=6, pady=4)
            label(f, 'Thumbnails', 15, weight='bold').pack(anchor='w', padx=20, pady=(14, 4))
            r = ctk.CTkFrame(f, fg_color='transparent')
            r.pack(fill='x', padx=14, pady=(0, 16))
            for t in th[:3]:
                with contextlib.suppress(Exception):
                    b = ctk.CTkLabel(r, text='', image=ctk.CTkImage(self.app.thumb(t, (640, 360)), size=(292, 164)))
                    b.pack(side='left', padx=6)
                    b.bind('<Button-1>', lambda e, t=t: open_path(t))
        f = card(self.list)
        f.pack(fill='x', padx=6, pady=6)
        label(f, 'Titles', 15, weight='bold').pack(anchor='w', padx=20, pady=(14, 4))
        for t in y['titles']:
            r = ctk.CTkFrame(f, fg_color='transparent')
            r.pack(fill='x', padx=20, pady=2)
            label(r, t, 14, anchor='w').pack(side='left')
            button(r, 'Copy', lambda t=t: self.copy(t), width=64, height=28, size=12).pack(side='right')
        label(f, '', 4).pack()
        for name, file in (('Description', 'description.txt'), ('Tags', 'tags.txt'), ('Pinned comment', 'pinned_comment.txt'), ('Before you upload', 'CHECKLIST.txt')):
            p = pr.out/'package'/file
            if not p.exists():
                continue
            txt = p.read_text(encoding='utf-8')
            f = card(self.list)
            f.pack(fill='x', padx=6, pady=6)
            r = ctk.CTkFrame(f, fg_color='transparent')
            r.pack(fill='x', padx=20, pady=(12, 2))
            label(r, name, 15, weight='bold').pack(side='left')
            button(r, 'Copy', lambda t=txt: self.copy(t), width=64, height=28, size=12).pack(side='right')
            label(f, txt, 13, MUTED, justify='left', anchor='w', wraplength=820).pack(fill='x', padx=20, pady=(0, 14))
        if not (pr.out/'package'/'description.txt').exists():
            label(self.list, 'Description, captions and checklist appear here after you build the full episode.', 13, MUTED).pack(pady=20)


class New(Page):
    def build(self):
        self.header('New What If', 'Name the idea. The studio writes it, you read it, then you decide whether to make it.')
        f = card(self)
        f.pack(fill='x', padx=30)
        f.grid_columnconfigure(1, weight=1)
        self.v = {}
        for i, (k, name, ph) in enumerate((('title', 'Title', 'What If Asta Never Received the Five-Leaf Grimoire?'), ('anime', 'Anime', 'Black Clover'))):
            label(f, name, 14, weight='bold').grid(row=i, column=0, sticky='w', padx=22, pady=(16 if i == 0 else 8, 4))
            e = ctk.CTkEntry(f, placeholder_text=ph, height=42, font=F(14), fg_color=CARD2, border_color=LINE, corner_radius=12)
            e.grid(row=i, column=1, sticky='ew', padx=(0, 22), pady=(16 if i == 0 else 8, 4))
            self.v[k] = e
        label(f, 'The twist', 14, weight='bold').grid(row=2, column=0, sticky='nw', padx=22, pady=12)
        self.v['premise'] = ctk.CTkTextbox(f, height=96, font=F(14), fg_color=CARD2, corner_radius=12)
        self.v['premise'].grid(row=2, column=1, sticky='ew', padx=(0, 22), pady=10)
        label(f, 'Size', 14, weight='bold').grid(row=3, column=0, sticky='w', padx=22, pady=8)
        r = ctk.CTkFrame(f, fg_color='transparent')
        r.grid(row=3, column=1, sticky='w', pady=8)
        self.size = ctk.CTkSegmentedButton(r, values=['Short test: 2 chapters', 'Half: 5 chapters', 'Full: 10 chapters'], font=F(13), selected_color=VIOLET, selected_hover_color=VIOLET_D, fg_color=CARD2, unselected_color=CARD2, height=38, corner_radius=12)
        self.size.set('Full: 10 chapters')
        self.size.pack()
        r = ctk.CTkFrame(f, fg_color='transparent')
        r.grid(row=4, column=1, sticky='w', pady=(8, 20))
        button(r, 'Create project', self.create, 'main', width=150, height=44).pack(side='left')
        g = card(self)
        g.pack(fill='x', padx=30, pady=14)
        label(g, 'Write the story', 15, weight='bold').pack(anchor='w', padx=22, pady=(16, 2))
        self.state = label(g, '', 13, MUTED, justify='left', anchor='w', wraplength=820)
        self.state.pack(fill='x', padx=22)
        r = ctk.CTkFrame(g, fg_color='transparent')
        r.pack(anchor='w', padx=22, pady=(10, 18))
        self.api = button(r, 'Write with OpenAI', self.write_api, 'gold', width=170)
        self.api.pack(side='left')
        button(r, 'Copy prompt for Claude (free)', self.copy_prompt, width=220).pack(side='left', padx=10)
        button(r, 'Open story folder', self.folder, width=140).pack(side='left')

    def refresh(self):
        pr = self.app.project
        n = pr.c['chapters']
        have = len(list((pr.out/'chapters').glob('[0-9][0-9].json')))
        calls = (0 if pr.plan else 1) + (n - have) * 2
        est = calls * engine.settings()['prices']['text_call']
        done = pr.plan and have >= n
        self.calls = calls
        self.state.configure(text=f'"{pr.title}" has {have} of {n} chapters written.' + ('' if done else f' Writing the rest with OpenAI needs up to {calls} text requests, about ${est:.2f}. Or copy the prompt into Claude, save its plan.json and 01.txt, 02.txt and so on in the story folder, then press Apply edits on the Story page.'))
        self.api.configure(state='disabled' if done or self.app.job else 'normal')

    def create(self):
        title, anime, premise = self.v['title'].get().strip(), self.v['anime'].get().strip(), self.v['premise'].get('1.0', 'end').strip()
        if not title or not anime:
            messagebox.showinfo(TITLE, 'Give the idea a title and an anime.')
            return
        ch = int(re.search(r'(\d+) chapters', self.size.get())[1])
        slug = re.sub(r'[^a-z0-9]+', '_', title.lower()).strip('_')[:60]
        base = ROOT/'Projects'/slug
        if (base/'project.json').exists():
            messagebox.showinfo(TITLE, 'A project with this title already exists. Pick it from the list on the left.')
            return
        c = dict(engine.load(ROOT/'project.json'))
        c.update(title=title, anime=anime, premise=premise or title, chapters=ch, minutes=6 * ch)
        base.mkdir(parents=True, exist_ok=True)
        engine.save(base/'project.json', c)
        (base/'work'/'story').mkdir(parents=True, exist_ok=True)
        items = [{'project': x['project'], 'output': x['output']} for x in projects()] + [{'project': f'Projects/{slug}/project.json', 'output': f'Projects/{slug}/work'}]
        engine.save(REGISTRY, items)
        self.app.load_projects(select=title)
        self.app.toast('Project created')
        self.refresh()

    def copy_prompt(self):
        self.clipboard_clear()
        self.clipboard_append(story.writing_prompt_for_chat(self.app.project.c))
        self.app.toast('Prompt copied. Paste it into Claude.')

    def folder(self):
        d = self.app.project.out/'story'
        d.mkdir(parents=True, exist_ok=True)
        open_path(d)

    def write_api(self):
        pr = self.app.project
        est = self.calls * engine.settings()['prices']['text_call']
        if not messagebox.askyesno(TITLE, f'Write this story with OpenAI?\n\nUp to {self.calls} text requests, about ${est:.2f}, on your OpenAI account. No pictures or voices are made.'):
            return
        args = ['write', '--chapter', '1', '--through', str(pr.c['chapters']), '--approve-paid', '--max-text', str(self.calls), '--events']

        def ev(e):
            if isinstance(e, str):
                self.state.configure(text=e[:200])

        def chapters(code, last):
            self.state.configure(text='Story written. Read it on the Story page before making anything.' if code == 0 else last[:260])
            self.app.reload()
        if pr.plan:
            self.app.run_job(args, ev, chapters)
        else:
            self.app.run_job(['plan', '--approve-paid', '--max-text', '1', '--events'], ev, lambda code, last: self.app.run_job(args[:-2] + [str(max(1, self.calls - 1)), '--events'], ev, chapters) if code == 0 else chapters(code, last))


class Settings(Page):
    def build(self):
        self.header('Settings', 'Keys stay in the .env file on this computer and are never shown here.')
        f = card(self)
        f.pack(fill='x', padx=30)
        r = ctk.CTkFrame(f, fg_color='transparent')
        r.pack(fill='x', padx=22, pady=(16, 4))
        label(r, 'Accounts', 15, weight='bold').pack(side='left')
        button(r, 'Check accounts (free)', self.keys, width=170, height=34).pack(side='right')
        button(r, 'Open key file', lambda: subprocess.Popen(['notepad.exe', str(ROOT/'.env')]), width=120, height=34).pack(side='right', padx=8)
        self.k = label(f, 'Press Check accounts to test the saved keys without spending anything.', 13, MUTED, justify='left', anchor='w')
        self.k.pack(fill='x', padx=22, pady=(0, 18))
        f = card(self)
        f.pack(fill='x', padx=30, pady=14)
        label(f, 'Video', 15, weight='bold').pack(anchor='w', padx=22, pady=(16, 6))
        s = engine.settings()
        self.sound = self.switch(f, 'Cinematic score and sound accents under the narration', s['sound'] == 'cinematic')
        self.cards = self.switch(f, 'Title card between chapters', s['title_cards'])
        self.end = self.switch(f, 'End screen with space for YouTube end cards', s['end_card'])
        self.head = self.switch(f, 'Headline at the top of Shorts (never subtitles)', s.get('shorts_headline', True))
        r = ctk.CTkFrame(f, fg_color='transparent')
        r.pack(fill='x', padx=22, pady=(8, 4))
        label(r, 'Music volume', 13).pack(side='left')
        self.vol = ctk.CTkSlider(r, from_=-8, to=4, number_of_steps=12, width=240, progress_color=VIOLET, button_color=GOLD, button_hover_color='#E5AC3F', fg_color=CARD2, command=lambda v: self.voll.configure(text=f'{v:+.0f} dB'))
        self.vol.set(s['music_level_db'])
        self.vol.pack(side='left', padx=14)
        self.voll = label(r, f'{s["music_level_db"]:+.0f} dB', 13, MUTED)
        self.voll.pack(side='left')
        r = ctk.CTkFrame(f, fg_color='transparent')
        r.pack(fill='x', padx=22, pady=(4, 6))
        label(r, 'Pictures drawn at the same time', 13).pack(side='left')
        self.workers = ctk.CTkSegmentedButton(r, values=['1', '2', '3', '4', '6'], font=F(13), selected_color=VIOLET, selected_hover_color=VIOLET_D, fg_color=CARD2, unselected_color=CARD2)
        self.workers.set(str(s['image_workers']))
        self.workers.pack(side='left', padx=14)
        button(f, 'Save settings', self.save, 'main', width=140).pack(anchor='w', padx=22, pady=(8, 20))
        label(self, f'Studio {engine.VERSION}.  Camera: approved Preview C, smooth 60 FPS.  Voice: Eleven v4.', 12, MUTED).pack(anchor='w', padx=36)

    def switch(self, parent, text, on):
        s = ctk.CTkSwitch(parent, text=text, font=F(13), progress_color=VIOLET, button_color='#FFFFFF', fg_color=CARD2)
        s.select() if on else s.deselect()
        s.pack(anchor='w', padx=22, pady=5)
        return s

    def save(self):
        f = ROOT/'studio_settings.json'
        cur = engine.load(f) if f.exists() else {}
        cur.update(sound='cinematic' if self.sound.get() else 'voice', title_cards=bool(self.cards.get()), end_card=bool(self.end.get()), shorts_headline=bool(self.head.get()), music_level_db=round(self.vol.get()), image_workers=int(self.workers.get()))
        engine.save(f, cur)
        self.app.toast('Settings saved')

    def keys(self):
        self.k.configure(text='Checking…')

        def work():
            engine.envfile()
            r = engine.check_keys()
            names = {'OPENAI_API_KEY': 'OpenAI', 'ELEVENLABS_API_KEY': 'ElevenLabs', 'ELEVENLABS_VOICE_ID': 'Voice choice', 'elevenlabs_credits_left': 'ElevenLabs characters left'}
            t = '      '.join(f'{names.get(k, k)}: {v:,}' if isinstance(v, int) else f'{names.get(k, k)}: {v}' for k, v in r.items())
            self.app.ui(lambda: self.k.configure(text=t))
        threading.Thread(target=work, daemon=True).start()


# ---------------------------------------------------------------- app shell

class App(ctk.CTk):
    PAGES = (('Home', Home), ('Story', StoryPage), ('Art', Art), ('Make', Make), ('Watch', Watch), ('Publish', Publish), ('New', New), ('Settings', Settings))
    NAMES = {'Art': 'Artwork', 'New': 'New What If'}

    def __init__(self):
        super().__init__(fg_color=BG)
        self.title(TITLE)
        w, h = min(1320, self.winfo_screenwidth() - 80), min(860, self.winfo_screenheight() - 120)
        self.geometry(f'{w}x{h}+{max(0, (self.winfo_screenwidth() - w) // 2)}+{max(0, (self.winfo_screenheight() - h) // 2 - 20)}')
        self.minsize(1080, 700)
        self.icon(self)
        self.q = queue.Queue()
        self.job = None
        self.status = None
        self.thumbs = {}
        self.page = 'Home'
        side = ctk.CTkFrame(self, width=236, fg_color=SIDE, corner_radius=0)
        side.pack(side='left', fill='y')
        side.pack_propagate(False)
        top = ctk.CTkFrame(side, fg_color=SIDE)
        top.pack(fill='x', padx=18, pady=(22, 14))
        ctk.CTkLabel(top, text='', image=ctk.CTkImage(Image.open(ASSETS/'logo_256.png'), size=(54, 54))).pack(side='left')
        t = ctk.CTkFrame(top, fg_color=SIDE)
        t.pack(side='left', padx=12)
        label(t, 'What If', 19, weight='bold', height=22).pack(anchor='w')
        label(t, 'ANIME STUDIO', 10, GOLD, 'bold', height=14).pack(anchor='w')
        self.proj = ctk.CTkOptionMenu(side, values=['…'], command=self.choose, fg_color=CARD2, button_color=CARD2, button_hover_color=LINE, font=F(12), dropdown_font=F(12), width=200, height=38, corner_radius=12, dynamic_resizing=False)
        self.proj.pack(padx=18, pady=(0, 14))
        self.nav = {}
        for k, _ in self.PAGES:
            b = ctk.CTkButton(side, text=self.NAMES.get(k, k), anchor='w', height=42, corner_radius=12, font=F(14), fg_color='transparent', hover_color=CARD2, text_color=MUTED, command=lambda k=k: self.go(k))
            b.pack(fill='x', padx=14, pady=2)
            self.nav[k] = b
        self.foot = label(side, '', 12, MUTED, wraplength=200, justify='left')
        self.foot.pack(side='bottom', anchor='w', padx=20, pady=18)
        self.body = ctk.CTkFrame(self, fg_color=BG, corner_radius=0)
        self.body.pack(side='left', fill='both', expand=True)
        self.pages = {k: cls(self) for k, cls in self.PAGES}
        self.load_projects()
        self.go('Home')
        self.protocol('WM_DELETE_WINDOW', self.close)
        self.after(60, self.pump)

    def icon(self, win):
        with contextlib.suppress(tk.TclError):
            win.iconbitmap(str(ASSETS/'studio.ico'))
            if win is not self:
                win.after(260, lambda: contextlib.suppress(tk.TclError).__enter__() or win.winfo_exists() and win.iconbitmap(str(ASSETS/'studio.ico')))

    # ---- threads to UI
    def ui(self, fn):
        self.q.put(fn)

    def pump(self):
        for _ in range(60):
            try:
                fn = self.q.get_nowait()
            except queue.Empty:
                break
            try:
                fn()
            except tk.TclError:
                pass
        self.after(50, self.pump)

    def thumb(self, f, size):
        st = f.stat()
        k = (str(f), st.st_mtime_ns, size)
        if k not in self.thumbs:
            if len(self.thumbs) > 400:
                self.thumbs.clear()
            with Image.open(f) as im:
                im.draft('RGB', size)
                self.thumbs[k] = ImageOps.fit(im.convert('RGB'), size, method=Image.Resampling.LANCZOS)
        return self.thumbs[k]

    def toast(self, text):
        self.foot.configure(text=text, text_color=GREEN)
        self.after(3500, lambda: self.foot.configure(text='Working…' if self.job else '', text_color=MUTED))

    # ---- navigation and projects
    def go(self, k):
        self.page = k
        for n, b in self.nav.items():
            b.configure(fg_color=VIOLET if n == k else 'transparent', text_color='#FFFFFF' if n == k else MUTED)
        for p in self.pages.values():
            p.pack_forget()
        self.pages[k].pack(fill='both', expand=True)
        self.pages[k].show()

    def load_projects(self, select=None):
        self.items = projects()
        self.proj.configure(values=[x['title'] for x in self.items])
        self.set_project(next((x for x in self.items if x['title'] == select), self.items[0]))

    def choose(self, title):
        if self.job:
            messagebox.showinfo(TITLE, 'Wait for the current job to finish, or stop it, before switching projects.')
            self.proj.set(self.project.title)
            return
        self.set_project(next(x for x in self.items if x['title'] == title))
        self.go(self.page)

    def set_project(self, item):
        self.project = Project(item)
        self.proj.set(self.project.title)
        self.status = None
        self.reload()

    def reload(self):
        pr = self.project

        def work():
            try:
                engine.envfile()
                d = engine.status_data(pr.c, pr.out)
            except Exception as e:
                msg = str(e)
                self.ui(lambda: self.foot.configure(text=f'Could not read project: {msg[:120]}', text_color=RED))
                return

            def done():
                if pr is self.project:
                    self.status = d
                    if self.page in ('Home', 'Watch'):
                        self.pages[self.page].refresh()
            self.ui(done)
        threading.Thread(target=work, daemon=True).start()

    # ---- engine jobs, always in a separate hidden process
    def command(self, args):
        return [python_exe(), '-u', str(ROOT/'studio.py')] + args + self.project.args()

    def spawn(self, args):
        env = {**os.environ, 'PYTHONIOENCODING': 'utf-8', 'PYTHONUTF8': '1'}
        return subprocess.Popen(self.command(args), cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, text=True, encoding='utf-8', errors='replace', creationflags=NO_WINDOW, env=env)

    def run_job(self, args, on_event, on_done):
        if self.job:
            messagebox.showinfo(TITLE, 'Another job is still running.')
            return
        engine.stop_file(self.project.out).unlink(missing_ok=True)
        self.job = self.spawn(args)
        self.foot.configure(text='Working…', text_color=GOLD)
        proc = self.job

        def read():
            last = ''
            for line in proc.stdout:
                line = line.rstrip()
                if line.startswith('@@EVT '):
                    with contextlib.suppress(ValueError):
                        ev = json.loads(line[6:])
                        self.ui(lambda ev=ev: on_event(ev))
                    continue
                if line:
                    last = line
                    self.ui(lambda line=line: on_event(line))
            code = proc.wait()

            def finish():
                self.job = None
                self.foot.configure(text='', text_color=MUTED)
                on_done(code, last.replace('STOP: ', ''))
                self.reload()
                if self.page in ('Watch', 'Publish', 'Make', 'New'):
                    self.pages[self.page].refresh()
            self.ui(finish)
        threading.Thread(target=read, daemon=True).start()

    def stop_job(self):
        engine.stop_file(self.project.out).write_text('stop', encoding='utf-8')

    def quick(self, args, ok):
        def done(code, last):
            if code == 0:
                self.toast(ok)
            else:
                messagebox.showwarning(TITLE, last or 'That did not work.')
            self.pages[self.page].refresh()
        self.run_job(args, lambda e: None, done)

    def close(self):
        if self.job:
            if not messagebox.askyesno(TITLE, 'Work is still running. Stop safely and close?\n\nFinished pictures and voices are kept.'):
                return
            self.stop_job()
            self.foot.configure(text='Stopping safely…', text_color=GOLD)
            self.wait_close(time.time())
            return
        self.destroy()

    def wait_close(self, t0):
        if self.job and self.job.poll() is None and time.time() - t0 < 180:
            self.after(400, lambda: self.wait_close(t0))
            return
        if self.job and self.job.poll() is None:
            self.job.terminate()
        self.destroy()


def single_instance():
    """Focus the window that is already open instead of starting a second studio."""
    k32, u32 = ctypes.windll.kernel32, ctypes.windll.user32
    single_instance.handle = k32.CreateMutexW(None, False, APP_ID)
    if k32.GetLastError() == 183:
        h = u32.FindWindowW(None, TITLE)
        if h:
            u32.ShowWindow(h, 9)
            u32.SetForegroundWindow(h)
        return False
    return True


def main():
    if not single_instance():
        return
    ctk.set_appearance_mode('dark')
    app = App()
    if '--selftest' in sys.argv:
        shots = Path(sys.argv[sys.argv.index('--selftest') + 1])
        shots.mkdir(parents=True, exist_ok=True)
        names = [k for k, _ in App.PAGES]

        def step(i=0):
            if i >= len(names):
                (shots/'ok.txt').write_text('ok')
                app.destroy()
                return
            app.go(names[i])
            app.after(3200 if i in (0, 2) else 1500, lambda: grab(i))

        def grab(i):
            from PIL import ImageGrab
            app.update()
            app.lift()
            app.attributes('-topmost', True)
            app.update()
            x, y, w, h = app.winfo_rootx(), app.winfo_rooty(), app.winfo_width(), app.winfo_height()
            ImageGrab.grab((x, y, x + w, y + h)).save(shots/f'{i}_{names[i]}.png')
            step(i + 1)
        app.after(2500, step)
    app.mainloop()


if __name__ == '__main__':
    try:
        main()
    except Exception:
        import traceback
        (ROOT/'app_error.log').write_text(traceback.format_exc(), encoding='utf-8')
        with contextlib.suppress(Exception):
            messagebox.showerror(TITLE, 'The studio could not start. Details are in app_error.log.')
        raise
