import subprocess
from pathlib import Path

from video_s.tools.probe import probe_source

FFMPEG = "/opt/homebrew/bin/ffmpeg"
MAX_FRAMES = 60
TIMEOUT_S = 30
MAX_BYTES = 200 * 1024


def grab_frames(source, work_dir, times, duration_s=None):
    source = Path(source)
    work_dir = Path(work_dir)
    frames_dir = work_dir / "frames"
    frames_dir.mkdir(parents=True, exist_ok=True)
    logs = work_dir / "logs"
    logs.mkdir(parents=True, exist_ok=True)

    try:
        times = [float(t) for t in times]
    except (TypeError, ValueError):
        raise ValueError("times must be numeric")
    if not times:
        raise ValueError("times is empty")
    if len(times) > MAX_FRAMES:
        raise ValueError(f"too many frames: {len(times)} (max {MAX_FRAMES})")

    if duration_s is None:
        duration_s = probe_source(source, work_dir)["duration_s"]
    duration_s = float(duration_s)
    for t in times:
        if t < 0 or t >= duration_s:
            raise ValueError(f"time {t} outside source duration {duration_s}")

    out = []
    log_path = logs / "ffmpeg-frames.log"
    with open(log_path, "a", encoding="utf-8") as log:
        for i, t in enumerate(times):
            path = frames_dir / f"frame-{i:02d}-{t:.3f}.jpg"
            argv = [
                FFMPEG, "-nostdin", "-y",
                "-ss", f"{t:.3f}",
                "-i", str(source),
                "-frames:v", "1",
                "-vf", "scale=1024:1024:force_original_aspect_ratio=decrease",
                "-q:v", "3",
                str(path),
            ]
            try:
                proc = subprocess.run(argv, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=TIMEOUT_S)
            except subprocess.TimeoutExpired:
                raise RuntimeError(f"ffmpeg frame at {t} timed out after {TIMEOUT_S} s")
            log.write(proc.stderr)
            if proc.returncode != 0:
                reason = proc.stderr.strip().splitlines()[-1] if proc.stderr.strip() else f"exit {proc.returncode}"
                raise RuntimeError(f"ffmpeg frame at {t} failed: {reason}")
            if not path.exists() or path.stat().st_size == 0:
                raise RuntimeError(f"ffmpeg produced no frame at {t}")
            size = path.stat().st_size
            if size > MAX_BYTES:
                raise RuntimeError(f"frame at {t} is {size} bytes (max {MAX_BYTES})")
            out.append({"t": t, "path": str(path), "bytes": size})

    if len(out) != len(times):
        raise RuntimeError(f"expected {len(times)} frames, got {len(out)}")
    return out
