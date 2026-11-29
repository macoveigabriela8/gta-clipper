"""The narrator for format 6 (story over gameplay): text in, a voice track out, with the time of every word.

- Kokoro (default): free, runs on this computer, Apache-2.0 (fine on monetised Shorts), no account. The pip package
  kokoro-onnx carries its own espeak-ng (no Homebrew, no system install, no admin), the same on Mac and Windows.
  Its model (88 MB) and voices (27 MB) download once into ~/GTAClipper/.models/kokoro on first use, checked by SHA-256.
- ElevenLabs (optional): only when the plan asks for it ("voice": "elevenlabs") and ELEVENLABS_API_KEY is set.
  Its free plan is non-commercial: monetised Shorts need a paid plan.

Each sentence is spoken on its own (natural intonation), its silence trimmed, and the sentences joined with a short
pause. The words' times come from listening to that voice track with the skill's own speech-to-text, matched to the
script's words, so the captions show exactly what is said, when it is said."""
from __future__ import annotations

import difflib
import hashlib
import json
import os
import re
import urllib.error
import urllib.request
import wave
from pathlib import Path

import numpy as np

from .paths import MODELS, log, run, ffmpeg, setting

RATE = 24000                    # Kokoro's sample rate (ElevenLabs is asked for the same)
DEFAULT_VOICE = "am_michael"    # a calm US male narrator (the reference reel's narrator is male, ~130 Hz)
SPEED = 1.3                     # Kokoro at 1.0 says ~2.4 words a second; the reference reel says 3.7
SENTENCE_GAP = 0.25             # pause between two sentences (the reel: 0.30-0.36 s at a full stop)
TRIM_DB = -45.0                 # quieter than this at a sentence's edges is silence
ELEVEN_VOICE = "pNInz6obpgDQGcFmaJgB"   # ElevenLabs' premade "Adam" (any voice id works: "elevenlabs:<id>")
_RELEASE = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/"
MODEL_FILES = {                 # name: (sha256, bytes); int8 measured as clear as fp16 / fp32 (speech-to-text 0.973-0.974)
    "kokoro-v1.0.int8.onnx": ("6e742170d309016e5891a994e1ce1559c702a2ccd0075e67ef7157974f6406cb", 92361271),
    "voices-v1.0.bin": ("bca610b8308e8d99f32e6fe4197e7ec01679264efed0cac9140fe9c29f1fbf7d", 28214398),
}
KOKORO_DIR = MODELS / "kokoro"
_kokoro = None


# ---------- the script ----------

def tokens(lines: list[str]) -> list[dict]:
    """Every word of the story in order: {"w" (as written, punctuation kept), "line" (index), "key" (for matching)}."""
    out = []
    for li, text in enumerate(lines):
        for w in str(text).split():
            out.append({"w": w, "line": li, "key": key(w)})
    return out


def key(w: str) -> str:
    """A word reduced for matching what was heard against what was written: lower case, letters and digits."""
    return re.sub(r"[^a-z0-9]", "", str(w).lower().replace("’", "'"))


def sentences(toks: list[dict]) -> list[list[int]]:
    """Token indexes grouped into sentences (a word ending in . ! ? closes one)."""
    out, cur = [], []
    for i, t in enumerate(toks):
        cur.append(i)
        if re.search(r"[.!?…][\"')\]]*$", t["w"]):
            out.append(cur)
            cur = []
    if cur:
        out.append(cur)
    return out


# ---------- Kokoro ----------

def _download(name: str) -> Path:
    sha, size = MODEL_FILES[name]
    dest = KOKORO_DIR / name
    if dest.is_file() and dest.stat().st_size == size:
        return dest
    KOKORO_DIR.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(dest.name + ".part")
    log(f"  getting the voice model {name} ({size / 1e6:.0f} MB, once)…")
    h, got, shown = hashlib.sha256(), 0, 0
    with urllib.request.urlopen(_RELEASE + name, timeout=60) as r, open(part, "wb") as f:
        while True:
            block = r.read(1 << 20)
            if not block:
                break
            f.write(block)
            h.update(block)
            got += len(block)
            if size and got * 100 // size >= shown + 25:
                shown = got * 100 // size // 25 * 25
                log(f"    {shown}%")
    if h.hexdigest() != sha:
        part.unlink(missing_ok=True)
        raise RuntimeError(f"the voice model {name} came down damaged (checksum differs): run it again")
    os.replace(part, dest)
    return dest


def have_kokoro() -> bool:
    return all((KOKORO_DIR / n).is_file() and (KOKORO_DIR / n).stat().st_size == s for n, (_, s) in MODEL_FILES.items())


def _load_kokoro():
    global _kokoro
    if _kokoro is None:
        model, voices = (_download(n) for n in MODEL_FILES)
        from kokoro_onnx import Kokoro
        _kokoro = Kokoro(str(model), str(voices))
    return _kokoro


def kokoro_voices() -> list[str]:
    return sorted(_load_kokoro().get_voices())


def _kokoro_say(text: str, voice: str, speed: float) -> np.ndarray:
    k = _load_kokoro()
    if voice not in k.get_voices():
        raise ValueError(f'"{voice}" is not a Kokoro voice. Try am_michael, am_fenrir, af_heart, bm_george.')
    lang = "en-gb" if voice[:1] == "b" else "en-us"
    samples, sr = k.create(text, voice=voice, speed=speed, lang=lang)
    x = np.asarray(samples, dtype=np.float32).reshape(-1)
    if sr != RATE:
        x = np.interp(np.arange(0, len(x), sr / RATE), np.arange(len(x)), x).astype(np.float32)
    return x


# ---------- ElevenLabs (optional) ----------

def eleven_key() -> str:
    return (os.environ.get("ELEVENLABS_API_KEY") or str(setting("elevenlabs_api_key") or "")).strip()


def _eleven_say(text: str, voice_id: str) -> np.ndarray:
    key_ = eleven_key()
    if not key_:
        raise RuntimeError('"voice": "elevenlabs" needs ELEVENLABS_API_KEY set (or use a Kokoro voice, free)')
    body = json.dumps({"text": text, "model_id": "eleven_multilingual_v2",
                       "voice_settings": {"stability": 0.45, "similarity_boost": 0.8, "speed": 1.1}}).encode()
    req = urllib.request.Request(
        f"https://api.elevenlabs.io/v1/text-to-speech/{voice_id}?output_format=pcm_24000", body,
        {"Content-Type": "application/json", "xi-api-key": key_, "Accept": "audio/pcm"})
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            raw = r.read()
    except urllib.error.HTTPError as e:              # never print the key; ElevenLabs' own reason is enough
        raise RuntimeError(f"ElevenLabs said no ({e.code}): {e.read()[:200].decode('utf-8', 'replace')}") from None
    return np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0


# ---------- the track ----------

def _trim(x: np.ndarray) -> np.ndarray:
    """Cut the silence before and after a spoken sentence (keeping 20 ms of air)."""
    win = int(0.01 * RATE)
    if len(x) < win * 3:
        return x
    rms = np.sqrt(np.convolve(x * x, np.ones(win) / win, mode="same"))
    loud = np.where(20 * np.log10(rms + 1e-9) > TRIM_DB)[0]
    if not loud.size:
        return x
    pad = int(0.02 * RATE)
    return x[max(0, loud[0] - pad):min(len(x), loud[-1] + pad)]


def engine_of(voice: str | None) -> tuple[str, str]:
    """("kokoro", voice name) or ("elevenlabs", voice id) from the plan's "voice" (or the "story_voice" setting)."""
    v = str(voice or setting("story_voice") or DEFAULT_VOICE).strip()
    if v.lower().startswith("elevenlabs"):
        return "elevenlabs", (v.split(":", 1)[1].strip() if ":" in v else ELEVEN_VOICE)
    return "kokoro", v


def speak(toks: list[dict], voice: str | None, wav: Path, speed: float | None = None) -> dict:
    """Say the story sentence by sentence into one 24 kHz mono wav. Returns {"engine", "voice", "spans"
    ([start, end] of every sentence in the track, seconds), "seconds"}."""
    engine, name = engine_of(voice)
    speed = float(speed or SPEED)
    parts, spans, t = [], [], 0.0
    gap = np.zeros(int(SENTENCE_GAP * RATE), dtype=np.float32)
    for n, idx in enumerate(sentences(toks)):
        text = " ".join(toks[i]["w"] for i in idx)
        x = _trim(_kokoro_say(text, name, speed) if engine == "kokoro" else _eleven_say(text, name))
        if n:
            parts.append(gap)
            t += len(gap) / RATE
        spans.append([round(t, 3), round(t + len(x) / RATE, 3)])
        parts.append(x)
        t += len(x) / RATE
    track = np.concatenate(parts) if parts else np.zeros(RATE, dtype=np.float32)
    peak = float(np.max(np.abs(track))) or 1.0
    track = track * min(1.0, 0.89 / peak)
    Path(wav).parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(wav), "wb") as f:
        f.setnchannels(1)
        f.setsampwidth(2)
        f.setframerate(RATE)
        f.writeframes((np.clip(track, -1, 1) * 32767).astype("<i2").tobytes())
    return {"engine": engine, "voice": name, "spans": spans, "seconds": round(len(track) / RATE, 3)}


def listen(audio_file: Path, work: Path) -> list[dict]:
    """What the skill's speech-to-text hears in a sound file: [{"w", "start", "end"}] (seconds of that file)."""
    from . import hearing
    wav16 = hearing.extract_wav(Path(audio_file), Path(work) / f"{Path(audio_file).stem}.16k.wav")
    audio = hearing.read_wav(wav16)
    model = hearing.load_model()
    import warnings
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        segs, _ = model.transcribe(audio, beam_size=5, word_timestamps=True, condition_on_previous_text=False)
        return [{"w": (w.word or "").strip(), "start": round(float(w.start), 3), "end": round(float(w.end), 3)}
                for s in segs for w in (s.words or []) if (w.word or "").strip()]


def match(script: list[str], heard: list[dict]) -> list[int | None]:
    """For every script word, the index of the heard word it matches (None when not heard as such). Numbers are
    often written one way and heard another ("25" / "twenty-five"): those stay None and get their time from their
    neighbours."""
    a = [key(w) for w in script]
    b = [key(h["w"]) for h in heard]
    out: list[int | None] = [None] * len(a)
    for blk in difflib.SequenceMatcher(None, a, b, autojunk=False).get_matching_blocks():
        for k in range(blk.size):
            if a[blk.a + k]:
                out[blk.a + k] = blk.b + k
    return out


def timings(toks: list[dict], heard: list[dict], spans: list[list[float]]) -> tuple[list[dict], float]:
    """The script's words with times: heard times where they match, else shared out by letters between the matched
    neighbours, inside the sentence's own span. Returns (words, share of words heard)."""
    groups = sentences(toks)
    pick = match([t["w"] for t in toks], heard)
    hit = sum(1 for p in pick if p is not None)
    words = [dict(t, start=None, end=None) for t in toks]
    for g, (s0, s1) in zip(groups, spans):
        for i in g:
            if pick[i] is not None:
                h = heard[pick[i]]
                words[i]["start"] = min(max(h["start"], s0), s1)
                words[i]["end"] = min(max(h["end"], words[i]["start"] + 0.04), s1)
        words[g[0]]["start"] = s0                      # a sentence starts where its sound starts (trimmed exactly)
        if words[g[0]]["end"] is not None and words[g[0]]["end"] <= s0 + 0.04:
            words[g[0]]["end"] = None
        _fill(words, g, s0, s1)
    for i in range(1, len(words)):                     # in order, never overlapping
        if words[i]["start"] < words[i - 1]["start"] + 0.04:
            words[i]["start"] = words[i - 1]["start"] + 0.04
        words[i - 1]["end"] = min(words[i - 1]["end"], max(words[i]["start"], words[i - 1]["start"] + 0.04))
    for w in words:
        w["start"], w["end"] = round(w["start"], 3), round(max(w["end"], w["start"] + 0.04), 3)
    return words, hit / max(1, len(toks))


def _fill(words: list[dict], g: list[int], s0: float, s1: float) -> None:
    """Missing starts / ends inside one sentence: shared out by letter count between the known times. The first
    word always has its start (the sentence's own start)."""
    weight = lambda i: max(1, len(words[i]["key"]))
    anchors = [k for k, i in enumerate(g) if words[i]["start"] is not None]
    bounds = anchors + [len(g)]
    for k0, k1 in zip(bounds, bounds[1:]):
        gap = list(range(k0 + 1, k1))
        t1 = words[g[k1]]["start"] if k1 < len(g) else s1
        own_end = words[g[k0]]["end"]
        if not gap:
            if own_end is None or own_end > t1:
                words[g[k0]]["end"] = max(t1, words[g[k0]]["start"] + 0.04)
            continue
        if own_end is not None and own_end < t1:
            t = own_end
        else:                                          # the anchor's end is unknown too: share its time as well
            gap, t = [k0] + gap, words[g[k0]]["start"]
        total = sum(weight(g[k]) for k in gap)
        span = max(0.04 * len(gap), t1 - t)
        for k in gap:
            d = span * weight(g[k]) / total
            if k != k0:
                words[g[k]]["start"] = t
            words[g[k]]["end"] = t + d
            t += d


def loudness_of(path: Path) -> float | None:
    """Integrated LUFS of a sound file (None when silent / unreadable)."""
    p = run([ffmpeg(), "-hide_banner", "-nostdin", "-nostats", "-i", str(path), "-af", "ebur128", "-f", "null", "-"])
    found = re.findall(r"\bI:\s+(-?inf|-?[\d.]+)\s+LUFS", p.stderr or "")
    if not found or "inf" in found[-1]:
        return None
    v = float(found[-1])
    return v if v > -70 else None


def sample(voice: str, text: str, out: Path, speed: float | None = None) -> Path:
    """A short sample of one voice (to let the user choose)."""
    speak(tokens([text]), voice, out, speed)
    return out
