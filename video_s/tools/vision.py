import base64
from pathlib import Path

from video_s.planner import extract_json

ROOT = Path(__file__).resolve().parents[2]
PROMPT = ROOT / "prompts" / "vision_check.md"
MAX_FRAMES = 60
MAX_GROUP = 12
MAX_NOTE_WORDS = 12
MAX_IMAGE_BYTES = 200 * 1024
KINDS = {"screen", "face", "other"}
QUALITIES = {"ok", "black", "blur", "overexposed"}


def _image_url(path):
    raw = Path(path).read_bytes()
    if len(raw) > MAX_IMAGE_BYTES:
        raise ValueError(f"frame too large: {len(raw)} bytes")
    return "data:image/jpeg;base64," + base64.b64encode(raw).decode("ascii")


def _parse_group(text, known_times):
    data = extract_json(text)
    frames = data.get("frames")
    if not isinstance(frames, list):
        raise ValueError("frames must be a list")
    out = []
    for f in frames:
        if not isinstance(f, dict):
            continue
        try:
            t = float(f.get("t"))
        except (TypeError, ValueError):
            continue
        match = min(known_times, key=lambda x: abs(x - t))
        if abs(match - t) > 1.0:
            continue
        kind = f.get("kind")
        quality = f.get("quality")
        if kind not in KINDS or quality not in QUALITIES:
            continue
        note = f.get("note") if isinstance(f.get("note"), str) else ""
        words = note.split()
        truncated = len(words) > MAX_NOTE_WORDS
        if truncated:
            words = words[:MAX_NOTE_WORDS]
        out.append({
            "t": match,
            "kind": kind,
            "quality": quality,
            "note": " ".join(words),
            "note_truncated": truncated,
        })
    seen = set()
    uniq = []
    for f in out:
        if f["t"] in seen:
            continue
        seen.add(f["t"])
        uniq.append(f)
    return uniq


def vision_check(frames, question, llm):
    if not frames:
        raise ValueError("no frames")
    if len(frames) > MAX_FRAMES:
        raise ValueError(f"too many frames: {len(frames)} (max {MAX_FRAMES})")
    if not getattr(getattr(llm, "config", None), "vision", False):
        return {"frames": [], "silent": True, "errors": ["vision disabled"], "model": None}

    system = PROMPT.read_text(encoding="utf-8").strip()
    known_times = [float(f["t"]) for f in frames]
    collected = []
    errors = []
    silent = False
    model = None
    for start in range(0, len(frames), MAX_GROUP):
        group = frames[start:start + MAX_GROUP]
        content = [{"type": "text", "text": question}]
        for f in group:
            content.append({"type": "text", "text": f"t={float(f['t']):.3f}"})
            content.append({"type": "image_url", "image_url": {"url": _image_url(f["path"])}})
        try:
            resp = llm.chat([
                {"role": "system", "content": system},
                {"role": "user", "content": content},
            ])
            model = getattr(resp, "model", None) or model
            parsed = _parse_group(resp.content, known_times)
            if not parsed:
                raise ValueError("no valid frames in response")
            collected.extend(parsed)
        except Exception as e:
            silent = True
            errors.append(f"{type(e).__name__}: {e}")
    return {"frames": collected, "silent": silent, "errors": errors, "model": model}
