import json
from pathlib import Path

MAX_SEGMENTS = 40


def _load(work_dir):
    path = Path(work_dir) / "transcript" / "source.json"
    if not path.exists():
        raise FileNotFoundError(f"transcript not found: {path}")
    return json.loads(path.read_text(encoding="utf-8"))


def read_transcript(work_dir, from_id, to_id):
    if from_id < 1:
        raise ValueError("from_id must be >= 1")
    if to_id < from_id:
        raise ValueError("to_id must be >= from_id")
    count = to_id - from_id + 1
    if count > MAX_SEGMENTS:
        raise ValueError(f"range too large: {count} segments (max {MAX_SEGMENTS})")
    data = _load(work_dir)
    segments = data.get("segments", [])
    if to_id > len(segments):
        raise ValueError(f"to_id {to_id} out of range ({len(segments)} segments)")
    return [dict(s) for s in segments[from_id - 1:to_id]]


def transcript_stats(work_dir):
    data = _load(work_dir)
    segments = data.get("segments", [])
    if not segments:
        return {"count": 0, "duration": 0.0, "first_text": None, "last_text": None}
    return {
        "count": len(segments),
        "duration": sum(s["end"] - s["start"] for s in segments),
        "first_text": segments[0]["text"],
        "last_text": segments[-1]["text"],
    }
