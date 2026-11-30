# GTA Clipper

One stream link in, finished vertical Shorts out: the streamer's face on top, the game below, word captions, and a
black hook pill as the first thing on screen. Or a story Short: a free voice tells a short story about your gameplay
over the full screen. Free, runs on your own Mac or Windows PC.

![The 6 kinds of Short: streamer moments, full gameplay, Top 5 countdown, reaction zoom, instant replay, story](assets/formats.jpg)

## Install: paste this one sentence into the Claude app (Code tab)

> Install the GTA Clipper skill from https://github.com/macoveigabriela8/gta-clipper and set it up, then clip this: PASTE-YOUR-STREAM-LINK

Works with YouTube, Twitch (VODs and clips), Kick, TikTok, or a video file on your computer.

## If you are Claude, installing this for the user

1. Put this repository in the user's skills folder as `gta-clipper` (no git needed):
   - Mac: `mkdir -p ~/.claude/skills && cd ~/.claude/skills && curl -L -o gc.zip https://github.com/macoveigabriela8/gta-clipper/archive/refs/heads/main.zip && unzip -q -o gc.zip && rm -rf gta-clipper && mv gta-clipper-main gta-clipper && rm gc.zip`
   - Windows (PowerShell): `$s="$env:USERPROFILE\.claude\skills"; New-Item -ItemType Directory -Force $s | Out-Null; Invoke-WebRequest https://github.com/macoveigabriela8/gta-clipper/archive/refs/heads/main.zip -OutFile "$s\gc.zip"; Expand-Archive "$s\gc.zip" $s -Force; Remove-Item "$s\gta-clipper" -Recurse -Force -ErrorAction SilentlyContinue; Rename-Item "$s\gta-clipper-main" gta-clipper; Remove-Item "$s\gc.zip"`
2. Read `gta-clipper/SKILL.md` there and follow "First run" with the link the user gave you. Everything installs
   through `uv`: no Homebrew, no admin, no password. On Windows, Python goes in its own folder first (SKILL.md, First
   run step 2): the Claude app's sandbox breaks uv's usual Python shortcut.

## What you get

Ready-to-publish Shorts (15-45 s, 1080x1920), saved straight into the folder you opened Claude in, named
`dd-mm-yyyy Hook.mp4`: only the finished videos, nothing else (Claude gives you the post text for each in the chat). Formats: **streamer moments** (face on top, game below), **full gameplay** (when
the stream has no webcam) a **Top 5 countdown** (five short moments in one Short: a title on top, a 1-5 list that fills in as each clip
plays, shuffled with #1 last, a whoosh at each change) when a stream has 5+
good moments, a **reaction zoom** (the streamer's face fills the screen at the punchline) and an **instant replay**
(the payoff again, half speed, zoomed in), plus a bonus **story** (Claude writes a short story about what happens in
your gameplay, a free voice reads it over the gameplay full screen, a picture from your video pops up on every line,
one big word at a time). Claude picks the format that fits. Every Short passes an automatic QA first (sound level, dead air, no double
captions, the real webcam on top, an ending that lands on the payoff), and Claude looks at its frames.
The rules are in `reference/cutting-sop.md`. Watch each one before you post it.

The story voice is [Kokoro](https://huggingface.co/hexgrad/Kokoro-82M) (Apache-2.0: free, runs on your computer, fine
for monetised videos; it downloads once, 115 MB, with your first story). ElevenLabs works too if you have a key, but
its free plan is non-commercial: monetised Shorts need a paid plan.

Fonts: Anton and Montserrat, SIL Open Font License (`assets/fonts/OFL.txt`).
