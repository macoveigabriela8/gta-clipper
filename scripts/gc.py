# /// script
# requires-python = ">=3.10,<3.13"
# dependencies = [
#   "numpy<2.3",
#   "opencv-python-headless>=4.8,<5",
#   "pillow",
#   "faster-whisper",
#   "imageio-ffmpeg",
#   "yt-dlp[default]",
#   "deno",
#   "certifi",
#   "kokoro-onnx>=0.6,<0.7",
#   "msvc-runtime; sys_platform == 'win32'",
# ]
# ///
"""GTA Clipper: one stream link (or video file) in, finished vertical Shorts out.

  gc setup                         install check + speech model (once)
  gc doctor                        check every piece, change nothing
  gc get <link or file>            download, listen, write scan/chunk_*.md      [--minutes 40]
  gc look <video> --from 6:40 --to 7:16 [--every 2]    contact sheet of that window
  gc make [project]                render every moment (and the Top 5 / story) in plan.json, then QA each one
  gc voices [--out folder]         10-second samples of three narrator voices (story Shorts)
  gc formats [--no-open]           open a picture of the kinds of Short (shown to the user after setup)
  gc done [project] [--all]        put the finished Shorts in the user's folder (only the videos) and open it
  gc review [project]              (optional) a page with every Short of a project, its post text and its QA notes

Run it as: uv run --python 3.12 <skill folder>/scripts/gc.py <command>
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

for _stream in (sys.stdout, sys.stderr):        # Windows consoles: print ✓ and 🔥 instead of crashing
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
try:                                            # certifi's certificates for every download (python.org Macs, Windows)
    import certifi
    for _var in ("SSL_CERT_FILE", "REQUESTS_CA_BUNDLE"):
        os.environ.setdefault(_var, certifi.where())
except Exception:
    pass
os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")
os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
os.environ.setdefault("HF_HUB_VERBOSITY", "error")      # no "set a HF_TOKEN" nag: the model is public
os.environ.setdefault("CT2_VERBOSE", "-1")              # speech engine: errors only

sys.path.insert(0, str(Path(__file__).resolve().parent))
from clipper import paths  # noqa: E402
from clipper.paths import log  # noqa: E402


# ---------- finding things ----------

def _projects() -> list[Path]:
    """Every project, oldest plan.json change first."""
    plans = paths.PROJECTS.glob("*/plan.json") if paths.PROJECTS.exists() else []
    return [p.parent for p in sorted(plans, key=lambda p: p.stat().st_mtime)]


def _project(arg: str | None) -> Path:
    """A project folder from its path, its name, its plan.json, or nothing (= the newest one)."""
    if not arg:
        found = _projects()
        if not found:
            raise SystemExit("No project yet. Start with: gc get <link or file>")
        return found[-1]
    raw = arg.strip().strip('"').strip("'")
    for cand in (Path(os.path.expanduser(raw)), paths.PROJECTS / raw):
        if cand.is_file() and cand.name == "plan.json":
            return cand.parent
        if (cand / "plan.json").is_file():
            return cand
    recent = ", ".join(p.name for p in _projects()[-5:]) or "none"
    raise SystemExit(f"No project called {raw}. Recent ones: {recent}")


def _plan(proj: Path) -> dict:
    f = proj / "plan.json"
    try:
        plan = json.loads(f.read_text(encoding="utf-8"))
    except ValueError as e:
        raise SystemExit(f"{f} isn't valid JSON ({e}). Fix the commas / quotes and run it again.")
    if not isinstance(plan, dict):
        raise SystemExit(f"{f} should hold {{\"source\": ..., \"moments\": [...]}}.")
    return plan


def _source(plan: dict, proj: Path) -> Path:
    src = plan.get("source") or plan.get("file")
    if not src or not Path(src).is_file():
        raise SystemExit(f"The video of {proj.name} is missing ({src}). Run gc get again.")
    return Path(src)


def _video_and_project(arg: str) -> tuple[Path, Path | None]:
    """`gc look` takes a video file or a project; returns the video and its project (if one uses it)."""
    p = Path(os.path.expanduser(arg.strip().strip('"').strip("'")))
    if p.is_file() and p.name != "plan.json":
        video = p.resolve()
        for proj in reversed(_projects()):
            src = (paths.load(proj / "plan.json", {}) or {}).get("source")
            if src and Path(src) == video:
                return video, proj
        return video, None
    proj = _project(arg)
    return _source(_plan(proj), proj), proj


# ---------- commands ----------

def cmd_setup(a) -> int:
    from clipper import setup
    return 0 if setup.setup() else 1


def cmd_doctor(a) -> int:
    from clipper import setup
    return 0 if setup.setup(doctor_only=True) else 1


def cmd_get(a) -> int:
    from clipper import fetch, hearing, hotspots
    t0 = time.time()
    proj = fetch.get(a.link, a.minutes)
    video = _source(_plan(proj), proj)
    hearing.transcribe(video, proj)
    chunks = hotspots.scan(video, proj)
    log(f"\nDone in {time.time() - t0:.0f} s. Read every notes file:")
    for c in chunks:
        log(f"  {c}")
    log(f"Video: {video}")
    log(f"Plan:  {proj / 'plan.json'}")
    log("Next: check each window with gc look, write 2-3 moments into the plan, then: "
        f'gc make "{proj}"')
    return 0


def cmd_look(a) -> int:
    from clipper import frames, sheets
    video, proj = _video_and_project(a.video)
    dur = frames.video_info(video)["dur"]
    start = paths.seconds(a.start) if a.start else 0.0
    end = paths.seconds(a.end) if a.end else start + 36
    if dur:
        start, end = min(start, max(0.0, dur - 0.5)), min(end, dur - 0.05)
    if end <= start:
        raise SystemExit(f"--to must be after --from (the video is {paths.clock(dur)} long).")
    out_dir = proj / "looks" if proj else paths.WORK / "looks"
    out = out_dir / f"{paths.slug(video.stem, 24)}_{start:.0f}-{end:.0f}_every{a.every:g}.jpg"
    sheets.contact_sheet(video, out, start, end, every=a.every)
    log(f"✓ contact sheet {paths.clock(start)}-{paths.clock(end)}: {out}")
    return 0


def _write_check(mp4: Path, info: dict, moment: dict, cam: dict | None, since: float) -> None:
    """Notes next to the Short for the review page, unless the renderer already wrote its own this run."""
    f = mp4.with_suffix(".json")
    if f.exists() and f.stat().st_mtime >= since:
        return
    paths.save(f, {"ok": bool(info.get("ok")), "notes": list(info.get("notes") or []),
                   "seconds": info.get("seconds"), "a": moment.get("a"), "b": moment.get("b"),
                   "hook": moment.get("hook"), "caption": moment.get("caption"), "cam": cam})


def _cam_for(m: dict, video: Path, start: float, end: float, default: dict | None = None) -> tuple[dict | None, bool]:
    """The facecam box of one moment: given in the plan, switched off, or found. Returns (box, usable)."""
    from clipper import facecam
    given = m.get("cam") if isinstance(m.get("cam"), dict) else None
    if given is None and m.get("facecam") is not False and isinstance(default, dict):
        given = default
    if given is not None:
        try:
            cam = {k: int(given[k]) for k in ("x", "y", "w", "h")}
        except (KeyError, ValueError, TypeError):
            log('✗ "cam" needs x, y, w, h in the video\'s pixels: skipped')
            return None, False
        log("  facecam: the box given in the plan")
        return cam, True
    if m.get("facecam") is False:
        log("  facecam: off for this moment")
        return None, True
    cam = facecam.detect(video, start, end)
    how = ""
    if cam:
        how = ("the webcam's edges measured" if cam.get("measured") else "sized from the face") + \
              (", read from the stream around this moment" if cam.get("nearby") else "")
    log(f"  facecam: found ({cam['w']}x{cam['h']} at {cam['x']},{cam['y']}; {how})" if cam
        else "  facecam: none found, gameplay goes full height")
    return cam, True


def _make_top5(top: dict, video: Path, words: list, out_dir: Path) -> dict | None:
    from clipper import top5

    def cam_for(item: dict, start: float, end: float) -> dict | None:
        cam, usable = _cam_for(item, video, start, end, top.get("cam"))
        if not usable:
            raise ValueError(f'#{item.get("rank")}: "cam" needs x, y, w, h')
        return cam

    items = top.get("items") or []
    log(f"\n[Top 5] {len(items)} pieces, shuffled, #1 last · {top.get('hook') or '(no hook)'}")
    t0 = time.time()
    try:
        info = top5.build(video, top, words, cam_for, out_dir)
    except Exception as e:
        log(f"✗ the Top 5 failed: {type(e).__name__}: {e}")
        return None
    secs = float(info.get("seconds") or 0)
    if Path(info["mp4"]).exists():
        log(f"{'✓' if info.get('ok') else '!'} {info['mp4']} ({secs:.1f} s long, made in {time.time() - t0:.0f} s)")
    for note in info.get("notes") or []:
        log(f"   - {note}")
    return info if Path(info["mp4"]).exists() else None


def _stories(plan: dict) -> list[dict]:
    """plan["story"]: one story (a dict) or several (a list)."""
    raw = plan.get("story")
    raw = [raw] if isinstance(raw, dict) else raw if isinstance(raw, list) else []
    return [s for s in raw if isinstance(s, dict)]


def _make_story(story: dict, video: Path, words: list, out_dir: Path) -> dict | None:
    from clipper import story as st

    def cam_for(s: dict, start: float, end: float) -> dict | None:
        cam, usable = _cam_for(s, video, start, end)
        if not usable:
            raise ValueError('"cam" needs x, y, w, h')
        return cam

    lines = story.get("lines") or []
    first = lines[0] if lines else ""
    first = first.get("say", "") if isinstance(first, dict) else str(first)
    log(f"\n[Story] {len(lines)} lines, a voice over full-screen gameplay · {first or '(no lines)'}")
    t0 = time.time()
    try:
        info = st.build(video, story, words, cam_for, out_dir)
    except Exception as e:
        log(f"✗ the story failed: {type(e).__name__}: {e}")
        return None
    secs = float(info.get("seconds") or 0)
    if Path(info["mp4"]).exists():
        log(f"{'✓' if info.get('ok') else '!'} {info['mp4']} ({secs:.1f} s long, made in {time.time() - t0:.0f} s)")
    for note in info.get("notes") or []:
        log(f"   - {note}")
    return info if Path(info["mp4"]).exists() else None


def cmd_make(a) -> int:
    from clipper import frames, gallery, hearing
    try:
        from clipper import render
    except ImportError as e:
        raise SystemExit(f"The renderer isn't installed yet (scripts/clipper/render.py): {e}")
    proj = _project(a.project)
    plan = _plan(proj)
    video = _source(plan, proj)
    moments = plan.get("moments") or []
    top = plan.get("top5") if isinstance(plan.get("top5"), dict) else None
    stories = _stories(plan)
    if not moments and not top and not stories:
        raise SystemExit(f"No moments in {proj / 'plan.json'} yet. Add them like: "
                         '{"a": 401, "b": 435, "hook": "...", "caption": "..."}')
    words = paths.load(proj / "words.json", None)
    if not isinstance(words, list):
        words = hearing.transcribe(video, proj)
    dur = frames.video_info(video)["dur"]
    out_dir = proj / "shorts"                       # work files (QA sheets, covers, notes) stay in the project
    out_dir.mkdir(parents=True, exist_ok=True)
    log(f"GTA Clipper · making {len(moments)} Short{'s' if len(moments) != 1 else ''}"
        f"{' + 1 Top 5 countdown' if top else ''}"
        f"{f' + {len(stories)} story' if stories else ''} from {proj.name}")
    made = 0
    run_t0, done_n = time.time(), 0
    qa_rows: list[tuple[str, bool, str]] = []
    made_rows: list[dict] = []                      # what `gc done` hands the user

    def keep(info: dict, title: str, about: str, kind: str) -> None:
        made_rows.append({"mp4": str(info["mp4"]), "txt": str(info.get("txt") or ""), "title": title.strip(),
                          "about": str(about or "").strip(), "kind": kind, "ok": bool(info.get("ok")),
                          "seconds": info.get("seconds")})
    for i, m in enumerate(moments, 1):
        try:
            start, end = paths.seconds(m["a"]), paths.seconds(m["b"])
        except (KeyError, ValueError, TypeError):
            log(f'\n✗ moment {i}: it needs "a" and "b" (seconds, or "m:ss")')
            continue
        if dur:
            end = min(end, dur)
        hook = str(m.get("hook") or "").strip()
        caption = str(m.get("caption") or "").strip()
        log(f"\n[{i}/{len(moments)}] {paths.clock(start)}-{paths.clock(end)} ({end - start:.0f} s) · {hook or '(no hook)'}")
        if end - start < 3:
            log("✗ shorter than 3 s: skipped")
            continue
        if not 10 <= end - start <= 60:
            log("! outside 10-60 s: most good Shorts are 15-45 s")
        cam, usable = _cam_for(m, video, start, end)
        if not usable:
            continue
        name = f"{i:02d}_{paths.slug(hook)}"
        t0 = time.time()
        try:
            info = render.build_short(video, start, end, hook, caption, words, cam, out_dir, name, moment=m)
        except Exception as e:
            log(f"✗ moment {i} failed: {type(e).__name__}: {e}")
            continue
        if not isinstance(info, dict) or not info.get("mp4"):
            log(f"✗ moment {i}: the renderer gave no video back")
            continue
        _write_check(Path(info["mp4"]), info, m, cam, t0)
        qa_rows.append((Path(info["mp4"]).name, bool(info.get("ok")), str(info.get("qa_sheet") or "")))
        keep(info, hook or f"Short {i}", m.get("payoff") or "", "moment")
        made += 1
        secs = info.get("seconds") or 0
        log(f"{'✓' if info.get('ok') else '!'} {info['mp4']} ({float(secs):.1f} s long, made in {time.time() - t0:.0f} s)")
        for note in info.get("notes") or []:
            log(f"   - {note}")
        done_n += 1
        rest = len(moments) - i
        if rest:
            each = (time.time() - run_t0) / done_n
            log(f"  Short {i} of {len(moments)} done · about {max(1, round(each * rest))} s for the other {rest}")
    wanted = len(moments)
    if top:
        wanted += 1
        info = _make_top5(top, video, words, out_dir)
        if info:
            made += 1
            qa_rows.append((Path(info["mp4"]).name, bool(info.get("ok")), str(info.get("qa_sheet") or "")))
            keep(info, str(top.get("hook") or "Top 5"), "a Top 5 countdown", "top5")
    for story in stories:
        wanted += 1
        info = _make_story(story, video, words, out_dir)
        if info:
            made += 1
            qa_rows.append((Path(info["mp4"]).name, bool(info.get("ok")), str(info.get("qa_sheet") or "")))
            keep(info, str(info.get("hook") or story.get("hook") or "Story"), "a story told over the gameplay", "story")
    paths.save(out_dir / "made.json", {"made": made_rows})
    gallery.build(out_dir)
    if qa_rows:
        good = sum(1 for _, ok, _ in qa_rows if ok)
        log(f"\nQA: {good} of {len(qa_rows)} passed the automatic checks"
            + ("" if good == len(qa_rows) else " · fix the NEEDS A LOOK ones (notes above) and make them again"))
        log("QA sheets to look at before telling the user (hook, middle, last 4 s; Top 5: each rank's edges; "
            "story: one frame per line):")
        for name, ok, sheet in qa_rows:
            log(f"  {'✓' if ok else '✗'} {sheet or name}")
    log(f"\n{made} of {wanted} Shorts made (work folder: {out_dir})")
    log("Next, after the QA above is clean: gc done  (puts only the finished videos in the user's folder and opens it)")
    return 0 if made else 1


def _unique(folder: Path, stem: str, ours: set[str]) -> Path:
    """folder/stem.mp4, or 'stem (2).mp4' when a file of that name is there and isn't one this project put there."""
    for n in range(1, 100):
        f = folder / (f"{stem}.mp4" if n == 1 else f"{stem} ({n}).mp4")
        if not f.exists() or str(f) in ours:
            return f
    return folder / f"{stem} ({int(time.time())}).mp4"


def cmd_done(a) -> int:
    """Copy the finished Shorts of the last `gc make` into the user's folder: only the videos, named
    'dd-mm-yyyy Hook.mp4'. Shorts this project put there before are replaced, nothing else is touched."""
    import shutil
    proj = _project(a.project)
    rows = (paths.load(proj / "shorts" / "made.json", {}) or {}).get("made") or []
    rows = [r for r in rows if Path(r.get("mp4", "")).is_file()]
    if not rows:
        raise SystemExit(f"No Shorts made yet for {proj.name}. Run gc make first.")
    give = rows if a.all else [r for r in rows if r.get("ok")]
    held = [r for r in rows if r not in give]
    if not give:
        raise SystemExit("None passed the checks yet: fix them and make again (or gc done --all after your eye check).")
    folder = Path(os.path.expanduser(a.to)) if a.to else paths.shorts_folder()
    folder.mkdir(parents=True, exist_ok=True)
    record = proj / "shorts" / "delivered.json"
    before = set((paths.load(record, {}) or {}).get("files") or [])
    for old in before:                               # this project's earlier hand-over: replaced, not piled up
        try:
            Path(old).unlink()
        except OSError:
            pass
    stamp, files = paths.day_stamp(), []
    for r in give:
        dst = _unique(folder, f"{stamp} {paths.file_name(r.get('title') or 'Short')}", before | set(files))
        shutil.copy2(r["mp4"], dst)
        files.append(str(dst))
        secs = float(r.get("seconds") or 0)
        log(f"✓ {dst.name}  ({secs:.0f} s){'  · ' + r['about'] if r.get('about') else ''}")
        txt = Path(r.get("txt") or "")
        if txt.is_file():
            post = " / ".join(x.strip() for x in txt.read_text(encoding="utf-8", errors="replace").split("\n") if x.strip())
            log(f"    post text: {post}")
    paths.save(record, {"files": files, "folder": str(folder)})
    for r in held:
        log(f"  left out (needs a look): {Path(r['mp4']).name}")
    log(f"\n{len(files)} Short{'s' if len(files) != 1 else ''} in {folder}")
    log(f"Link for the user: {folder.resolve().as_uri()}")
    if not a.no_open:
        paths.open_path(folder)
    return 0


def cmd_voices(a) -> int:
    """Three narrator voices reading the same 10 seconds, to let the user pick one for story Shorts."""
    from clipper import voice
    out = Path(os.path.expanduser(a.out)) if a.out else paths.WORK / "voice-samples"
    out.mkdir(parents=True, exist_ok=True)
    text = ("One GTA player thought an airboat could outrun four police cruisers. So he floated straight into "
            "the swamp, and the cops followed him right in. "
            "Twenty minutes later, only one of them was still dry.")
    for v in a.voice or ["am_michael", "am_fenrir", "af_heart"]:
        f = voice.sample(v, text, out / f"voice_{v}.wav")
        log(f"✓ {v}: {f}")
    log('Pick one and set "voice" on the story (or "story_voice" in settings.json). Default: am_michael.')
    return 0


def cmd_formats(a) -> int:
    out = paths.SKILL_DIR / "assets" / "formats.jpg"          # real frames of the 6 kinds, shipped with the skill
    if not out.is_file():
        raise SystemExit(f"The formats picture is missing ({out}). Reinstall the skill.")
    log(f"✓ the 6 kinds of Short, side by side (real frames): {out}")
    if not a.no_open:
        paths.open_path(out)
    return 0


def cmd_review(a) -> int:
    from clipper import gallery
    proj = _project(a.project)
    if not (proj / "shorts").is_dir():
        raise SystemExit(f"No Shorts made yet for {proj.name}. Run gc make first.")
    page = gallery.build(proj / "shorts")
    log(f"Review page: {page}")
    paths.open_path(page)
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="gc", description="GTA Clipper: one link in, finished vertical Shorts out.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("setup", help="install check + download the speech model (once)")
    sub.add_parser("doctor", help="check every piece, change nothing")
    g = sub.add_parser("get", help="download / open a video, listen to it, write the hot-spot notes")
    g.add_argument("link", help="a YouTube / Twitch / Kick / TikTok link, or a video file")
    g.add_argument("--minutes", type=float, default=40, help="long streams: how many minutes to fetch (40)")
    lk = sub.add_parser("look", help="contact sheet of a window of the video")
    lk.add_argument("video", help="the video file (or its project)")
    lk.add_argument("--from", dest="start", help="start, seconds or m:ss (0)")
    lk.add_argument("--to", dest="end", help="end, seconds or m:ss (start + 36 s)")
    lk.add_argument("--every", type=float, default=2.0, help="seconds between frames (2)")
    mk = sub.add_parser("make", help="render every moment of a project's plan.json")
    mk.add_argument("project", nargs="?", help="project folder or name (newest when left out)")
    mk.add_argument("--no-open", action="store_true", help=argparse.SUPPRESS)   # older instructions; make opens nothing
    dn = sub.add_parser("done", help="put the finished Shorts in the user's folder (only the videos) and open it")
    dn.add_argument("project", nargs="?", help="project folder or name (newest when left out)")
    dn.add_argument("--all", action="store_true", help="also the ones the checks flagged (after your eye check)")
    dn.add_argument("--to", help="another folder (default: the folder Claude was opened in)")
    dn.add_argument("--no-open", action="store_true", help="don't open the folder")
    vc = sub.add_parser("voices", help="samples of the narrator voices for story Shorts")
    vc.add_argument("--out", help="folder for the samples (~/GTAClipper/voice-samples)")
    vc.add_argument("--voice", action="append", help="a Kokoro voice name (repeat for more)")
    fm = sub.add_parser("formats", help="open a picture of the kinds of Short (to show the user)")
    fm.add_argument("--no-open", action="store_true", help="only write the picture")
    rv = sub.add_parser("review", help="(optional) a page with a project's Shorts, post texts and QA notes")
    rv.add_argument("project", nargs="?", help="project folder or name (newest when left out)")
    a = ap.parse_args(argv)
    commands = {"setup": cmd_setup, "doctor": cmd_doctor, "get": cmd_get, "look": cmd_look, "make": cmd_make,
                "voices": cmd_voices, "formats": cmd_formats, "done": cmd_done, "review": cmd_review}
    try:
        return commands[a.cmd](a) or 0
    except KeyboardInterrupt:
        log("\nstopped.")
        return 130


if __name__ == "__main__":
    sys.exit(main())
