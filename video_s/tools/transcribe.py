import json
import os
import subprocess
import time
from pathlib import Path

from video_s.gates import _normalize_text, _parse_srt, gate4_transcript_sane
from video_s.tools.hallucinations import filter_segments
from video_s.tools.silence import detect_silences

FFMPEG = "/opt/homebrew/bin/ffmpeg"
WHISPER = "/opt/homebrew/bin/whisper-cli"
PROJECT_ROOT = Path(__file__).resolve().parents[2]


def model_path():
    return Path(os.environ.get("VIDEO_S_WHISPER_MODEL", PROJECT_ROOT / "models" / "ggml-large-v3.bin"))


def vad_model_path():
    return Path(os.environ.get("VIDEO_S_VAD_MODEL", PROJECT_ROOT / "models" / "ggml-silero-v5.1.2.bin"))
FFMPEG_TIMEOUT_S = 600
WHISPER_TIMEOUT_S = 1800


def _fmt_srt_time(seconds):
    seconds = max(0.0, float(seconds))
    h = int(seconds // 3600)
    m = int((seconds % 3600) // 60)
    s = int(seconds % 60)
    ms = int(round((seconds - int(seconds)) * 1000))
    if ms == 1000:
        ms = 0
        s += 1
        if s == 60:
            s = 0
            m += 1
            if m == 60:
                m = 0
                h += 1
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def _run(argv, timeout, log_path):
    try:
        proc = subprocess.run(argv, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"{Path(argv[0]).name} timed out after {timeout} s")
    log_path.parent.mkdir(parents=True, exist_ok=True)
    log_path.write_text(proc.stderr, encoding="utf-8")
    if proc.returncode != 0:
        reason = proc.stderr.strip().splitlines()[-1] if proc.stderr.strip() else f"exited {proc.returncode}"
        raise RuntimeError(f"{Path(argv[0]).name} failed: {reason}")
    return proc


def _collapse_ladders(segments, threshold=5):
    """Stopgap for M0: keep one segment of a >N identical ladder. M1 adds audio-energy filtering."""
    out = []
    removed = 0
    i = 0
    while i < len(segments):
        j = i
        norm = _normalize_text(segments[i]["text"])
        while j + 1 < len(segments) and _normalize_text(segments[j + 1]["text"]) == norm:
            j += 1
        count = j - i + 1
        if count > threshold:
            out.append(segments[i])
            removed += count - 1
        else:
            out.extend(segments[i:j + 1])
        i = j + 1
    for idx, s in enumerate(out, 1):
        s["id"] = idx
    return out, removed


def transcribe(source, work_dir, terms_path=None):
    source = Path(source)
    work_dir = Path(work_dir)
    audio_dir = work_dir / "audio"
    transcript_dir = work_dir / "transcript"
    logs = work_dir / "logs"
    audio_dir.mkdir(parents=True, exist_ok=True)
    transcript_dir.mkdir(parents=True, exist_ok=True)
    logs.mkdir(parents=True, exist_ok=True)
    wav = audio_dir / "source.wav"
    raw_srt = transcript_dir / "source.raw.srt"
    srt = transcript_dir / "source.srt"
    started = time.time()

    _run(
        [FFMPEG, "-nostdin", "-y", "-i", str(source), "-vn", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", str(wav)],
        FFMPEG_TIMEOUT_S,
        logs / "ffmpeg-audio.log",
    )

    argv = [WHISPER, "-m", str(model_path()), "-f", str(wav), "-l", "ru", "-bs", "5", "-of", str(transcript_dir / "source.raw"), "-osrt", "-ojf"]
    vad_model = vad_model_path()
    vad_status = "skipped(no-model)"
    if vad_model.exists():
        argv += ["--vad", "-vm", str(vad_model)]
        vad_status = "enabled(silero)"
    terms_path = Path(terms_path) if terms_path else None
    if terms_path and terms_path.exists():
        terms = " ".join(line.strip() for line in terms_path.read_text(encoding="utf-8").splitlines() if line.strip())
        if terms:
            argv += ["--prompt", terms]

    _run(argv, WHISPER_TIMEOUT_S, logs / "whisper.log")

    if not raw_srt.exists():
        raise RuntimeError("whisper produced no SRT")

    segments = []
    for seg in _parse_srt(raw_srt.read_text(encoding="utf-8")):
        text = seg["text"].strip()
        if not _normalize_text(text):
            continue
        segments.append({"id": len(segments) + 1, "start": seg["start"], "end": seg["end"], "text": text})

    silences = detect_silences(source, work_dir)
    segments, hallucinations = filter_segments(segments, wav, silences["silences"])
    segments, ladder_removed = _collapse_ladders(segments)
    (transcript_dir / "hallucination_report.json").write_text(
        json.dumps({"dropped": hallucinations, "silence_count": silences["count"]},
                   ensure_ascii=False, indent=2), encoding="utf-8")

    lines = []
    for s in segments:
        lines.append(str(s["id"]))
        lines.append(f"{_fmt_srt_time(s['start'])} --> {_fmt_srt_time(s['end'])}")
        lines.append(s["text"])
        lines.append("")
    srt.write_text("\n".join(lines), encoding="utf-8")

    gate = gate4_transcript_sane(srt)
    if not gate.ok:
        raise RuntimeError(f"gate4 failed: {gate.reason}")

    total_duration_s = sum(s["end"] - s["start"] for s in segments)
    source_json = {
        "source": str(source),
        "language": "ru",
        "vad": vad_status,
        "model": "ggml-large-v3",
        "no_hallucination_filter": False,
        "hallucination_filter": "silence_energy+ladder_collapse",
        "hallucinations_dropped": len(hallucinations),
        "ladder_collapsed": ladder_removed,
        "segment_filter": "drop_empty",
        "segments": segments,
    }
    (transcript_dir / "source.json").write_text(json.dumps(source_json, ensure_ascii=False, indent=2), encoding="utf-8")

    return {
        "segments": segments,
        "total_duration_s": total_duration_s,
        "srt_paths": {"raw": str(raw_srt), "final": str(srt)},
        "vad": vad_status,
        "hallucinations_dropped": len(hallucinations),
        "ladder_collapsed": ladder_removed,
        "elapsed_s": time.time() - started,
    }
