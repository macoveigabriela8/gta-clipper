"""Format 4, Reaction zoom: at the payoff the Short cuts to the streamer's webcam, full screen, then pushes in fast
onto the face and holds it tight with a hand-held shake (1.8 s in all), then the split layout comes back, or the
Short ends on the face. The move, measured frame by frame on a viral reaction-zoom reel:
  0.00-0.25 s  wide: the widest 9:16 crop of the webcam fills the screen (the face and the room around it)
  0.25-0.80 s  the push onto the face, easing out (two thirds of it in the first half); no frame blending
  0.80 s-end   tight: the face fills most of the width, the picture keeps shaking, creeping in another 4%
  no flash, no added sound: the streamer's own scream carries it.
Every pixel on screen comes from the webcam (QA zoom_fill). How far it pushes is capped by the face's REAL detail: a
soft webcam (a re-encoded compilation, motion blur) holds less detail than its pixel count says, so the cap counts
screen pixels per real pixel of detail (MAX_BLOWUP). A webcam too soft for even the widest full-screen crop plus a
real push gets no zoom and a note instead of a mushy face.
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
WIDE_S = 0.25         # the cut lands on the widest full-screen crop for this long...
PUSH_S = 0.55         # ...then the push onto the face takes this long (eases out)
WIDE_Z = 1.05         # the wide beat sits 5% in, so the shake never reaches past the webcam's crop
TIGHT = 0.90          # after the push the face box is this share of the screen's width (when the detail allows)...
PUSH_GOAL = 1.5       # ...and the push is 1.5x at least, whatever the webcam box measured (a few pixels must not
                      # change the move: a close streamer's face already fills ~60% of the wide crop)...
FACE_END = 1.05       # ...but the face box never ends wider than 105% of the screen (creep included)
PUSH_MIN = 1.35       # room for less than 1.35x (face or detail) doesn't read as a move: then no zoom (with a note)
CREEP = 0.04          # the tight hold keeps creeping in by this much
MAX_BLOWUP = 19.0     # at its tightest one pixel of the face's real detail becomes at most 19 screen pixels
                      # (measured: a sharp 1080p stream webcam ~18 = fine; a soft compilation webcam 32 = mush)
DETAIL_KEEP = 0.85    # a face shown at 1/s of its size keeping 85% of its edge detail = s source pixels per real one
SHAKE_X, SHAKE_Y = 0.020, 0.012  # shake size, share of the screen's width / height (two uneven wobbles, 6-13 Hz)
FACE_Y = 0.42         # once tight, the face's middle sits at 42% of the height (our captions drop to 80%)
START_TOL = 0.3       # QA: the cut to the face lands this close to the payoff
FACE_MIN_W = 0.30     # QA: the face box is at least this share of the zoomed picture's width...
FACE_MAX_W = 1.15     # ...and at most this (a face box this much wider than the screen = only part of the face)
FILL_MAX = 0.02       # QA: at most 2% of the screen may show anything but webcam pixels (a blurred fill, a pad)
CAPTION_Y = 0.80      # during the zoom our captions drop to here (centre, share of the height): off the eyes and mouth
MOTION_PUSH = 1.3     # QA, on the finished Short (matched to the source webcam): the picture gets 1.3x bigger...
MOTION_PUSH_S = 1.2   # ...within 1.2 s of the cut (a fast push, not a drift)...
MOTION_SHAKE = 0.012  # ...and once tight it keeps shaking: median 1.2% of the width per frame (ours ~2.5%; the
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


def detail_scale(face: np.ndarray) -> float:
    """Source pixels per pixel of REAL detail in a grey face crop (native pixels): the face is shrunk by 1.25, 1.5,
    ... 8 and blown back up; s = the shrink where only DETAIL_KEEP of its edge detail is left (interpolated). A sharp
    1080p webcam face: ~1.5; a re-encoded, motion-blurred one: ~3 (it looks the same at a third of its size)."""
    import cv2
    img = np.asarray(face, np.float32)
    h, w = img.shape[:2]
    edge = lambda a: float(np.mean(np.abs(np.diff(a, axis=0))) + np.mean(np.abs(np.diff(a, axis=1))))
    e0 = edge(img)
    if e0 < 1e-3 or min(h, w) < 16:
        return 1.0
    prev_f, prev_k = 1.0, 1.0
    for f in (1.25, 1.5, 2.0, 2.5, 3.0, 4.0, 5.0, 6.0, 8.0):
        small = cv2.resize(img, (max(2, round(w / f)), max(2, round(h / f))), interpolation=cv2.INTER_AREA)
        k = edge(cv2.resize(small, (w, h), interpolation=cv2.INTER_CUBIC)) / e0
        if k < DETAIL_KEEP:
            return round(prev_f + (f - prev_f) * (prev_k - DETAIL_KEEP) / max(1e-6, prev_k - k), 2)
        prev_f, prev_k = f, k
    return 8.0


def _softness(video: Path, faces: list[tuple[float, tuple[float, float, float, float]]], src_w: int) -> float:
    """The median detail_scale of the face boxes (time, box in source pixels), read at the source's own size."""
    vals = []
    for (t, f), fr in zip(faces, grab_frames(Path(video), [t for t, _ in faces], src_w)):
        g = np.asarray(fr.convert("L"), np.float32)
        pad = 0.15 * (f[1] - f[0])
        x0, x1 = int(max(0, f[0] - pad)), int(min(g.shape[1], f[1] + pad))
        y0, y1 = int(max(0, f[2] - pad)), int(min(g.shape[0], f[3] + pad))
        if x1 - x0 >= 16 and y1 - y0 >= 16:
            vals.append(detail_scale(g[y0:y1, x0:x1]))
    return round(float(np.median(vals)), 2) if vals else 1.5


def face_track(seen: list[tuple[float, tuple[float, float, float, float] | None]]) -> list[list[float]] | None:
    """The face over the zoom from boxes seen every ~0.3 s ((u, box or None), u = seconds after the cut, box in
    source pixels): [[u, centre x, centre y, width], ...], gaps filled in between, each value smoothed with its
    neighbours (a 3-point median: the detector's box jitters). None when no face was seen."""
    pts = [(u, ((f[0] + f[1]) / 2, (f[2] + f[3]) / 2, f[1] - f[0])) for u, f in seen if f]
    if not pts:
        return None
    us = [u for u, _ in seen]
    known_u = [u for u, _ in pts]
    cols = [np.interp(us, known_u, [v[i] for _, v in pts]) for i in range(3)]
    smooth = [[float(np.median(c[max(0, i - 1):i + 2])) for i in range(len(us))] for c in cols]
    return [[round(u, 2), round(smooth[0][i], 1), round(smooth[1][i], 1), round(smooth[2][i], 1)]
            for i, u in enumerate(us)]


def _track_at(z: dict, u: float) -> tuple[float, float, float] | None:
    """(centre x, centre y, width) of the face u seconds after the cut, from the track (straight lines between
    its points), or None without one."""
    tr = z.get("track")
    if not tr:
        return None
    us = [t[0] for t in tr]
    return tuple(float(np.interp(u, us, [t[i] for t in tr])) for i in (1, 2, 3))


def scale_at(z: dict, u: float) -> float:
    """The zoom u seconds after the cut, without the shake (1 = the widest full-screen crop): the planned push and
    creep, eased back only as far as needed when the streamer leans in, so the face never gets wider than FACE_END
    of the screen (never back past the wide beat). graph() draws the same curve."""
    p = min(1.0, max(0.0, (u - WIDE_S) / PUSH_S))
    rest = max(0.05, z["t1"] - z["t0"] - WIDE_S - PUSH_S)
    q = min(1.0, max(0.0, (u - WIDE_S - PUSH_S) / rest))
    planned = (z["z_wide"] + (z["z_tight"] - z["z_wide"]) * (1 - (1 - p) ** 2)) * (1 + CREEP * q)
    face = _track_at(z, u)
    if not face:
        return planned
    return min(planned, max(z["z_wide"], FACE_END * z["crop"]["w"] / face[2]))


def view_at(z: dict, u: float) -> tuple[float, float, float, float]:
    """(x, y, w, h) in source pixels of what the screen shows u seconds after the cut (the shake left out): the
    face's middle (followed along the track) at the centre and FACE_Y, always inside the crop (graph() clamps the
    same way)."""
    c, s = z["crop"], scale_at(z, u)
    face = _track_at(z, u)
    fx, fy = (face[0], face[1]) if face else (z["focus"]["x"], z["focus"]["y"])
    vw, vh = c["w"] / s, c["h"] / s
    vx = min(max(fx - vw / 2, c["x"]), c["x"] + c["w"] - vw)
    vy = min(max(fy - FACE_Y * vh, c["y"]), c["y"] + c["h"] - vh)
    return vx, vy, vw, vh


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
    us = [round(float(u), 2) for u in np.arange(0.1, t1 - t0, 0.3)]           # the face every 0.3 s of the zoom
    seen = list(zip(us, _source_faces(video, cam, [pay + u for u in us], src_w)))
    early = [f for u, f in seen if f and u <= 1.0] or [f for _, f in seen if f]   # the push: how far to go
    found = [(pay + u, f) for u, f in seen if f]
    fr = framing(cam, early, _softness(video, found, src_w) if found else 1.5, face_track(seen))
    if fr.get("too_close"):
        return None, (f"No zoom: the face already fills {fr['face_share']:.0%} of the full-screen webcam crop, so "
                      "there is no room to push in. The moment keeps the split layout.")
    if fr.get("too_soft"):
        return None, (f"No zoom: this webcam is too soft for a full-screen close-up (a re-encoded or tiny webcam). "
                      f"Filling the screen already blows the face's real detail up {fr['blowup_wide']:.0f}x, with no "
                      f"room for a push under the {MAX_BLOWUP:.0f}x limit, so the moment keeps the split layout. For a "
                      "reaction zoom, pick a moment from a sharper stream.")
    return {"t0": round(t0, 3), "t1": round(t1, 3), "ends_on_face": t1 >= dur, **fr,
            "video": str(video), "cam": dict(cam), "src_w": src_w}, ""


def framing(cam: dict, faces: list[tuple[float, float, float, float]], softness: float,
            track: list[list[float]] | None = None) -> dict:
    """The crop and the zooms from the face boxes seen just after the payoff (source pixels) and the face's
    softness (detail_scale). Crop = the widest 9:16 crop of the webcam (its full height), centred on the face.
    Tight = the face TIGHT of the screen's width and PUSH_GOAL past the wide beat at least, but the face never
    ends wider than FACE_END and its real detail is never blown up past MAX_BLOWUP (creep included). So the push
    is the same from a hand-set or a measured webcam box. Room for less than PUSH_MIN: "too_soft" (the detail
    cap) or "too_close" (the face already fills the crop). track (face_track) makes the zoom follow the face."""
    ch = _even(cam["h"])
    cw = _even(ch * W / H)
    cx = float(np.median([(f[0] + f[1]) / 2 for f in faces])) if faces else cam["x"] + cam["w"] / 2
    cy = float(np.median([(f[2] + f[3]) / 2 for f in faces])) if faces else cam["y"] + cam["h"] * 0.4
    x0 = _even(min(max(cam["x"], cx - cw / 2), cam["x"] + cam["w"] - cw))
    share = float(np.median([f[1] - f[0] for f in faces])) / cw if faces else 0.5   # of the crop's width
    upscale = H / ch                                    # screen pixels per source pixel at zoom 1
    cap = MAX_BLOWUP / (upscale * softness * (1 + CREEP))
    face_cap = FACE_END / share / (1 + CREEP)
    z_tight = round(min(max(TIGHT / share, WIDE_Z * PUSH_GOAL), face_cap, cap), 3)
    out = {"crop": {"x": x0, "y": cam["y"], "w": cw, "h": ch}, "upscale": round(upscale, 1),
           "softness": round(softness, 2), "z_wide": WIDE_Z, "z_tight": z_tight, "push": round(z_tight / WIDE_Z, 2),
           "face_share": round(share, 3), "focus": {"x": round(cx, 1), "y": round(cy, 1)},
           "blowup_wide": round(upscale * softness * WIDE_Z, 1),
           "blowup": round(upscale * softness * z_tight * (1 + CREEP), 1)}
    if track:
        out["track"] = track
    if z_tight < WIDE_Z * PUSH_MIN - 1e-6:
        out["too_soft" if cap <= face_cap else "too_close"] = True
    return out


def _lerp_expr(u: str, pts: list[tuple[float, float]]) -> str:
    """An ffmpeg expression of u: straight lines through pts [(u, value), ...], flat before the first and after
    the last (the same as np.interp)."""
    expr = f"{pts[-1][1]:.2f}"
    for (u0, v0), (u1, v1) in reversed(list(zip(pts, pts[1:]))):
        expr = f"if(lt({u},{u1}),{v0:.2f}+({v1 - v0:.2f})*clip(({u}-{u0})/{max(1e-3, u1 - u0):.3f},0,1),{expr})"
    return expr


def graph(src: str, base: str, out: str, z: dict) -> str:
    """Filter chain: [src] (the raw video, a split branch) -> the crop blown up to the full screen, zoomed along
    scale_at / view_at with the shake (following the face's track when there is one; no frame blending: it would
    show a double image), laid over [base] between t0 and t1. zoompan's x / y are pixels of the blown-up crop
    before the zoom, so the shake (screen pixels) is divided by the zoom."""
    c = z["crop"]
    kx, ky = W / c["w"], H / c["h"]
    f0 = round(z["t0"] * FPS)
    u = f"((in-{f0})/{FPS})"
    rest = max(0.05, z["t1"] - z["t0"] - WIDE_S - PUSH_S)
    zw, zt = z["z_wide"], z["z_tight"]
    zexp = (f"({zw}+({zt}-{zw})*(1-pow(1-clip(({u}-{WIDE_S})/{PUSH_S},0,1),2)))"
            f"*(1+{CREEP}*clip(({u}-{WIDE_S + PUSH_S})/{rest:.3f},0,1))")
    tr = z.get("track")
    if tr:                                              # the face leans in: ease back so it stays FACE_END wide
        zexp = f"min({zexp},max({zw},{_lerp_expr(u, [(t[0], FACE_END * c['w'] / t[3]) for t in tr])}))"
        fx = _lerp_expr(u, [(t[0], (t[1] - c["x"]) * kx) for t in tr])
        fy = _lerp_expr(u, [(t[0], (t[2] - c["y"]) * ky) for t in tr])
    else:
        fx, fy = f"{(z['focus']['x'] - c['x']) * kx:.1f}", f"{(z['focus']['y'] - c['y']) * ky:.1f}"
    sx = f"{SHAKE_X * W:.1f}*(0.6*sin(2*PI*7.3*{u})+0.4*sin(2*PI*12.9*{u}+1.7))"
    sy = f"{SHAKE_Y * H:.1f}*(0.6*sin(2*PI*6.1*{u}+0.9)+0.4*sin(2*PI*11.3*{u}+2.4))"
    xexp = f"clip({fx}-iw/zoom/2+{sx}/zoom,0,iw-iw/zoom)"
    yexp = f"clip({fy}-{FACE_Y}*ih/zoom+{sy}/zoom,0,ih-ih/zoom)"
    return (f"[{src}]crop={c['w']}:{c['h']}:{c['x']}:{c['y']},scale={W}:{H}:flags=lanczos,setsar=1,"
            f"zoompan=z='{zexp}':x='{xexp}':y='{yexp}':d=1:s={W}x{H}:fps={FPS}[zface];"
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


def screen_map(short: np.ndarray, src_cam: np.ndarray, hint: float) -> dict | None:
    """Where a grey Short frame comes from in the grey webcam crop of the source at the same instant (native
    pixels): ORB features + RANSAC similarity. hint = the expected Short pixels per source pixel (tried x0.7 and
    x1.4 too). Returns {"fill": share of the screen that maps outside the webcam (a blurred fill, a pad),
    "scale": Short pixels per source pixel, "inliers"}, or None when nothing matches."""
    import cv2
    clahe = cv2.createCLAHE(clipLimit=3.0, tileGridSize=(4, 4))
    orb = cv2.ORB_create(2000, nlevels=8, fastThreshold=3, edgeThreshold=11, patchSize=11)
    bf = cv2.BFMatcher(cv2.NORM_HAMMING, crossCheck=True)
    ch, cw = src_cam.shape[:2]
    src2 = clahe.apply(cv2.resize(src_cam, (cw * 2, ch * 2), interpolation=cv2.INTER_CUBIC))
    ks, ds = orb.detectAndCompute(src2, None)
    best = None
    for h in (hint, hint * 0.7, hint * 1.4):
        r = 2.0 / h                                      # Short pixels -> "2x source" pixels
        sh, sw = short.shape[:2]
        small = clahe.apply(cv2.resize(short, (max(16, round(sw * r)), max(16, round(sh * r))),
                                       interpolation=cv2.INTER_AREA))
        kq, dq = orb.detectAndCompute(small, None)
        if dq is None or ds is None or len(kq) < 8:
            continue
        m = bf.match(dq, ds)
        if len(m) < 8:
            continue
        pa = np.float32([kq[x.queryIdx].pt for x in m])
        pb = np.float32([ks[x.trainIdx].pt for x in m])
        M, inl = cv2.estimateAffinePartial2D(pa, pb, method=cv2.RANSAC, ransacReprojThreshold=3.0)
        if M is None or not np.isfinite(M).all() or int(inl.sum()) < 15 or (best and int(inl.sum()) <= best[2]):
            continue
        best = (M, r, int(inl.sum()))
    if not best:
        return None
    M, r, n = best
    sh, sw = short.shape[:2]
    gx, gy = np.meshgrid(np.linspace(0, sw - 1, 27) * r, np.linspace(0, sh - 1, 48) * r)
    px = (M[0, 0] * gx + M[0, 1] * gy + M[0, 2]) / 2.0                    # each screen point in source pixels
    py = (M[1, 0] * gx + M[1, 1] * gy + M[1, 2]) / 2.0
    tol_x, tol_y = 0.015 * cw, 0.015 * ch
    out = (px < -tol_x) | (px > cw + tol_x) | (py < -tol_y) | (py > ch + tol_y)
    m_scale = float(np.hypot(M[0, 0], M[1, 0]))       # 2x-source pixels per small-Short pixel
    return {"fill": round(float(out.mean()), 3), "scale": round(2.0 / (m_scale * r), 2), "inliers": n}


def _measure_screen(mp4: Path, z: dict, a: float, span: float) -> list[dict]:
    """screen_map at 7 moments of the zoom (the wide beat, the push, the hold), Short read at 540 px wide."""
    us = sorted({round(min(u, span - 0.08), 2) for u in (0.05, 0.15, 0.35, 0.55, 0.85, span * 0.65, span - 0.08)})
    shorts = grab_frames(Path(mp4), [z["t0"] + u for u in us], W // 2)
    srcs = grab_frames(Path(z["video"]), [a + z["t0"] + u for u in us], z["src_w"])
    cam = z["cam"]
    found = []
    for u, sf, src in zip(us, shorts, srcs):
        crop = src.crop((int(cam["x"]), int(cam["y"]), int(cam["x"] + cam["w"]), int(cam["y"] + cam["h"])))
        hint = H / z["crop"]["h"] * scale_at(z, u) / 2   # at 540 px wide
        got = screen_map(np.asarray(sf.convert("L")), np.asarray(crop.convert("L")), hint)
        if got:
            found.append(dict(got, u=u, scale=round(got["scale"] * 2, 2)))   # scale back to the 1080 px screen
    return found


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

    # Every zoom frame matched to the source webcam at the same instant: what lands outside the webcam = a fill or
    # a pad; the scale = the zoom itself (the streamer's own head moves in both, so it doesn't count).
    shots = _measure_screen(mp4, z, a, span)

    # The move: the picture must grow a lot, fast (read from the matched scale), then keep shaking (frame to frame).
    mv = motion(_grey_frames(mp4, t0 + 0.04, min(dur, t1) - 0.04))
    push, push_s = mv["push"], mv["push_s"]
    if len(shots) >= 3:
        growth = [(m["u"], m["scale"] / shots[0]["scale"]) for m in shots]
        push = round(max(g for _, g in growth), 2)
        push_s = next((u for u, g in growth if g >= MOTION_PUSH), None)
    fast = push_s is not None and push_s <= MOTION_PUSH_S
    moves = push >= MOTION_PUSH and fast and mv["shake"] >= MOTION_SHAKE
    when = "never" if push_s is None else f"{push_s:.1f} s after the cut"
    add("zoom_motion", moves,
        "" if moves else f"The zoom barely moves: it pushes in {push:.2f}x (needs {MOTION_PUSH}x+, "
        f"reached {when}; needs {MOTION_PUSH_S} s or less) and shakes {mv['shake']:.1%} of the width per frame "
        f"once tight (needs {MOTION_SHAKE:.1%}+): a near-still face. Make it again with this version of the skill; "
        "still failing, look at the zoom on the QA sheet.")

    worst = max(shots, key=lambda m: m["fill"]) if shots else None
    filled = len(shots) >= 3 and worst["fill"] <= FILL_MAX
    add("zoom_fill", filled,
        "" if filled else (f"Only {len(shots)} of 7 zoom frames could be matched to the webcam: can't tell what fills "
                           "the screen. Look at the zoom on the QA sheet." if len(shots) < 3 else
                           f"{worst['fill']:.0%} of the screen isn't webcam {worst['u']:.2f} s into the zoom (a "
                           "blurred fill or a pad around the webcam): the zoom must fill the whole frame. Make it "
                           "again with this version of the skill."))
    blow = max((m["scale"] for m in shots), default=z["upscale"] * scale_at(z, span)) * z.get("softness", 1.0)
    sharp = blow <= MAX_BLOWUP * 1.1                         # 10% measuring room
    add("zoom_sharp", sharp,
        "" if sharp else f"At its tightest the zoom blows the face's real detail up {blow:.0f}x (most {MAX_BLOWUP:.0f}x"
        f"; this webcam holds one real pixel per {z.get('softness', 1.0):.1f} of its pixels): the face looks mushy. "
        'If it does on the QA sheet, remove "zoom" from this moment.')
    return out
