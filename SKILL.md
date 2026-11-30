---
name: gta-clipper
description: Turns one stream or gameplay link (YouTube, Twitch, Kick, TikTok) or a video file into finished vertical Shorts of its best moments, with the streamer's facecam on top, gameplay below, word-by-word captions and a black hook pill first; or into a story Short (a free narrator voice tells a short story over full-screen gameplay). Runs on the user's own Mac or Windows PC, free, no account or key. Use when someone wants to clip a stream, make GTA (or any game) Shorts from a link, says "clip this", or says "set up GTA Clipper".
---

# GTA Clipper

One link in, finished Shorts out. The heavy work (download, listening, facecam, edit) runs on the user's computer
through one script. Your job is the taste: which moments, where each starts and ends, and the hook.

**The command** (run it from the folder the user opened you in: the finished Shorts go there):
- Mac: `uv run --python 3.12 "<this skill's folder>/scripts/gc.py" <command>`
- Windows: `uv run --python "$HOME/GTAClipper/.python/cpython-3.12-windows-x86_64-none/python.exe" "<this skill's folder>/scripts/gc.py" <command>`
  (that Python comes from First run step 2; if the folder isn't there, use the `cpython-3.12.<n>-windows-x86_64-none`
  folder next to it)

Below written as `gc <command>`. This skill's folder is the one holding this SKILL.md (normally
`~/.claude/skills/gta-clipper`, on Windows `%USERPROFILE%\.claude\skills\gta-clipper`).

## How you talk to the user (read this first)

The user is usually not technical: someone who saw a video and pasted one sentence. Short, friendly sentences, like
texting a friend. They see only three kinds of lines:
- **before a step**: what happens and how long ("Getting everything ready, about 2 minutes, only the first time.");
- **after a step**: the result in a few words ("Ready." · "Found 7 good moments." · "Short 1 of 3 done.");
- **at the end**: where the Shorts are and what is in each one (step 9).

Never tell them about: commands, folders other than their Shorts folder, file types, Python, uv, installs that
needed a second try, your safety review of the code, QA checks, scores, fix rounds, loudness, frames, sheets, or paid
services and keys. If something went wrong and you fixed it, say nothing. Ask them only what only they can decide (how
many Shorts, a different link), in one plain sentence. The app folds command output away: what you write is all they see.

## First run (do it all, one go)

1. **uv** (it brings Python and every library; no admin, no password). Check `uv --version`. If missing:
   - Windows: `winget install --id astral-sh.uv -e --source winget` (Microsoft's own installer). Without winget:
     `powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"`
   - Mac: `curl -LsSf https://astral.sh/uv/install.sh | sh` (or `brew install uv` when Homebrew is there)
   If the app's safety check stops one way, use the other; only if both are stopped, ask the user to allow it.
   Until a new terminal opens, call uv by its full path: winget `$env:LOCALAPPDATA\Microsoft\WinGet\Links\uv.exe`,
   the script `$env:USERPROFILE\.local\bin\uv.exe` (Windows) or `~/.local/bin/uv` (Mac).
2. **Windows only, Python in its own folder**: `uv python install 3.12 --install-dir "$HOME/GTAClipper/.python" --no-bin --no-registry`
   (the Claude app on Windows runs in a sandbox that breaks uv's usual Python shortcut with "Missing expected target
   directory for Python minor version link"; a folder outside AppData avoids it). From now on use the Windows command
   above. Mac: nothing to do here.
3. `gc setup` — installs the libraries and downloads the speech model once (about 1-2 minutes). Wait for "Ready".
   Then SHOW the user the 6 kinds as a picture IN the chat, never as a link or a path: if you have a tool that shows a
   file to the user (in the Claude app: SendUserFile), send `assets/formats.jpg` with it; only without one, `gc formats`
   opens it on their screen. Under it, just this:
   "This is what I can make:
   1 Streamer moments: face on top, game below
   2 Full gameplay: when there's no webcam
   3 Top 5 countdown
   4 Reaction zoom: the face fills the screen at the punchline
   5 Instant replay: the payoff again in slow motion
   6 Story: a voice tells a short story over the gameplay
   I'll pick what fits your stream."
4. `gc get "<link or file>"` — downloads the video (long streams: the first 40 min; `--minutes 90` for more), listens
   to it and writes `scan/chunk_*.md` in a new project under `~/GTAClipper/projects/`.
5. Read `reference/cutting-sop.md` (the cutting rules and the QA), then every chunk file. Lines marked 🔥🔥 / 🔥
   are the loudest, wildest seconds. Find every moment worth a Short (below) and check each window with
   `gc look "<video>" --from 6:40 --to 7:16 --every 3` (read the contact sheet): you must SEE the setup and the
   payoff inside it.
6. **Always ask, even for one moment** (unless they already said how many, or "you choose"): list what you found,
   best first, one line each (time, length, the hook), then "I found N clippable moments. Make just the best one,
   or all N? Each takes about 10 seconds." With one: "I found 1 clippable moment: … Make it, or pick a different
   part?" **The format is your call, said inside that same question** (no extra step): the layout follows the
   webcam (found: face on top; none: full gameplay), and with 5+ decent moments add one Top 5 countdown: "I found
   7 moments. I'll make the best 3 as Shorts plus one Top 5 countdown. Go, or just the best one?" The user can
   still say "only the Top 5" or "full gameplay". Top 5 rules and its plan shape: `reference/cutting-sop.md` § 7.
   Per moment, one extra at most (say it in the same line, e.g. "#2 with a reaction zoom"): **reaction zoom**
   `"zoom": true` when the streamer's face IS the punchline (a scream, laugh or stunned stare right at the payoff;
   needs a webcam, never a hand-set `"cam"`; drop it if `zoom_sharp` warns or the face looks mushy) · **instant replay** `"replay": true` when
   the payoff is fast and visual (a crash, a fall, a shot; not a line of words). Both need `"payoff_at"`. § 8 / § 9.
   **Story** (format 6, see "The story" below): offer one when the user asks for it, or when the stream tells a clear
   story (a chase, a heist, a mission with a twist) but the streamer is quiet or has no webcam: "…plus one story Short:
   a voice tells what happened over the gameplay." You write it into the plan under `"story"`.
   Then write the chosen ones into the project's `plan.json` under `"moments"`:
   `{"a": 401, "b": 435, "hook": "He just paid 25K for this truck", "caption": "Never complain out loud #gtarp",
   "payoff": "the truck flips into the river", "payoff_at": 432.5}`
   (`a` / `b` / `payoff_at` in seconds of the video; end 1-3 s after the payoff). "You choose" = the best 3.
7. `gc make "<project folder>"` — renders them one by one (and the `"top5"` / `"story"`, when the plan has them)
   and runs the QA on each (below). Everything it writes stays in the project's work folder.
8. **QA, never skipped, and silent.** Fix every ✗ the make printed (the fix for each is in
   `reference/cutting-sop.md` § 6), then Read every `<name>_qa.jpg` it lists and do the eye check (§ 5): real
   webcam on top, no second set of captions, the last 4 frames land on the payoff. Make again until clean (two rounds
   at most; then drop that moment). None of this reaches the user; a dropped moment gets one plain line ("I left one
   out: its ending didn't land.").
9. `gc done "<project folder>"` — copies only the finished videos into the folder the user opened you in, named
   `dd-mm-yyyy Hook.mp4` (their Desktop's "GTA Shorts" folder when you were opened in their home folder), and opens
   that folder. A Short the checks flagged but your eye check cleared (a game button prompt read as a subtitle, say):
   `gc done --all`. Then end with this message, nothing more (the link is the "Link for the user" line it printed;
   the post text is its "post text" line; what is in each Short comes from its payoff):
   "Your 3 Shorts are ready, in the folder that just opened: [<that folder's name>](file:///…)
   1. **He was this close to winning 400K** (31 s): Kai spins out one turn before the finish.
      Post text: How did he fumble that #gta6 #kaicenat
   2. …
   Watch each one with the sound on before you post it."

**Times to say before each step** (one line each): setup "Getting everything ready, about 2 minutes, only the first
time." · get "Downloading and listening to the stream, about 1-3 minutes per 10 minutes of video (this one is N
min)." · make "Making N Shorts, about 15-30 seconds each." A story takes about 2 minutes (the first one also fetches
the free voice once). Add once: "You can click the running step to watch it live."

No link given? Ask for one: a YouTube video or VOD, a Twitch VOD or clip, or a video file on the computer.

## Picking a moment

- Keep it if someone with the sound off gets it in two seconds, and it has a setup and a payoff (the plan, then what
  really happened). End right after the payoff (the reaction, the explosion, the "no way").
- Window: start 3-6 s before the setup, end 1-3 s after the payoff. 15-45 s.
- **The payoff must be inside the link.** A short clip (a 30 s Twitch clip) often stops mid-scene where the viewer
  who cut it stopped. If the payoff isn't there, say so and ask for a longer link (the full stream or VOD); never
  hand over a Short whose ending doesn't land.
- Prefer moments where the streamer talks or reacts out loud: when only the game is heard, the captions stay empty
  and the Short loses the streamer (QA warns under 0.5 words a second).
- Never put a 🔇 silent stretch (listed in the notes) inside a window: start after it or end before it. Silence at
  the very start or end of a Short is trimmed for you; silence of 2 s or more in the middle makes the Short come
  back "needs a look" with the second it happens. Then move the window or split it into two moments and make it
  again. Don't hand over a Short with a silent middle.
- Drop it if it needs five minutes of context, has music or radio playing (claims), or is a menu or loading screen.
- A compilation (several streamers): each moment finds its own facecam; stay inside one clip.

## The hook (the black pill, on screen from the first frame, 3 s)

5-9 words. Say what's about to happen, never the payoff. Formulas that keep working:
- **He thought X…** — "He thought the van could swim"
- **Stakes** — "He just paid 25K for this truck"
- **Wait for it** — "Wait for the cop's reaction"
- **POV** — "POV: you trust your GTA RP friend"
- **Number** — "He tried this 47 times"
- **Question** — "Can a car actually float in GTA?"
Write it like you'd text a friend. No emoji, no hashtags in the hook.

## The story (format 6: a voice over full-screen gameplay)

You write a short, original story about what happens in this link (no scraping, no Reddit, nobody else's words),
from the chunk notes and what you SAW with `gc look`. 80-115 words, which comes out 25-40 s:
- **Hook first**: the words up to the first comma or full stop, 4-16 plain words that make people stay ("Nobody at
  this swamp pig farm would tell Jason where Donnie was.").
- **Payoff last**: the twist or punchline, and stop there ("He was what the pigs were eating.").
- Game characters and what happens in the game only: no real private people, nothing hateful, nothing sexual.
- Cut it into lines of 2-9 words; each line gets a picture: `"pic"` = the second of the video that shows what that
  line says (no gore, menus or loading screens). A line without `"pic"` keeps the one before.
- `"a"` = where 30-45 s of continuous, bright gameplay starts (a drive, a chase, a boat); it plays full screen under
  the voice, off the webcam.

`"story": {"a": 598, "caption": "He was there the whole time #gta6", "lines": [{"say": "Nobody at this swamp pig farm
would tell Jason where Donnie was.", "pic": 168}, {"say": "The owners just smiled", "pic": 196}, ...]}`

The voice is Kokoro (free, on the user's computer, allowed on monetised Shorts; a calm male narrator by default):
no key, no account, so never ask for one. `gc voices` saves samples of three voices; set `"voice": "af_heart"` (or
another) on the story to change it, and `"speed"` (1.3) if the pace check warns. ElevenLabs only when the user asks
for it by name: `"voice": "elevenlabs"` with their `ELEVENLABS_API_KEY` set; tell them its free plan doesn't allow
monetised use. Rules, QA and fixes:
`reference/cutting-sop.md` § 10. Eye check: `story_<hook>_qa.jpg` shows one frame per line (its picture and word).

## If something goes wrong

- `gc doctor` checks every piece. Setup problems: run `gc setup` again (it only fetches what's missing).
- The story voice's download failed (no internet, a cut connection) → `gc make` again: it fetches it once more and
  checks it before use.
- No facecam found → the Short uses the gameplay full height (that's fine). Wrong face picked → set
  `"facecam": false` on that moment, or give `"cam": {"x":..,"y":..,"w":..,"h":..}` in the video's pixels.
- Game subtitles or stream captions still showing under ours → `"drop_bottom": 0.25` on that moment (the share of
  the picture's height cut off the bottom; the tool finds most of them by itself). A black cutscene bar still at the
  top → `"drop_top": 0.12`.
- A link fails → `gc get` already tries five YouTube players, waits and tries again. Still failing: YouTube is
  rate-limiting this computer. Offer, in this order: a Twitch / Kick link of the same stream, trying again in a few
  minutes, or the video file. Optional paid backup for YouTube: if the user has an Apify token, save it as
  `"apify_token"` in `~/GTAClipper/settings.json` (never print it back) and run `gc get` again; it costs cents,
  capped at $1 a video.

## Honest notes for the user

Only clip streamers who are fine with it (many invite clippers), or add your own reaction or voice: platforms pay
less, or nothing, for re-uploads with nothing new in them. Footage you recorded yourself is always yours to post.
Views are never guaranteed.
