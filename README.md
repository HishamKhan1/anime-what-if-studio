<p align="center">
  <img src="assets/logo_256.png" alt="Anime What If Studio logo" width="128">
</p>

<h1 align="center">Anime What If Studio</h1>

<p align="center">
  <img src="https://img.shields.io/badge/version-0.3-8b5cf6" alt="Version 0.3">
  <img src="https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white" alt="Python">
  <img src="https://img.shields.io/badge/OpenAI-images%20%2B%20story-412991?logo=openai&logoColor=white" alt="OpenAI">
  <img src="https://img.shields.io/badge/ElevenLabs-narration-000000" alt="ElevenLabs">
  <img src="https://img.shields.io/badge/FFmpeg-60%20FPS-007808?logo=ffmpeg&logoColor=white" alt="FFmpeg">
</p>

A desktop studio for producing long-form, narrated **"What if…?" alternate-timeline anime videos**, from story to a finished YouTube upload package.

It writes and lints the story, generates cinematic artwork shot by shot, narrates it, animates every picture with smooth camera moves, composes an original score, and assembles the full episode with title cards, captions, thumbnails and Shorts. Paid API calls only run inside cost limits you approve, and everything after the artwork and narration is rendered locally for free.

## Features

- **Five-step workflow:** Story → Make → Artwork → Watch → Publish, in a CustomTkinter desktop app
- **Editable story as the source of truth:** chapters are plain text files with a format checker and writing-quality linter. Edit one line and only that shot is redone
- **AI artwork:** OpenAI image generation per shot (48 shots per chapter), with a consistent style prompt. *Redraw this shot* replaces a single picture and keeps the old one
- **AI narration:** ElevenLabs text-to-speech, 10–25 spoken words per shot
- **Smooth camera:** centred Lanczos zooms at 60 FPS. The motion function is frozen and covered by a test
- **Original score, synthesized locally:** no samples and no licences. Music follows each shot's mood, ducks under speech and accents the cuts
- **Full packaging:** title cards, chapter join, burned captions, thumbnails, Shorts, contact sheets, and a copy-ready title, description, tags and pinned comment
- **Automatic QA:** checks artwork (e.g. comic-panel gutters), chapters and the final episode
- **Cost controls:** *Check cost* is free. Runs need an approval tick and stop at hard caps for images, TTS characters and dollars
- **Safe retries and resume:** retries only HTTP 429/5xx with back-off, stops on billing errors, never auto-retries a timeout that may already be billed, and resumes where it left off
- **Nothing paid for is deleted:** rejected and replaced artwork is archived, and every API error is logged with its request ID
- **Never uploads for you:** publishing stays a manual step

## Pipeline

```mermaid
flowchart LR
    P[project.json<br/>premise + style] --> S[Story<br/>chapters + linter]
    S --> I[Artwork<br/>OpenAI images]
    S --> V[Narration<br/>ElevenLabs TTS]
    I --> M[Smooth motion<br/>60 FPS zooms]
    V --> M
    M --> C[Chapter videos]
    C --> K[Package<br/>score, cards, captions,<br/>thumbnails, Shorts]
    K --> Q[QA report]
    Q --> U[Upload package<br/>manual publish]
```

## Getting started

**Requirements:** Windows 10/11, Python 3.12, FFmpeg on PATH, OpenAI and ElevenLabs API keys.

1. Clone and install:
   ```powershell
   git clone https://github.com/HishamKhan1/anime-what-if-studio.git
   cd anime-what-if-studio
   py -3.12 -m pip install -r requirements.txt
   ```
2. Copy `.env.example` to `.env` and fill in `OPENAI_API_KEY`, `ELEVENLABS_API_KEY` and `ELEVENLABS_VOICE_ID`. `.env` is git-ignored.
3. Edit `project.json` with your premise, length and style.
4. Start the app:
   ```powershell
   py -3.12 app.py
   ```

The packaged build runs on a bundled Python in `runtime/` and starts through a small C# launcher (`tools/Launcher.cs`), with Desktop and Start Menu shortcuts from `tools/Install_Shortcuts.ps1`.

### Command line

```powershell
py studio.py status
py studio.py estimate
py studio.py batch --chapter 2 --through 10 --approve-paid --max-image N --max-tts T --max-tts-chars C --max-usd D
py studio.py finish
```

## Project structure

| File | What it does |
|---|---|
| `app.py` | Desktop app (CustomTkinter) |
| `studio.py` | Engine: cost caps, retries, cached artwork, batch runs, command line |
| `whatif_story.py` | Story format, writing rules and quality linter |
| `whatif_smooth_motion.py` | Frozen 60 FPS camera motion |
| `whatif_sound.py` | Original synthesized score and sound accents |
| `whatif_package.py` | Title cards, join, captions, thumbnails, Shorts, upload package |
| `whatif_qa.py` | Automatic artwork, chapter and episode checks |
| `tests/test_studio.py` | 24 tests. Several expect a generated `Pilot/` project |
| `tools/` | Windows launcher, shortcut installer, project migration |

Generated projects (story, artwork, audio and renders) live in `Pilot/`, which is excluded from git.

## A note on fan content

Fan-made stories about existing characters can get copyright or reused-content reviews on YouTube. All artwork is generated from original prompts (no screenshots or copied panels), but check current platform policies before monetizing.
