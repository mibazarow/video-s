from pathlib import Path

from video_s.tools.frames import grab_frames
from video_s.tools.vision import vision_check

QUESTION = "Для каждого кадра: это экран/слайд, лицо в камеру или иное? Качество кадра?"


def _sample(segments, limit):
    n = len(segments)
    if n <= limit:
        return list(segments)
    if limit <= 1:
        return [segments[0]]
    step = (n - 1) / (limit - 1)
    idx = sorted({round(i * step) for i in range(limit)})
    return [segments[i] for i in idx]


class VisionSensor:
    def __init__(self, source, work_dir, llm, max_frames=60):
        self.source = Path(source)
        self.work_dir = Path(work_dir)
        self.llm = llm
        self.max_frames = max_frames

    @property
    def available(self):
        return bool(getattr(getattr(self.llm, "config", None), "vision", False))

    def describe_segments(self, segments, duration_s):
        if not self.available:
            return {"enabled": False, "segments": {}, "frames": 0, "silent": True,
                    "errors": ["vision disabled"], "model": None}
        if not segments:
            return {"enabled": True, "segments": {}, "frames": 0, "silent": True,
                    "errors": ["no segments"], "model": None}
        duration_s = float(duration_s)
        chosen = _sample(segments, self.max_frames)
        times = []
        for s in chosen:
            t = (float(s["start"]) + float(s["end"])) / 2.0
            if t >= duration_s:
                t = max(0.0, duration_s - 0.05)
            times.append(round(t, 3))
        try:
            frames = grab_frames(self.source, self.work_dir, times, duration_s=duration_s)
            result = vision_check(frames, QUESTION, self.llm)
        except Exception as e:
            return {"enabled": True, "segments": {}, "frames": 0, "silent": True,
                    "errors": [f"{type(e).__name__}: {e}"], "model": None}

        by_t = {float(f["t"]): f for f in result["frames"]}
        mapped = {}
        for seg, t in zip(chosen, times):
            f = by_t.get(float(t))
            if f is None:
                continue
            mapped[seg["id"]] = {
                "t": t,
                "kind": f["kind"],
                "quality": f["quality"],
                "note": f["note"],
            }
        return {
            "enabled": True,
            "segments": mapped,
            "frames": len(result["frames"]),
            "silent": result["silent"],
            "errors": result["errors"],
            "model": result["model"],
        }
