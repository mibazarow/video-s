import subprocess
from pathlib import Path

FFMPEG = "/opt/homebrew/bin/ffmpeg"
TIMEOUT_S = 3600


def select_filter(kept, fps):
    video = "+".join(f"between(n,{int(a)},{int(b) - 1})" for a, b in kept)
    audio = "+".join(f"between(t,{float(a) / fps:.6f},{float(b) / fps - 1e-6:.6f})" for a, b in kept)
    return (f"[0:v]select='{video}',setpts=N/FRAME_RATE/TB[vout];"
            f"[0:a]aselect='{audio}',asetpts=N/SR/TB[aout]")


def render_h264(source, kept, out, fps, script_path, log_path=None):
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    script_path = Path(script_path)
    script_path.parent.mkdir(parents=True, exist_ok=True)
    filter_text = select_filter(kept, float(fps))
    script_path.write_text(filter_text, encoding="utf-8")
    argv = [
        FFMPEG, "-nostdin", "-y", "-i", str(source),
        "-filter_complex", filter_text,
        "-map", "[vout]", "-map", "[aout]",
        "-c:v", "libx264", "-preset", "medium",
        "-b:v", "16000k", "-maxrate", "24000k", "-bufsize", "48000k",
        "-profile:v", "high", "-level", "5.2", "-pix_fmt", "yuv420p",
        "-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709",
        "-c:a", "aac", "-b:a", "256k", "-movflags", "+faststart",
        str(out),
    ]
    try:
        proc = subprocess.run(argv, capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=TIMEOUT_S)
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"ffmpeg fallback timed out after {TIMEOUT_S} s")
    if log_path is not None:
        log_path = Path(log_path)
        log_path.parent.mkdir(parents=True, exist_ok=True)
        log_path.write_text(proc.stderr, encoding="utf-8")
    if proc.returncode != 0:
        tail = proc.stderr.strip().splitlines()[-1] if proc.stderr.strip() else f"exit {proc.returncode}"
        raise RuntimeError(f"ffmpeg fallback failed: {tail}")
    if not out.exists() or out.stat().st_size == 0:
        raise RuntimeError("ffmpeg fallback produced no file")
    return {"path": str(out), "bytes": out.stat().st_size}
