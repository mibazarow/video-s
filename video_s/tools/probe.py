import json
import subprocess
from datetime import datetime, timezone
from pathlib import Path

FFPROBE = "/opt/homebrew/bin/ffprobe"
TIMEOUT_S = 60


def _ts():
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%f")


def _parse_fps(r_frame_rate):
    if not r_frame_rate:
        return None
    try:
        num, den = r_frame_rate.split("/")
        den = float(den)
        if den == 0:
            return None
        return float(num) / den
    except (ValueError, ZeroDivisionError):
        return None


def probe_source(source, work_dir):
    source = Path(source)
    work_dir = Path(work_dir)
    logs = work_dir / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    ts = _ts()
    argv = [FFPROBE, "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(source)]
    try:
        proc = subprocess.run(argv, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=TIMEOUT_S)
    except subprocess.TimeoutExpired:
        raise RuntimeError("ffprobe timed out after 60 s")
    (logs / f"ffprobe-{ts}.json").write_text(proc.stdout, encoding="utf-8")
    (logs / f"ffprobe-{ts}.stderr.txt").write_text(proc.stderr, encoding="utf-8")
    if proc.returncode != 0:
        reason = proc.stderr.strip().splitlines()[-1] if proc.stderr.strip() else f"ffprobe exited {proc.returncode}"
        raise RuntimeError(f"ffprobe failed: {reason}")
    try:
        data = json.loads(proc.stdout)
    except json.JSONDecodeError as e:
        raise RuntimeError(f"ffprobe returned invalid JSON: {e}")
    fmt = data.get("format", {})
    streams = data.get("streams", [])
    video = next((s for s in streams if s.get("codec_type") == "video"), None)
    audio = next((s for s in streams if s.get("codec_type") == "audio"), None)
    if video is None:
        raise RuntimeError("no video stream found")
    facts = {
        "duration_s": float(fmt["duration"]) if fmt.get("duration") else None,
        "fps": _parse_fps(video.get("r_frame_rate")),
        "width": video.get("width"),
        "height": video.get("height"),
        "video_codec": video.get("codec_name"),
        "audio_codec": audio.get("codec_name") if audio else None,
        "bitrate": int(fmt["bit_rate"]) if fmt.get("bit_rate") else None,
        "pix_fmt": video.get("pix_fmt"),
        "has_audio": audio is not None,
    }
    for key in ("color_space", "color_transfer", "color_primaries"):
        if video.get(key):
            facts[key] = video[key]
    return facts
