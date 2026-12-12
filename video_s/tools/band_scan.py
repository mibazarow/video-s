import subprocess
from pathlib import Path

import numpy as np

FFMPEG = "/opt/homebrew/bin/ffmpeg"
TIMEOUT_S = 900
SCALE_W = 320
SCALE_H = 180
SAMPLE_FPS = 5
ROW_DIFF = 25
ROWS_THRESHOLD = 4
SIGNATURE_RANGES = ((10, 13), (21, 24))
SIGNATURE_MAX_PCT = 0.05


def frame_rows(prev, cur):
    diff = np.abs(cur.astype(np.int16) - prev.astype(np.int16)).mean(axis=1)
    return np.where(diff > ROW_DIFF)[0]


def is_signature(rows):
    if len(rows) < ROWS_THRESHOLD:
        return False
    span = int(rows.max() - rows.min() + 1)
    return any(lo <= span <= hi for lo, hi in SIGNATURE_RANGES)


def scan(path, width=SCALE_W, height=SCALE_H, fps=SAMPLE_FPS):
    argv = [
        FFMPEG, "-nostdin", "-v", "error", "-i", str(path),
        "-vf", f"fps={fps},scale={width}:{height}:flags=area,format=gray",
        "-f", "rawvideo", "-",
    ]
    try:
        proc = subprocess.run(argv, capture_output=True, timeout=TIMEOUT_S)
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"band_scan timed out after {TIMEOUT_S} s")
    if proc.returncode != 0:
        tail = proc.stderr.decode("utf-8", "replace").strip().splitlines()
        raise RuntimeError(f"band_scan ffmpeg failed: {tail[-1] if tail else proc.returncode}")
    raw = proc.stdout
    frame_bytes = width * height
    frames = len(raw) // frame_bytes
    band_frames = 0
    signature_frames = 0
    prev = None
    for index in range(frames):
        chunk = raw[index * frame_bytes:(index + 1) * frame_bytes]
        cur = np.frombuffer(chunk, dtype=np.uint8).reshape(height, width)
        if prev is not None:
            rows = frame_rows(prev, cur)
            if len(rows) >= ROWS_THRESHOLD:
                band_frames += 1
                if is_signature(rows):
                    signature_frames += 1
        prev = cur
    signature_pct = (signature_frames / frames) if frames else 0.0
    return {
        "frames": frames,
        "band_frames": band_frames,
        "band_pct": round((band_frames / frames) if frames else 0.0, 4),
        "signature_frames": signature_frames,
        "signature_pct": round(signature_pct, 4),
        "ok": bool(frames) and signature_pct <= SIGNATURE_MAX_PCT,
    }
