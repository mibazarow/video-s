MARKERS = {
    "[кашель]", "(кашель)", "[cough]", "(cough)", "[coughing]", "(coughing)",
    "[смех]", "(смех)", "[laugh]", "(laugh)", "[шум]", "(шум)",
    "[sigh]", "(sigh)", "[clears throat]", "(clears throat)",
    "кхм", "кхе", "кхе-кхе", "кхм-кхм", "эм", "э-э", "мм", "а-а",
}


def _normalize(text):
    return " ".join(str(text).strip().lower().rstrip(".,!?;:").split())


def marker_cuts(segments):
    cuts = []
    for s in segments:
        if _normalize(s.get("text", "")) in MARKERS:
            cuts.append((float(s["start"]), float(s["end"])))
    return cuts


def expand_cuts(cuts, duration_s, margin=0.08):
    out = []
    for a, b in cuts:
        a = max(0.0, float(a) - margin)
        b = min(float(duration_s), float(b) + margin)
        if b > a:
            out.append((a, b))
    return out
