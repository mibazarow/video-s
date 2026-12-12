import re
import subprocess

FFMPEG = "/opt/homebrew/bin/ffmpeg"
TIMEOUT_S = 600
THRESHOLD = 0.98
WINDOWS = ((0.10, 20), (0.50, 20), (0.80, 20))


def parse_ssim(text):
    return [float(x) for x in re.findall(r"All:([0-9.]+)", text)]


def ssim_sample(a, b, duration_s, threshold=THRESHOLD, windows=WINDOWS):
    values = []
    for frac, length in windows:
        start = max(0.0, float(duration_s) * frac - length / 2)
        argv = [
            FFMPEG, "-nostdin", "-v", "info",
            "-ss", f"{start:.3f}", "-t", str(length), "-i", str(a),
            "-ss", f"{start:.3f}", "-t", str(length), "-i", str(b),
            "-lavfi", "[0:v][1:v]ssim", "-f", "null", "-",
        ]
        try:
            proc = subprocess.run(argv, capture_output=True, text=True, encoding="utf-8",
                                  errors="replace", timeout=TIMEOUT_S)
        except subprocess.TimeoutExpired:
            raise RuntimeError(f"SSIM timed out after {TIMEOUT_S} s")
        parsed = parse_ssim(proc.stderr)
        if not parsed:
            tail = proc.stderr.strip().splitlines()[-1] if proc.stderr.strip() else f"exit {proc.returncode}"
            raise RuntimeError(f"SSIM produced no value: {tail}")
        values.append(parsed[-1])
    worst = min(values) if values else 0.0
    return {"values": values, "min": round(worst, 6), "ok": bool(values) and worst >= threshold}
