"""Format 4, Reaction zoom: at the payoff the Short cuts to the streamer's webcam, full screen and wide, then
pushes in fast onto the face and holds it tight with a hand-held shake (1.8 s in all), then the split layout comes
back, or the Short ends on the face. The move, measured frame by frame on a viral reaction-zoom reel:
  0.00-0.25 s  wide: the whole webcam, the face ~28-40% of the screen's width
  0.25-0.80 s  the push: the face grows 2-3x, easing out (two thirds of it in the first half), motion-blurred
               once the webcam covers the screen
  0.80 s-end   tight: the face ~85% of the width, the picture keeps shaking, creeping in another 8%
  no flash, no added sound: the streamer's own scream carries it.
Streamers sit close to their webcams: a full-height 9:16 slice of one already shows the face 60-70% wide, so
there is no wide shot to push in from. The wide beat shows the whole webcam across the screen instead (a blurred,
darkened copy of it fills above and below, gone ~0.1 s into the push, once the webcam covers the height).
A moment asks for it with "zoom": true; it needs "payoff_at" and a webcam. Also its QA, measured on the finished Short.
render.py and qc.py only call window() / graph() / skip() / checks()."""
from __future__ import annotations

import math
import re
import subprocess
from pathlib import Path

import numpy as np

from .frames import grab_frames
from .paths import FPS, H, W, ffmpeg, seconds

HOLD = 1.8            # seconds the zoom lasts: wide beat + push + tight hold
MIN_LEFT = 0.8        # less Short than this after the payoff: no zoom (it would only flash)
END_ON_FACE = 1.0     # less than this would be left after the hold: hold to the end instead (ends on the face)
WIDE_S = 0.25         # the cut lands on the whole webcam for this long...
PUSH_S = 0.55         # ...then the push onto the face takes this long (eases out)
WIDE_FACE = 0.28      # wide: the face box is this share of the screen's width (never wider than the whole webcam)...
MIN_BAND = 0.60       # ...but the webcam covers at least 60% of the height: less blurred fill above and below
TIGHT = 0.85          # tight: the face box is this share of the width (more when the webcam must cover the height)
PUSH_MIN = 1.8        # the push is 1.8x at least: it must read as a crash zoom
MAX_BLOWUP = 13.0     # tight: one webcam pixel becomes at most 13 screen pixels (the old still zoom: ~11)
CREEP = 0.08          # the tight hold keeps creeping in by this much
SHAKE_X, SHAKE_Y = 0.020, 0.012  # shake size, share of the screen's width / height (two uneven wobbles, 6-13 Hz)
FACE_Y = 0.42         # once tight, the face's middle sits at 42% of the height (our captions drop to 80%)
BLUR = "1 2 1"        # motion blur on the push: each frame mixed with its two neighbours
START_TOL = 0.3       # QA: the cut to the face lands this close to the payoff
FACE_MIN_W = 0.30     # QA: the face box is at least this share of the zoomed picture's width...
FACE_MAX_W = 1.15     # ...and at most this (a face box this much wider than the screen = only part of the face)
SOFT_UPSCALE = 9.0    # QA: the webcam blown up more than this looks soft
CAPTION_Y = 0.80      # during the zoom our captions drop to here (centre, share of the height): off the eyes and mouth
MOTION_PUSH = 1.4     # QA, on the finished Short: the picture grows 1.4x or more inside the zoom...
MOTION_PUSH_S = 1.2   # ...and 1.4x bigger within 1.2 s of the cut (a fast push, not a drift)...
MOTION_SHAKE = 0.012  # ...and once tight it keeps shaking: median 1.2% of the width per frame (ours ~2.2%; the
                      # old still zoom 0.2-0.9%, only the streamer's own head moving)
MOTION_BAND = (0.22, 0.72)  # QA reads the motion between these heights: under the hook, above our captions
MATCH_MIN = 12        # QA: two frames match when 12+ features agree on one scale + shift


def _even(v: float) -> int:
    return max(2, int(v) // 2 * 2)


def _source_faces(video: Path, cam: dict, times: list[float], src_w: int
                  ) -> list[tuple[float, float, float, float] | None]:
    """Per time: (left, right, top, bottom) in source pixels of the biggest face inside the cam box, or None. Read
    at 960 px wide, the size facecam.detect finds webcam faces at (the detector misses a face blown up to fill a
    whole Short)."""
    from .facecam import _faces
    k = 960 / src_w
    out = []
    for fr in grab_frames(Path(video), times, 960):
        found = _faces(fr.crop((int(cam["x"] * k), int(cam["y"] * k), int((cam["x"] + cam["w"]) * k),
                                int((cam["y"] + cam["h"]) * k))))
        if found:
            x, y, w, h = max(found, key=lambda f: f[2] * f[3])
            out.append((cam["x"] + x / k, cam["x"] + (x + w) / k, cam["y"] + y / k, cam["y"] + (y + h) / k))
        else:
            out.append(None)
    return out


def scale_at(z: dict, u: float) -> float:
    """The zoom u seconds after the cut, without the shake (1 = the whole webcam across the screen's width).
    graph() draws the same curve."""
    p = min(1.0, max(0.0, (u - WIDE_S) / PUSH_S))
    rest = max(0.05, z["t1"] - z["t0"] - WIDE_S - PUSH_S)
    q = min(1.0, max(0.0, (u - WIDE_S - PUSH_S) / rest))
    return (z["z_wide"] + (z["z_tight"] - z["z_wide"]) * (1 - (1 - p) ** 2)) * (1 + CREEP * q)


def _canvas(cam: dict) -> tuple[float, int, int]:
    """(k, band_h, band_y): the webcam drawn across the 1080 x 1920 canvas, k screen pixels per webcam pixel."""
    k = W / cam["w"]
    bh = _even(cam["h"] * k)
    return k, bh, (H - bh) // 2


def view_at(z: dict, u: float) -> tuple[float, float, float, float]:
    """(x, y, w, h) in source pixels of what the screen shows u seconds after the cut (the shake left out): the
    face's middle at the centre and FACE_Y, kept inside the webcam once it covers the height (graph() does the
    same). While it doesn't, the webcam sits in the middle and the view reaches past it (the blurred fill)."""
    cam, f, s = z["cam"], z["focus"], scale_at(z, u)
    k, bh, by = _canvas(cam)
    fx, fy = (f["x"] - cam["x"]) * k, by + (f["y"] - cam["y"]) * k
    vw, vh = W / s, H / s
    vx = min(max(fx - vw / 2, 0.0), W - vw)
    if vh <= bh:
        vy = min(max(fy - FACE_Y * vh, by), by + bh - vh)
    else:
        vy = min(max(by + bh / 2 - vh / 2, 0.0), H - vh)
    return cam["x"] + vx / k, cam["y"] + (vy - by) / k, vw / k, vh / k


def window(moment: dict | None, a: float, b: float, cam: dict | None, video: Path, src_w: int
           ) -> tuple[dict | None, str]:
    """(zoom, note). a and b are the FINAL source seconds of the Short (after the silence trim, word snap and cut
    moves; the same a the render seeks to), so the payoff's second in the Short is payoff_at - a.
    cam is the fitted cam box (render.fit_cam). No "zoom" on the moment: (None, "")."""
    moment = moment or {}
    if not moment.get("zoom"):
        return None, ""
    if not cam:
        return None, "No zoom: this moment has no webcam to zoom into (the zoom shows the streamer's face)."
    try:
        pay = seconds(moment["payoff_at"])
    except (KeyError, TypeError, ValueError):
        return None, 'No zoom: it starts on the payoff, so the moment needs "payoff_at" (a second of the video).'
    dur, t0 = b - a, pay - a
    if t0 < 0 or dur - t0 < MIN_LEFT:
        return None, (f"No zoom: the payoff ({pay:.1f} s) is outside the Short or too close to its end "
                      f"({dur - t0:.1f} s left). End 1-3 s after the payoff.")
    t1 = t0 + HOLD
    if dur - t1 < END_ON_FACE:
        t1 = dur
    faces = [f for f in _source_faces(video, cam, [pay + d for d in (0.1, 0.5, 0.9, 1.3)], src_w) if f]
    return {"t0": round(t0, 3), "t1": round(t1, 3), "ends_on_face": t1 >= dur, "upscale": round(H / _even(cam["h"]), 1),
            **framing(cam, faces), "video": str(video), "cam": dict(cam), "src_w": src_w}, ""


def framing(cam: dict, faces: list[tuple[float, float, float, float]]) -> dict:
    """The zooms from the face boxes seen just after the payoff (source pixels). Tight = the face TIGHT of the
    screen's width, never blown up past MAX_BLOWUP, always far enough in that the webcam covers the height. Wide =
    the face WIDE_FACE of the width with the webcam MIN_BAND of the height at least (never past the whole webcam),
    and always PUSH_MIN or more below tight: a face that is big in its webcam starts with more fill instead."""
    cx = float(np.median([(f[0] + f[1]) / 2 for f in faces])) if faces else cam["x"] + cam["w"] / 2
    cy = float(np.median([(f[2] + f[3]) / 2 for f in faces])) if faces else cam["y"] + cam["h"] * 0.4
    share = float(np.median([f[1] - f[0] for f in faces])) / cam["w"] if faces else 0.25   # of the webcam's width
    k, bh, _ = _canvas(cam)
    full = H / bh                                       # from this zoom on the webcam covers the screen's height
    z_tight = max(min(TIGHT / share, MAX_BLOWUP / k), full * 1.02, PUSH_MIN)
    z_wide = max(1.0, min(full, max(WIDE_FACE / share, MIN_BAND * full), z_tight / PUSH_MIN))
    return {"z_wide": round(z_wide, 3), "z_tight": round(z_tight, 3), "push": round(z_tight / z_wide, 2),
            "face_share": round(share, 3), "focus": {"x": round(cx, 1), "y": round(cy, 1)}}


def graph(src: str, base: str, out: str, z: dict) -> str:
    """Filter chain: [src] (the raw video, a split branch) -> the webcam across a 1080 x 1920 canvas (a blurred,
    darkened copy behind it), zoomed along scale_at / view_at with the shake, motion-blurred during the push (once
    the webcam covers the screen), laid over [base] between t0 and t1. zoompan's x / y are canvas pixels before
    the zoom, so the shake (screen pixels) is divided by the zoom."""
    cam, f = z["cam"], z["focus"]
    cw, ch = _even(cam["w"]), _even(cam["h"])
    k, bh, by = _canvas(cam)
    fx, fy = (f["x"] - cam["x"]) * k, by + (f["y"] - cam["y"]) * k
    f0 = round(z["t0"] * FPS)
    u = f"((in-{f0})/{FPS})"
    rest = max(0.05, z["t1"] - z["t0"] - WIDE_S - PUSH_S)
    zw, zt = z["z_wide"], z["z_tight"]
    zexp = (f"({zw}+({zt}-{zw})*(1-pow(1-clip(({u}-{WIDE_S})/{PUSH_S},0,1),2)))"
            f"*(1+{CREEP}*clip(({u}-{WIDE_S + PUSH_S})/{rest:.3f},0,1))")
    sx = f"{SHAKE_X * W:.1f}*(0.6*sin(2*PI*7.3*{u})+0.4*sin(2*PI*12.9*{u}+1.7))"
    sy = f"{SHAKE_Y * H:.1f}*(0.6*sin(2*PI*6.1*{u}+0.9)+0.4*sin(2*PI*11.3*{u}+2.4))"
    xexp = f"clip({fx:.1f}-iw/zoom/2+{sx}/zoom,0,iw-iw/zoom)"
    yexp = (f"if(lte(ih/zoom,{bh}),clip({fy:.1f}-{FACE_Y}*ih/zoom+{sy}/zoom,{by},{by + bh}-ih/zoom),"
            f"clip({by + bh / 2:.1f}-ih/zoom/2+{sy}/zoom,0,ih-ih/zoom))")
    # blur only once the webcam covers the screen: a blurred fill edge mixed over 3 frames turns into stripes
    e = min(1.0, max(0.0, (H / bh - zw) / max(1e-6, zt - zw)))
    p0, p1 = z["t0"] + WIDE_S + (1 - math.sqrt(1 - e)) * PUSH_S + 1 / FPS, z["t0"] + WIDE_S + PUSH_S
    return (f"[{src}]crop={cw}:{ch}:{cam['x']}:{cam['y']},split=2[zc1][zc2];"
            f"[zc1]scale={W}:{bh}:flags=lanczos,setsar=1[zcam];"
            f"[zc2]scale={W // 2}:{H // 2}:force_original_aspect_ratio=increase,crop={W // 2}:{H // 2},"
            f"gblur=sigma=24,eq=brightness=-0.05,scale={W}:{H}:flags=bicubic,setsar=1[zbg];"
            f"[zbg][zcam]overlay=0:{by}[zcanvas];"
            f"[zcanvas]zoompan=z='{zexp}':x='{xexp}':y='{yexp}':d=1:s={W}x{H}:fps={FPS},split=2[zsharp][zmix];"
            f"[zmix]tmix=frames=3:weights='{BLUR}'[zblur];"
            f"[zsharp][zblur]overlay=0:0:enable='between(t,{p0:.3f},{p1:.3f})'[zface];"
            f"[{base}][zface]overlay=0:0:enable='between(t,{z['t0']:.3f},{z['t1']:.3f})'[{out}]")


def caption_y(normal: int, z: dict | None, band_h: int) -> str:
    """The caption band's y for overlay: unchanged without a zoom (the same graph as before), lower inside it
    (at the seam a full-screen face has its eyes right there)."""
    if not z:
        return str(normal)
    low = round(H * CAPTION_Y - band_h / 2)
    return f"'if(between(t,{z['t0']:.3f},{z['t1']:.3f}),{low},{normal})'"


def skip(ctx: dict) -> tuple[float, float] | None:
    """The zoom window (Short seconds): the older band checks don't sample inside it (no split layout there)."""
    z = (ctx or {}).get("zoom")
    return (z["t0"] - 0.1, z["t1"] + 0.1) if z else None


def outside(times: list[float], win: tuple[float, float] | None) -> list[float]:
    kept = [t for t in times if not (win and win[0] <= t <= win[1])]
    return kept or times


def _cuts(mp4: Path, a: float, b: float) -> list[tuple[float, float]]:
    """(Short second, score) of every hard cut of the whole picture between a and b. Threshold 8, not 14: the cut
    from dark night gameplay to the face scores only ~10."""
    p = subprocess.run([ffmpeg(), "-hide_banner", "-nostdin", "-nostats", "-ss", f"{a:.3f}", "-t", f"{b - a:.3f}",
                        "-i", str(mp4), "-an", "-vf", "scale=160:-2,scdet=threshold=8", "-f", "null", "-"],
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    found = re.findall(r"lavfi\.scd\.score:\s*([\d.]+),\s*lavfi\.scd\.time:\s*([\d.]+)", p.stderr or "")
    return [(round(a + float(t), 2), float(s)) for s, t in found]


def _similar(a, b, orb, bf) -> tuple[float, float, int] | None:
    """(scale, shift in px, inliers) taking grey frame a onto b: ORB features + RANSAC similarity, or None."""
    import cv2
    ka, da = a
    kb, db = b
    if da is None or db is None or len(ka) < 8 or len(kb) < 8:
        return None
    m = bf.match(da, db)
    if len(m) < 8:
        return None
    pa = np.float32([ka[x.queryIdx].pt for x in m])
    pb = np.float32([kb[x.trainIdx].pt for x in m])
    M, inl = cv2.estimateAffinePartial2D(pa, pb, method=cv2.RANSAC, ransacReprojThreshold=2.0)
    if M is None:
        return None
    return float(np.hypot(M[0, 0], M[1, 0])), float(np.hypot(M[0, 2], M[1, 2])), int(inl.sum())


def motion(frames: list[np.ndarray], fps: float = FPS) -> dict:
    """How the picture moves over grey frames (each the same size), by ORB features + RANSAC similarity.
    push = how much bigger the picture got than in the first frame (1.06 = the old slow push). Each frame is read
    against a reference frame, first frame 0; when a frame no longer matches it (a 2x blow-up looks too different,
    blurred push frames have few features), the last frame that matched becomes the reference and the scales chain.
    push_s = when the picture first was MOTION_PUSH bigger (s; None: never); shake = median frame-to-frame shift
    once 90% of the push is reached, as a share of the width (a still frame: ~0)."""
    import cv2
    if len(frames) < 3:
        return {"push": 1.0, "push_s": None, "shake": 0.0}
    # a webcam blown up 15x is smooth: local contrast evened out and a low corner threshold still find features
    clahe = cv2.createCLAHE(clipLimit=3.0, tileGridSize=(4, 4))
    orb = cv2.ORB_create(1500, nlevels=10, fastThreshold=3, edgeThreshold=11, patchSize=11)
    bf = cv2.BFMatcher(cv2.NORM_HAMMING, crossCheck=True)
    feats = [orb.detectAndCompute(clahe.apply(f), None) for f in frames]
    curve, ref, last = [1.0], 0, 0
    for k in range(1, len(feats)):
        r = _similar(feats[ref], feats[k], orb, bf)
        if (not r or r[2] < MATCH_MIN) and last > ref:
            ref = last
            r = _similar(feats[ref], feats[k], orb, bf)
        if r and r[2] >= MATCH_MIN:
            curve.append(curve[ref] * r[0])
            last = k
        else:
            curve.append(float("nan"))
    good = sorted(v for v in curve if v == v)
    push = float(np.median(good[-5:])) if good else 1.0
    big = next((i for i, v in enumerate(curve) if v == v and v >= MOTION_PUSH), None)
    reach = next((i for i, v in enumerate(curve) if v == v and (push <= 1.0 or math.log(v) >= 0.9 * math.log(push))),
                 0)
    held = [r[1] for r in (_similar(feats[i - 1], feats[i], orb, bf) for i in range(max(1, reach), len(feats)))
            if r and r[2] >= MATCH_MIN]
    return {"push": round(push, 2), "push_s": round(big / fps, 2) if big is not None else None,
            "shake": round(float(np.median(held)) / frames[0].shape[1], 4) if held else 0.0}


def _grey_frames(mp4: Path, a: float, b: float, width: int = 240) -> list[np.ndarray]:
    """The Short's frames from a to b, grey, `width` px wide, only the MOTION_BAND (no hook, no captions)."""
    lo, hi = MOTION_BAND
    p = subprocess.run([ffmpeg(), "-v", "error", "-ss", f"{a:.3f}", "-t", f"{b - a:.3f}", "-i", str(mp4), "-an",
                        "-vf", f"crop=iw:ih*{hi - lo}:0:ih*{lo},scale={width}:-2", "-f", "rawvideo",
                        "-pix_fmt", "gray", "-"], capture_output=True)
    h = int(round(H * (hi - lo) * width / W / 2)) * 2
    n = len(p.stdout) // (width * h)
    return list(np.frombuffer(p.stdout[:n * width * h], np.uint8).reshape(n, h, width)) if n else []


def checks(mp4: Path, ctx: dict, dur: float) -> list[dict]:
    """QA of the zoom, only for a moment with "zoom": true."""
    moment = ctx.get("moment") or {}
    if not moment.get("zoom"):
        return []
    from .qc import result                                 # (here: qc imports this module)
    out: list[dict] = []
    add = lambda cid, ok, say="": out.append(result(cid, ok, say))
    z = ctx.get("zoom")
    if not z:
        add("zoom", False, (ctx.get("zoom_note") or "No zoom was made.") +
            ' Fix it, or remove "zoom" from the moment.')
        return out
    t0, t1 = z["t0"], z["t1"]
    pay = seconds(moment["payoff_at"]) - float(ctx.get("a", 0))
    cuts = _cuts(mp4, max(0.0, t0 - 1.0), min(dur, t1 + 0.6))
    near_pay = [c for c in cuts if abs(c[0] - pay) <= 1.0]
    start = max(near_pay, key=lambda c: c[1])[0] if near_pay else None
    back = z["ends_on_face"] or any(abs(c[0] - t1) <= START_TOL for c in cuts)
    inside = 0 <= t0 < t1 <= dur + 0.05
    good = start is not None and abs(start - pay) <= START_TOL and back and inside
    add("zoom_window", good,
        "" if good else f"The zoom should cut in on the payoff ({pay:.1f} s in the Short) and "
        f"{'stay to the end' if z['ends_on_face'] else f'cut back at {t1:.1f} s'}; measured: cut in at "
        f"{'none found' if start is None else f'{start:.1f} s'}, cut back {'found' if back else 'missing'}"
        f"{'' if inside else ', window outside the Short'}. Check payoff_at.")

    # The face the zoom shows, measured on the exact source pixels each screen shows once the push is done (the
    # face is biggest then): big (30-115% of the screen's width) and centred, so it is not cut off. Faces in the
    # finished Short are blown up too far for the detector, so it reads them at webcam size.
    span, a = t1 - t0, float(ctx.get("a", 0))
    us = sorted({round(min(u, span - 0.15), 2) for u in (WIDE_S + PUSH_S, (WIDE_S + PUSH_S + span) / 2, span - 0.15)})
    hit, seen = 0, []
    for u, f in zip(us, _source_faces(Path(z["video"]), z["cam"], [a + t0 + u for u in us], z["src_w"])):
        if not f:
            seen.append("no face")
            continue
        vx, vy, vw, vh = view_at(z, u)
        share, mid, high = (f[1] - f[0]) / vw, ((f[0] + f[1]) / 2 - vx) / vw, ((f[2] + f[3]) / 2 - vy) / vh
        seen.append(f"{share:.0%} wide at {mid:.0%} across, {high:.0%} down")
        hit += FACE_MIN_W <= share <= FACE_MAX_W and 0.25 <= mid <= 0.75 and 0.15 <= high <= 0.75
    add("zoom_face", hit >= 2,
        "" if hit >= 2 else f"Once the zoom is tight a big, centred face shows in only {hit} of {len(us)} frames "
        f"({'; '.join(seen)}; needs 30-115% of the width, centred): the face is cut off, small or not there. Look "
        'at the QA sheet; give "cam" by hand, or remove "zoom".')

    # The move itself, measured on the finished Short: the picture must grow a lot, fast, then keep shaking.
    mv = motion(_grey_frames(mp4, t0 + 0.04, min(dur, t1) - 0.04))
    fast = mv["push_s"] is not None and mv["push_s"] <= MOTION_PUSH_S
    moves = mv["push"] >= MOTION_PUSH and fast and mv["shake"] >= MOTION_SHAKE
    when = "never" if mv["push_s"] is None else f"{mv['push_s']:.1f} s after the cut"
    add("zoom_motion", moves,
        "" if moves else f"The zoom barely moves: it pushes in {mv['push']:.2f}x (needs {MOTION_PUSH}x+, "
        f"reached {when}; needs {MOTION_PUSH_S} s or less) and shakes {mv['shake']:.1%} of the width per frame "
        f"once tight (needs {MOTION_SHAKE:.1%}+): a near-still face. Make it again with this version of the skill; "
        "still failing, look at the zoom on the QA sheet.")
    add("zoom_sharp", z["upscale"] <= SOFT_UPSCALE,
        "" if z["upscale"] <= SOFT_UPSCALE else f"The webcam is blown up {z['upscale']:.1f}x for the zoom (tiny "
        'webcam): the face may look mushy. If it does on the QA sheet, remove "zoom" from this moment.')
    return out
