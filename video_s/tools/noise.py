import array
import math
import subprocess
import wave
from pathlib import Path

from video_s.silence_plan import merge_cuts

FFMPEG = "/opt/homebrew/bin/ffmpeg"
TIMEOUT_S = 600
FRAME_S = 0.02
HOP_S = 0.01
MIN_DUR_S = 0.12
MAX_DUR_S = 0.8
SCORE_CUT = 0.72


def ensure_wav(source, work_dir):
    work_dir = Path(work_dir)
    wav = work_dir / "audio" / "source.wav"
    if wav.exists() and wav.stat().st_size > 0:
        return wav
    wav.parent.mkdir(parents=True, exist_ok=True)
    argv = [
        FFMPEG, "-nostdin", "-y", "-i", str(source), "-vn",
        "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", str(wav),
    ]
    try:
        proc = subprocess.run(argv, capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=TIMEOUT_S)
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"ffmpeg audio extraction timed out after {TIMEOUT_S} s")
    if proc.returncode != 0:
        tail = proc.stderr.strip().splitlines()[-1] if proc.stderr.strip() else f"exit {proc.returncode}"
        raise RuntimeError(f"ffmpeg audio extraction failed: {tail}")
    if not wav.exists() or wav.stat().st_size == 0:
        raise RuntimeError("no audio track or empty wav")
    return wav


def read_wav(path):
    with wave.open(str(path), "rb") as w:
        channels = w.getnchannels()
        width = w.getsampwidth()
        rate = w.getframerate()
        raw = w.readframes(w.getnframes())
    if width != 2:
        raise ValueError(f"expected 16-bit wav, got {width * 8}-bit")
    samples = array.array("h")
    samples.frombytes(raw)
    if channels == 2:
        mono = array.array("h", [0]) * (len(samples) // 2)
        for i in range(len(mono)):
            mono[i] = (samples[2 * i] + samples[2 * i + 1]) // 2
        samples = mono
    return samples, rate


def _median(values):
    if not values:
        return 0.0
    ordered = sorted(values)
    return ordered[len(ordered) // 2]


def _frames(samples, frame_len, hop):
    for start in range(0, max(0, len(samples) - frame_len + 1), hop):
        yield start, samples[start:start + frame_len]


def detect_wav(wav_path, cut_score=SCORE_CUT):
    samples, rate = read_wav(wav_path)
    frame_len = max(1, int(rate * FRAME_S))
    hop = max(1, int(rate * HOP_S))
    rms_values = []
    zcr_values = []
    for _, chunk in _frames(samples, frame_len, hop):
        energy = 0
        crossings = 0
        prev = 0
        for x in chunk:
            energy += x * x
            if (x >= 0) != (prev >= 0):
                crossings += 1
            prev = x
        rms_values.append(math.sqrt(energy / len(chunk)) / 32768.0)
        zcr_values.append(crossings / max(1, len(chunk) - 1))

    active = [r for r in rms_values if r > 0.005]
    median_rms = _median(active)
    median_zcr = _median([z for r, z in zip(rms_values, zcr_values) if r > 0.005])
    if median_rms <= 0:
        return {"candidates": [], "cuts": [], "rate": rate, "frames": len(rms_values)}

    flagged = []
    for i, (rms, zcr) in enumerate(zip(rms_values, zcr_values)):
        if rms > max(0.03, 1.8 * median_rms) and zcr > max(0.10, 1.4 * median_zcr):
            flagged.append(i)

    groups = []
    for idx in flagged:
        if groups and idx - groups[-1][-1] <= 2:
            groups[-1].append(idx)
        else:
            groups.append([idx])

    candidates = []
    for group in groups:
        start = group[0] * hop / rate
        end = (group[-1] * hop + frame_len) / rate
        duration = end - start
        if duration < MIN_DUR_S or duration > MAX_DUR_S:
            continue
        peak_rms = max(rms_values[i] for i in group)
        peak_zcr = max(zcr_values[i] for i in group)
        rms_ratio = peak_rms / median_rms
        zcr_ratio = peak_zcr / max(1e-6, median_zcr)
        score = min(1.0, 0.4 * min(rms_ratio / 2.0, 1.0)
                    + 0.4 * min(zcr_ratio / 2.0, 1.0)
                    + 0.2 * min(duration / 0.3, 1.0))
        candidates.append({
            "start": round(start, 3), "end": round(end, 3), "duration": round(duration, 3),
            "rms": round(peak_rms, 4), "zcr": round(peak_zcr, 4), "score": round(score, 3),
        })
    candidates.sort(key=lambda c: c["start"])
    cuts = [(c["start"], c["end"]) for c in candidates if c["score"] >= cut_score]
    return {"candidates": candidates, "cuts": cuts, "rate": rate, "frames": len(rms_values),
            "median_rms": round(median_rms, 4), "median_zcr": round(median_zcr, 4)}


def gap_noise_cuts(wav_path, segments, zcr_min=0.25, rms_min=0.02, min_dur=0.08,
                   max_dur=0.8, margin=0.08):
    samples, rate = read_wav(wav_path)
    frame_len = max(1, int(rate * FRAME_S))
    hop = max(1, int(rate * HOP_S))
    cuts = []
    for prev, nxt in zip(segments, segments[1:]):
        start, end = float(prev["end"]), float(nxt["start"])
        if end - start < min_dur:
            continue
        flagged = []
        for st in range(int(start * rate), int(end * rate) - frame_len + 1, hop):
            chunk = samples[st:st + frame_len]
            if not chunk:
                continue
            rms = math.sqrt(sum(x * x for x in chunk) / len(chunk)) / 32768.0
            prev_sample = 0
            crossings = 0
            for x in chunk:
                if (x >= 0) != (prev_sample >= 0):
                    crossings += 1
                prev_sample = x
            zcr = crossings / max(1, len(chunk) - 1)
            if rms >= rms_min and zcr >= zcr_min:
                flagged.append(st / rate)
        groups = []
        for t in flagged:
            if groups and t - groups[-1][-1] <= 2 * HOP_S:
                groups[-1].append(t)
            else:
                groups.append([t])
        for group in groups:
            g_start = group[0]
            g_end = group[-1] + frame_len / rate
            duration = g_end - g_start
            if min_dur <= duration <= max_dur:
                cuts.append((max(start, g_start - margin), min(end, g_end + margin)))
    return merge_cuts(cuts)


def detect_coughs(source, work_dir, segments=None, cut_score=SCORE_CUT):
    wav = ensure_wav(source, work_dir)
    result = detect_wav(wav, cut_score=cut_score)
    gap_cuts = gap_noise_cuts(wav, segments) if segments else []
    candidates = list(result["candidates"])
    for a, b in gap_cuts:
        candidates.append({"start": round(a, 3), "end": round(b, 3),
                           "duration": round(b - a, 3), "kind": "gap_noise"})
    result["candidates"] = candidates
    result["gap_cuts"] = gap_cuts
    result["cuts"] = merge_cuts(result["cuts"] + gap_cuts)
    result["wav"] = str(wav)
    return result
