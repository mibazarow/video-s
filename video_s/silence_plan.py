def _prev_segment(segments, start):
    prev = None
    for seg in segments:
        if float(seg["end"]) <= start + 0.5:
            prev = seg
        elif float(seg["start"]) > start:
            break
    return prev


def _next_segment(segments, end):
    for seg in segments:
        if float(seg["start"]) >= end - 0.5:
            return seg
    return None


def _is_logical(prev, nxt, gap_s, block_starts):
    if prev is not None:
        text = str(prev.get("text", "")).strip()
        last = text[-1:] if text else ""
        if last in ("?", "!"):
            return True
        if last == ".":
            nxt_text = str(nxt.get("text", "")).strip() if nxt else ""
            if nxt_text[:1].isupper():
                return True
    if nxt is not None and int(nxt["id"]) in block_starts:
        return True
    return gap_s > 4.0


def plan_pauses(silences, segments, duration_s, block_starts=(), keep_default=0.3,
                keep_logical=1.0, min_gap=0.5, min_cut=0.2):
    segments = sorted(segments, key=lambda s: float(s["start"]))
    block_starts = set(int(x) for x in block_starts)
    cuts = []
    for s, e in silences:
        s, e = float(s), float(e)
        gap = e - s
        if gap < min_gap:
            continue
        if s < 0 or e > duration_s:
            continue
        prev = _prev_segment(segments, s)
        nxt = _next_segment(segments, e)
        keep = keep_logical if _is_logical(prev, nxt, gap, block_starts) else keep_default
        cut_start = s + keep
        if e - cut_start >= min_cut:
            cuts.append((cut_start, e))
    return merge_cuts(cuts)


def merge_cuts(cuts):
    ordered = sorted((float(a), float(b)) for a, b in cuts if b > a)
    merged = []
    for a, b in ordered:
        if merged and a <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], b))
        else:
            merged.append((a, b))
    return merged


def cuts_to_frames(cuts, fps):
    out = []
    for a, b in cuts:
        fa, fb = round(float(a) * fps), round(float(b) * fps)
        if fb > fa:
            out.append((fa, fb))
    return out
