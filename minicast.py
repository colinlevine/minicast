"""Cast a local video file to a Chromecast / Google TV and let the TV remote control it."""
import argparse, importlib.util, json, mimetypes, os, re, shutil, socket, subprocess, sys, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import quote

CONTENT_TYPES = {".mp4": "video/mp4", ".m4v": "video/mp4", ".webm": "video/webm",
                 ".mkv": "video/x-matroska", ".mov": "video/quicktime", ".mp3": "audio/mpeg"}
NATIVE = {"video/mp4": ({"h264"}, {"aac", "mp3"}), "video/webm": ({"vp8", "vp9"}, {"opus", "vorbis"})}
CHUNK = 256 * 1024
RESUME_FILE = os.path.join(os.path.expanduser("~"), ".minicast_resume.json")


def load_positions():
    try:
        with open(RESUME_FILE, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save_position(key, pos):
    positions = load_positions()
    if pos is None:
        positions.pop(key, None)
    else:
        positions[key] = round(pos, 1)
    with open(RESUME_FILE, "w", encoding="utf-8") as f:
        json.dump(positions, f, indent=1)


def srt_to_vtt(srt_path):
    """Chromecast only reads WebVTT: add the header and switch 00:00:01,000 to 00:00:01.000."""
    with open(srt_path, encoding="utf-8-sig", errors="replace") as f:
        text = f.read().replace("\r\n", "\n")
    return ("WEBVTT\n\n" + re.sub(r"(\d\d:\d\d:\d\d),(\d\d\d)", r"\1.\2", text)).encode("utf-8")


def make_handler(path, url_path, ctype, vtt=None):
    size = os.path.getsize(path)

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *args):  # keep the console for status lines
            pass

        def handle(self):
            try:
                super().handle()
            except ConnectionError:
                pass  # the TV drops connections when seeking; that's normal

        def do_HEAD(self):
            self.do_GET(body=False)

        def do_GET(self, body=True):
            if vtt and self.path.split("?")[0] == "/subs.vtt":
                self.send_response(200)
                self.send_header("Content-Type", "text/vtt; charset=utf-8")
                self.send_header("Content-Length", str(len(vtt)))
                self.send_header("Access-Control-Allow-Origin", "*")  # the TV refuses captions without CORS
                self.end_headers()
                if body:
                    self.wfile.write(vtt)
                return
            if self.path.split("?")[0] != url_path:
                self.send_error(404)
                return
            start, end = 0, size - 1
            rng = self.headers.get("Range")
            if rng:
                m = re.fullmatch(r"bytes=(\d*)-(\d*)", rng.strip())
                if not m or (not m[1] and not m[2]):
                    return self.send_416()
                if m[1]:
                    start = int(m[1])
                    end = min(int(m[2]), size - 1) if m[2] else size - 1
                else:  # suffix range: last N bytes
                    start = max(size - int(m[2]), 0)
                if start >= size or start > end:
                    return self.send_416()
            length = end - start + 1
            self.send_response(206 if rng else 200)
            self.send_header("Content-Type", ctype)
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Length", str(length))
            if rng:
                self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
            self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()
            if not body:
                return
            try:
                with open(path, "rb") as f:
                    f.seek(start)
                    while length > 0:
                        data = f.read(min(CHUNK, length))
                        if not data:
                            break
                        self.wfile.write(data)
                        length -= len(data)
            except (ConnectionError, OSError):
                pass  # the TV drops connections when seeking; that's normal

        def send_416(self):
            self.send_response(416)
            self.send_header("Content-Range", f"bytes */{size}")
            self.send_header("Content-Length", "0")
            self.end_headers()

    return Handler


def lan_ip_towards(host):
    """IP of the local interface that routes to the Chromecast (skips loopback/WSL/Hyper-V)."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.connect((host, 8009))  # UDP connect sends nothing; it just picks the route
        return s.getsockname()[0]


def check_codecs(path, ctype):
    if not shutil.which("ffprobe"):
        return
    try:
        out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,codec_name",
                              "-of", "json", path], capture_output=True, text=True, timeout=30).stdout
        streams = json.loads(out).get("streams", [])
    except Exception as e:
        print(f"(ffprobe failed: {e})")
        return
    vids = {s["codec_name"] for s in streams if s.get("codec_type") == "video"}
    auds = {s["codec_name"] for s in streams if s.get("codec_type") == "audio"}
    ok_v, ok_a = NATIVE.get(ctype, (set(), set()))
    if ctype not in NATIVE or (vids and not vids & ok_v) or (auds and not auds & ok_a):
        print(f"WARNING: {ctype} with video={sorted(vids)} audio={sorted(auds)} may not play natively.\n"
              "  Chromecast wants H.264/AAC in MP4 or VP8/VP9/Opus in WebM.")


def pick_device(name):
    import pychromecast
    print("Discovering Chromecasts...")
    if name:
        casts, browser = pychromecast.get_listed_chromecasts(friendly_names=[name], timeout=10)
    else:
        casts, browser = pychromecast.get_chromecasts(timeout=10)
    # Keep the browser (zeroconf) running: the cast's connection thread needs it to resolve the host.
    if not casts:
        browser.stop_discovery()
        sys.exit(f"No Chromecast found{f' named {name!r}' if name else ''}.")
    casts.sort(key=lambda c: c.cast_info.friendly_name)
    if name:  # --device already chose it
        return casts[0], browser
    for i, c in enumerate(casts, 1):
        print(f"  {i}. {c.cast_info.friendly_name} ({c.cast_info.host})")
    while True:
        choice = input("Pick a device number: ").strip()
        if choice.isdigit() and 1 <= int(choice) <= len(casts):
            return casts[int(choice) - 1], browser


def fmt(sec):
    sec = int(sec or 0)
    return f"{sec // 3600}:{sec // 60 % 60:02d}:{sec % 60:02d}"


def main(argv=None):
    ap = argparse.ArgumentParser(description="Cast a local video file to a Chromecast / Google TV.")
    ap.add_argument("file", help="path to the video file")
    ap.add_argument("--device", help="Chromecast friendly name (skips the picker)")
    ap.add_argument("--port", type=int, default=8765, help="HTTP port to serve on (default 8765)")
    ap.add_argument("--restart", action="store_true", help="ignore the saved position, start from 0")
    ap.add_argument("--subs", help="captions .srt (default: <video name>.srt next to the video, if present)")
    has_captions = importlib.util.find_spec("faster_whisper") is not None  # checks without importing it
    ap.add_argument("--make-captions", action="store_true",
                    help="generate captions first if the video has no .srt" + (
                        "" if has_captions else " (needs the caption add-on: see README, Install step 2)"))
    args = ap.parse_args(argv)

    path = os.path.abspath(args.file)
    if not os.path.isfile(path):
        sys.exit(f"File not found: {path}")
    ext = os.path.splitext(path)[1].lower()
    ctype = CONTENT_TYPES.get(ext) or mimetypes.guess_type(path)[0] or "video/mp4"
    title = os.path.basename(path)
    check_codecs(path, ctype)
    subs = args.subs or os.path.splitext(path)[0] + ".srt"
    if args.make_captions:
        if os.path.isfile(subs):
            print(f"Using existing captions {os.path.basename(subs)} (delete it to regenerate)")
        else:
            here = os.path.dirname(os.path.abspath(__file__))
            # "captions/" in the repo; installed as "minicast_captions/" (see pyproject.toml)
            tool = next((t for t in (os.path.join(here, d, "make_srt.py") for d in ("captions", "minicast_captions"))
                         if os.path.isfile(t)), None)
            if not tool:
                sys.exit("Caption tool not found (captions/make_srt.py).")
            print("Generating captions before casting...", flush=True)
            if subprocess.run([sys.executable, tool, path, "--out", subs]).returncode:
                sys.exit("Caption generation failed (see above). To add caption support, see the README, "
                         "Install step 2.")
    if args.subs and not os.path.isfile(subs):
        sys.exit(f"Subtitle file not found: {subs}")
    vtt = srt_to_vtt(subs) if os.path.isfile(subs) else None
    if os.name == "nt":
        print("If the TV can't reach this PC, allow the port (run PowerShell as Administrator):\n"
              f'  New-NetFirewallRule -DisplayName "minicast {args.port}" -Direction Inbound '
              f"-Protocol TCP -LocalPort {args.port} -Action Allow -Profile Private\n")
    else:
        print(f"If the TV can't reach this machine, open TCP port {args.port} in your firewall "
              f"(e.g. sudo ufw allow {args.port}/tcp).\n")

    cast, browser = pick_device(args.device)
    cast.wait(timeout=15)
    if not cast.socket_client.is_connected:
        browser.stop_discovery()
        sys.exit(f"Could not connect to {cast.cast_info.friendly_name}.")
    from pychromecast import IDLE_APP_ID
    # Another app (e.g. Spotify) holding the TV keeps our video from loading: close it first.
    # Not cast.is_idle: that also says idle when the TV is on another input.
    if cast.app_id not in (None, IDLE_APP_ID):
        print(f"Closing {cast.app_display_name or cast.app_id} on the TV...")
        cast.quit_app()
    ip = lan_ip_towards(cast.cast_info.host)
    url_path = "/" + quote(title)
    server = ThreadingHTTPServer(("0.0.0.0", args.port), make_handler(path, url_path, ctype, vtt))
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://{ip}:{args.port}{url_path}"
    print(f"Serving {url}\nCasting to {cast.cast_info.friendly_name} as {ctype}")
    subs_url = f"http://{ip}:{args.port}/subs.vtt" if vtt else None
    if subs_url:
        print(f"Captions: {os.path.basename(subs)}")

    key = os.path.normcase(path)  # case-insensitive on Windows only
    start = 0 if args.restart else load_positions().get(key, 0)
    if start:
        answer = input(f"You stopped at {fmt(start)}. Pick up where you left off? [Y/n] ").strip().lower()
        if answer in ("n", "no"):
            start = 0
    mc = cast.media_controller
    # Caption track + style sent directly: pychromecast's subtitles= shortcut forces its own style.
    caption_info = {"tracks": [{"trackId": 1, "type": "TEXT", "subtype": "SUBTITLES", "name": "Captions",
                                "trackContentId": subs_url, "trackContentType": "text/vtt", "language": "en"}],
                    "textTrackStyle": {"fontFamily": "Roboto", "fontGenericFamily": "SANS_SERIF",
                                       "foregroundColor": "#FFFFFFFF", "backgroundColor": "#00000000",
                                       "edgeType": "OUTLINE", "edgeColor": "#000000FF"}} if subs_url else None
    mc.play_media(url, ctype, title=title, stream_type="BUFFERED", current_time=start or None,
                  media_info=caption_info)
    mc.block_until_active(timeout=20)
    if subs_url:
        try:
            mc.enable_subtitle(1)  # play_media only attaches the track; this turns it on
        except Exception as e:
            print(f"(couldn't turn captions on: {e})")
    try:
        while True:
            time.sleep(5)
            mc.update_status()
            st = mc.status
            pos, dur = st.adjusted_current_time, st.duration
            print(f"[{time.strftime('%H:%M:%S')}] {st.player_state:<10} "
                  f"{fmt(pos)} / {fmt(dur)}", flush=True)
            if st.idle_reason == "FINISHED" or (dur and pos and pos > dur - 30):
                save_position(key, None)  # watched to the end: next run starts fresh
            elif st.player_state in ("PLAYING", "PAUSED") and pos and pos > 10:
                save_position(key, pos)
    except KeyboardInterrupt:
        print("\nStopping...")
    finally:
        try:
            mc.stop()
            cast.disconnect(timeout=5)
        except Exception:
            pass
        browser.stop_discovery()
        server.shutdown()
        server.server_close()


if __name__ == "__main__":
    main()
