import argparse
import json
import re
import sys
from pathlib import Path

from video_s.gates_post import (gate12_band, gate13_subtitles, gate14_outputs, gate7_timeline,
                                gate8_edges, gate9_duration, sha256_file)
from video_s.noise_plan import expand_cuts, marker_cuts
from video_s.silence_plan import cuts_to_frames, merge_cuts, plan_pauses
from video_s.state import JobState
from video_s.tools.band_scan import scan as band_scan
from video_s.tools.ffmpeg_cut import render_h264
from video_s.tools.noise import detect_coughs
from video_s.tools.probe import probe_source
from video_s.tools.silence import detect_silences
from video_s.tools.transcribe import transcribe


def parse_plan_frames(plan_path):
    text = Path(plan_path).read_text(encoding="utf-8")
    cuts = [(int(a), int(b)) for a, b in re.findall(r"frames=(\d+)-(\d+)", text)]
    if not cuts:
        raise ValueError("plan has no frame ranges")
    cuts.sort()
    for a, b in cuts:
        if a < 0 or b <= a:
            raise ValueError(f"invalid cut range {a}-{b}")
    for prev, cur in zip(cuts, cuts[1:]):
        if cur[0] < prev[1]:
            raise ValueError("plan cuts overlap")
    return cuts


def build_kept_ranges(cuts, source_end_frame, offset=3):
    if offset < 0:
        raise ValueError("offset must be >= 0")
    if source_end_frame <= 0:
        raise ValueError("source_end_frame must be positive")
    shrunk = []
    for a, b in sorted(cuts):
        a2, b2 = a + offset, b - offset
        if b2 <= a2:
            raise ValueError(f"cut {a}-{b} too short for offset {offset}")
        shrunk.append((a2, b2))
    kept = []
    pos = 0
    for a, b in shrunk:
        if a < pos:
            raise ValueError("cuts overlap after offset")
        if a > pos:
            kept.append((pos, a))
        pos = b
    if pos > source_end_frame:
        raise ValueError("cut range exceeds source")
    if pos < source_end_frame:
        kept.append((pos, source_end_frame))
    return kept


def make_subtitles(final_path, work_dir, terms_path=None):
    final_path = Path(final_path)
    work_dir = Path(work_dir)
    terms = Path(terms_path) if terms_path and Path(terms_path).exists() else None
    facts = transcribe(final_path, work_dir, terms_path=terms)
    srt = work_dir / "transcript" / "source.srt"
    dst = final_path.with_suffix(".srt")
    dst.write_text(srt.read_text(encoding="utf-8"), encoding="utf-8")
    return {
        "path": str(dst),
        "bytes": dst.stat().st_size,
        "segments": len(facts["segments"]),
        "elapsed_s": facts["elapsed_s"],
        "ladder_collapsed": facts.get("ladder_collapsed", 0),
    }


def run(source, root, offset=3, remove_silence=True, remove_coughs=True,
        keep_default=0.3, keep_logical=0.7):
    root = Path(root)
    source = Path(source)
    work = root / "work" / source.stem
    plan = work / "plan" / "plan.md"
    if not plan.exists():
        raise RuntimeError(f"approved plan not found: {plan}")
    state = JobState.load(work)
    if state.stage != "PLAN_APPROVED":
        raise RuntimeError(f"state is {state.stage}, need PLAN_APPROVED")
    out = root / "OUT"
    print("stage:cut Сборка: считаю вырезки плана, паузы и кашель…", flush=True)
    plan_cuts = parse_plan_frames(plan)
    print("postprod: plan cuts", len(plan_cuts), flush=True)
    facts = probe_source(source, work)
    duration_s = float(facts["duration_s"])
    fps = float(facts["fps"])
    source_end = int(round(duration_s * fps))
    source_sha = sha256_file(source)
    pauses = {"count": 0, "total_s": 0.0, "silence_count": 0, "silence_total_s": 0.0,
              "keep_default": keep_default, "keep_logical": keep_logical}
    coughs = {"count": 0, "total_s": 0.0, "candidates": 0}
    cuts = list(plan_cuts)
    segments = None
    if remove_silence or remove_coughs:
        segments = json.loads((work / "transcript" / "source.json").read_text(encoding="utf-8"))["segments"]
    if remove_silence:
        try:
            blocks = json.loads((work / "storyboard" / "storyboard.json").read_text(encoding="utf-8"))["blocks"]
            block_starts = {int(b["from_seg"]) for b in blocks} - {1}
        except Exception:
            block_starts = set()
        sil = detect_silences(source, work, duration_s=duration_s)
        print(f"postprod: silences {sil['count']} / {sil['total_s']:.1f}s", flush=True)
        pause_cuts = plan_pauses(sil["silences"], segments, duration_s, block_starts,
                                 keep_default=keep_default, keep_logical=keep_logical)
        print(f"postprod: pause cuts {len(pause_cuts)} / {sum(b-a for a,b in pause_cuts):.1f}s", flush=True)
        cuts = merge_cuts(cuts + cuts_to_frames(pause_cuts, fps))
        pauses = {"count": len(pause_cuts), "total_s": sum(b - a for a, b in pause_cuts),
                  "silence_count": sil["count"], "silence_total_s": sil["total_s"],
                  "keep_default": keep_default, "keep_logical": keep_logical}
    if remove_coughs:
        noise = detect_coughs(source, work, segments=segments)
        cough_cuts = expand_cuts(merge_cuts(noise["cuts"] + marker_cuts(segments or [])), duration_s)
        cuts = merge_cuts(cuts + cuts_to_frames(cough_cuts, fps))
        coughs = {"count": len(cough_cuts), "total_s": sum(b - a for a, b in cough_cuts),
                  "candidates": len(noise["candidates"])}
        print(f"postprod: cough cuts {len(cough_cuts)} / {sum(b-a for a,b in cough_cuts):.1f}s "
              f"(candidates {len(noise['candidates'])})", flush=True)
    kept = build_kept_ranges(cuts, source_end, offset=offset)
    expected = sum(b - a for a, b in kept)
    print(f"postprod: kept {len(kept)} ranges, {expected} frames / {expected / fps:.2f}s", flush=True)
    print("stage:render Сборка: ffmpeg режет и кодирует H.264…", flush=True)
    print("postprod: ffmpeg H.264 render...", flush=True)
    final = render_h264(source, kept, out / "video-final.mp4", fps,
                        work / "render" / "select.filter", work / "logs" / "render.log")
    final_facts = probe_source(Path(final["path"]), work / "render" / "probe")
    actual = int(round(float(final_facts["duration_s"]) * fps))
    print("stage:subtitles Сборка: второй проход whisper по финалу…", flush=True)
    subs = make_subtitles(final["path"], work / "subtitles", terms_path=root / "terms.txt")
    timeline_items = []
    pos = 0
    for a, b in kept:
        span = b - a
        timeline_items.append((pos, pos + span))
        pos += span
    print("stage:gates Сборка: проверяю таймлайн, края, полосы и субтитры…", flush=True)
    gates = {
        "7": gate7_timeline(timeline_items, expected),
        "8": gate8_edges(plan_cuts, source_end, fps),
        "9": gate9_duration(expected, actual, tolerance=5),
        "12": gate12_band(band_scan(final["path"])),
        "13": gate13_subtitles(subs["path"]),
        "14": gate14_outputs(final["path"], subs["path"], source, source_sha),
    }
    print("postprod: gates 7-9, 12-14 done", flush=True)
    report = {"source": str(source), "kept": kept, "cuts": cuts, "pauses": pauses,
              "coughs": coughs, "final": final, "final_duration_s": final_facts["duration_s"],
              "subtitles": subs, "gates": gates}
    (work / "postprod.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    (out / "report.md").write_text(_report_md(report, fps), encoding="utf-8")
    failed = [k for k, g in gates.items() if g.get("ok") is False]
    if failed:
        raise RuntimeError("postprod gates failed: " + ", ".join(failed))
    return report


def _report_md(report, fps):
    kept = report["kept"]
    frames = sum(b - a for a, b in kept)
    lines = [
        "# Постпродакшн",
        "",
        f"- source: {report['source']}",
        f"- cuts: {len(report['cuts'])} (plan + pauses + coughs)",
        f"- kept: {len(kept)} ranges, {frames} frames / {frames / fps:.3f} s",
        f"- pauses: {report['pauses']['count']} cuts, {report['pauses']['total_s']:.3f} s;"
        f" silencedetect {report['pauses']['silence_count']} pauses / {report['pauses']['silence_total_s']:.1f} s;"
        f" keep {report['pauses']['keep_default']}/{report['pauses']['keep_logical']} s",
        f"- coughs: {report['coughs']['count']} cuts, {report['coughs']['total_s']:.3f} s;"
        f" candidates {report['coughs']['candidates']}",
        f"- final: {report['final']['path']} ({report['final']['bytes']} bytes),"
        f" {report['final_duration_s']} s",
        f"- subtitles: {report['subtitles']['path']} ({report['subtitles']['bytes']} bytes,"
        f" {report['subtitles']['segments']} segments)",
        f"- gates: " + ", ".join(f"{k}='ok'" if v.get("ok") else f"{k}=FAIL({v.get('reason')})" for k, v in report["gates"].items()),
        "",
    ]
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description="VIDEO-S postproduction: ffmpeg cut, H.264, subtitles")
    parser.add_argument("source")
    parser.add_argument("--root", default="/Users/mb/Movies/MONTAZ")
    parser.add_argument("--offset", type=int, default=3)
    parser.add_argument("--no-silence", action="store_true", help="disable pause removal")
    parser.add_argument("--keep-default", type=float, default=0.3)
    parser.add_argument("--keep-logical", type=float, default=0.7)
    parser.add_argument("--no-coughs", action="store_true", help="disable cough removal")
    args = parser.parse_args(argv)
    root = Path(args.root).resolve()
    source = Path(args.source)
    if not source.is_absolute():
        source = root / source
    try:
        report = run(source.resolve(), root, offset=args.offset, remove_silence=not args.no_silence,
                     remove_coughs=not args.no_coughs, keep_default=args.keep_default,
                     keep_logical=args.keep_logical)
    except Exception as e:
        print(f"ошибка: {e}", file=sys.stderr)
        return 2
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
