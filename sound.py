"""Sound design for the finished video. Runs AFTER render.py and BEFORE upload.py.

Three independent features, all off by default and switched on in the workflow:
  SOUND_GAP_CLEAN=1    silence short noises the voice model leaves between stories
  SOUND_TRANSITIONS=1  short "new story" sound at every story change
  SOUND_MUSIC=1        quiet news music bed under the whole video

The video picture is not re-encoded, only the audio track is replaced.
If anything fails, video.mp4 is left exactly as render.py made it.
"""
import json
import os
import subprocess
import sys
import traceback
import wave
from pathlib import Path

GAP_CLEAN = os.getenv("SOUND_GAP_CLEAN", "0") == "1"
TRANSITIONS = os.getenv("SOUND_TRANSITIONS", "0") == "1"
MUSIC = os.getenv("SOUND_MUSIC", "0") == "1"

# Your own files in the repo root are used when they exist; otherwise a built-in sound is generated.
MUSIC_FILE = Path(os.getenv("MUSIC_FILE", "music.mp3"))
TRANSITION_FILE = Path(os.getenv("TRANSITION_FILE", "transition.mp3"))
MUSIC_DB = float(os.getenv("MUSIC_DB", "-24"))              # music level (more negative = quieter)
TRANSITION_DB = float(os.getenv("TRANSITION_DB", "-10"))    # story-change sound level

# Gap cleaning: a sound at the edge of a story counts as noise when it is cut off from the
# speech by a pause and is either very short, or short and not a voice.
GAP_MIN_PAUSE = float(os.getenv("SOUND_GAP_MIN_PAUSE", "0.16"))   # seconds of quiet that isolate it
GAP_SHORT = float(os.getenv("SOUND_GAP_SHORT", "0.30"))           # up to this long: always noise
GAP_UNVOICED = float(os.getenv("SOUND_GAP_UNVOICED", "1.5"))      # up to this long: noise if not a voice
# The voice model also ends some answers with a loud hiss right after the last word. It is
# recognised as noise-like sound that is as loud as the loudest speech, in the last part of a story.
BURST_TAIL = float(os.getenv("SOUND_BURST_TAIL", "0.6"))          # seconds at the end that are checked
BURST_DB = float(os.getenv("SOUND_BURST_DB", "-2"))               # loudness vs. the loud speech level
BURST_MIN = float(os.getenv("SOUND_BURST_MIN", "0.03"))           # shortest burst that counts

SR = 48000


def run(cmd):
    r = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
    if r.returncode != 0:
        raise RuntimeError(f"ffmpeg failed:\n{r.stderr[-1500:]}")


def duration(path):
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                        "-of", "default=nw=1:nk=1", str(path)],
                       capture_output=True, text=True, check=True)
    return float(r.stdout.strip())


def latest_day_dir():
    days = sorted(p for p in Path("daily").glob("*") if (p / "video.mp4").exists())
    return days[-1] if days else None


def write_wav(path, data, sr=SR):
    import numpy as np
    peak = float(abs(data).max()) or 1.0
    pcm = (data / peak * 0.7 * 32767).astype(np.int16)          # peak at about -3 dB
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(pcm.tobytes())


# ---------------- built-in sounds ----------------

def synth_transition(path):
    """Short rising whoosh into a soft two-note chime (about 0.8 s)."""
    import numpy as np
    rng = np.random.default_rng(7)
    n = int(SR * 0.8)
    t = np.arange(n) / SR
    out = np.zeros(n)

    rise = 0.30                                               # the chime lands here
    m = int(SR * rise)
    tr = t[:m]
    env = (tr / rise) ** 2
    sweep = np.sin(2 * np.pi * (300 * tr + (1500 - 300) / (2 * rise) * tr ** 2))
    noise = np.convolve(rng.standard_normal(m), np.ones(12) / 12, mode="same")
    out[:m] += env * (0.35 * sweep + 0.9 * noise)

    th = t[m:] - rise
    thump = np.sin(2 * np.pi * (55 * th + 45 * 0.06 * (1 - np.exp(-th / 0.06)))) * np.exp(-th / 0.10)
    chime = (np.sin(2 * np.pi * 1046.5 * th) + 0.8 * np.sin(2 * np.pi * 1568.0 * th)
             + 0.25 * np.sin(2 * np.pi * 2093.0 * th)) * np.exp(-th / 0.16)
    hit = 0.9 * thump + 0.5 * chime
    hit[:int(SR * 0.004)] *= np.linspace(0, 1, int(SR * 0.004))
    out[m:] += hit

    fade = int(SR * 0.05)
    out[-fade:] *= np.linspace(1, 0, fade)
    write_wav(path, out)


def synth_music(path):
    """Loopable news bed: low pulse, soft pad, quiet ticker. 4 bars at 100 BPM (9.6 s)."""
    import numpy as np
    beat = 0.6
    bar = 4 * beat
    chords = [                                               # (bass note, pad notes) per bar
        (110.00, (220.00, 261.63, 329.63)),                  # A minor
        (110.00, (220.00, 261.63, 329.63)),
        (87.31, (174.61, 220.00, 261.63)),                   # F
        (98.00, (196.00, 246.94, 293.66)),                   # G
    ]
    n_bar = int(SR * bar)
    out = np.zeros(n_bar * len(chords))
    tb = np.arange(n_bar) / SR

    edge = int(SR * 0.25)
    pad_env = np.ones(n_bar)
    pad_env[:edge] = np.linspace(0, 1, edge)
    pad_env[-edge:] = np.linspace(1, 0, edge)
    pulse = 0.75 + 0.25 * np.cos(2 * np.pi * tb / (beat / 2))  # gentle eighth-note movement

    n8 = int(SR * beat / 2)
    t8 = np.arange(n8) / SR
    att = np.minimum(1.0, t8 / 0.005)
    n16 = int(SR * beat / 4)
    t16 = np.arange(n16) / SR

    for b, (bass, notes) in enumerate(chords):
        seg = np.zeros(n_bar)
        for f in notes:                                      # pad
            for det in (1.0, 1.004):
                seg += 0.5 * (np.sin(2 * np.pi * f * det * tb)
                              + 0.30 * np.sin(2 * np.pi * 2 * f * det * tb)
                              + 0.12 * np.sin(2 * np.pi * 3 * f * det * tb))
        seg *= 0.10 * pad_env * pulse
        for k in range(8):                                   # bass pulse on every eighth note
            note = (np.sin(2 * np.pi * bass * t8) + 0.5 * np.sin(2 * np.pi * 2 * bass * t8)) \
                   * np.exp(-t8 / 0.11) * att
            seg[k * n8:(k + 1) * n8] += (0.55 if k % 2 == 0 else 0.38) * note
        for k in range(16):                                  # ticker on every sixteenth note
            tick = np.sin(2 * np.pi * 1760.0 * t16) * np.exp(-t16 / 0.012) * np.minimum(1.0, t16 / 0.002)
            seg[k * n16:(k + 1) * n16] += (0.07 if k % 4 == 0 else 0.035) * tick
        out[b * n_bar:(b + 1) * n_bar] = seg
    write_wav(path, out)


# ---------------- noise between stories ----------------

def voiced_share(x, sr):
    """Share of 40 ms frames that have a voice pitch (60-300 Hz)."""
    import numpy as np
    fl, hop = int(sr * 0.04), int(sr * 0.02)
    lo, hi = int(sr / 300), int(sr / 60)
    voiced = frames = 0
    for i in range(0, max(0, len(x) - fl), hop):
        f = x[i:i + fl] - x[i:i + fl].mean()
        frames += 1
        if np.sqrt((f ** 2).mean()) < 32768 * 10 ** (-40 / 20):
            continue
        ac = np.correlate(f, f, "full")[fl - 1:]
        k = lo + int(np.argmax(ac[lo:hi]))
        if ac[k] > 0.45 * ac[0]:
            voiced += 1
    return voiced / frames if frames else 0.0


def tail_burst(data, sr, loud_db):
    """Start (seconds) of a loud hiss at the end of a part, or None."""
    import numpy as np
    flen = int(sr * 0.005)
    first = max(0, len(data) - int(sr * BURST_TAIL))
    tail = data[first:]
    nf = len(tail) // flen
    if nf < 10:
        return None
    x = tail[:nf * flen].reshape(nf, flen)
    db = 20 * np.log10(np.sqrt((x ** 2).mean(axis=1)) / 32768 + 1e-9)
    zcr = (np.diff(np.signbit(x), axis=1) != 0).mean(axis=1)
    hits = np.where((zcr > 0.25) & (db > loud_db + BURST_DB))[0]
    if len(hits) * 0.005 < BURST_MIN:
        return None
    k = int(hits[0])
    voiced_after = (zcr[k:] < 0.12) & (db[k:] > loud_db - 20)     # real speech after it: leave it alone
    if voiced_after.sum() * 0.005 > 0.04:
        return None
    for _ in range(6):                                        # step back to where the burst begins
        if k > 0 and db[k - 1] > loud_db - 10:
            k -= 1
        else:
            break
    return max(0.0, (first + k * flen) / sr - 0.010)


def speech_span(wav_path):
    """(start_sec, end_sec, length_sec) of the real speech in a part, without edge noises.
    Returns None when nothing needs to be cut."""
    import numpy as np
    with wave.open(str(wav_path), "rb") as w:
        sr = w.getframerate()
        ch = w.getnchannels()
        data = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(np.float32)
    if ch > 1:
        data = data.reshape(-1, ch).mean(axis=1)
    flen = int(sr * 0.02)
    nf = len(data) // flen
    if nf < 25:
        return None
    x = data[:nf * flen].reshape(nf, flen)
    db = 20 * np.log10(np.sqrt((x ** 2).mean(axis=1)) / 32768 + 1e-9)
    loud_db = float(np.percentile(db, 95))
    length = len(data) / sr
    burst = tail_burst(data, sr, loud_db)
    active = db > max(loud_db - 35, -55)

    gap = max(1, round(GAP_MIN_PAUSE / 0.02))
    islands = []                                             # [first frame, end frame) of each sound
    start = None
    for i, a in enumerate(list(active) + [False]):
        if a and start is None:
            start = i
        elif not a and start is not None:
            if islands and start - islands[-1][1] < gap:
                islands[-1][1] = i
            else:
                islands.append([start, i])
            start = None
    if len(islands) < 2:
        return (0.0, burst, length) if burst is not None else None
    total = sum(b - a for a, b in islands)

    def is_noise(a, b):
        sec = (b - a) * 0.02
        if sec <= GAP_SHORT:
            return True
        if sec <= GAP_UNVOICED:
            return voiced_share(data[a * flen:b * flen], sr) < 0.2
        return False

    lo, hi, dropped = 0, len(islands), 0
    for _ in range(3):                                       # at most 3 noises per edge
        a, b = islands[hi - 1]
        if hi - lo > 1 and dropped + (b - a) <= 0.25 * total and is_noise(a, b):
            hi -= 1
            dropped += b - a
        else:
            break
    for _ in range(3):
        a, b = islands[lo]
        if hi - lo > 1 and dropped + (b - a) <= 0.25 * total and is_noise(a, b):
            lo += 1
            dropped += b - a
        else:
            break
    pad = 4                                                  # keep 80 ms around the speech
    s = 0.0 if lo == 0 else max(0, islands[lo][0] - pad) * 0.02
    e = length if hi == len(islands) else min(nf, islands[hi - 1][1] + pad) * 0.02
    if burst is not None:
        e = min(e, burst)
    if s == 0.0 and e >= length:
        return None
    return s, e, length


def mute_windows(day_dir, parts):
    """Time ranges of the narration to silence: noises before/after the speech of each part."""
    windows = []
    for p in parts:
        wav = day_dir / (p.get("audio") or "")
        if not wav.is_file() or wav.suffix.lower() != ".wav":
            continue
        try:
            span = speech_span(wav)
        except Exception as e:
            print(f"  [!] {p['id']}: noise check failed ({e})")
            continue
        if not span:
            continue
        s, e, length = span
        if s > 0:
            windows.append((p["start"], p["start"] + s))
            print(f"  {p['id']}: silencing {s:.2f}s of noise before the story")
        if e < length:
            windows.append((p["start"] + e, p["start"] + length))
            print(f"  {p['id']}: silencing {length - e:.2f}s of noise after the story")
    return windows


# ---------------- mix ----------------

def main():
    if not (GAP_CLEAN or TRANSITIONS or MUSIC):
        print("Sound design is off - skipping")
        return
    day_dir = latest_day_dir()
    if day_dir is None or not (day_dir / "audio.json").exists():
        print("No finished video found - skipping")
        return
    audio = json.loads((day_dir / "audio.json").read_text(encoding="utf-8"))
    parts = audio["parts"]
    narration = day_dir / audio["narration"]
    video = day_dir / "video.mp4"
    total = duration(video)
    pause = float(audio.get("pause", 0.6))
    sound_dir = day_dir / "sound"
    sound_dir.mkdir(exist_ok=True)

    # the voice goes to both speakers at its original level; time is counted from its first sample
    voice = "[0:a]aresample=48000,asetpts=N/SR/TB,pan=stereo|c0=c0|c1=c0"
    if GAP_CLEAN:
        print("Checking for noise between stories...")
        windows = mute_windows(day_dir, parts)
        if not windows:
            print("  none found")
        if windows:
            # small audio blocks, so that the silencing starts and ends exactly where the noise does
            gate = "+".join(f"between(t,{a:.3f},{b:.3f})" for a, b in windows)
            voice += f",asetnsamples=n=64:p=0,volume=0:enable='{gate}'"
    filters = [voice + "[voice]"]
    inputs = ["-i", str(narration)]
    mix = ["[voice]"]
    n = 1

    if MUSIC:
        if MUSIC_FILE.is_file():
            music = MUSIC_FILE
            print(f"Music: {music}")
        else:
            music = sound_dir / "music_builtin.wav"
            synth_music(music)
            print(f"Music: built-in news bed ({MUSIC_FILE} not found in the repo)")
        inputs += ["-stream_loop", "-1", "-i", str(music)]
        fade_out = max(0.0, total - 2.5)
        filters.append(f"[{n}:a]aresample=48000,aformat=channel_layouts=stereo,volume={MUSIC_DB}dB,"
                       f"afade=t=in:d=1.5,afade=t=out:st={fade_out:.3f}:d=2.5[music]")
        mix.append("[music]")
        n += 1

    if TRANSITIONS and len(parts) > 1:
        if TRANSITION_FILE.is_file():
            sting = TRANSITION_FILE
            lead = 0.0
            print(f"Story-change sound: {sting}")
        else:
            sting = sound_dir / "transition_builtin.wav"
            synth_transition(sting)
            lead = 0.30                                      # the chime sits 0.30 s into the built-in sound
            print(f"Story-change sound: built-in ({TRANSITION_FILE} not found in the repo)")
        # the sound starts in the pause, so that its accent lands just before the new story
        times = [max(0.0, p["start"] - max(pause, lead + 0.1)) for p in parts[1:]]
        inputs += ["-i", str(sting)]
        labels = "".join(f"[s{k}]" for k in range(len(times)))
        filters.append(f"[{n}:a]aresample=48000,aformat=channel_layouts=stereo,"
                       f"volume={TRANSITION_DB}dB,asplit={len(times)}{labels}")
        for k, t in enumerate(times):
            filters.append(f"[s{k}]adelay={int(t * 1000)}:all=1[d{k}]")
            mix.append(f"[d{k}]")
        print(f"  {len(times)} story changes")
        n += 1

    if len(mix) > 1:
        filters.append(f"{''.join(mix)}amix=inputs={len(mix)}:normalize=0:duration=first,"
                       f"alimiter=limit=0.95:level=disabled[out]")
    else:
        filters.append("[voice]anull[out]")

    mixed = sound_dir / "mix.flac"
    run(["ffmpeg", "-hide_banner", "-y", *inputs, "-filter_complex", ";".join(filters), "-map", "[out]",
         "-t", f"{total:.3f}", "-ar", "48000", "-c:a", "flac", str(mixed)])

    tmp = day_dir / "video_sound.mp4"
    run(["ffmpeg", "-hide_banner", "-y", "-i", str(video), "-i", str(mixed), "-map", "0:v:0", "-map", "1:a:0",
         "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-t", f"{total:.3f}",
         "-movflags", "+faststart", str(tmp)])
    if not tmp.exists() or abs(duration(tmp) - total) > 1.0:
        tmp.unlink(missing_ok=True)
        raise RuntimeError("the new video file is not complete")
    os.replace(tmp, video)
    print(f"Saved -> {video} (new sound track)")


if __name__ == "__main__":
    try:
        main()
    except Exception:
        traceback.print_exc()
        print("[!] sound design failed - the video keeps its original sound")
        sys.exit(0)
