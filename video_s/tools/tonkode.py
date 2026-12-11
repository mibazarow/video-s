import subprocess
from pathlib import Path

FFMPEG = "/opt/homebrew/bin/ffmpeg"
TIMEOUT_S = 3600


def tonkode_h264(src, dst, bitrate="16000k", maxrate="24000k", bufsize="48000k",
                 level="5.2", log_path=None):
    src = Path(src)
    dst = Path(dst)
    dst.parent.mkdir(parents=True, exist_ok=True)
    argv = [
        FFMPEG, "-nostdin", "-y", "-i", str(src),
        "-c:v", "libx264", "-preset", "medium",
        "-b:v", bitrate, "-maxrate", maxrate, "-bufsize", bufsize,
        "-profile:v", "high", "-level", str(level), "-pix_fmt", "yuv420p",
        "-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709",
        "-c:a", "aac", "-b:a", "256k", "-movflags", "+faststart",
        str(dst),
    ]
    try:
        proc = subprocess.run(argv, capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=TIMEOUT_S)
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"ffmpeg H.264 timed out after {TIMEOUT_S} s")
    if log_path is not None:
        log_path = Path(log_path)
        log_path.parent.mkdir(parents=True, exist_ok=True)
        log_path.write_text(proc.stderr, encoding="utf-8")
    if proc.returncode != 0:
        tail = proc.stderr.strip().splitlines()[-1] if proc.stderr.strip() else f"exit {proc.returncode}"
        raise RuntimeError(f"ffmpeg H.264 failed: {tail}")
    if not dst.exists() or dst.stat().st_size == 0:
        raise RuntimeError("ffmpeg produced no H.264 file")
    return {"path": str(dst), "bytes": dst.stat().st_size}
