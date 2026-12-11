import re
import subprocess
from pathlib import Path

from video_s.tools.probe import probe_source

FFMPEG = "/opt/homebrew/bin/ffmpeg"
TIMEOUT_S = 600


def parse_silencedetect(text, duration_s=None):
    starts = [float(x) for x in re.findall(r"silence_start: ([\d.]+)", text)]
    ends = [float(x) for x in re.findall(r"silence_end: ([\d.]+)", text)]
    pairs = []
    for i, s in enumerate(starts):
        e = ends[i] if i < len(ends) else duration_s
        if e is None or e <= s:
            continue
        pairs.append((s, float(e)))
    return pairs


def detect_silences(source, work_dir, noise_db=-30, min_duration=0.5, duration_s=None):
    source = Path(source)
    work_dir = Path(work_dir)
    logs = work_dir / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    if duration_s is None:
        duration_s = probe_source(source, work_dir)["duration_s"]
    argv = [
        FFMPEG, "-nostdin", "-i", str(source), "-vn",
        "-af", f"silencedetect=noise={noise_db}dB:d={min_duration}",
        "-f", "null", "-",
    ]
    try:
        proc = subprocess.run(argv, capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=TIMEOUT_S)
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"silencedetect timed out after {TIMEOUT_S} s")
    (logs / "silencedetect.log").write_text(proc.stderr, encoding="utf-8")
    if proc.returncode != 0:
        tail = proc.stderr.strip().splitlines()[-1] if proc.stderr.strip() else f"exit {proc.returncode}"
        raise RuntimeError(f"silencedetect failed: {tail}")
    pairs = parse_silencedetect(proc.stderr, duration_s=float(duration_s))
    return {"silences": pairs, "count": len(pairs),
            "total_s": sum(e - s for s, e in pairs), "duration_s": float(duration_s)}
