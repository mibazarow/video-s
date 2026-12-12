import math
from pathlib import Path

from video_s.tools.noise import read_wav

FRAME_S = 0.02
MIN_SILENCE_S = 4.0
RMS_THRESHOLD = 0.01


def _max_rms(samples, rate, start, end):
    a = max(0, int(start * rate))
    b = min(len(samples), int(end * rate))
    if b <= a:
        return 0.0
    frame = max(1, int(rate * FRAME_S))
    peak = 0.0
    for pos in range(a, b - frame + 1, frame):
        chunk = samples[pos:pos + frame]
        if not chunk:
            continue
        rms = math.sqrt(sum(x * x for x in chunk) / len(chunk)) / 32768.0
        if rms > peak:
            peak = rms
    return peak


def filter_segments(segments, wav_path, silences, min_silence=MIN_SILENCE_S,
                    rms_threshold=RMS_THRESHOLD):
    samples, rate = read_wav(Path(wav_path))
    kept = []
    dropped = []
    for seg in segments:
        start = float(seg["start"])
        end = float(seg["end"])
        hit = None
        for a, b in silences:
            if float(a) < start < float(b) and (float(b) - float(a)) >= min_silence:
                hit = (float(a), float(b))
                break
        if hit is not None:
            rms = _max_rms(samples, rate, start, end)
            if rms < rms_threshold:
                dropped.append({
                    "id": seg["id"],
                    "start": round(start, 3),
                    "end": round(end, 3),
                    "text": seg["text"],
                    "max_rms": round(rms, 4),
                    "silence": [round(hit[0], 3), round(hit[1], 3)],
                })
                continue
        kept.append(seg)
    for idx, seg in enumerate(kept, 1):
        seg["id"] = idx
    return kept, dropped
