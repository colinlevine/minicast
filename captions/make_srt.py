"""Generate one-line SRT captions for a video or audio file with faster-whisper (GPU if available, else CPU).

usage: minicast-captions <file> [--out captions.srt]   (or: python captions/make_srt.py ...)
Writes <file name>.srt next to the file by default, which minicast picks up automatically.
"""
import argparse, glob, os, queue, shutil, subprocess, sys, threading, time

try:  # make pip's NVIDIA CUDA libraries (captions/requirements.txt) findable before ctranslate2 loads
    import nvidia
    for root in nvidia.__path__:
        if os.name == "nt":  # Windows: register the DLL folders
            for d in glob.glob(os.path.join(root, "*", "bin")):
                os.add_dll_directory(d)
                os.environ["PATH"] = d + os.pathsep + os.environ["PATH"]
        else:  # Linux: preload the shared libraries (LD_LIBRARY_PATH can't change after startup)
            import ctypes
            for _ in range(2):  # second pass picks up libraries whose dependencies loaded later
                for lib in sorted(glob.glob(os.path.join(root, "*", "lib", "lib*.so*"))):
                    try:
                        ctypes.CDLL(lib, mode=ctypes.RTLD_GLOBAL)
                    except OSError:
                        pass
except ImportError:
    pass

try:
    import numpy as np
    from faster_whisper import WhisperModel
except ImportError:
    sys.exit("Caption support isn't installed. See the README, Install step 2: install minicast with the [captions] "
             "extra, or run: pip install -r captions/requirements.txt")

SR, CHUNK_S, MAX_CHARS, MODEL = 16000, 300, 40, "small.en"


def split_points(audio):
    """Chunk boundaries near every CHUNK_S seconds, moved to the quietest 0.5 s within +/-10 s."""
    pts, n, win = [0], len(audio), SR // 2
    t = CHUNK_S * SR
    while t < n - 60 * SR:
        lo, hi = max(t - 10 * SR, 0), min(t + 10 * SR, n)
        energy = np.convolve(audio[lo:hi] ** 2, np.ones(win), "valid")
        pts.append(lo + int(np.argmin(energy)) + win // 2)
        t = pts[-1] + CHUNK_S * SR
    return pts + [n]


def to_cues(words):
    """Pack (start, end, word) tuples into one-line cues, breaking at MAX_CHARS, pauses and sentence ends."""
    cues, cur = [], []
    join = lambda ws: " ".join(w[2] for w in ws)
    for w in words:
        gap = cur and w[0] - cur[-1][1] > 0.7
        sentence_end = cur and cur[-1][2][-1:] in ".?!" and len(join(cur)) > 12
        if cur and (len(join(cur + [w])) > MAX_CHARS or gap or sentence_end):
            cues.append(cur)
            cur = []
        cur.append(w)
    if cur:
        cues.append(cur)
    return [[c[0][0], c[-1][1], join(c)] for c in cues]


def ts(s):
    ms = int(round(s * 1000))
    return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}"


def sec(stamp):
    h, m, s = stamp.replace(",", ".").split(":")
    return int(h) * 3600 + int(m) * 60 + float(s)


def write_srt(path, cues):
    with open(path, "w", encoding="utf-8") as f:
        f.writelines(f"{n}\n{ts(s)} --> {ts(e)}\n{text}\n\n" for n, (s, e, text) in enumerate(cues, 1))


def read_srt(path):
    cues = []
    for block in open(path, encoding="utf-8").read().strip().split("\n\n"):
        lines = block.split("\n")
        if len(lines) >= 3:
            s, e = lines[1].split(" --> ")
            cues.append([sec(s), sec(e), "\n".join(lines[2:])])
    return cues


def load_model():
    try:
        return "GPU", WhisperModel(MODEL, device="cuda", compute_type="float16")
    except Exception as e:
        print(f"GPU unavailable ({e}); using CPU (much slower)", flush=True)
        return "CPU", WhisperModel(MODEL, device="cpu", compute_type="int8")


def main():
    ap = argparse.ArgumentParser(description="Generate one-line SRT captions for a video or audio file.")
    ap.add_argument("video", metavar="file", help="path to the video or audio file")
    ap.add_argument("--out", help="output .srt (default: next to the file)")
    args = ap.parse_args()
    if not shutil.which("ffmpeg"):
        sys.exit("ffmpeg is required: winget install ffmpeg (Windows, then open a new terminal) "
                 "or sudo apt install ffmpeg (Linux).")
    video = os.path.abspath(args.video)
    out = args.out or os.path.splitext(video)[0] + ".srt"
    parts_dir = out + ".parts"  # one file per chunk, so an interrupted run can resume
    os.makedirs(parts_dir, exist_ok=True)

    t0 = time.time()
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", video, "-vn", "-ac", "1", "-ar", str(SR),
                          "-f", "f32le", "-"], capture_output=True, check=True).stdout
    audio = np.frombuffer(raw, dtype=np.float32)
    total = len(audio) / SR
    pts = split_points(audio)
    part = lambda i: os.path.join(parts_dir, f"part{i + 1:02d}.srt")
    todo = [(i, pts[i], pts[i + 1]) for i in range(len(pts) - 1) if not os.path.exists(part(i))]
    print(f"{total / 60:.1f} min of audio, {len(pts) - 1} chunks, {len(todo)} to do", flush=True)

    name, model = load_model()
    for n, (i, a, b) in enumerate(todo, 1):
        st, off = time.time(), a / SR
        segs, _ = model.transcribe(audio[a:b], language="en", word_timestamps=True, vad_filter=True,
                                   condition_on_previous_text=False)
        words = [(w.start + off, w.end + off, w.word.strip()) for s in segs for w in (s.words or [])]
        write_srt(part(i), to_cues(words))
        dur = (b - a) / SR
        print(f"[{name}] chunk {i + 1}/{len(pts) - 1}: {dur / 60:.1f} min in {time.time() - st:.0f}s"
              f" ({dur / (time.time() - st):.0f}x realtime)", flush=True)

    cues = [c for i in range(len(pts) - 1) for c in read_srt(part(i))]
    for a, b in zip(cues, cues[1:]):
        a[1] = b[0]  # no gaps or overlaps: each caption stays up until the next one starts
    write_srt(out, cues)
    shutil.rmtree(parts_dir)
    print(f"Wrote {len(cues)} captions to {out} in {(time.time() - t0) / 60:.1f} min", flush=True)


if __name__ == "__main__":
    main()
