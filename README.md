# minicast

Cast a local video or audio file to a Chromecast or Google TV and control it with the TV remote: play/pause, D-pad seeking, scrub bar. No phone app, no GUI. The TV's own player handles playback, and this tool just serves the file over your network.

Works on Windows and Linux. The computer and the TV must be on the same network. WSL2 is not supported by default, because its virtual network hides it from the TV.

## Install

minicast installs with [uv](https://docs.astral.sh/uv/), which also takes care of Python for you.

**1. Install uv** (skip if you have it):

- **Windows** (PowerShell):
  ```powershell
  powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
  ```
- **Linux**:
  ```sh
  curl -LsSf https://astral.sh/uv/install.sh | sh
  ```

**2. Install minicast.** Pick **one**:

- **Standard:** casting, plus showing captions you already have as `.srt` files.
  ```sh
  uv tool install git+https://github.com/colinlevine/minicast
  ```
- **With caption generation:** everything above, plus making captions from the video's audio (`--make-captions`). It's about 2 GB larger, mostly NVIDIA graphics libraries for speed. Install [ffmpeg](https://ffmpeg.org/) first (`winget install ffmpeg` on Windows, `sudo apt install ffmpeg` on Debian/Ubuntu), then:
  ```sh
  uv tool install "minicast[captions] @ git+https://github.com/colinlevine/minicast"
  ```

Changed your mind later? Just run the other command. uv updates the existing install to match, so you don't need to uninstall first.

**3. Close your terminal and open a new one**, then check it works:

```sh
minicast --help
```

If it says the command isn't found, run `uv tool update-shell`, then open a new terminal again.

**Updating:** `uv tool upgrade minicast`. **Uninstalling:** `uv tool uninstall minicast`.

## Use

```sh
minicast movie.mp4
minicast movie.mp4 --device "Living Room TV"
```

- Finds cast devices on your network and asks which one to use. `--device` skips the question (the name must match the Google Home app exactly).
- Serves the file on port 8765 (`--port` to change). Seeking works because the server supports HTTP Range requests.
- Prints playback status every 5 seconds. **Ctrl+C** stops the cast and exits.
- Remembers where you stopped and asks whether to resume next time (`--restart` starts from the beginning). Positions are saved in `~/.minicast_resume.json`.

### Supported formats

Chromecast plays these natively: **H.264 + AAC in MP4**, **VP8/VP9 + Opus/Vorbis in WebM**, and **MP3 / WAV** audio. If [ffmpeg](https://ffmpeg.org/) is installed, minicast checks the file and warns you when it may not play.

## Captions

A `.srt` file with the same name as the video or audio file (`movie.srt` next to `movie.mp4`, or `podcast.srt` next to `podcast.mp3` / `podcast.wav`) is shown on the TV automatically. Use `--subs path/to/file.srt` for a different file.

Because Chromecast's default player only renders captions on video streams, casting an `.mp3` or `.wav` with captions automatically wraps it in a temporary black MP4 (requires [ffmpeg](https://ffmpeg.org/)) so the captions appear on screen and clean up on exit.

No captions? With caption generation installed (see [Install](#install), step 2), minicast can generate them from the audio:

```sh
minicast movie.mp4 --make-captions     # makes movie.srt if it's missing, then casts
minicast podcast.mp3 --make-captions   # works for audio files (.mp3, .wav) too
minicast-captions movie.mp4            # only makes movie.srt
```

How it works: ffmpeg pulls the audio out of the video, and OpenAI's Whisper speech-recognition model (the English-only `small.en` size, run through [faster-whisper](https://github.com/SYSTRAN/faster-whisper)) transcribes it with a timestamp for each word. The audio is processed in roughly 5-minute chunks, split at quiet moments so no words get cut in half, and the words are grouped into one-line captions that break at pauses and sentence ends. It runs on an NVIDIA GPU if you have one (an hour of video takes a few minutes) and falls back to the CPU otherwise (much slower). The model (about 460 MB) downloads on first use, and everything runs locally: no audio leaves your computer.

Without the add-on, `--make-captions` stops with a message explaining how to add it. More details are in [`captions/`](captions/).

## Troubleshooting

- **`invalid peer certificate` during install:** some networks and antivirus programs inspect secure connections. Add `--system-certs` so uv trusts your system's certificates: `uv tool install --system-certs git+https://github.com/colinlevine/minicast`.
- **`ModuleNotFoundError: No module named 'minicast'`:** the install is broken, usually because an earlier install or switch was interrupted (for example, minicast was still running, or antivirus locked a file). Close any running minicast, then run your install command again with `--reinstall` added, which rebuilds it from scratch. For example: `uv tool install --reinstall "minicast[captions] @ git+https://github.com/colinlevine/minicast"`.

## Running from source

Prefer not to install? Clone the repo and run the script directly (Python 3.11+):

```sh
pip install -r requirements.txt
python minicast.py movie.mp4
```
