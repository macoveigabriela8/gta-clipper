"""Top 5 countdown in the ranked-list look: one Short, five moments of one stream. The title sits on top for the whole
Short, the gameplay fills the box below it with the streamer's webcam as a rounded box in its top-right corner, and
the list 1-5 runs down the left: each label fills in when its clip plays (the one playing is lit yellow). The order
is shuffled, #1 always last. Every piece is an ordinary Short made by render.build_short, drawn with picture()
instead of the facecam band; the five are joined with one re-encode, a generated whoosh on each rank change,
levelled, then checked like any Short plus the countdown's own rules (reference/cutting-sop.md § 7)."""
from __future__ import annotations

import hashlib
import random
import re
import tempfile
import time
from collections import Counter
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

from . import edges, overlays, qc, render
from .frames import grab_frames, video_info
from .paths import FPS, H, W, ffmpeg, log, run, save, seconds, setting, slug

PIECE_S = (3.0, 10.0)       # every piece lasts this long
PAYOFF_AFTER = (0.3, 3.0)   # a piece ends this long after its payoff
APART_S = 1.0               # pieces never share seconds of the video: at least this gap between two
PILL_MATCH = 0.7            # share of a pill's pixels that must look like the pill on the finished Short (replay.py)
WHOOSH_UNDER = (8.0, 10.0)  # the whoosh at each rank change sits this many dB under the game (aim: the middle)
WHOOSH_RISE, WHOOSH_FALL = 0.15, 0.3   # it swells for 0.15 s, is loudest right on the cut, then dies in 0.3 s
HOOK_WORDS = (3, 8)         # the title: big on 1-2 lines
# judged on each piece's own render: every piece has its own cam crop and game crop
PER_PIECE = ("webcam", "cam_border", "game_clear", "one_clip", "no_black_bars")

# The layout on the 1080 x 1920 Short (x, y, w, h), measured on a 3.7M-view ranked-list Short.
GAME = (0, 432, 1080, 1056)            # the gameplay box; above it the title, below it a blurred copy of the game
CAM = (580, 432, 500, 404)             # the webcam: flush with the gameplay's top-right corner, left corners rounded
CAM_RADIUS = 36
BARS = (0, GAME[1], CAM[0], GAME[3])   # where a letterbox bar would show: the gameplay left of the webcam (QA)
TITLE_MID, TITLE_CAP, TITLE_MIN_CAP, TITLE_MAX_W = 240, 75, 44, 960   # 1-2 lines centred on y=240
TITLE_PITCH = 1.42                     # baseline to baseline, in capital heights (75 px capitals: 107 px)
LIST_X, LIST_TOP, LIST_PITCH = 88, GAME[1] + 30, 105   # row 1's capitals start 30 px into the gameplay: a letterbox
LIST_CAP, LIST_MIN_CAP = 46, 30        # bar above them stays in view for the QA (no_black_bars)
LABEL_GAP, CAM_GAP = 16, 24            # number to label; a label ends this far left of the webcam
CAPTION_MID = 1290                     # the word captions' centre, in the lower part of the gameplay
NUMBER_RGB = {1: (240, 84, 4), 2: (243, 252, 15), 3: (242, 86, 120), 4: (238, 1, 6), 5: (249, 251, 251)}
CYAN = (87, 251, 247, 255)             # the title's highlighted words (the game's name)
WHITE, LIT = overlays.WHITE, overlays.YELLOW
GAME_NAME = re.compile(r"\bGTA(?:\s+(?:VI|IV|V|6|5|4))?\b", re.I)   # highlighted when the plan names none
DRAWN_MIN = 100   # a list entry is on screen when its letters are this much brighter than their black outline (0-255)
LIT_BLUE = 110    # the lit label's letters are yellow: blue under this; a white one's: over 255 - LIT_BLUE


# ---------- the order ----------

def play_order(ranks: list[int], hook: str, given=None) -> list[int]:
    """The order the pieces play in: the plan's "order" when it gives one (checked by rank_once / one_last), else
    ranks 5-2 shuffled and #1 last. The shuffle is seeded by the hook, so every computer makes the same Short."""
    if given:
        try:
            return [int(r) for r in given]
        except (TypeError, ValueError):
            pass
    rest = sorted((r for r in ranks if r != 1), reverse=True)
    rng = random.Random(int(hashlib.sha1(hook.encode("utf-8")).hexdigest()[:8], 16))
    for _ in range(20):                                    # a shuffle that lands on 5, 4, 3, 2 again isn't one
        rng.shuffle(rest)
        if len(rest) < 2 or rest != sorted(rest, reverse=True):
            break
    return rest + [r for r in ranks if r == 1]


# ---------- the picture ----------

def _anton(cap: int):
    """Anton (the caption font) at the size whose capitals are `cap` px tall."""
    size = max(8, round(cap / 0.735))
    for _ in range(6):
        box = overlays.caption_font(size).getbbox("H")
        got = box[3] - box[1]
        if got == cap:
            break
        size += 1 if got < cap else -1
    return overlays.caption_font(size)


def _ink(runs: list[tuple[str, tuple]], cap: int, stroke: int) -> dict:
    """One line of text (runs of (text, colour) side by side) with a black outline and a soft drop shadow, on a
    transparent image just big enough. {"img", "dx": text's left edge in it, "dy": the capitals' top in it,
    "fill" / "ring": the letters' own pixels and their outline's (for the QA), "w": the text's width}."""
    font = _anton(cap)
    space = font.getlength(" ")
    width = sum(font.getlength(t) for t, _ in runs) + space * (len(runs) - 1)
    top = font.getbbox("H")[1]
    pad = stroke + 16
    size = (int(width) + 2 * pad, int(cap * 1.5) + 2 * pad)
    xs, x = [], pad
    for t, _ in runs:
        xs.append(x)
        x += font.getlength(t) + space
    shadow, solid, fill = (Image.new("RGBA", size, (0, 0, 0, 0)) for _ in range(3))
    sd, kd, fd = ImageDraw.Draw(shadow), ImageDraw.Draw(solid), ImageDraw.Draw(fill)
    for (t, colour), xx in zip(runs, xs):
        sd.text((xx + 3, pad - top + 5), t, font=font, fill=(0, 0, 0, 170), stroke_width=stroke,
                stroke_fill=(0, 0, 0, 170))
        kd.text((xx, pad - top), t, font=font, fill=(0, 0, 0, 255), stroke_width=stroke, stroke_fill=(0, 0, 0, 255))
        fd.text((xx, pad - top), t, font=font, fill=tuple(colour[:3]) + (255,))
    img = Image.alpha_composite(Image.alpha_composite(shadow.filter(ImageFilter.GaussianBlur(4)), solid), fill)
    fa, sa = np.asarray(fill)[..., 3], np.asarray(solid)[..., 3]
    return {"img": img, "dx": pad, "dy": pad, "w": width, "fill": fa > 250, "ring": (sa > 250) & (fa < 5)}


def _title_runs(hook: str, highlight: str = "") -> tuple[list[list[tuple[str, tuple]]], int]:
    """The hook in capitals on 1 line, else 2 balanced lines, as big as fits (capitals TITLE_CAP px at most); the
    plan's "highlight" words (else the game's name, e.g. GTA 6) in cyan. Returns (lines of runs, capital height)."""
    text = " ".join(str(hook).split()).upper()
    words = text.split() or [" "]
    want = " ".join(str(highlight).split()).upper()
    span = (text.find(want), text.find(want) + len(want)) if want and want in text else None
    if span is None:
        m = GAME_NAME.search(text)
        span = m.span() if m else (-1, -1)
    runs, at = [], 0
    for w in words:                                         # a word is cyan when it sits inside the highlight
        start = text.find(w, at)
        at = start + len(w)
        runs.append((w, CYAN if span[0] <= start and at <= span[1] else WHITE))
    for cap in range(TITLE_CAP, TITLE_MIN_CAP - 1, -1):
        font = _anton(cap)
        width = lambda rs: font.getlength(" ".join(w for w, _ in rs))
        if width(runs) <= TITLE_MAX_W:
            return [runs], cap
        best = min(((max(width(runs[:i]), width(runs[i:])), i) for i in range(1, len(runs))), default=None)
        if best and best[0] <= TITLE_MAX_W:
            return [runs[:best[1]], runs[best[1]:]], cap
    i = max(1, len(runs) // 2)
    return [runs[:i], runs[i:]] if len(runs) > 1 else [runs], TITLE_MIN_CAP


def _label_cap(labels: list[str], room: float) -> int:
    """One capital height for every label: the biggest (LIST_CAP at most) at which they all fit `room` px."""
    for cap in range(LIST_CAP, LIST_MIN_CAP - 1, -1):
        font = _anton(cap)
        if all(font.getlength(l) <= room for l in labels):
            return cap
    return LIST_MIN_CAP


def list_layout(hook: str, labels: dict[int, str], highlight: str = "") -> dict:
    """Every element of the overlay, drawn once, each as {"img", "x", "y", "fill", "ring"} (its place on the Short):
    "title" (its lines), "numbers" {rank: element} and "labels" {rank: {"on": white, "lit": yellow}}, plus "full"
    (the label size before any shrinking) and "label_cap"."""
    out: dict = {"title": [], "numbers": {}, "labels": {}}
    lines, cap = _title_runs(hook, highlight)
    pitch = round(cap * TITLE_PITCH)
    first = TITLE_MID - (cap + pitch * (len(lines) - 1)) / 2           # the block's capitals centred on TITLE_MID
    for i, runs in enumerate(lines):
        el = _ink(runs, cap, max(2, cap // 18))
        out["title"].append(dict(el, x=round((W - el["w"]) / 2 - el["dx"]), y=round(first + i * pitch - el["dy"])))
    num_w = max(_anton(LIST_CAP).getlength(f"{r}.") for r in NUMBER_RGB)
    label_x = LIST_X + num_w + LABEL_GAP
    room = CAM[0] - CAM_GAP - label_x
    names = {r: " ".join(str(l).split()).upper() for r, l in labels.items()}
    lcap = _label_cap(list(names.values()), room)
    out["label_cap"], out["room"] = lcap, room
    for r in sorted(NUMBER_RGB):
        top = LIST_TOP + (r - 1) * LIST_PITCH
        el = _ink([(f"{r}.", NUMBER_RGB[r])], LIST_CAP, 3)
        out["numbers"][r] = dict(el, x=round(LIST_X - el["dx"]), y=round(top - el["dy"]))
        if r not in names:
            continue
        c = lcap
        while c > 12 and _anton(c).getlength(names[r]) > room:     # still too long at the smallest size: its own
            c -= 1
        y = top + (LIST_CAP - c) / 2                                  # centred on the number's capitals
        kinds = {"on": _ink([(names[r], WHITE)], c, 3), "lit": _ink([(names[r], LIT)], c, 3)}
        out["labels"][r] = {k: dict(e, x=round(label_x - e["dx"]), y=round(y - e["dy"])) for k, e in kinds.items()}
    return out


def overlay_png(els: dict, played: list[int], playing: int, out: Path) -> Path:
    """The whole overlay for one piece: the title, the numbers 1-5, the labels of the ranks already played (white)
    and the one playing now (lit), as a 1080 x 1920 transparent PNG."""
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    parts = list(els["title"]) + list(els["numbers"].values())
    parts += [els["labels"][r]["on"] for r in played if r in els["labels"]]
    if playing in els["labels"]:
        parts.append(els["labels"][playing]["lit"])
    for e in parts:
        img.alpha_composite(e["img"], (max(0, e["x"]), max(0, e["y"])))
    out = Path(out)
    img.save(out, compress_level=3)
    return out


def _corner_mask(w: int, h: int, r: int) -> str:
    """geq alpha for a box whose two LEFT corners are rounded (radius r, smooth edge); the right ones meet the edge."""
    tl = f"255*clip({r}+0.5-hypot({r}-X-0.5,{r}-Y-0.5),0,1)"
    bl = f"255*clip({r}+0.5-hypot({r}-X-0.5,Y+0.5-{h - r}),0,1)"
    return f"if(lt(X,{r})*lt(Y,{r}),{tl},if(lt(X,{r})*gte(Y,{h - r}),{bl},255))"


def picture(sw: int, sh: int, cam: dict | None, cam_raw: dict | None, cap_input: int | None, over_input: int,
            layout: dict, keep: float = 1.0, top: float = 0.0) -> list[str]:
    """The filter chains for one piece (render._graph's picture part): a blurred, darkened copy of the gameplay fills
    the frame, the gameplay sits in its box, the webcam in its rounded box, then the captions and the overlay."""
    gx, gy, gw, gh = (int(v) for v in layout["game"])
    g = render.game_box(sw, sh, bool(cam), cam_raw, keep, top, size=(gw, gh))
    crop = f"crop={g['w']}:{g['h']}:{g['x']}:{g['y']}"
    f = [f"[0:v]fps={FPS},split={3 if cam else 2}[pg][pb]" + ("[pc]" if cam else ""),
         f"[pb]{crop},scale=270:480:force_original_aspect_ratio=increase,crop=270:480,boxblur=10:2,"
         f"scale={W}:{H}:flags=bicubic,eq=brightness=-0.10:saturation=0.85,setsar=1[pbg]",
         f"[pg]{crop},scale={gw}:{gh}:flags=bicubic,setsar=1[pgame]",
         f"[pbg][pgame]overlay={gx}:{gy}[pbase]"]
    last = "pbase"
    if cam:
        cx, cy, cw, ch = (int(v) for v in layout["cam"])
        mask = _corner_mask(cw, ch, int(layout.get("radius", CAM_RADIUS)))
        f.append(f"[pc]crop={cam['w']}:{cam['h']}:{cam['x']}:{cam['y']},scale={cw}:{ch}:flags=bicubic,setsar=1,"
                 f"format=yuva420p,geq=lum='lum(X,Y)':cb='cb(X,Y)':cr='cr(X,Y)':a='{mask}'[pcam]")
        f.append(f"[{last}][pcam]overlay={cx}:{cy}[pwcam]")
        last = "pwcam"
    if cap_input is not None:
        cap_y = int(layout.get("caption_mid", CAPTION_MID)) - overlays.CAP_BAND_H // 2
        f.append(f"[{cap_input}:v]format=rgba[pcap]")
        f.append(f"[{last}][pcap]overlay=0:{cap_y}:eof_action=pass[pwcap]")
        last = "pwcap"
    f.append(f"[{over_input}:v]format=rgba[pover]")
    f.append(f"[{last}][pover]overlay=0:0,format=yuv420p[vout]")
    return f


# ---------- sound and joining ----------

def whoosh_track(cuts: list[float], length: float, out: Path, gain_db: float = 0.0) -> Path:
    """One sound track holding a whoosh on every cut, generated here (noise shaped into a quick swell and
    band-limited so it reads as rushing air), so there's no sound file to license."""
    swells = "+".join(
        f"between(t,{c - WHOOSH_RISE:.3f},{c + WHOOSH_FALL:.3f})*pow(if(lt(t,{c:.3f}),"
        f"(t-{c - WHOOSH_RISE:.3f})/{WHOOSH_RISE},({c + WHOOSH_FALL:.3f}-t)/{WHOOSH_FALL}),2)" for c in cuts) or "0"
    run([ffmpeg(), "-hide_banner", "-nostdin", "-v", "error", "-y", "-f", "lavfi", "-i",
         f"aevalsrc='(2*random(0)-1)*({swells})':s=48000:d={length:.3f}",
         "-af", f"highpass=f=250,lowpass=f=4500,volume={gain_db:.2f}dB", "-ac", "2", "-ar", "48000", str(out)])
    return out


def _join(pieces: list[Path], out: Path, whoosh: Path | None = None) -> None:
    """The finished pieces back to back (hard cuts), one re-encode with the same settings as a normal Short.
    The whoosh track is added on top as is (amerge + pan: a plain sum, no level change to the game)."""
    cmd = [ffmpeg(), "-hide_banner", "-nostdin", "-y"]
    for p in pieces:
        cmd += ["-i", str(p)]
    n = len(pieces)
    graph = "".join(f"[{i}:v][{i}:a]" for i in range(n)) + f"concat=n={n}:v=1:a=1[v][a]"
    if whoosh:
        cmd += ["-i", str(whoosh)]
        graph = (graph.replace("[v][a]", "[v][game]") +
                 f";[game][{n}:a]amerge=inputs=2,pan=stereo|c0=c0+c2|c1=c1+c3[a]")
    cmd += ["-filter_complex", graph, "-map", "[v]", "-map", "[a]", "-r", str(FPS), "-c:v", "libx264",
            "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p", "-profile:v", "high", "-c:a", "aac",
            "-b:a", "160k", "-ar", "48000", "-ac", "2", "-movflags", "+faststart", str(out)]
    run(cmd)


# ---------- the checks ----------

def _pill_shows(mp4: Path, piece: dict, work: Path) -> float:
    """How much of a pill is really on screen half-way through a piece (0-1): the pill drawn again and laid over the
    same spot of the finished frame, pixel by pixel (the instant replay's REPLAY pill, replay.py)."""
    png, x, y = overlays.hook_png(piece["text"], work / f"check_{piece['rank']}.png")
    pill = np.asarray(Image.open(png).convert("RGBA"), dtype=float)
    frame = grab_frames(mp4, [(piece["t0"] + piece["t1"]) / 2], 1080)
    if not frame:
        return 0.0
    spot = np.asarray(frame[0].convert("RGB"), dtype=float)[y:y + pill.shape[0], x:x + pill.shape[1]]
    if spot.shape[:2] != pill.shape[:2]:
        return 0.0
    solid = pill[..., 3] > 200
    close = np.abs(spot - pill[..., :3]).mean(axis=2) < 60
    return float(close[solid].mean()) if solid.any() else 0.0


def ink_on(frame: np.ndarray, el: dict) -> tuple[float, float]:
    """Is this list entry drawn on the frame (RGB, 1080 wide)? (how much brighter its letters are than their black
    outline, 0-255: ~240 when drawn, near 0 over bare gameplay; the letters' mean blue: ~10 yellow, ~250 white)."""
    x, y = el["x"], el["y"]
    fill, ring = el["fill"], el["ring"]
    spot = frame[max(0, y):y + fill.shape[0], max(0, x):x + fill.shape[1]].astype(float)
    if spot.shape[:2] != fill.shape or not fill.any() or not ring.any():
        return 0.0, 0.0
    bright = spot.max(axis=2)
    return float(bright[fill].mean() - bright[ring].mean()), float(spot[..., 2][fill].mean())


def list_states(frame: np.ndarray, els: dict) -> dict:
    """What the list shows on one frame: {"numbers": [ranks drawn], "labels": {rank: "lit" | "on" | "off"}}."""
    nums = [r for r, e in els["numbers"].items() if ink_on(frame, e)[0] >= DRAWN_MIN]
    labels = {}
    for r, kinds in els["labels"].items():
        drawn, blue = ink_on(frame, kinds["on"])
        labels[r] = "off" if drawn < DRAWN_MIN else "lit" if blue < LIT_BLUE else \
            "on" if blue > 255 - LIT_BLUE else "?"
    return {"numbers": nums, "labels": labels}


def list_problems(seen: list[dict], order: list[int]) -> tuple[list[str], list[str]]:
    """(list_visible problems, list_lit problems) from what the list showed half-way through each piece (in play
    order): all five numbers always; the playing rank lit, the ones played before white, the rest still empty."""
    hidden, wrong = [], []
    for k, (s, rank) in enumerate(zip(seen, order)):
        missing = sorted(set(NUMBER_RGB) - set(s["numbers"]))
        if missing:
            hidden.append(f"#{rank}'s clip (no {', '.join(f'{m}.' for m in missing)})")
        for r, state in sorted(s["labels"].items()):
            want = "lit" if r == rank else "on" if r in order[:k] else "off"
            if state != want:
                word = {"lit": "lit", "on": "filled in", "off": "empty", "?": "unclear"}
                wrong.append(f"during #{rank}'s clip label {r} is {word[state]} (should be {word[want]})")
    return hidden, wrong


def checks(items: list[dict], pieces: list[dict], words: list[dict], hook: str, total: float,
           mp4: Path, work: Path, whoosh: dict | None = None, els: dict | None = None) -> list[dict]:
    """The countdown's own rules (levels in qc.RULES). `pieces` are in play order."""
    out: list[dict] = []
    add = lambda cid, ok, say="": out.append(qc.result(cid, ok, say))

    ranks = sorted(int(i.get("rank", 0)) for i in items)
    add("ranks", ranks == [1, 2, 3, 4, 5],
        f"The ranks are {ranks}: a Top 5 needs exactly 5, 4, 3, 2 and 1, each once.")
    order = [p["rank"] for p in pieces]
    count = Counter(order)
    twice = sorted(r for r, n in count.items() if n > 1)
    never = sorted(r for r in (1, 2, 3, 4, 5) if r not in count)
    add("rank_once", not twice and not never,
        f"The clips play as {', '.join(f'#{r}' for r in order)}: " +
        "; ".join(x for x in (f"{', '.join(f'#{r}' for r in twice)} twice" if twice else "",
                              f"{', '.join(f'#{r}' for r in never)} never" if never else "") if x) +
        '. Each rank plays exactly once: fix "order" (or the ranks) in the plan.')
    add("one_last", bool(order) and order[-1] == 1,
        f"#1 must play last, but the clips play as {', '.join(f'#{r}' for r in order)}. Put 1 at the end of "
        '"order" (or leave "order" out: the tool shuffles 5-2 and plays #1 last).')

    bad = [f"#{p['rank']} is {p['b'] - p['a']:.1f} s" for p in pieces
           if not PIECE_S[0] <= p["b"] - p["a"] <= PIECE_S[1]]
    add("item_length", not bad, "; ".join(bad) + f" (each piece {PIECE_S[0]:.0f}-{PIECE_S[1]:.0f} s).")

    by_time = sorted(pieces, key=lambda p: p["a"])
    close = [f"#{p['rank']} and #{q['rank']}" for p, q in zip(by_time, by_time[1:]) if q["a"] - p["b"] < APART_S]
    add("items_apart", not close,
        "These pieces share seconds of the video (or sit under 1 s apart): " + ", ".join(close) +
        ". Each piece must be its own moment.")

    pay_bad = []
    for p in pieces:
        try:
            pay = seconds(p["payoff_at"])
        except (KeyError, TypeError, ValueError):
            pay_bad.append(f"#{p['rank']} has no payoff_at")
            continue
        if not p["a"] < pay < p["b"]:
            pay_bad.append(f"#{p['rank']}'s payoff ({pay:.1f} s) is outside it ({p['a']:.1f}-{p['b']:.1f})")
        elif not PAYOFF_AFTER[0] <= p["b"] - pay <= PAYOFF_AFTER[1]:
            pay_bad.append(f"#{p['rank']} ends {p['b'] - pay:.1f} s after its payoff")
    add("item_payoff", not pay_bad,
        "; ".join(pay_bad) + f" (end each piece {PAYOFF_AFTER[0]}-{PAYOFF_AFTER[1]:.0f} s after its payoff).")

    if els is not None:                                  # half-way through each piece, read the list off the frame
        frames = grab_frames(mp4, [(p["t0"] + p["t1"]) / 2 for p in pieces], W)
        seen = [list_states(np.asarray(f.convert("RGB")), els) for f in frames]
        hidden, wrong = (list_problems(seen, order) if len(seen) == len(pieces)
                         else (["the frames couldn't be read"], []))
        add("list_visible", not hidden,
            "The list 1-5 isn't fully on screen in " + ", ".join(hidden) + ". Look at the QA sheet; usually a "
            "broken render: make it again.")
        add("list_lit", not wrong, "The list shows the wrong labels: " + "; ".join(wrong) + ". Look at the QA sheet.")

    max_s = float(setting("max_short_s") or 59)
    add("total_length", total <= max_s + 0.01,
        f"It's {total:.1f} s: over {max_s:.0f} s is too long for YouTube Shorts. Shorten a piece.")

    wordy = [f"#{p['rank']} \"{p['label']}\"" for p in pieces if not 2 <= len(str(p["label"]).split()) <= 4]
    if els is not None and els["label_cap"] < LIST_CAP:
        wordy.append(f"the longest is too wide for the list, so every label shrank to "
                     f"{els['label_cap'] / LIST_CAP:.0%}")
    add("labels", not wordy, "Labels should be 2-4 short words (about 14 letters at most): " + ", ".join(wordy) + ".")

    cut = []
    for p in pieces:                                   # the same rule the edge snap uses (edges.py)
        hit = next((w for w in edges.cut_words(words, p["a"], p["b"]) if w is not None), None)
        if hit is not None:
            cut.append(f"#{p['rank']} (\"{hit.strip()}\")")
    add("item_edges", not cut, "A word is cut in half at the edge of " + ", ".join(cut) + ".")

    if whoosh is not None:
        under, n = whoosh.get("under"), whoosh.get("n", 0)
        good = n == len(pieces) - 1 and under is not None and WHOOSH_UNDER[0] <= under <= WHOOSH_UNDER[1]
        add("whoosh", good,
            "No whoosh in the mix." if under is None else
            f"{n} whooshes for {len(pieces) - 1} rank changes, {under:.1f} dB under the game "
            f"(want one per change, {WHOOSH_UNDER[0]:.0f}-{WHOOSH_UNDER[1]:.0f} dB under).")

    add("hook", qc.plain_hook(hook, HOOK_WORDS),
        f'The title "{hook}" should be {HOOK_WORDS[0]}-{HOOK_WORDS[1]} plain words (no emoji, no hashtags).')
    return out


def qa_sheet(mp4: Path, out_jpg: Path, pieces: list[dict]) -> Path:
    """One column per clip in play order. Rows: its first frame, the middle (the list read by the QA), its last."""
    from .sheets import sheet_at
    marks = {}
    for row, (word, at) in enumerate((("first", lambda p: p["t0"] + 0.1), ("mid", lambda p: (p["t0"] + p["t1"]) / 2),
                                      ("last", lambda p: p["t1"] - 0.15))):
        for p in pieces:
            marks[round(at(p), 2)] = f"#{p['rank']} {word} (src {p['a'] + at(p) - p['t0']:.1f})"
    return sheet_at(mp4, out_jpg, list(marks), f"{mp4.stem} · QA: first, middle and last frame of each clip",
                    lambda t: marks.get(round(t, 2), f"{t:.1f}s"), cols=len(pieces), width=216)


# ---------- making it ----------

def build(video: Path, plan: dict, words: list[dict], cam_for, out_dir: Path) -> dict:
    """Render plan["top5"] = {"hook", "caption", "items": [{"rank", "a", "b", "label", "payoff_at", ...}],
    optional "order" (e.g. [4, 5, 3, 2, 1]) and "highlight" (the title's cyan words)}. cam_for(item, a, b) -> facecam
    box or None. Writes top5_<slug>.mp4 / .jpg / .txt / .json / _qa.jpg."""
    video, out_dir = Path(video), Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    hook = " ".join(str(plan.get("hook") or "").split())
    caption = str(plan.get("caption") or "").strip()
    items = [i for i in plan.get("items") or [] if isinstance(i, dict)]
    name = f"top5_{slug(hook or 'countdown')}"
    mp4, jpg, txt, js = (out_dir / f"{name}{ext}" for ext in (".mp4", ".jpg", ".txt", ".json"))
    notes: list[str] = []
    result = {"mp4": str(mp4), "cover": str(jpg), "txt": str(txt), "ok": False, "notes": notes, "format": "top5"}
    t_start = time.time()
    try:
        txt.write_text(render._post_text(hook, caption), encoding="utf-8")
        src = video_info(video)
        by_rank = {int(i.get("rank", 0)): i for i in items}
        order = play_order(list(by_rank), hook, plan.get("order"))
        els = list_layout(hook, {r: i.get("label", "") for r, i in by_rank.items()}, str(plan.get("highlight") or ""))
        log(f"  play order: {', '.join(f'#{r}' for r in order)}"
            "  (each piece prints its own quick check; only the joined Top 5's QA counts)")
        pieces: list[dict] = []
        with tempfile.TemporaryDirectory(prefix="gtaclip-top5-") as tmp:
            work, t = Path(tmp), 0.0
            for k, rank in enumerate(order):
                it = by_rank.get(rank)
                if it is None:
                    notes.append(f'"order" names #{rank}, but no item has that rank: skipped.')
                    continue
                a, b = seconds(it["a"]), seconds(it["b"])
                cam = cam_for(it, a, b)
                png = overlay_png(els, [r for r in order[:k] if r != rank], rank, work / f"over_{k}.png")
                layout = {"png": str(png), "game": GAME, "cam": CAM, "bars": BARS, "radius": CAM_RADIUS,
                          "caption_mid": CAPTION_MID}
                made = render.build_short(video, a, b, str(it.get("label", "")), "", words, cam, work,
                                          f"rank{rank}_{k}", moment={**it, "layout": layout})
                if not Path(made["mp4"]).exists():
                    raise RuntimeError(f"#{rank} couldn't be made: " + " ".join(made.get("notes") or []))
                notes += [f"#{rank}: {x}" for x in made.get("notes") or [] if not x.startswith(("✗", "!"))]
                # the webcam and one_clip are judged per piece: each piece has its own cam crop, so across the joined
                # Short the box "changes background" (and jumps) at every rank change even when it's the right face
                own = {c["check"]: c for c in made.get("qa") or [] if c["check"] in PER_PIECE}
                d = video_info(Path(made["mp4"]))["dur"]
                pieces.append({"rank": rank, "label": str(it.get("label", "")), "payoff_at": it.get("payoff_at"),
                               "a": float(made.get("a", a)), "b": float(made.get("b", b)), "t0": t, "t1": t + d,
                               "mp4": made["mp4"], "own": own,
                               "cam": render.fit_cam(cam, src["w"], src["h"]) is not None})
                t += d
            # the whoosh: measured against the pieces' own loudness, then set WHOOSH_UNDER's middle below it
            heard = [x for x in (render._loudness_of(Path(p["mp4"]))[0] for p in pieces) if x is not None and x > -60]
            game = sum(heard) / len(heard) if heard else -14.0
            cuts = [p["t0"] for p in pieces[1:]]
            wav = whoosh_track(cuts, t + 0.5, work / "whoosh.wav")
            raw = render._loudness_of(wav)[0]
            if raw is not None and raw > -70:
                whoosh_track(cuts, t + 0.5, wav, max(-40.0, min(20.0, game - sum(WHOOSH_UNDER) / 2 - raw)))
                level = render._loudness_of(wav)[0]
            else:
                level = None
            whoosh = {"n": len(cuts) if level is not None else 0, "under": None if level is None else game - level}
            _join([Path(p["mp4"]) for p in pieces], mp4, wav if level is not None else None)
            level = render._settle_loudness(mp4)
            if level:
                notes.append(level)
            render._cover(mp4, jpg, render.COVER_AT)
            ok, qc_notes, measured, found = qc.check(mp4, t, setting("max_short_s"),
                                                     {"top5": True, "cam": False, "layout": {"game": GAME, "cam": CAM}})
            for cid in PER_PIECE:
                judged = [p for p in pieces if cid in p["own"]]
                if judged:
                    bad = [f"#{p['rank']}: {p['own'][cid]['say']}" for p in judged if not p["own"][cid]["pass"]]
                    found.append(qc.result(cid, not bad, " ".join(bad)))
            found += checks(items, pieces, words, hook, video_info(mp4)["dur"], mp4, work, whoosh, els)
        ok = all(c["pass"] for c in found if c["level"] == "fail")
        notes += qc.notes_of(found)
        result.update(ok=ok, qa=found, seconds=round(t, 2), lufs=measured.get("lufs"), order=order,
                      pieces=[{k: p[k] for k in ("rank", "label", "a", "b", "t0", "t1")} for p in pieces])
        result["qa_sheet"] = str(qa_sheet(mp4, out_dir / f"{name}_qa.jpg", pieces))
        passed = sum(1 for c in found if c["pass"])
        log(f"  {name}: {t:.1f} s, {measured.get('lufs')} LUFS · QA {passed}/{len(found)} checks passed · "
            f"{'ok' if ok else 'NEEDS A LOOK'} ({time.time() - t_start:.0f} s to make)")
    except Exception as e:
        notes.append(f"Couldn't make the Top 5: {e}")
    save(js, result)
    return result
