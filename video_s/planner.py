import json
import math
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PROMPTS = ROOT / "prompts"

MAX_BLOCK_SEGMENTS = 30
EDGE_SECONDS = 30


class PlannerError(Exception):
    pass


def _normalize(text):
    return re.sub(r"[^\w\s]", "", str(text).lower(), flags=re.UNICODE).strip()


def _load_prompt(name):
    return (PROMPTS / name).read_text(encoding="utf-8").strip()


def extract_json(text):
    t = str(text).strip()
    t = re.sub(r"^```(?:json)?\s*", "", t)
    t = re.sub(r"\s*```\s*$", "", t)
    start = t.find("{")
    end = t.rfind("}")
    if start == -1 or end == -1 or end <= start:
        raise PlannerError("no JSON object found")
    try:
        return json.loads(t[start:end + 1])
    except json.JSONDecodeError as e:
        raise PlannerError(f"invalid JSON: {e}")


def _segment_time(seg):
    return float(seg["start"]), float(seg["end"])


def _block_time(segments, from_seg, to_seg):
    first = next(s for s in segments if s["id"] == from_seg)
    last = next(s for s in segments if s["id"] == to_seg)
    return float(first["start"]), float(last["end"])


def _validate_storyboard_block(data, segments, first_id, last_id):
    if not isinstance(data, dict):
        raise PlannerError("storyboard is not an object")
    blocks = data.get("blocks")
    if not isinstance(blocks, list) or not blocks:
        raise PlannerError("storyboard has no blocks")
    seg_by_id = {s["id"]: s for s in segments}
    intervals = []
    for b in blocks:
        if not isinstance(b, dict):
            raise PlannerError("block is not an object")
        from_seg = b.get("from_seg")
        to_seg = b.get("to_seg")
        verdict = b.get("verdict")
        quote_first = b.get("quote_first")
        quote_last = b.get("quote_last")
        reason = b.get("reason")
        if isinstance(from_seg, bool) or isinstance(to_seg, bool):
            raise PlannerError("from_seg/to_seg must be ints")
        if not isinstance(from_seg, int) or not isinstance(to_seg, int):
            raise PlannerError("from_seg/to_seg must be ints")
        if not (first_id <= from_seg <= to_seg <= last_id):
            raise PlannerError(f"block range {from_seg}-{to_seg} out of range [{first_id},{last_id}]")
        if verdict not in ("keep", "cut", "ask"):
            raise PlannerError(f"invalid verdict: {verdict!r}")
        if not isinstance(quote_first, str) or not quote_first.strip():
            raise PlannerError("quote_first missing")
        if not isinstance(quote_last, str) or not quote_last.strip():
            raise PlannerError("quote_last missing")
        if not isinstance(reason, str) or not reason.strip():
            raise PlannerError("reason missing")
        first_seg = seg_by_id.get(from_seg)
        last_seg = seg_by_id.get(to_seg)
        if first_seg is None or last_seg is None:
            raise PlannerError("segment id not found")
        if _normalize(quote_first) not in _normalize(first_seg["text"]):
            raise PlannerError(f"quote_first not found in segment {from_seg}")
        if _normalize(quote_last) not in _normalize(last_seg["text"]):
            raise PlannerError(f"quote_last not found in segment {to_seg}")
        intervals.append((from_seg, to_seg, b))
    intervals.sort(key=lambda x: x[0])
    if intervals[0][0] != first_id or intervals[-1][1] != last_id:
        raise PlannerError("blocks do not cover the requested range")
    for i in range(1, len(intervals)):
        if intervals[i][0] <= intervals[i - 1][1]:
            raise PlannerError("blocks overlap")
        if intervals[i][0] != intervals[i - 1][1] + 1:
            raise PlannerError("blocks have a gap")
    return [b for _, _, b in intervals]


def storyboard(segments, llm, duration_s, fps=None, source=None, vision_sensor=None):
    if not segments:
        raise PlannerError("no segments")
    duration_s = float(duration_s)
    system = _load_prompt("storyboard_blocks.md")
    blocks = []
    forced_edge_blocks = 0
    n = len(segments)
    for start_idx in range(0, n, MAX_BLOCK_SEGMENTS):
        chunk = segments[start_idx:start_idx + MAX_BLOCK_SEGMENTS]
        first_id = chunk[0]["id"]
        last_id = chunk[-1]["id"]
        lines = []
        for s in chunk:
            lines.append(f"[{s['id']}] {float(s['start']):.1f}-{float(s['end']):.1f} {s['text']}")
        user = "\n".join(lines)
        last_err = None
        parsed = None
        for attempt in range(2):
            try:
                resp = llm.chat([
                    {"role": "system", "content": system},
                    {"role": "user", "content": user},
                ])
                data = extract_json(resp.content)
                parsed = _validate_storyboard_block(data, chunk, first_id, last_id)
                break
            except PlannerError as e:
                last_err = str(e)
                continue
            except Exception as e:
                last_err = f"{type(e).__name__}: {e}"
                continue
        if parsed is None:
            raise PlannerError(f"storyboard block {first_id}-{last_id} failed: {last_err}")
        for b in parsed:
            b_start, b_end = _block_time(chunk, b["from_seg"], b["to_seg"])
            b["start"] = b_start
            b["end"] = b_end
            edge = (b_start < EDGE_SECONDS) or (b_end > duration_s - EDGE_SECONDS)
            if edge:
                b["verdict"] = "keep"
                b["forced_keep_edges"] = True
                forced_edge_blocks += 1
            else:
                b["forced_keep_edges"] = False
            blocks.append(b)
    vision_summary = {"enabled": False, "frames": 0, "silent": True, "errors": []}
    seg_map = {}
    if vision_sensor is not None:
        try:
            vision_result = vision_sensor.describe_segments(segments, duration_s)
        except Exception as e:
            vision_result = {"enabled": True, "segments": {}, "frames": 0, "silent": True,
                             "errors": [f"{type(e).__name__}: {e}"]}
        vision_summary = {k: v for k, v in vision_result.items() if k != "segments"}
        seg_map = vision_result.get("segments") or {}
    for b in blocks:
        visual = []
        for sid in range(b["from_seg"], b["to_seg"] + 1):
            v = seg_map.get(sid)
            if v is not None:
                visual.append({"seg": sid, **v})
        b["visual"] = visual
    return {
        "source": source,
        "duration_s": duration_s,
        "blocks": blocks,
        "forced_edge_blocks": forced_edge_blocks,
        "vision": vision_summary,
    }


def write_storyboard_md(storyboard, path):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    blocks = storyboard.get("blocks", [])
    keep = sum(1 for b in blocks if b.get("verdict") == "keep")
    cut = sum(1 for b in blocks if b.get("verdict") == "cut")
    ask = sum(1 for b in blocks if b.get("verdict") == "ask")
    source = storyboard.get("source") or "unknown"
    duration = storyboard.get("duration_s")
    duration_s = f"{float(duration):.1f}s" if duration is not None else "unknown"
    lines = [
        "# Раскадровка",
        "",
        f"- source: {source}",
        f"- duration: {duration_s}",
        f"- blocks: {len(blocks)}",
        f"- keep: {keep}  cut: {cut}  ask: {ask}",
        f"- forced_edge_blocks: {storyboard.get('forced_edge_blocks', 0)}",
        f"- vision: {'on' if storyboard.get('vision', {}).get('enabled') else 'off'}"
        f" frames={storyboard.get('vision', {}).get('frames', 0)}"
        f" silent={storyboard.get('vision', {}).get('silent', True)}",
        "",
    ]
    for b in blocks:
        lines.append(
            f"- [{b['from_seg']}-{b['to_seg']}] {float(b['start']):.1f}–{float(b['end']):.1f} | {b['verdict']} | «{b['quote_first']}» … «{b['quote_last']}» | {b['reason']}"
        )
        for v in b.get("visual", []):
            lines.append(
                f"  visual seg {v['seg']}: {v['kind']}/{v['quality']} — {v['note']} (по кадру, а не по речи)"
            )
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def _validate_cuts(data, segments, duration_s, fps):
    if not isinstance(data, dict):
        raise PlannerError("plan is not an object")
    cuts = data.get("cuts")
    if not isinstance(cuts, list):
        raise PlannerError("plan has no cuts")
    max_frame = round(duration_s * fps)
    min_len = max(1, round(0.25 * fps))
    seg_by_id = {s["id"]: s for s in segments}
    out = []
    for c in cuts:
        if not isinstance(c, dict):
            raise PlannerError("cut is not an object")
        from_frame = c.get("from_frame")
        to_frame = c.get("to_frame")
        quote_first = c.get("quote_first")
        quote_last = c.get("quote_last")
        reason = c.get("reason")
        if isinstance(from_frame, bool) or isinstance(to_frame, bool):
            raise PlannerError("from_frame/to_frame must be ints")
        if not isinstance(from_frame, int) or not isinstance(to_frame, int):
            raise PlannerError("from_frame/to_frame must be ints")
        if not (0 <= from_frame < to_frame <= max_frame):
            raise PlannerError(f"invalid range {from_frame}-{to_frame} (max {max_frame})")
        from_s = from_frame / fps
        to_s = to_frame / fps
        if from_s < EDGE_SECONDS or to_s > duration_s - EDGE_SECONDS:
            raise PlannerError(f"range {from_s:.1f}-{to_s:.1f}s intersects first/last 30s")
        if to_frame - from_frame < min_len:
            raise PlannerError(f"range too short: {to_frame - from_frame} frames (min {min_len})")
        if not isinstance(quote_first, str) or not quote_first.strip():
            raise PlannerError("quote_first missing")
        if not isinstance(quote_last, str) or not quote_last.strip():
            raise PlannerError("quote_last missing")
        if not isinstance(reason, str) or not reason.strip():
            raise PlannerError("reason missing")
        overlapping = [s for s in segments if float(s["end"]) > from_s and float(s["start"]) < to_s]
        if not overlapping:
            raise PlannerError("range intersects no segments")
        first_seg = overlapping[0]
        last_seg = overlapping[-1]
        if _normalize(quote_first) not in _normalize(first_seg["text"]):
            raise PlannerError("quote_first not found in first overlapping segment")
        if _normalize(quote_last) not in _normalize(last_seg["text"]):
            raise PlannerError("quote_last not found in last overlapping segment")
        out.append({
            "from_frame": from_frame,
            "to_frame": to_frame,
            "quote_first": quote_first,
            "quote_last": quote_last,
            "reason": reason,
        })
    out.sort(key=lambda c: c["from_frame"])
    for i in range(1, len(out)):
        if out[i]["from_frame"] < out[i - 1]["to_frame"]:
            raise PlannerError("cuts overlap")
    return out


def plan_from_storyboard(storyboard, segments, duration_s, fps):
    if not isinstance(storyboard, dict):
        raise PlannerError("storyboard is not an object")
    blocks = storyboard.get("blocks")
    if not isinstance(blocks, list) or not blocks:
        raise PlannerError("storyboard has no blocks")
    duration_s = float(duration_s)
    fps = float(fps)
    seg_by_id = {s["id"]: s for s in segments}
    # visual fields are deliberately ignored: the sensor must never move cut ranges
    # "ask" blocks are treated as keep in M0 (the human approved the storyboard)
    cut_blocks = []
    for b in blocks:
        if not isinstance(b, dict):
            raise PlannerError("block is not an object")
        if b.get("verdict") != "cut":
            continue
        from_seg = b.get("from_seg")
        to_seg = b.get("to_seg")
        if isinstance(from_seg, bool) or isinstance(to_seg, bool):
            raise PlannerError("from_seg/to_seg must be ints")
        if not isinstance(from_seg, int) or not isinstance(to_seg, int):
            raise PlannerError("from_seg/to_seg must be ints")
        if from_seg > to_seg:
            raise PlannerError("block range is inverted")
        cut_blocks.append(b)
    if not cut_blocks:
        raise PlannerError("storyboard has no cut blocks")
    cut_blocks.sort(key=lambda b: b["from_seg"])
    groups = []
    for b in cut_blocks:
        if groups and b["from_seg"] == groups[-1][-1]["to_seg"] + 1:
            groups[-1].append(b)
        else:
            groups.append([b])
    cuts = []
    for group in groups:
        first_seg = seg_by_id.get(group[0]["from_seg"])
        last_seg = seg_by_id.get(group[-1]["to_seg"])
        if first_seg is None or last_seg is None:
            raise PlannerError("segment id not found")
        from_frame = math.ceil(float(first_seg["start"]) * fps)
        to_frame = math.floor(float(last_seg["end"]) * fps)
        if to_frame <= from_frame:
            raise PlannerError("cut range is empty")
        reason = "; ".join(b["reason"] for b in group if isinstance(b.get("reason"), str) and b["reason"].strip())
        if not reason:
            raise PlannerError("reason missing")
        cuts.append({
            "from_frame": from_frame,
            "to_frame": to_frame,
            "quote_first": first_seg["text"],
            "quote_last": last_seg["text"],
            "reason": reason,
        })
    validated = _validate_cuts({"cuts": cuts}, segments, duration_s, fps)
    removed_s = sum((c["to_frame"] - c["from_frame"]) / fps for c in validated)
    return {"cuts": validated, "cut_count": len(validated), "removed_s": removed_s}


def plan_cuts(segments, duration_s, fps, llm):
    if not segments:
        raise PlannerError("no segments")
    duration_s = float(duration_s)
    fps = float(fps)
    system = _load_prompt("plan_cuts.md")
    lines = []
    for s in segments:
        lines.append(f"[{s['id']}] {float(s['start']):.1f}-{float(s['end']):.1f} {s['text']}")
    user = "\n".join(lines)
    last_err = None
    cuts = None
    for attempt in range(2):
        try:
            resp = llm.chat([
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ])
            data = extract_json(resp.content)
            cuts = _validate_cuts(data, segments, duration_s, fps)
            break
        except PlannerError as e:
            last_err = str(e)
            continue
        except Exception as e:
            last_err = f"{type(e).__name__}: {e}"
            continue
    if cuts is None:
        raise PlannerError(f"plan failed: {last_err}")
    removed_s = sum((c["to_frame"] - c["from_frame"]) / fps for c in cuts)
    return {"cuts": cuts, "cut_count": len(cuts), "removed_s": removed_s}


def _tc(seconds):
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
    return f"{h:02d}:{m:02d}:{s:02d}.{ms:03d}"


def write_plan_md(plan, source_name, duration_s, fps, path):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    cuts = plan.get("cuts", [])
    removed_s = plan.get("removed_s", sum((c["to_frame"] - c["from_frame"]) / float(fps) for c in cuts))
    lines = [
        "# План монтажа",
        "",
        f"- source: {source_name}",
        f"- duration: {float(duration_s):.1f}s",
        f"- fps: {float(fps):g}",
        f"- cuts: {len(cuts)}",
        f"- removed: {removed_s:.1f}s",
        "",
        "## Вырезки",
        "",
    ]
    for c in cuts:
        from_s = c["from_frame"] / float(fps)
        to_s = c["to_frame"] / float(fps)
        lines.append(
            f"{_tc(from_s)}–{_tc(to_s)}  frames={c['from_frame']}-{c['to_frame']}  quote_first=\"{c['quote_first']}\" quote_last=\"{c['quote_last']}\"  reason=\"{c['reason']}\""
        )
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path
