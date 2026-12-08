import json
import os
import shutil
import subprocess
import time
from pathlib import Path

from video_s.gates import _parse_srt, gate4_transcript_sane

FFMPEG = "/opt/homebrew/bin/ffmpeg"
WHISPER = "/opt/homebrew/bin/whisper-cli"
PROJECT_ROOT = Path(__file__).resolve().parents[2]
MODEL = Path(os.environ.get("VIDEO_S_WHISPER_MODEL", PROJECT_ROOT / "models" / "ggml-large-v3.bin"))
FFMPEG_TIMEOUT_S = 600
WHISPER_TIMEOUT_S = 1800


def _run(argv, timeout, log_path):
    try:
        proc = subprocess.run(argv, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"{Path(argv[0]).name} timed out after {timeout} s")
    log_path.parent.mkdir(parents=True, exist_ok=True)
    log_path.write_text(proc.stderr, encoding="utf-8")
    if proc.returncode != 0:
        reason = proc.stderr.strip().splitlines()[-1] if proc.stderr.strip() else f"exited {proc.returncode}"
        raise RuntimeError(f"{Path(argv[0]).name} failed: {reason}")
    return proc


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

    argv = [WHISPER, "-m", str(MODEL), "-f", str(wav), "-l", "ru", "-bs", "5", "-ml", "1", "-of", str(transcript_dir / "source.raw"), "-osrt", "-ojf"]
    terms_path = Path(terms_path) if terms_path else None
    if terms_path and terms_path.exists():
        terms = " ".join(line.strip() for line in terms_path.read_text(encoding="utf-8").splitlines() if line.strip())
        if terms:
            argv += ["--prompt", terms]

    _run(argv, WHISPER_TIMEOUT_S, logs / "whisper.log")

    if not raw_srt.exists():
        raise RuntimeError("whisper produced no SRT")
    shutil.copyfile(raw_srt, srt)

    segments = []
    for i, seg in enumerate(_parse_srt(raw_srt.read_text(encoding="utf-8")), start=1):
        segments.append({"id": i, "start": seg["start"], "end": seg["end"], "text": seg["text"]})

    gate = gate4_transcript_sane(srt)
    if not gate.ok:
        raise RuntimeError(f"gate4 failed: {gate.reason}")

    total_duration_s = sum(s["end"] - s["start"] for s in segments)
    source_json = {
        "source": str(source),
        "language": "ru",
        "vad": "skipped(no-model)",
        "model": "ggml-large-v3",
        "no_hallucination_filter": True,
        "segments": segments,
    }
    (transcript_dir / "source.json").write_text(json.dumps(source_json, ensure_ascii=False, indent=2), encoding="utf-8")

    return {
        "segments": segments,
        "total_duration_s": total_duration_s,
        "srt_paths": {"raw": str(raw_srt), "final": str(srt)},
        "vad": "skipped(no-model)",
        "elapsed_s": time.time() - started,
    }
