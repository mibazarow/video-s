import hashlib
from pathlib import Path

from video_s.gates import _parse_srt, _normalize_text, gate4_transcript_sane

DEFAULT_EDGE_S = 30.0


def _result(ok, reason, **data):
    return {"ok": bool(ok), "reason": reason, "data": data}


def gate7_timeline(items, expected_frames):
    if not items:
        return _result(False, "timeline has no items", items=0)
    gaps = []
    overlaps = []
    for prev, cur in zip(items, items[1:]):
        if cur[0] > prev[1]:
            gaps.append((prev[1], cur[0]))
        elif cur[0] < prev[1]:
            overlaps.append((cur[0], prev[1]))
    total = sum(int(b) - int(a) for a, b in items)
    ok = not gaps and not overlaps and total == int(expected_frames)
    return _result(ok, "timeline contiguous" if ok else "gaps/overlaps/duration mismatch",
                   gaps=gaps, overlaps=overlaps, total=total, expected=int(expected_frames))


def gate8_edges(cuts, duration_frames, fps, edge_s=DEFAULT_EDGE_S):
    edge = int(round(float(edge_s) * float(fps)))
    bad = [(int(a), int(b)) for a, b in cuts
           if a < edge or b > int(duration_frames) - edge]
    return _result(not bad, "edges untouched" if not bad else "semantic cut intersects edges",
                   edge_frames=edge, bad=bad)


def gate9_duration(expected_frames, actual_frames, tolerance=1):
    ok = abs(int(expected_frames) - int(actual_frames)) <= int(tolerance)
    return _result(ok, "duration matches" if ok else "duration mismatch",
                   expected=int(expected_frames), actual=int(actual_frames))


def gate10_band(result):
    return _result(result.get("ok", False), "H.265 band scan" + ("" if result.get("ok") else " failed"),
                   **{k: v for k, v in result.items() if k != "ok"})


def gate11_ssim(result):
    return _result(result.get("ok", False), "SSIM" + ("" if result.get("ok") else " below threshold"),
                   values=result.get("values"), min=result.get("min"))


def gate12_band(result):
    return _result(result.get("ok", False), "H.264 band scan" + ("" if result.get("ok") else " failed"),
                   **{k: v for k, v in result.items() if k != "ok"})


def gate13_subtitles(srt_path):
    path = Path(srt_path)
    if not path.exists() or path.stat().st_size == 0:
        return _result(False, "SRT missing or empty")
    gate = gate4_transcript_sane(path)
    return _result(gate.ok, "subtitles sane" if gate.ok else gate.reason,
                   segments=gate.data.get("segments"), ladder=gate.data.get("ladder"))


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def gate14_outputs(mp4_path, srt_path, source_path, source_sha_before):
    mp4 = Path(mp4_path)
    srt = Path(srt_path)
    missing = [str(p) for p in (mp4, srt) if not p.exists() or p.stat().st_size == 0]
    if missing:
        return _result(False, "output files missing", missing=missing)
    after = sha256_file(source_path)
    ok = after == source_sha_before
    return _result(ok, "source unchanged" if ok else "source changed",
                   source_sha256=after, expected=source_sha_before)
