# /// script
# requires-python = ">=3.10,<3.13"
# dependencies = ["numpy<2.3", "opencv-python-headless>=4.8,<5", "pillow", "imageio-ffmpeg"]
# ///
"""Fast checks that need no video: the SOP and the code agree, every check is written one way, and the edge snap,
subtitle room, letterbox finder and webcam rectangle behave on made-up cases built from real measurements.
Run: uv run --python 3.12 tests/test_rules.py   (prints each test; exits 1 on any failure)"""
from __future__ import annotations

import random
import re
import sys
import traceback
from pathlib import Path

import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from clipper import burned, edges, facecam, qc  # noqa: E402

LEVEL = {"✗": "fail", "!": "warn"}


def sop_levels() -> dict[str, set[str]]:
    """Every check id the SOP gives a level to, with the level(s) it says."""
    found: dict[str, set[str]] = {}
    for line in (ROOT / "reference" / "cutting-sop.md").read_text(encoding="utf-8").splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")] if line.startswith("|") else []
        if len(cells) >= 2 and cells[-1] in LEVEL:                       # § 4 table: | `id` | rule | ✗ |
            for cid in re.findall(r"`([a-z_]+)`", cells[0]):
                found.setdefault(cid, set()).add(LEVEL[cells[-1]])
        for sym, cid in re.findall(r"([✗!]) `([a-z_]+)`", line):        # ✗ `payoff`
            found.setdefault(cid, set()).add(LEVEL[sym])
        for cid, sym in re.findall(r"`([a-z_]+)` \(?([✗!])\)?", line):  # `webcam` ✗  /  `talking` (!)
            found.setdefault(cid, set()).add(LEVEL[sym])
    return found


def test_sop_matches_code():
    said = sop_levels()
    wrong = {c: (sorted(l), qc.RULES.get(c)) for c, l in said.items() if c in qc.RULES and l != {qc.RULES[c]}}
    unknown = sorted(c for c in said if c not in qc.RULES and c not in ("clean_", "cam", "drop_bottom", "drop_top"))
    missing = sorted(c for c in qc.RULES if c not in said)
    assert not wrong, f"SOP level differs from qc.RULES: {wrong}"
    assert not unknown, f"SOP names checks the code doesn't have: {unknown}"
    assert not missing, f"checks with no level in the SOP: {missing}"


def test_every_check_goes_through_result():
    for f in (ROOT / "scripts" / "clipper").glob("*.py"):
        for n, line in enumerate(f.read_text(encoding="utf-8").splitlines(), 1):
            if '"level":' in line and f.name != "qc.py":
                raise AssertionError(f"{f.name}:{n} builds a check by hand; use qc.result()")
    for f in (ROOT / "scripts" / "clipper").glob("*.py"):
        for cid in re.findall(r'(?:add|result)\("([a-z_]+)"', f.read_text(encoding="utf-8")):
            assert cid in qc.RULES, f"{f.name}: check {cid!r} has no level in qc.RULES"


def test_passing_checks_say_nothing():
    assert qc.result("size", True, "The picture is 1080x1920, not 1080x1920.")["say"] == ""
    bad = qc.result("size", False, "The picture is 720x1280, not 1080x1920.")
    assert bad["say"] and bad["level"] == "fail"
    assert qc.notes_of([qc.result("peak", False, "Peaks hit -0.1 dB.")]) == ["! Peaks hit -0.1 dB."]


# ---------- format 6: story over gameplay (story.py, voice.py) ----------

def test_story_picture_keeps_clear_of_the_webcam():
    from clipper import story
    for cam in ({"x": 1428, "y": 68, "w": 490, "h": 272}, {"x": 0, "y": 88, "w": 464, "h": 252},   # top-right, top-left
                {"x": 40, "y": 700, "w": 420, "h": 330}):                                         # bottom-left
        box = story.card_crop(1920, 1080, cam, 0.0, 0.83)
        assert box and story.overlap(box, cam) == 0, (cam, box)
        assert abs(box["w"] / box["h"] - 4 / 3) < 0.02 and box["y"] + box["h"] <= 0.83 * 1080 + 1, box
    free = story.card_crop(1920, 1080, None)
    assert abs((free["x"] + free["w"] / 2) - 960) <= 2 and free["h"] >= 0.7 * 1080, free     # no webcam: the middle
    assert story.overlap({"x": 0, "y": 0, "w": 100, "h": 100}, {"x": 50, "y": 50, "w": 100, "h": 100}) == 0.25


def test_story_word_times_follow_the_voice():
    from clipper import voice
    toks = voice.tokens(["Kidnappers asked for 25 million dollars.", "He offered 3."])
    assert [len(g) for g in voice.sentences(toks)] == [6, 3]
    spans = [[0.0, 2.2], [2.45, 3.3]]
    heard = [{"w": w, "start": s, "end": e} for w, s, e in [        # "25" heard as words; "3" missed entirely
        ("Kidnappers", 0.02, 0.5), ("asked", 0.5, 0.75), ("for", 0.75, 0.9), ("twenty-five", 0.9, 1.4),
        ("million", 1.4, 1.75), ("dollars.", 1.75, 2.2), ("He", 2.47, 2.6), ("offered", 2.6, 2.95)]]
    words, share = voice.timings(toks, heard, spans)
    assert abs(share - 7 / 9) < 1e-6, share
    starts = [w["start"] for w in words]
    assert starts == sorted(starts) and all(w["end"] > w["start"] for w in words), words
    assert words[0]["start"] == 0.0 and words[6]["start"] == 2.45            # a sentence starts on its own sound
    assert 0.9 - 1e-6 <= words[3]["start"] <= 1.0 and words[3]["end"] <= 1.4 + 1e-6, words[3]   # "25" between its neighbours
    assert 2.95 - 1e-6 <= words[8]["start"] < 3.3, words[8]                    # "3." after "offered", inside the span


def test_story_one_word_and_one_picture_at_a_time():
    from clipper import story
    words = [{"w": w, "start": s, "end": s + 0.2, "line": li} for w, s, li in
             [("One", 0.05, 0), ("big", 0.3, 0), ("swamp,", 0.6, 0), ("then", 1.2, 1), ("pigs.", 1.5, 2)]]
    ws = story.word_states(words, 2.3)
    assert ws[0][0] == 0.0 and ws[-1][1] == 2.3 and all(a[1] == b[0] for a, b in zip(ws, ws[1:])), ws
    lines = [{"own_pic": True}, {"own_pic": False}, {"own_pic": True}]
    ls = story.line_states(words, lines, 2.3)
    assert [round(t0, 2) for t0, _, _ in ls] == [0.0, 1.2, 1.5], ls                # a picture changes on a word
    assert [round(h, 2) for h in story.holds(ls, lines)] == [1.5, 0.8]           # a line with no pic keeps the last
    assert [w["w"] for w in story.hook_words(words)] == ["One", "big", "swamp,"]  # the hook = up to the first comma


def test_story_plan_needs_a_first_picture():
    from clipper import story
    lines = story.parse({"lines": [{"say": "One  airboat", "pic": "10:02"}, {"say": "two cops"}]})
    assert lines[0]["pic"] == 602 and lines[1]["pic"] == 602 and not lines[1]["own_pic"] and lines[0]["say"] == "One airboat"
    for bad in ({"lines": []}, {"lines": [{"say": "no picture"}]}, {"lines": [{"pic": 3}]}):
        try:
            story.parse(bad)
        except ValueError:
            continue
        raise AssertionError(f"accepted {bad}")


def test_story_fills_sees_padding_not_the_card():
    """A 16:9 picture padded into 9:16 (blurred bands above and below) leaves a fixed full-width edge: found. Full-
    screen moving gameplay with the card and the word at their fixed places: nothing found."""
    from clipper import story
    rng = np.random.default_rng(5)
    w, h = 540, 960
    full, padded = [], []
    k = h / 1920
    for i in range(10):
        img = np.clip(rng.normal(110, 45, (h, w)), 0, 255)
        img[int(story.CARD_Y * k):int((story.CARD_Y + story.CARD_H) * k), int(story.CARD_X * k):int((story.CARD_X + story.CARD_W) * k)] = 200
        full.append(Image.fromarray(np.repeat(img.astype(np.uint8)[..., None], 3, axis=2)))
        pad = np.clip(rng.normal(110, 45, (h, w)), 0, 255)
        band0, band1 = int(0.34 * h), int(0.66 * h)
        pad[:band0] = 70 + i
        pad[band1:] = 75 + i                                                    # blurred fill: flat next to the picture
        padded.append(Image.fromarray(np.repeat(pad.astype(np.uint8)[..., None], 3, axis=2)))
    assert story.fixed_lines(full) == {"rows": [], "cols": []}, story.fixed_lines(full)
    assert story.fixed_lines([full[0]] * 8) == {"rows": [], "cols": []}          # a still, textured scene too
    assert story.fixed_lines(padded)["rows"], "the padding edge was missed"


def test_snap_never_lands_in_a_word():
    # real words from a stream (an airboat chase): the old snap moved an end at 655.4 to 656.07, inside "want"
    w = [{"w": t, "start": s, "end": e} for t, s, e in [
        ("Match", 654.57, 654.87), ("him", 654.87, 655.11), ("up", 655.11, 655.27), ("I", 655.27, 655.87),
        ("want", 655.87, 656.13), ("to", 656.13, 656.33)]]
    a, b, note = edges.snap(w, 640.0, 655.4, 1185.0)
    assert edges.cut_words(w, a, b) == (None, None) and note, (a, b)
    assert b <= 655.87 + 1e-6, b
    _, b2, _ = edges.snap(w, 640.0, 655.4, 1185.0, hi=655.5)       # just moved off a cut at 655.6: may not go past
    assert b2 <= 655.5 and edges.cut_words(w, 640.0, b2)[1] is None, b2
    rnd = random.Random(7)
    for _ in range(300):                                             # any edge, any word layout: never inside a word
        t, words = 0.0, []
        for _ in range(40):
            t += rnd.choice([0.0, 0.02, 0.1, 0.4, 1.2])
            d = rnd.uniform(0.08, 0.7)
            words.append({"w": "x", "start": t, "end": t + d})
            t += d
        a0, b0 = rnd.uniform(1, t / 2), rnd.uniform(t / 2 + 2, t)
        lo = a0 if rnd.random() < 0.3 else None           # as in build_short: the edge just moved off a cut
        hi = b0 if rnd.random() < 0.3 else None
        a, b, _ = edges.snap(words, a0, b0, t + 5, lo=lo, hi=hi)
        assert edges.cut_words(words, a, b) == (None, None), (a0, b0, a, b)
        assert lo is None or a >= lo - 1e-6
        assert hi is None or b <= hi + 1e-6


def test_subtitle_room_holds_three_lines():
    # an airboat chase: only the bottom line was ever seen (0.894, letters 0.0185 tall); the 3-line top line sat at ~0.806
    cut = burned.subtitle_cut([{"top": 0.894, "h": 0.0185, "frames": {1, 2}}])
    assert cut <= 0.806 - 0.005, cut
    # a cutscene where two lines were seen
    cut2 = burned.subtitle_cut([{"top": 0.859, "h": 0.0204, "frames": {1, 2}}, {"top": 0.889, "h": 0.0204, "frames": {3, 4}}])
    assert cut2 < 0.859 - 0.03, cut2
    assert burned.keep_share({"cut": 0.5}) == 1 - burned.MAX_CUT     # never more than MAX_CUT


def _frame(bars: int = 0, night: bool = False, seed: int = 0) -> Image.Image:
    rng = np.random.default_rng(seed)
    h, w = 540, 960
    if night:                                                        # a dark scene that fades to the top: no bar
        img = np.clip(np.linspace(8, 60, h)[:, None] + rng.normal(0, 4, (h, w)), 0, 255)
    else:
        img = np.clip(rng.normal(110, 40, (h, w)), 0, 255)
    if bars:
        img[:bars] = 2
        img[h - bars:] = 2
        img[h - bars + 8:h - bars + 20, 380:580] = 235                # a subtitle drawn inside the bottom bar
    return Image.fromarray(np.repeat(img.astype(np.uint8)[..., None], 3, axis=2))


def test_letterbox_found_and_night_left_alone():
    found = burned._bars([_frame(30, seed=i) for i in range(6)])
    assert abs(found["top"] - 30 / 540) < 0.006 and abs(found["bottom"] - 30 / 540) < 0.006, found
    none = burned._bars([_frame(0, night=True, seed=i) for i in range(6)])
    assert none["top"] == 0 and none["bottom"] == 0, none
    # a pure black night sky that "ends" at a fixed HUD strip in every frame (a streamer's webcam) is not a letterbox
    sky = []
    for i in range(6):
        img = np.asarray(_frame(0, seed=i).convert("L")).astype(np.float32).copy()
        img[:60] = 3
        img[60:70, :200] = 230                                       # the fixed overlay, part of the width only
        img[60:70, 200:] = 4
        img[70:140, 384:] = 4                                        # and the black sky goes on beside it
        sky.append(Image.fromarray(np.repeat(img.astype(np.uint8)[..., None], 3, axis=2)))
    assert burned._bars(sky)["top"] == 0, burned._bars(sky)
    assert burned._bars([_frame(0, seed=i) for i in range(6)])["top"] == 0


def test_text_vs_long_edges():
    """A subtitle line is text; a long thin bright edge (a wing, a cage bar) at the same size is not."""
    from PIL import ImageDraw, ImageFont
    img = Image.new("RGB", (960, 540), (60, 70, 80))
    d = ImageDraw.Draw(img)
    try:
        font = ImageFont.truetype("Arial.ttf", 13)
    except OSError:
        font = ImageFont.load_default()
    d.text((330, 480), "You hear me? I want him buried in his own mess!", font=font, fill=(245, 245, 245))
    assert burned.text_rows(img), "the subtitle was not seen"
    edge = Image.new("RGB", (960, 540), (60, 70, 80))
    ImageDraw.Draw(edge).line([(300, 470), (660, 478)], fill=(245, 245, 245), width=2)
    assert not burned.text_rows(edge), "a long edge was taken for text"
    try:                                                             # a compilation's bold one-word caption
        bold = ImageFont.truetype("Arial Bold.ttf", 34)
    except OSError:
        bold = None
    if bold is not None:
        word = Image.new("RGB", (960, 540), (60, 70, 80))
        ImageDraw.Draw(word).text((440, 440), "HEY", font=bold, fill=(250, 250, 250))
        assert burned.text_rows(word), "a bold caption word was not seen"
    # a short word that never changes (a button prompt) is not a caption; short words that change are
    prompt = [[(0.80, 0.83, 0.10, False)], [(0.80, 0.83, 0.102, False)], [(0.801, 0.83, 0.099, False)]]
    assert burned._lines(prompt) == [], "a fixed button prompt was taken for a caption"
    caption = [[(0.80, 0.84, 0.18, False)], [(0.80, 0.84, 0.07, False)], [(0.80, 0.84, 0.12, False)]]
    assert len(burned._lines(caption)) == 1, "changing caption words were missed"
    held = [[(0.89, 0.91, 0.30, True)], [(0.89, 0.91, 0.30, True)]]   # one subtitle line held for 2 frames
    assert len(burned._lines(held)) == 1
    # a subtitle blown up by the crop splits into words: words side by side on one baseline are one row (a line);
    # a wire mesh never gets here because its pieces don't pass as text, and pieces at other heights don't join
    words = [(100, 500, 90, 24), (215, 501, 70, 23), (310, 499, 120, 25), (300, 430, 60, 24)]
    rows = sorted(burned._rows_of(words))
    assert len(rows) == 2 and rows[0][4] == 3, rows
    big = burned.subtitle_cut([{"top": 0.82, "h": 0.06, "frames": {1, 2}}])
    assert abs(big - (0.82 - burned.EDGE_ROOM)) < 1e-6, big       # one bold line: no room for 3 lines


def test_webcam_rect_skips_room_lines():
    """A still 'room' webcam (with a shelf line inside it) on top of moving game: the rectangle is the webcam's
    real sides, not the shelf, flush to the picture's left edge."""
    rng = np.random.default_rng(3)
    h, w = 540, 960
    room = np.clip(rng.normal(150, 6, (134, 240)), 0, 255)
    room[:, 60:62] = 40                                              # a shelf edge inside the room
    room[20:22, :] = 40
    frames = []
    for i in range(24):
        game = np.clip(rng.normal(90, 50, (h, w)), 0, 255)           # the game changes every frame
        game[40:174, 0:240] = room
        frames.append(Image.fromarray(np.repeat(game.astype(np.uint8)[..., None], 3, axis=2)))
    vert, horz = facecam.fixed_edges(frames)
    got = facecam.webcam_rect((100, 90, 46, 46), vert, horz, facecam.change_map(frames))
    assert got, "no rectangle"
    (x0, y0, x1, y1), lines = got
    assert x0 == 0 and abs(x1 - 240) <= 8 and abs(y0 - 40) <= 6 and abs(y1 - 174) <= 6, got


# ---------- Top 5 in the ranked-list look (top5.py) ----------

def _lists(seed: int, bright: bool) -> tuple:
    """A made-up gameplay frame (bright sky or dark night) with no overlay, and the overlay's elements."""
    from clipper import top5
    rng = np.random.default_rng(seed)
    base = np.clip(rng.normal(215 if bright else 25, 25, (1920, 1080, 3)), 0, 255).astype(np.uint8)
    els = top5.list_layout("Ranking the wildest GTA 6 moments",
                           {5: "Reunion hug", 4: "High five", 3: "Chopper getaway", 2: "Airboat jump", 1: "Airboat brawl"})
    return Image.fromarray(base).convert("RGBA"), els


def test_top5_order_shuffled_one_last():
    from clipper import top5
    for hook in ("Ranking the wildest GTA 6 moments", "5 wildest moments of GTA 6", "x", ""):
        order = top5.play_order([5, 4, 3, 2, 1], hook)
        assert sorted(order) == [1, 2, 3, 4, 5] and order[-1] == 1, order
        assert order[:4] != [5, 4, 3, 2], f"not shuffled: {order}"
        assert order == top5.play_order([5, 4, 3, 2, 1], hook), "the same hook must give the same order"
    assert top5.play_order([5, 4, 3, 2, 1], "x", [4, 5, 3, 2, 1]) == [4, 5, 3, 2, 1]
    # a bad hand-made order is played as given and caught by the checks (no frames needed without els)
    pieces = [{"rank": r, "label": "Two words", "a": 10.0 * i, "b": 10.0 * i + 6, "payoff_at": 10.0 * i + 5,
               "t0": 6.0 * i, "t1": 6.0 * i + 6} for i, r in enumerate([5, 1, 3, 3, 2])]
    items = [{"rank": r} for r in (5, 4, 3, 2, 1)]
    got = {c["check"]: c for c in top5.checks(items, pieces, [], "Ranking the wildest GTA 6 moments", 30.0,
                                               Path("none.mp4"), Path("."))}
    assert not got["rank_once"]["pass"] and "#3 twice" in got["rank_once"]["say"] and "#4 never" in got["rank_once"]["say"]
    assert not got["one_last"]["pass"] and got["rank_once"]["level"] == got["one_last"]["level"] == "fail"
    good = [dict(p, rank=r) for p, r in zip(pieces, [3, 5, 4, 2, 1])]
    got = {c["check"]: c for c in top5.checks(items, good, [], "Ranking the wildest GTA 6 moments", 30.0,
                                               Path("none.mp4"), Path("."))}
    assert got["rank_once"]["pass"] and got["one_last"]["pass"]


def test_top5_list_read_off_the_frame():
    """The list drawn for one clip is read back right over a bright sky and a dark night; a wrong or missing list is
    caught, and an empty label over bare gameplay never counts as drawn."""
    from clipper import top5
    order = [3, 5, 4, 2, 1]
    for bright in (True, False):
        base, els = _lists(1, bright)
        seen = []
        for k, rank in enumerate(order):
            img = base.copy()
            img.alpha_composite(Image.open(top5.overlay_png(els, order[:k], rank, Path(_tmp()) / "o.png")))
            seen.append(top5.list_states(np.asarray(img.convert("RGB")), els))
        hidden, wrong = top5.list_problems(seen, order)
        assert not hidden and not wrong, (bright, hidden, wrong, seen)
        assert seen[2]["labels"] == {1: "off", 2: "off", 3: "on", 4: "lit", 5: "on"}, seen[2]
        bare = top5.list_states(np.asarray(base.convert("RGB")), els)
        assert bare["numbers"] == [] and set(bare["labels"].values()) == {"off"}, bare
        _, wrong = top5.list_problems(seen[:1] + seen[2:3], [3, 5])     # #5 plays but the frame lights #4
        assert wrong and "label 4 is lit" in wrong[0], wrong
        hidden, _ = top5.list_problems([bare], [3])
        assert hidden, "a frame without the list must fail list_visible"


def test_top5_labels_fit_left_of_the_webcam():
    from clipper import top5
    _, els = _lists(2, True)
    for r, kinds in els["labels"].items():
        e = kinds["on"]
        assert e["x"] + e["dx"] + e["w"] <= top5.CAM[0] - top5.CAM_GAP + 1, (r, e["x"], e["w"])
    long = top5.list_layout("Ranking the wildest GTA 6 moments", {1: "The longest label anyone ever wrote here"})
    e = long["labels"][1]["on"]
    assert long["label_cap"] == top5.LIST_MIN_CAP and e["x"] + e["dx"] + e["w"] <= top5.CAM[0] - top5.CAM_GAP + 1
    title = els["title"]
    assert len(title) == 2 and all(0 <= t["x"] and t["x"] + t["img"].width <= 1080 for t in title)


def _tmp() -> str:
    import tempfile
    return tempfile.mkdtemp(prefix="gtaclip-test-")


def test_webcam_box_steps_off_a_black_stream_bar():
    """A stream layout's black bar above the webcam (no line to measure, still like the room): the box flush with
    the picture's top steps down off it; a box not flush with an edge is left alone. The QA flags a black strip."""
    rng = np.random.default_rng(5)
    still = np.clip(rng.normal(90, 30, (540, 960)), 0, 255)
    still[:34] = 2                                                    # the bar, 0-34 px at sample size
    still[34:200, 700:960] = np.clip(rng.normal(120, 20, (166, 260)), 0, 255)   # the webcam's room under it
    box = facecam.off_black(still, (700, 0, 960, 196), (False, True, True, False))
    assert box[1] >= 34 and box[0] == 700 and box[2] == 960 and box[3] == 196, box
    assert facecam.off_black(still, (700, 0, 960, 196), (False, False, True, False)) == (700, 0, 960, 196)
    wall = np.linspace(70, 160, 250)[None, :] + np.linspace(-20, 20, 200)[:, None]   # a still room, a little noise
    room = [Image.fromarray(np.clip(wall + rng.normal(0, 2, wall.shape), 0, 255).astype(np.uint8)).convert("RGB")
            for _ in range(8)]
    assert "top" not in qc._band_border(room)
    for im in room:
        im.paste((1, 1, 1), (0, 0, 250, 36))                          # the old box: 18% black on top
    assert "top" in qc._band_border(room), qc._band_border(room)
def _texture(w: int = 1920, h: int = 1080, seed: int = 3) -> Image.Image:
    """A still, detailed picture (blobs + rings) to zoom into: features the motion measure can follow."""
    from PIL import ImageDraw
    rng = np.random.default_rng(seed)
    img = Image.fromarray((rng.random((h // 16, w // 16, 3)) * 255).astype(np.uint8)).resize((w, h), Image.BICUBIC)
    d = ImageDraw.Draw(img)
    for _ in range(600):
        x, y, r = int(rng.integers(0, w)), int(rng.integers(0, h)), int(rng.integers(4, 40))
        d.ellipse((x, y, x + r, y + r), fill=tuple(int(v) for v in rng.integers(0, 255, 3)), outline=(0, 0, 0), width=3)
    return img


# webcams, the face boxes seen just after a payoff (source pixels of a 1920 x 1080 stream) and the face's measured
# softness (source pixels per real pixel of detail): a sharp 1080p stream webcam (1.6), a re-encoded compilation
# webcam of the same size (3.2, too soft for a full-screen zoom); made-up: a face at the webcam's edge, a big face
_CAMS = [({"x": 44, "y": 82, "w": 388, "h": 266},
          [(246, 326, 166, 246), (236, 314, 168, 246), (224, 320, 188, 284), (202, 304, 196, 298)], 1.6),
         ({"x": 6, "y": 170, "w": 370, "h": 252},
          [(170, 272, 242, 344), (176, 248, 262, 334), (164, 258, 258, 352), (146, 256, 260, 370)], 3.2),
         ({"x": 1500, "y": 60, "w": 400, "h": 225}, [(1505, 1575, 100, 170)], 1.2),
         ({"x": 0, "y": 0, "w": 300, "h": 200}, [(120, 185, 40, 105)], 1.2)]


# a streamer leaning in and to the left during the zoom (measured: his face box grows 77 -> 100 px, its centre
# moves 274 -> 251): (u seconds after the cut, face box), one box missing, one jittery
_LEAN = [(0.1, (236, 312, 166, 242)), (0.4, (234, 314, 168, 248)), (0.7, None), (1.0, (214, 314, 182, 282)),
         (1.3, (205, 305, 195, 295)), (1.6, (201, 301, 198, 298))]


def _zoom_of(i: int, track: bool = False) -> dict:
    from clipper import zoom
    cam, faces, soft = _CAMS[i]
    return {"t0": 1.0, "t1": 2.8, "ends_on_face": False, "cam": cam,
            **zoom.framing(cam, faces, soft, zoom.face_track(_LEAN) if track else None)}


def test_zoom_graph_moves_like_a_reaction_zoom():
    """The real filter chain on a still picture, following a leaning face: a wide beat on the full 9:16 crop, a
    fast push, a shake; it passes zoom_motion, its scale matched to the webcam is the planned curve (eased back for
    the lean) and every frame is webcam (zoom_fill measures 0). The old zoom (1.00 -> 1.06, no shake) fails."""
    import subprocess
    import tempfile
    import cv2
    from clipper import zoom
    from clipper.paths import H, W, ffmpeg
    z = _zoom_of(0, track=True)
    with tempfile.TemporaryDirectory() as tmp:
        tex, mp4 = Path(tmp) / "tex.png", Path(tmp) / "z.mp4"
        _texture().save(tex)
        g = f"[0:v]fps=30,split=2[s1][s3];[s1]scale={W}:{H},setsar=1[base];" + zoom.graph("s3", "base", "vout", z)
        subprocess.run([ffmpeg(), "-v", "error", "-y", "-loop", "1", "-framerate", "30", "-t", "3.2", "-i", str(tex),
                        "-filter_complex", g, "-map", "[vout]", "-c:v", "libx264", "-preset", "veryfast", "-crf", "18",
                        "-pix_fmt", "yuv420p", str(mp4)], check=True)
        mv = zoom.motion(zoom._grey_frames(mp4, z["t0"] + 0.04, z["t1"] - 0.04))
        shots = [zoom.screen_map(np.asarray(f.convert("L")), np.asarray(_texture().convert("L"))[
            z["cam"]["y"]:z["cam"]["y"] + z["cam"]["h"], z["cam"]["x"]:z["cam"]["x"] + z["cam"]["w"]],
            H / z["crop"]["h"] * zoom.scale_at(z, u) / 2)
            for u, f in zip((0.05, 0.4, 1.2), zoom.grab_frames(mp4, [z["t0"] + u for u in (0.05, 0.4, 1.2)], W // 2))]
    want = zoom.scale_at(z, 1.76) / z["z_wide"]
    assert abs(mv["push"] / want - 1) < 0.15, (mv, want)
    assert mv["push"] >= zoom.MOTION_PUSH and mv["push_s"] is not None and mv["push_s"] <= zoom.MOTION_PUSH_S, mv
    assert mv["shake"] >= zoom.MOTION_SHAKE, mv
    assert all(s and s["fill"] <= zoom.FILL_MAX for s in shots), shots
    grew, planned = shots[-1]["scale"] / shots[0]["scale"], zoom.scale_at(z, 1.2) / zoom.scale_at(z, 0.05)
    assert abs(grew / planned - 1) < 0.05, (grew, planned)            # zoom_motion's push, matched to the webcam
    src = cv2.cvtColor(np.asarray(_texture(640, 360)), cv2.COLOR_RGB2GRAY)
    old = []
    for i in range(45):
        s = 1 + 0.06 * i / 44
        M = np.float32([[s, 0, 320 * (1 - s)], [0, s, 180 * (1 - s)]])
        old.append(cv2.warpAffine(src, M, (640, 360))[60:300, 140:500])
    still = zoom.motion(old)
    assert still["push"] < zoom.MOTION_PUSH and still["push_s"] is None and still["shake"] < zoom.MOTION_SHAKE, still


def test_zoom_fill_catches_a_padded_webcam():
    """zoom_fill: a full-screen crop of the webcam maps 100% inside it; the whole webcam laid across the screen with a
    blurred copy above and below (the zoom-v2 wide beat) leaves ~40% of the screen outside it: must fail."""
    import cv2
    from clipper import zoom
    src = np.asarray(_texture().convert("L"))
    cam = {"x": 44, "y": 82, "w": 388, "h": 266}
    webcam = src[cam["y"]:cam["y"] + cam["h"], cam["x"]:cam["x"] + cam["w"]]
    crop = webcam[:, 120:270]                                         # a 9:16 crop, full height
    full = cv2.resize(crop, (540, 960), interpolation=cv2.INTER_CUBIC)
    got = zoom.screen_map(full, webcam, 960 / 266)
    assert got and got["fill"] <= zoom.FILL_MAX and abs(got["scale"] - 960 / 266) < 0.3, got
    band_h = round(266 * 540 / 388)                                  # the webcam across the width: 370 px high
    pad = cv2.GaussianBlur(cv2.resize(webcam, (540, 960)), (0, 0), 24)
    pad[(960 - band_h) // 2:(960 - band_h) // 2 + band_h] = cv2.resize(webcam, (540, band_h),
                                                                       interpolation=cv2.INTER_CUBIC)
    got = zoom.screen_map(pad, webcam, 540 / 388)
    assert got and got["fill"] > 0.3, got


def test_zoom_push_same_from_measured_box():
    """The plan never needs "cam" for the zoom: the webcam box the finder measures (here 458 x 250 at 6,88, fitted
    to 364 x 250; the face then fills 62% of the wide crop instead of 60%) gets the same push as a hand-set box
    (474 x 266 at 2,82, fitted to 388 x 266): PUSH_GOAL, not a push that shrinks with the box. A face that already
    fills the crop gets no zoom ("too_close") instead of a push too small to see."""
    from clipper import zoom
    hand_cam, hand_faces, hand_soft = _CAMS[0]
    measured = zoom.framing({"x": 52, "y": 88, "w": 364, "h": 250},
                            [(236, 312, 166, 242), (234, 314, 168, 248), (224, 318, 186, 280), (198, 304, 194, 300)],
                            1.34)
    hand = zoom.framing(hand_cam, hand_faces, hand_soft)
    assert not measured.get("too_soft") and not measured.get("too_close"), measured
    assert abs(measured["push"] - hand["push"]) <= 0.03 and measured["push"] >= zoom.PUSH_GOAL - 0.01, (measured, hand)
    assert measured["face_share"] * measured["z_tight"] * (1 + zoom.CREEP) <= zoom.FACE_END + 0.01, measured
    close = zoom.framing({"x": 0, "y": 0, "w": 300, "h": 200}, [(100, 200, 40, 140)], 1.2)
    assert close.get("too_close") and not close.get("too_soft"), close


def test_zoom_follows_a_leaning_face():
    """The track fills a missing box and smooths a jittery one; along it the face stays centred and, as the
    streamer leans in, the zoom eases back just enough that the face never ends wider than FACE_END (never back
    past the wide beat). Without the track the same lean ends wider than FACE_END and off-centre (~26% across)."""
    from clipper import zoom
    tr = zoom.face_track(_LEAN)
    assert len(tr) == len(_LEAN) and all(t[3] > 0 for t in tr), tr
    z, fixed = _zoom_of(0, track=True), _zoom_of(0)
    c = z["crop"]
    worst_fixed, off_fixed = 0.0, 0.5
    for u in np.arange(zoom.WIDE_S + zoom.PUSH_S, z["t1"] - z["t0"], 0.1):
        cx, cy, w = zoom._track_at(z, float(u))
        vx, vy, vw, vh = zoom.view_at(z, float(u))
        assert c["x"] - 1e-6 <= vx and vx + vw <= c["x"] + c["w"] + 1e-6, u
        assert 0.3 <= (cx - vx) / vw <= 0.7 and 0.2 <= (cy - vy) / vh <= 0.7, (u, (cx - vx) / vw)
        assert w / vw <= zoom.FACE_END + 0.01 and zoom.scale_at(z, float(u)) >= z["z_wide"] - 1e-6, (u, w / vw)
        fvx, _, fvw, _ = zoom.view_at(fixed, float(u))
        worst_fixed, off_fixed = max(worst_fixed, w / fvw), min(off_fixed, (cx - fvx) / fvw)
    assert worst_fixed > zoom.FACE_END + 0.03 and off_fixed < 0.3, (worst_fixed, off_fixed)


def test_zoom_soft_webcam_gets_no_zoom():
    """The face's real detail sets how far it may push: a sharp face measures ~1-2 source pixels per real one, the
    same face shrunk 3x and blown back up ~3. A sharp stream webcam gets a push of 1.35x+ within MAX_BLOWUP; the
    soft compilation webcam (same pixel size) is too soft even for the widest full-screen crop: no zoom."""
    import cv2
    from clipper import zoom
    from PIL import ImageDraw
    rng = np.random.default_rng(5)
    img = Image.new("L", (140, 140), 120)                            # crisp edges + fine grain, like a sharp webcam
    d = ImageDraw.Draw(img)
    for _ in range(25):
        x, y, r = int(rng.integers(0, 140)), int(rng.integers(0, 140)), int(rng.integers(6, 40))
        d.ellipse((x, y, x + r, y + r), fill=int(rng.integers(30, 230)), outline=int(rng.integers(0, 255)), width=2)
    face = np.clip(np.asarray(img, np.float32) + rng.normal(0, 6, (140, 140)), 0, 255).astype(np.float32)
    sharp = zoom.detail_scale(face)
    soft = zoom.detail_scale(cv2.resize(cv2.resize(face, (47, 47), interpolation=cv2.INTER_AREA), (140, 140),
                                        interpolation=cv2.INTER_CUBIC))
    assert sharp < 2.0 and 2.4 <= soft <= 3.8, (sharp, soft)
    ok = _zoom_of(0)
    assert not ok.get("too_soft") and ok["push"] >= zoom.PUSH_MIN - 0.01 and ok["blowup"] <= zoom.MAX_BLOWUP, ok
    assert _zoom_of(1).get("too_soft"), _zoom_of(1)


def test_zoom_framing_stays_on_the_face():
    """Wide: the full-height 9:16 crop (the screen is all webcam). Through the whole move the view stays inside the
    crop; once tight the face is centred (even at the webcam's edge) and 30-115% of the screen's width."""
    from clipper import zoom
    for i, (cam, faces, _) in enumerate(_CAMS):
        z = _zoom_of(i)
        if z.get("too_soft"):
            continue
        c = z["crop"]
        assert c["h"] <= cam["h"] and c["x"] >= cam["x"] and c["x"] + c["w"] <= cam["x"] + cam["w"], (i, c)
        fw = float(np.median([f[1] - f[0] for f in faces]))
        fx = float(np.median([(f[0] + f[1]) / 2 for f in faces]))
        fy = float(np.median([(f[2] + f[3]) / 2 for f in faces]))
        for u in np.arange(0, z["t1"] - z["t0"], 0.1):
            vx, vy, vw, vh = zoom.view_at(z, float(u))
            assert c["x"] - 1e-6 <= vx and vx + vw <= c["x"] + c["w"] + 1e-6, (i, u)
            assert c["y"] - 1e-6 <= vy and vy + vh <= c["y"] + c["h"] + 1e-6, (i, u)
            if u >= zoom.WIDE_S + zoom.PUSH_S:
                assert 0.25 <= (fx - vx) / vw <= 0.75 and 0.15 <= (fy - vy) / vh <= 0.75, (i, u)
                assert zoom.FACE_MIN_W <= fw / vw <= zoom.FACE_MAX_W, (i, u, fw / vw)


def main() -> int:
    tests = [(n, f) for n, f in globals().items() if n.startswith("test_") and callable(f)]
    bad = 0
    for name, fn in tests:
        try:
            fn()
            print(f"✓ {name}")
        except Exception:
            bad += 1
            print(f"✗ {name}\n{traceback.format_exc()}")
    print(f"\n{len(tests) - bad}/{len(tests)} passed")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
