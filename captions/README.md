# Captions (extra utility)

Generates captions for a video or audio file (`.mp3`, `.wav`, etc.), using [faster-whisper](https://github.com/SYSTRAN/faster-whisper). It writes a `.srt` file next to the file, which minicast then shows on the TV automatically.

It's an optional add-on, so the main tool stays small if you don't need it.

## Setup

1. **Install ffmpeg:** `winget install ffmpeg` on Windows (then open a new terminal), or `sudo apt install ffmpeg` on Debian/Ubuntu.
2. **Install minicast with caption support** (about 2 GB, mostly NVIDIA GPU libraries):
   ```sh
   uv tool install "minicast[captions] @ git+https://github.com/colinlevine/minicast"
   ```
   Already installed minicast without it? Run the same command with `--reinstall` added.

Running from source instead? `pip install -r captions/requirements.txt`.

## Use

```sh
minicast movie.mp4 --make-captions     # make captions if missing, then cast
minicast-captions movie.mp4            # just write movie.srt
minicast-captions movie.mp4 --out other.srt
```

From source: `python captions/make_srt.py movie.mp4`.

- One-line captions (up to 40 characters), split at pauses and sentence ends. Each stays on screen until the next one starts.
- Uses an NVIDIA GPU when available. On a laptop RTX 4050 an hour of video takes about 2–3 minutes; on CPU it is much slower.
- The first run downloads the Whisper `small.en` model (about 460 MB). English only.
- An interrupted run resumes where it left off.
