import hashlib
import re
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class GateResult:
    id: int
    ok: bool
    reason: str
    data: dict = field(default_factory=dict)


def hash_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def gate1_one_source(task_dir):
    task_dir = Path(task_dir)
    mp4s = []
    if task_dir.exists():
        mp4s = [p for p in task_dir.iterdir() if p.is_file() and p.suffix.lower() == ".mp4"]
    if len(mp4s) != 1:
        return GateResult(1, False, f"expected exactly one .mp4 in task root, found {len(mp4s)}", {"mp4_count": len(mp4s)})
    name = mp4s[0].stem
    work = task_dir / "work"
    if work.exists():
        for d in work.iterdir():
            if d.name.startswith("."):
                continue
            if d.is_dir() and d.name != name:
                return GateResult(1, False, f"leftover work/{d.name} from a different source", {"work_dir": d.name})
    out = task_dir / "OUT"
    visible = [p for p in out.iterdir() if not p.name.startswith(".")] if out.exists() else []
    if visible:
        return GateResult(1, False, "OUT not clean", {"out_files": len(visible)})
    return GateResult(1, True, "ok", {"mp4": mp4s[0].name})


def gate2_resolve_ready(source, source_fps, probe):
    try:
        ok, reason = probe(Path(source), float(source_fps))
    except Exception as e:
        return GateResult(2, False, f"{type(e).__name__}: {e}", {})
    if ok:
        return GateResult(2, True, reason, {"probe": reason})
    return GateResult(2, False, reason, {})


def gate3_fps_before_timeline(project_fps, source_fps):
    if project_fps is None or source_fps is None:
        return GateResult(3, False, "fps must not be None", {})
    try:
        project_fps = float(project_fps)
        source_fps = float(source_fps)
    except (TypeError, ValueError):
        return GateResult(3, False, "fps must be numeric", {})
    if project_fps <= 0 or source_fps <= 0:
        return GateResult(3, False, "fps must be positive", {})
    if abs(project_fps - source_fps) > 0.01:
        return GateResult(3, False, f"project fps {project_fps} != source fps {source_fps}", {"project_fps": project_fps, "source_fps": source_fps})
    return GateResult(3, True, "ok", {"fps": source_fps})


def _srt_time_to_seconds(h, m, s, ms):
    return int(h) * 3600 + int(m) * 60 + int(s) + int(ms) / 1000.0


def _parse_srt(text):
    segments = []
    for block in re.split(r"\n\s*\n", text.strip()):
        lines = [l for l in block.strip().splitlines() if l.strip()]
        if not lines:
            continue
        tc_idx = None
        for i, l in enumerate(lines):
            if "-->" in l:
                tc_idx = i
                break
        if tc_idx is None:
            continue
        m = re.match(r"(\d{2}):(\d{2}):(\d{2})[,.](\d{3})\s*-->\s*(\d{2}):(\d{2}):(\d{2})[,.](\d{3})", lines[tc_idx])
        if not m:
            continue
        start = _srt_time_to_seconds(m.group(1), m.group(2), m.group(3), m.group(4))
        end = _srt_time_to_seconds(m.group(5), m.group(6), m.group(7), m.group(8))
        text_lines = lines[tc_idx + 1:]
        segments.append({"start": start, "end": end, "text": " ".join(text_lines)})
    return segments


def _normalize_text(text):
    return re.sub(r"[^\w\s]", "", text.lower(), flags=re.UNICODE).strip()


def gate4_transcript_sane(srt_path):
    srt_path = Path(srt_path)
    if not srt_path.exists():
        return GateResult(4, False, "SRT not found", {})
    text = srt_path.read_text(encoding="utf-8")
    segments = _parse_srt(text)
    if not segments:
        return GateResult(4, False, "empty SRT", {})
    for i, s in enumerate(segments, start=1):
        if not _normalize_text(s["text"]):
            return GateResult(4, False, "empty segment text", {"id": i})
    if len(segments) <= 10:
        return GateResult(4, False, f"too few segments: {len(segments)}", {"segments": len(segments)})
    normalized = [_normalize_text(s["text"]) for s in segments]
    max_ladder = 1
    ladder = 1
    for i in range(1, len(normalized)):
        if normalized[i] == normalized[i - 1]:
            ladder += 1
            max_ladder = max(max_ladder, ladder)
        else:
            ladder = 1
    if max_ladder > 5:
        return GateResult(4, False, f"ladder of {max_ladder} identical segments", {"segments": len(segments), "max_ladder": max_ladder})
    durations = [s["end"] - s["start"] for s in segments]
    return GateResult(4, True, "ok", {"segments": len(segments), "durations": durations, "total_duration": sum(durations)})


def gate5_storyboard_shown(storyboard_path, approved_hash):
    p = Path(storyboard_path)
    if not p.exists():
        return GateResult(5, False, "storyboard not found", {})
    if p.stat().st_size == 0:
        return GateResult(5, False, "storyboard empty", {})
    if not approved_hash:
        return GateResult(5, False, "no approved hash", {})
    h = hash_file(p)
    if h != approved_hash:
        return GateResult(5, False, "storyboard hash mismatch", {"sha256": h})
    return GateResult(5, True, "ok", {"sha256": h})


def gate6_plan_approved(plan_path, approved_hash):
    p = Path(plan_path)
    if not p.exists():
        return GateResult(6, False, "plan not found", {})
    if p.stat().st_size == 0:
        return GateResult(6, False, "plan empty", {})
    if not approved_hash:
        return GateResult(6, False, "no approved hash", {})
    h = hash_file(p)
    if h != approved_hash:
        return GateResult(6, False, "plan hash mismatch", {"sha256": h})
    text = p.read_text(encoding="utf-8")
    cut_lines = [
        l for l in text.splitlines()
        if re.search(r"\d{2}:\d{2}:\d{2}", l) and "quote_first=" in l and "quote_last=" in l
    ]
    if not cut_lines:
        return GateResult(6, False, "plan has no cut range lines with quote markers", {})
    return GateResult(6, True, "ok", {"sha256": h, "cut_lines": len(cut_lines)})
