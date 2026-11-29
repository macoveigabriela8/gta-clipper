"""Format 6 · Story over gameplay: a voice tells a short story Claude wrote into plan.json ("story"), the link's
gameplay fills the whole screen (no webcam, no bars), a still from the same video pops in at the top on every line,
and one big word at a time sits under it, in sync with the voice. Rules and QA: reference/cutting-sop.md § 10.

Measured on the reference reel (25 s, 8.6M views on a 58.6K-subscriber channel), frame by frame and from its sound:
- 90 words in 24.4 s = 3.7 words a second; a word stays on screen 0.22 s (median; 0.12-0.44 s), one word at a time,
  as written (sentence case, punctuation kept), white, a heavy geometric font with a dark outline and drop shadow,
  centred at 57.5% of the height, about 650 px wide for "basically";
- a new picture every 1.2 s on average (20 in 24.6 s), switched on a word with a hard cut (no animation), inside a
  box 5.5-94.5% of the width by 8-48% of the height, most often 4:3 (89% x 37.5%), there from the first frame;
- the gameplay fills the whole screen, no game sound; a quiet stereo music bed about 13 dB under the voice;
- the hook is the first line (13 words, said in 3.5 s), the payoff the last (a number); the file ends 0.25 s later."""
from __future__ import annotations

import tempfile
import time
from functools import lru_cache
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from . import burned, facecam, qc, render, voice
from .frames import grab_frames, video_info
from .paths import FPS, H, HOOK_FONT, W, ffmpeg, log, run, save, seconds, setting, slug

CARD_X, CARD_Y, CARD_W, CARD_H = 60, 178, 960, 720    # 4:3, 5.6-94.4% of the width, 9.3-46.8% of the height
SHADOW = 28                                           # room for the card's soft shadow on every side
WORD_Y = 0.575                                        # the word's centre, share of the height
WORD_SIZE, WORD_MIN, WORD_STROKE, WORD_MAX_W, WORD_BAND = 140, 70, 8, 1000, 300
LEAD, TAIL = 0.05, 0.6        # the voice starts 0.05 s in; the Short ends 0.6 s after the last word
GAME_UNDER = 16.0             # the game's sound sits this many LU under the voice
VOICE_OVER = 10.0             # QA: the voice at least this much louder than the game
LENGTH_S = (20.0, 45.0)       # QA: the Short's length (aim 25-40 s)
HOOK_WORDS = (4, 16)          # QA: the hook (the story's words up to the first , . ! ? : ;)...
HOOK_BY = 4.5                 # ...is all said by this second
PACE = (2.8, 4.2)             # QA (warn): words a second (the reel: 3.7)
PIC_HOLD = (0.4, 4.0)         # QA: a picture stays at least / at most this long
END_AFTER = (0.2, 1.5)        # QA (warn): the Short ends this long after the last word
SYNC = (0.15, 0.35)           # QA: caption vs heard start, median / 90th percentile (seconds)
HEARD_MIN = 0.85              # QA: share of the story's words heard back
CARD_MATCH = 0.7              # QA: share of a card's pixels really on screen half-way through its line
EDGE_LINE = 0.85              # QA: a fixed straight line along 85%+ of the width / height = bars or padding...
LINE_SIDE = 6                 # ...with under half as many edges 6 px (at 540 wide) to one side of it
SUB_EXTRA = 0.06              # gameplay with subtitles: one more line of room (an objective line under 3 subtitle
                              # lines peeked in by half a line on a Clix stream)
CARD_KEEP = 0.85              # a picture never uses the bottom 15% of its still: subtitles and objectives sit there
SUB_EDGE = 0.01               # QA: no text row of the source reaches within 1% of the gameplay crop's bottom edge
CARD_ZOOM = 0.78              # a picture is the middle 78% of the biggest clear window: the action, not the corners
                              # (stream overlays, the minimap, a sponsor logo sit in the corners)


# ---------- the plan ----------

def parse(story: dict) -> list[dict]:
    """plan["story"]["lines"] -> [{"say", "pic" (seconds of the video)}]. A line with no "pic" keeps the picture
    before it; the first line must have one."""
    raw = story.get("lines")
    if not isinstance(raw, list) or not raw:
        raise ValueError('the story needs "lines": [{"say": "...", "pic": 412.5}, ...]')
    lines, last = [], None
    for n, item in enumerate(raw, 1):
        if isinstance(item, str):
            item = {"say": item}
        say = " ".join(str((item or {}).get("say") or "").split())
        if not say:
            raise ValueError(f'line {n} has no "say"')
        pic = item.get("pic")
        if pic is not None:
            try:
                last = seconds(pic)
            except (TypeError, ValueError):
                raise ValueError(f'line {n}: "pic" should be a second of the video, not {pic!r}') from None
        if last is None:
            raise ValueError('the first line needs a "pic" (a second of the video to show)')
        lines.append({"say": say, "pic": last, "own_pic": pic is not None})
    return lines


# ---------- pictures ----------

def _even(v: float) -> int:
    return max(2, int(v) // 2 * 2)


def card_crop(sw: int, sh: int, cam: dict | None, top: float = 0.0, keep: float = 1.0, zoom: float = CARD_ZOOM
              ) -> dict | None:
    """The middle `zoom` of the biggest 4:3 window of the source between `top` and `keep` (shares of its height:
    below a letterbox bar, above burned-in subtitles) that keeps clear of the webcam (with a 2% margin). None when
    none fits."""
    y0, y1 = sh * max(0.0, top), sh * min(1.0, keep)
    regions = [(0.0, y0, float(sw), y1)]
    if cam:
        mx, my = 0.02 * sw, 0.02 * sh
        cx0, cy0 = float(cam["x"]) - mx, float(cam["y"]) - my
        cx1, cy1 = float(cam["x"]) + float(cam["w"]) + mx, float(cam["y"]) + float(cam["h"]) + my
        regions = [(0.0, y0, max(0.0, cx0), y1), (min(float(sw), cx1), y0, float(sw), y1),
                   (0.0, y0, float(sw), min(y1, max(y0, cy0))), (0.0, max(y0, cy1), float(sw), y1)]
    aspect, best = CARD_W / CARD_H, None
    for rx0, ry0, rx1, ry1 in regions:
        w, h = rx1 - rx0, ry1 - ry0
        if w < 64 or h < 48:
            continue
        cw, ch = (h * aspect, h) if w / h > aspect else (w, w / aspect)
        if best is None or cw * ch > best[0]:
            best = (cw * ch, rx0 + (w - cw) / 2, ry0 + (h - ch) / 2, cw, ch)
    if best is None:
        return None
    _, x, y, cw, ch = best
    x, y, cw, ch = x + cw * (1 - zoom) / 2, y + ch * (1 - zoom) / 2, cw * zoom, ch * zoom
    cw, ch = _even(cw), _even(ch)
    return {"x": _even(min(max(0.0, x), sw - cw)), "y": _even(min(max(0.0, y), sh - ch)), "w": cw, "h": ch}


def overlap(box: dict | None, cam: dict | None) -> float:
    """Share of `box` covered by the webcam box (0 = clear)."""
    if not box or not cam:
        return 0.0
    ox = max(0.0, min(box["x"] + box["w"], cam["x"] + cam["w"]) - max(box["x"], cam["x"]))
    oy = max(0.0, min(box["y"] + box["h"], cam["y"] + cam["h"]) - max(box["y"], cam["y"]))
    return ox * oy / max(1.0, box["w"] * box["h"])


def card_png(img: Image.Image, crop: dict, out: Path) -> Path:
    """One picture card: the crop scaled to 960 x 720 on a transparent canvas with a soft shadow under it."""
    pic = img.crop((crop["x"], crop["y"], crop["x"] + crop["w"], crop["y"] + crop["h"]))
    pic = pic.convert("RGB").resize((CARD_W, CARD_H), Image.LANCZOS)
    canvas = Image.new("RGBA", (CARD_W + 2 * SHADOW, CARD_H + 2 * SHADOW), (0, 0, 0, 0))
    shade = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    ImageDraw.Draw(shade).rectangle([SHADOW, SHADOW + 8, SHADOW + CARD_W, SHADOW + CARD_H + 8], fill=(0, 0, 0, 150))
    canvas = Image.alpha_composite(canvas, shade.filter(ImageFilter.GaussianBlur(12)))
    canvas.paste(pic, (SHADOW, SHADOW))
    canvas.save(out)
    return Path(out)


# ---------- the gameplay area ----------

def area(video: Path, a: float, b: float, words: list[dict], cam: dict | None, src: dict, story: dict
         ) -> tuple[float, float, list[str], dict]:
    """(top, keep, notes, what was seen): the share of the source's height the full-screen gameplay may use, judged
    on the story's own narrow 9:16 crop (render._game_area judges the split layout's wider one, and its columns can
    miss a subtitle line this crop shows). Same rules and hand settings as render._game_area ("drop_bottom" /
    "drop_top"), plus one more line of room when subtitles were seen."""
    sw, sh = src["w"], src["h"]
    g = render.game_box(sw, sh, False, cam)
    seen = burned.look(video, a, b, g["x"] / sw, (g["x"] + g["w"]) / sw, words)
    subs, bars, notes = seen["subs"], seen["bars"], []
    hand_bottom = render._share(story.get("drop_bottom", setting("drop_bottom")), burned.MAX_CUT)
    if hand_bottom is not None:
        keep = 1.0 - hand_bottom
        if hand_bottom:
            notes.append(f"Cut the bottom {hand_bottom:.0%} of the game (set by hand).")
    else:
        keep = burned.keep_share(subs)
        if keep < 0.999:
            keep = round(max(1.0 - burned.MAX_CUT, keep - SUB_EXTRA), 3)
            notes.append(f"Cut the bottom {1 - keep:.0%} of the game: it carries subtitles or stream captions "
                         f"(seen in {subs['frames']} of {subs['of']} frames), so none of them shows.")
        if bars["bottom"] and 1.0 - bars["bottom"] < keep:
            keep = round(1.0 - bars["bottom"], 3)
            notes.append(f"Cut a black bar at the bottom ({bars['bottom']:.0%} of the height).")
    hand_top = render._share(story.get("drop_top", setting("drop_top")), burned.BAR_SHARE[1])
    top = hand_top if hand_top is not None else bars["top"]
    if top:
        notes.append(f"Cut the top {top:.0%} of the game" + (" (set by hand)." if hand_top is not None
                                                              else ", a cutscene's letterbox."))
    return top, keep, notes, seen


def cut_rows(video: Path, a: float, b: float, game: dict, src: dict, words: list[dict]) -> list[float]:
    """Seconds of the background window where a line of text in the source reaches the gameplay crop's bottom
    edge (cut through, or just above it): half a subtitle line peeking in. Read on the source at 960 px, where
    subtitles are big enough to be seen as text, inside the crop's columns."""
    from .frames import grab_frames
    sw, sh = src["w"], src["h"]
    edge = (game["y"] + game["h"]) / sh
    if edge >= 0.999:
        return []
    times = burned.sample_times(a, b, words)
    hit = []
    for t, f in zip(times, grab_frames(video, times, 960)):
        rows = burned.text_rows(f, game["x"] / sw, (game["x"] + game["w"]) / sw, top=max(0.3, edge - 0.25))
        if any(line and r0 < edge and r1 > edge - SUB_EDGE for r0, r1, _, line in rows):   # a line of words,
            hit.append(round(t - a, 1))                                     # not one bright piece (a lit hand)
    return hit if len(hit) >= 2 else []                                      # a subtitle stays 1.5 s+: 2 frames


# ---------- the word ----------

@lru_cache(maxsize=32)
def _word_font(size: int) -> ImageFont.FreeTypeFont:
    f = ImageFont.truetype(str(HOOK_FONT), size)
    try:
        f.set_variation_by_name("ExtraBold")
    except Exception:
        try:
            f.set_variation_by_axes([800])
        except Exception:
            pass
    return f


def word_png(text: str, out: Path) -> Path:
    """One word, white, dark outline, soft drop shadow, centred in a W x WORD_BAND strip (shrunk to fit)."""
    size = WORD_SIZE
    while size > WORD_MIN and _word_font(size).getlength(text) + 2 * WORD_STROKE > WORD_MAX_W:
        size -= 4
    f = _word_font(size)
    box = f.getbbox("x")
    y = WORD_BAND / 2 - (box[1] + box[3]) / 2               # the x-height centred in the strip
    x = W / 2
    shadow = Image.new("RGBA", (W, WORD_BAND), (0, 0, 0, 0))
    ImageDraw.Draw(shadow).text((x + 5, y + 8), text, font=f, fill=(0, 0, 0, 170), anchor="ma",
                                stroke_width=WORD_STROKE + 2, stroke_fill=(0, 0, 0, 170))
    ink = Image.new("RGBA", (W, WORD_BAND), (0, 0, 0, 0))
    ImageDraw.Draw(ink).text((x, y), text, font=f, fill=(255, 255, 255, 255), anchor="ma",
                             stroke_width=WORD_STROKE, stroke_fill=(12, 12, 12, 255))
    img = Image.alpha_composite(shadow.filter(ImageFilter.GaussianBlur(6)), ink)
    img.save(out, compress_level=3)
    return Path(out)


# ---------- timing ----------

def word_states(words: list[dict], length: float) -> list[tuple[float, float, int]]:
    """(t0, t1, word index): each word from its start to the next word's start (the first from 0, the last to the
    end), so exactly one word is on screen at every moment."""
    out = []
    for i, w in enumerate(words):
        t0 = 0.0 if i == 0 else float(w["start"])
        t1 = float(words[i + 1]["start"]) if i + 1 < len(words) else length
        if t1 > t0:
            out.append((t0, t1, i))
    return out


def line_states(words: list[dict], lines: list[dict], length: float) -> list[tuple[float, float, int]]:
    """(t0, t1, line index) of every line's picture: from its first word to the next line's first word."""
    starts = {}
    for w in words:
        starts.setdefault(w["line"], float(w["start"]))
    order = sorted(starts)
    out = []
    for k, li in enumerate(order):
        t0 = 0.0 if k == 0 else starts[li]
        t1 = starts[order[k + 1]] if k + 1 < len(order) else length
        if t1 > t0:
            out.append((t0, t1, li))
    return out


def holds(states: list[tuple[float, float, int]], lines: list[dict]) -> list[float]:
    """How long each picture stays on screen (lines that keep the picture before them add to its time)."""
    out: list[float] = []
    for t0, t1, li in states:
        if out and not lines[li]["own_pic"]:
            out[-1] += t1 - t0
        else:
            out.append(t1 - t0)
    return out


def _concat(states: list[tuple[float, float, Path]], length: float, work: Path, name: str) -> Path:
    """An ffmpeg concat list playing these PNGs at these times (frame-exact), a blank where nothing shows."""
    blank = work / "blank.png"
    if not blank.exists():
        Image.new("RGBA", (16, 16), (0, 0, 0, 0)).save(blank)
    q = lambda t: round(max(0.0, min(length, t)) * FPS)
    rows, cursor = [], 0
    for t0, t1, png in states:
        f0, f1 = max(q(t0), cursor), q(t1)
        if f1 <= f0:
            continue
        if f0 > cursor:
            rows.append((cursor, f0, blank))
        rows.append((f0, f1, png))
        cursor = f1
    rows.append((cursor, round(length * FPS) + FPS, rows[-1][2] if rows else blank))
    lines = ["ffconcat version 1.0"]
    for f0, f1, png in rows:
        lines += [f"file '{png.name}'", f"duration {(f1 - f0) / FPS:.6f}"]
    lines.append(f"file '{rows[-1][2].name}'")
    out = work / f"{name}.ffconcat"
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return out


# ---------- QA ----------

def _card_shows(mp4: Path, png: Path, at: float) -> float:
    """Share of the card's pixels that really show on the finished Short at `at` (0-1)."""
    card = np.asarray(Image.open(png).convert("RGBA"), dtype=float)[SHADOW:SHADOW + CARD_H, SHADOW:SHADOW + CARD_W]
    frame = grab_frames(mp4, [at], W)
    if not frame:
        return 0.0
    spot = np.asarray(frame[0].convert("RGB"), dtype=float)[CARD_Y:CARD_Y + CARD_H, CARD_X:CARD_X + CARD_W]
    if spot.shape[:2] != card.shape[:2]:
        return 0.0
    return float((np.abs(spot - card[..., :3]).mean(axis=2) < 40).mean())


def _proxy(mp4: Path, work: Path) -> Path:
    """A small copy of the Short, 4 frames a second, every frame a keyframe: the webcam finder reads ~80 frames,
    and seeking each one in the real file (keyframes seconds apart) took 54 s; in this copy it takes ~3 s."""
    out = Path(work) / "proxy.mp4"
    run([ffmpeg(), "-hide_banner", "-nostdin", "-v", "error", "-y", "-i", str(mp4), "-an", "-vf", "fps=4,scale=960:-2",
         "-c:v", "libx264", "-preset", "ultrafast", "-crf", "20", "-g", "1", str(out)])
    return out


def fixed_lines(frames) -> dict:
    """Straight lines that stay put across the frames of a finished Short, outside the card and the word (both sit
    at fixed places on purpose): a full-width one = a bar's or a blurred padding's edge, a full-height one = a
    pillarbox. Returns {"rows": [...], "cols": [...]} as shares of the height / width."""
    if not frames:
        return {"rows": [], "cols": []}
    vert, horz = facecam.fixed_edges(frames)
    h, w = horz.shape
    k = h / H
    busy = np.zeros(h, bool)
    busy[max(0, int((CARD_Y - SHADOW - 12) * k)):int((CARD_Y + CARD_H + SHADOW + 12) * k)] = True
    wy = WORD_Y * h
    busy[max(0, int(wy - WORD_BAND * k / 2)):int(wy + WORD_BAND * k / 2)] = True
    # a lone straight line, flat on at least one side (a bar, a blurred fill): dense texture (grass, a mesh) is
    # an edge everywhere, so its neighbouring rows are full of edges too and it doesn't count
    d = LINE_SIDE
    row_share, free = horz.mean(axis=1), ~busy
    col_share = vert[free].mean(axis=0) if free.any() else np.zeros(w)
    lone = lambda share, i: share[i] >= EDGE_LINE and min(share[max(0, i - d)], share[min(len(share) - 1, i + d)]) < 0.5
    rows = [y / h for y in range(2, h - 2) if not busy[y] and lone(row_share, y)]
    cols = [x / w for x in range(2, w - 2) if free.any() and lone(col_share, x)]
    return {"rows": rows, "cols": cols}


def hook_words(words: list[dict]) -> list[dict]:
    """The hook: the story's first words up to the first , . ! ? : ; (a clause, as in the reference: 13 words)."""
    out = []
    for w in words:
        out.append(w)
        if str(w["w"]).rstrip("\"')]").endswith((",", ".", "!", "?", ":", ";", "…")):
            break
    return out


def checks(mp4: Path, c: dict) -> list[dict]:
    """The story's own rules (levels in qc.RULES), on the finished Short and what made it."""
    out: list[dict] = []
    add = lambda cid, ok, say="": out.append(qc.result(cid, ok, say))
    words, lines, length = c["words"], c["lines"], float(c["length"])

    under = c.get("under")
    loud = c.get("voice_lufs") is not None and c["heard_share"] >= HEARD_MIN
    add("story_voice", loud and (under is None or under >= VOICE_OVER),
        "The voice is missing or unclear (only {:.0%} of the story heard back from the voice track).".format(
            c["heard_share"]) if not loud else
        f"The voice is only {under:.1f} LU louder than the game (want {VOICE_OVER:.0f}+): the game drowns it.")

    heard = voice.listen(mp4, c["work"])
    pick = voice.match([w["w"] for w in words], heard)
    got = [(float(w["start"]), heard[p]["start"]) for w, p in zip(words, pick) if p is not None]
    share = len(got) / max(1, len(words))
    off = sorted(abs(a - b) for a, b in got)
    med = off[len(off) // 2] if off else 9.0
    p90 = off[min(len(off) - 1, int(0.9 * len(off)))] if off else 9.0
    single = all(len(str(w["w"]).split()) == 1 for w in words)
    add("story_captions", share >= HEARD_MIN and med <= SYNC[0] and p90 <= SYNC[1] and single,
        f"The captions and the voice don't line up: {share:.0%} of the caption words heard back on the finished "
        f"Short (want {HEARD_MIN:.0%}+), each word {med:.2f} s off (median; want {SYNC[0]} s or less, 90% within "
        f"{SYNC[1]} s). Make it again; still off = rewrite the line it trips on (odd names or symbols).")
    c["heard_back"] = round(share, 3)
    c["sync"] = {"median": round(med, 3), "p90": round(p90, 3)}

    cam = c.get("cam")
    bad = []
    if overlap(c["game"], cam) > 0:
        bad.append(f"the gameplay crop covers {overlap(c['game'], cam):.0%} of it")
    if overlap(c["card"], cam) > 0:
        bad.append(f"the picture crop covers {overlap(c['card'], cam):.0%} of it")
    seen = facecam.detect(_proxy(mp4, c["work"]), 0.0, length)
    if seen:
        bad.append(f"a webcam-like face sits still at {seen['x']},{seen['y']} ({seen['w']}x{seen['h']}) in the Short")
    add("story_no_webcam", not bad,
        "The streamer's webcam shows: " + "; ".join(bad) + '. Give "cam" by hand on the story (the whole webcam) '
        "or pick another window.")

    g = c["game"]
    shape_ok = abs(g["w"] / g["h"] - W / H) <= 0.01 * W / H
    sharp_ok = g["w"] >= W / 3
    lines_found = fixed_lines(grab_frames(mp4, [float(t) for t in np.linspace(0.3, max(0.4, length - 0.3), 16)], 540))
    add("story_fills", shape_ok and sharp_ok and not lines_found["rows"] and not lines_found["cols"],
        "The gameplay doesn't fill the screen: " + "; ".join(x for x in (
            "" if shape_ok else f"the crop is {g['w']}x{g['h']}, not 9:16",
            "" if sharp_ok else f"only {g['w']} px of the source are blown up to {W} (a blurry mess)",
            "" if not lines_found["rows"] else
            f"a fixed straight line runs across the frame at {lines_found['rows'][0]:.0%} of the height (a bar or "
            "padding edge)",
            "" if not lines_found["cols"] else
            f"a fixed straight line runs down the frame at {lines_found['cols'][0]:.0%} of the width") if x) + ".")

    cut = c.get("cut_rows") or []
    add("story_no_subtitles", not cut,
        f"A line of the game's subtitles is cut through by the bottom of the gameplay (at {', '.join(map(str, cut[:4]))} "
        's of the Short): half a line peeks in. Set "drop_bottom" on the story (e.g. 0.3) or pick another "a".')

    add("story_length", LENGTH_S[0] <= length <= LENGTH_S[1],
        f"It's {length:.1f} s long: a story Short is {LENGTH_S[0]:.0f}-{LENGTH_S[1]:.0f} s (aim 25-40). "
        "Write fewer / more lines.")

    first = hook_words(words)
    n_hook = len(first)
    said_by = float(first[-1]["end"]) if first else 99.0
    add("story_hook", HOOK_WORDS[0] <= n_hook <= HOOK_WORDS[1] and said_by <= HOOK_BY,
        f'The hook ("{" ".join(w["w"] for w in first[:18])}") has {n_hook} words and is said by {said_by:.1f} s: '
        f"it should be {HOOK_WORDS[0]}-{HOOK_WORDS[1]} words up to the first comma or full stop, all said in the "
        f"first {HOOK_BY} s. Shorten it.")

    states = c["line_states"]
    kept = holds(states, lines)
    shows = {li: _card_shows(mp4, c["cards"][li], (t0 + t1) / 2) for t0, t1, li in states}
    pic_bad = []
    short = [f"line {li + 1} ({t1 - t0:.2f} s)" for t0, t1, li in states if t1 - t0 < PIC_HOLD[0]]
    if short:
        pic_bad.append("a picture flashes by too fast on " + ", ".join(short) +
                       f" (join it to the next line or give it more words; {PIC_HOLD[0]} s at least)")
    if kept and max(kept) > PIC_HOLD[1]:
        pic_bad.append(f"one picture stays {max(kept):.1f} s (a new one at least every {PIC_HOLD[1]:.0f} s: "
                       'split the line, give it a "pic")')
    hidden = [f"line {li + 1} ({s:.0%})" for li, s in shows.items() if s < CARD_MATCH]
    if hidden:
        pic_bad.append("the picture isn't clearly on screen for " + ", ".join(hidden))
    add("story_pictures", not pic_bad, "Pictures: " + "; ".join(pic_bad) + ".")

    tail = length - float(words[-1]["end"]) if words else 0.0
    add("story_end", END_AFTER[0] <= tail <= END_AFTER[1],
        f"It ends {tail:.1f} s after the last word (want {END_AFTER[0]}-{END_AFTER[1]} s): land on the payoff line.")

    span = float(words[-1]["end"]) - float(words[0]["start"]) if words else 1.0
    rate = len(words) / max(0.1, span)
    c["pace"] = round(rate, 2)
    add("story_pace", PACE[0] <= rate <= PACE[1],
        f"The voice says {rate:.1f} words a second (want {PACE[0]}-{PACE[1]}; the reference: 3.7). "
        'Set "speed" on the story (1.0-1.5).')
    return out


def qa_sheet(mp4: Path, out_jpg: Path, states: list[tuple[float, float, int]], words: list[dict], length: float
             ) -> Path:
    """One frame half-way through every line (its picture and a word of it), then the last 2 s."""
    from .sheets import sheet_at
    marks = {}
    for t0, t1, li in states:
        said = " ".join(w["w"] for w in words if w["line"] == li)
        marks[round((t0 + t1) / 2, 2)] = f"L{li + 1} {said[:22]}"
    for back in (2.0, 1.0, 0.1):
        marks.setdefault(round(max(0.0, length - back), 2), f"{length - back:.1f}s END")
    times = sorted(marks)
    return sheet_at(mp4, out_jpg, times, f"{mp4.stem} · QA: one frame per line, then the end",
                    lambda t: marks.get(round(t, 2), f"{t:.1f}s"), cols=6, width=216)


# ---------- the Short ----------

def build(video: Path, story: dict, words_src: list[dict], cam_for, out_dir: Path) -> dict:
    """Render one story Short from plan["story"] = {"a": second the gameplay starts, "lines": [{"say", "pic"}],
    "caption", "voice" (optional), "speed" (optional), "cam" / "facecam" / "drop_bottom" / "drop_top" (optional)}.
    cam_for(story, a, b) -> the webcam box (source pixels) or None. Writes story_<slug>.mp4 / .jpg / .txt / .json /
    _qa.jpg into out_dir."""
    video, out_dir = Path(video), Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    lines = parse(story)
    hook = lines[0]["say"]
    name = f"story_{slug(hook)}"
    mp4, jpg, txt, js = (out_dir / f"{name}{ext}" for ext in (".mp4", ".jpg", ".txt", ".json"))
    notes: list[str] = []
    result = {"mp4": str(mp4), "cover": str(jpg), "txt": str(txt), "ok": False, "notes": notes, "format": "story",
              "hook": hook, "caption": story.get("caption")}
    t_start = time.time()
    try:
        txt.write_text(render._post_text(hook, str(story.get("caption") or "")), encoding="utf-8")
        src = video_info(video)
        sw, sh = src["w"], src["h"]
        with tempfile.TemporaryDirectory(prefix="gtaclip-story-") as tmp:
            work = Path(tmp)
            # 1. the voice, and the time of every word in it
            toks = voice.tokens([ln["say"] for ln in lines])
            wav = work / "voice.wav"
            spoken = voice.speak(toks, story.get("voice"), wav, story.get("speed"))
            heard = voice.listen(wav, work)
            words, heard_share = voice.timings(toks, heard, spoken["spans"])
            for w in words:
                w["start"], w["end"] = round(w["start"] + LEAD, 3), round(w["end"] + LEAD, 3)
            length = round(float(words[-1]["end"]) + TAIL, 3)
            log(f"  voice: {spoken['engine']} {spoken['voice']}, {len(words)} words in {length:.1f} s")
            # 2. the gameplay under it: from "a", as long as the voice, off the webcam, bars and subtitles cut
            a = seconds(story.get("a", 0))
            if src["dur"] and a + length > src["dur"] - 0.1:
                a = max(0.0, src["dur"] - 0.1 - length)
                notes.append(f"The gameplay window ran past the video's end: it starts at {a:.1f} s instead.")
            b = a + length
            cam = cam_for(story, a, b)
            avoid = {k: float(cam[k]) for k in ("x", "y", "w", "h")} if cam else None
            top, keep, area_notes, _ = area(video, a, b, words_src, avoid, src, story)
            notes += area_notes
            game = render.game_box(sw, sh, False, avoid, keep, top)
            card = card_crop(sw, sh, avoid, top, min(keep, CARD_KEEP))
            if card is None:
                raise RuntimeError("no room for a picture beside the webcam: give \"cam\" by hand")
            # 3. the pictures (one per line) and the words (one at a time)
            cards, made = {}, {}
            for li, ln in enumerate(lines):
                t = round(ln["pic"], 2)
                if t not in made:
                    frame = grab_frames(video, [min(t, max(0.0, src["dur"] - 0.1))], sw)
                    if not frame:
                        raise RuntimeError(f"couldn't read the picture of line {li + 1} at {t:.1f} s")
                    made[t] = card_png(frame[0], card, work / f"card_{len(made):03d}.png")
                cards[li] = made[t]
            pngs = {}
            for i, w in enumerate(words):
                pngs.setdefault(w["w"], None)
            for n, text in enumerate(pngs):
                pngs[text] = word_png(text, work / f"word_{n:04d}.png")
            l_states = line_states(words, lines, length)
            w_states = word_states(words, length)
            card_list = _concat([(t0, t1, cards[li]) for t0, t1, li in l_states], length, work, "cards")
            word_list = _concat([(t0, t1, pngs[words[i]["w"]]) for t0, t1, i in w_states], length, work, "words")
            # 4. the sound: the voice on top, the game well under it
            v_lufs = voice.loudness_of(wav)
            g_lufs = None
            if src["has_audio"]:
                seg = work / "game.wav"
                run([ffmpeg(), "-hide_banner", "-nostdin", "-v", "error", "-y", "-ss", f"{a:.3f}", "-t", f"{length:.3f}",
                     "-i", str(video), "-vn", "-ac", "2", "-ar", "48000", str(seg)])
                g_lufs = voice.loudness_of(seg)
            v_gain = -16.0 - (v_lufs if v_lufs is not None else -16.0)
            g_gain = None if g_lufs is None else max(-45.0, min(12.0, (-16.0 - GAME_UNDER) - g_lufs))
            under = None if g_gain is None or v_lufs is None else round((v_lufs + v_gain) - (g_lufs + g_gain), 1)
            # 5. one render
            cmd = [ffmpeg(), "-hide_banner", "-nostdin", "-y", "-ss", f"{a:.3f}", "-t", f"{length:.3f}", "-i", str(video),
                   "-i", str(wav), "-f", "concat", "-safe", "0", "-i", str(card_list),
                   "-f", "concat", "-safe", "0", "-i", str(word_list)]
            wy = round(H * WORD_Y - WORD_BAND / 2)
            f = [f"[0:v]fps={FPS},crop={game['w']}:{game['h']}:{game['x']}:{game['y']},"
                 f"scale={W}:{H}:flags=bicubic,setsar=1[bg]",
                 "[2:v]format=rgba[cd]", f"[bg][cd]overlay={CARD_X - SHADOW}:{CARD_Y - SHADOW}:eof_action=pass[v1]",
                 "[3:v]format=rgba[wd]", f"[v1][wd]overlay=0:{wy}:eof_action=pass,format=yuv420p[vout]",
                 f"[1:a]aresample=48000,aformat=channel_layouts=stereo,volume={v_gain:.2f}dB,"
                 f"adelay={int(LEAD * 1000)}|{int(LEAD * 1000)},apad[vo]"]
            if g_gain is not None:
                f.append(f"[0:a]aresample=48000,aformat=channel_layouts=stereo,volume={g_gain:.2f}dB[ga]")
                f.append("[vo][ga]amerge=inputs=2,pan=stereo|c0=c0+c2|c1=c1+c3[mix]")
            else:
                f.append("[vo]anull[mix]")
            f.append(f"[mix]alimiter=limit=0.89:level=false,atrim=0:{length:.3f},afade=t=in:st=0:d=0.03,"
                     f"afade=t=out:st={max(0.0, length - 0.15):.3f}:d=0.15[aout]")
            cmd += ["-filter_complex", ";".join(f), "-map", "[vout]", "-map", "[aout]", "-t", f"{length:.3f}",
                    "-r", str(FPS), "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-g", str(2 * FPS),
                    "-pix_fmt", "yuv420p", "-profile:v", "high", "-c:a", "aac", "-b:a", "160k", "-ar", "48000", "-ac", "2",
                    "-movflags", "+faststart", str(mp4)]
            run(cmd)
            level = render._settle_loudness(mp4)
            if level:
                notes.append(level)
            render._cover(mp4, jpg, min(render.COVER_AT, length / 2))
            # 6. QA: every file check of a Short, then the story's own
            ok, _, measured, found = qc.check(mp4, length, setting("max_short_s"), {"story": True, "cam": False})
            ctx = {"words": words, "lines": lines, "length": length, "heard_share": heard_share,
                   "cut_rows": cut_rows(video, a, b, game, src, words_src),
                   "voice_lufs": v_lufs, "under": under, "work": work, "cam": avoid, "game": game, "card": card,
                   "line_states": l_states, "cards": cards}
            found += checks(mp4, ctx)
            ok = all(x["pass"] for x in found if x["level"] == "fail")
            notes += qc.notes_of(found)
            result.update(ok=ok, qa=found, seconds=length, lufs=measured.get("lufs"), a=round(a, 2), b=round(b, 2),
                          voice={k: spoken[k] for k in ("engine", "voice")}, under=under, pace=ctx.get("pace"),
                          sync=ctx.get("sync"), heard_back=ctx.get("heard_back"), cam=avoid, game=game, card=card,
                          words=[{k: w[k] for k in ("w", "start", "end", "line")} for w in words],
                          lines=[{"say": ln["say"], "pic": ln["pic"]} for ln in lines])
            result["qa_sheet"] = str(qa_sheet(mp4, out_dir / f"{name}_qa.jpg", l_states, words, length))
            passed = sum(1 for x in found if x["pass"])
            log(f"  {name}: {length:.1f} s, {measured.get('lufs')} LUFS · QA {passed}/{len(found)} checks passed · "
                f"{'ok' if ok else 'NEEDS A LOOK'} ({time.time() - t_start:.0f} s to make)")
    except Exception as e:
        notes.append(f"Couldn't make the story: {type(e).__name__}: {e}")
        for p in (mp4, jpg):
            if p.exists() and p.stat().st_size < 1000:
                p.unlink()
    save(js, result)
    return result
