import argparse
import json
import sys
from pathlib import Path

from video_s.config import Config
from video_s.gates_post import (gate12_band, gate13_subtitles, gate14_outputs, gate7_timeline,
                                gate8_edges, gate9_duration, sha256_file)
from video_s.noise_plan import expand_cuts, marker_cuts
from video_s.postprod import build_kept_ranges, make_subtitles, parse_plan_frames
from video_s.silence_plan import cuts_to_frames, merge_cuts, plan_pauses
from video_s.tools.band_scan import scan as band_scan
from video_s.tools.ffmpeg_cut import render_h264
from video_s.tools.noise import detect_coughs
from video_s.tools.probe import probe_source
from video_s.tools.silence import detect_silences


def run(source, root):
    root = Path(root).resolve()
    source = Path(source)
    if not source.is_absolute():
        source = root / source
    source = source.resolve()
    work = root / "work" / source.stem
    plan = work / "plan" / "plan.md"
    if not plan.exists():
        raise RuntimeError(f"нет плана: {plan}")
    facts = probe_source(source, work)
    duration_s = float(facts["duration_s"])
    fps = float(facts["fps"])
    source_end = int(round(duration_s * fps))
    source_sha = sha256_file(source)
    plan_cuts = parse_plan_frames(plan)
    segments = json.loads((work / "transcript" / "source.json").read_text(encoding="utf-8"))["segments"]
    storyboard = json.loads((work / "storyboard" / "storyboard.json").read_text(encoding="utf-8"))
    block_starts = {int(b["from_seg"]) for b in storyboard["blocks"]} - {1}
    silences = detect_silences(source, work, duration_s=duration_s)
    pause_cuts = plan_pauses(silences["silences"], segments, duration_s, block_starts,
                             keep_default=0.3, keep_logical=0.7)
    noise = detect_coughs(source, work, segments=segments)
    cough_cuts = expand_cuts(merge_cuts(noise["cuts"] + marker_cuts(segments)), duration_s)
    cuts = merge_cuts(plan_cuts + cuts_to_frames(pause_cuts, fps) + cuts_to_frames(cough_cuts, fps))
    kept = build_kept_ranges(cuts, source_end, offset=3)
    expected = sum(b - a for a, b in kept)
    print(f"fallback: kept {len(kept)} ranges, {expected} frames / {expected / fps:.2f}s", flush=True)
    print("fallback: ffmpeg H.264 render...", flush=True)
    final = render_h264(source, kept, root / "OUT" / "video-final.mp4", fps,
                        work / "fallback.filter", work / "logs" / "fallback.log")
    final_facts = probe_source(Path(final["path"]), work / "fallback_probe")
    actual = int(round(float(final_facts["duration_s"]) * fps))
    subs = make_subtitles(final["path"], work / "subtitles", terms_path=root / "terms.txt")
    timeline_items = []
    pos = 0
    for a, b in kept:
        span = b - a
        timeline_items.append((pos, pos + span))
        pos += span
    gates = {
        "7": gate7_timeline(timeline_items, expected),
        "8": gate8_edges(plan_cuts, source_end, fps),
        "9": gate9_duration(expected, actual, tolerance=5),
        "10": {"ok": None, "reason": "skipped: Resolve H.265 render crashed at 49%", "data": {"skipped": True}},
        "11": {"ok": None, "reason": "skipped: no Resolve H.265 for SSIM", "data": {"skipped": True}},
        "12": gate12_band(band_scan(final["path"])),
        "13": gate13_subtitles(subs["path"]),
        "14": gate14_outputs(final["path"], subs["path"], source, source_sha),
    }
    report = {
        "fallback": True,
        "reason": "Resolve H.265 render crashed at 49%; ffmpeg H.264 from source",
        "source": str(source),
        "kept": kept,
        "cuts": cuts,
        "pauses": len(pause_cuts),
        "coughs": len(cough_cuts),
        "final": final,
        "final_duration_s": final_facts["duration_s"],
        "subtitles": subs,
        "gates": gates,
    }
    (work / "postprod_fallback.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    lines = [
        "# Постпродакшн (fallback ffmpeg)",
        "",
        "Resolve упал на H.265-рендере (49%), финал собран из исходника через ffmpeg.",
        f"- kept: {len(kept)} диапазонов, {expected} кадров / {expected / fps:.2f} с",
        f"- final: {final['path']} ({final['bytes']} bytes), {final_facts['duration_s']} с",
        f"- subtitles: {subs['path']} ({subs['segments']} реплик)",
        f"- gates: " + ", ".join(f"{k}={'ok' if v.get('ok') else 'SKIP' if v.get('ok') is None else 'FAIL'}"
                                  for k, v in gates.items()),
        "",
    ]
    (root / "OUT" / "report.md").write_text("\n".join(lines), encoding="utf-8")
    computed_failed = [k for k, v in gates.items() if v.get("ok") is False]
    if computed_failed:
        raise RuntimeError("fallback gates failed: " + ", ".join(computed_failed))
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description="VIDEO-S fallback: ffmpeg montage without Resolve")
    parser.add_argument("source")
    parser.add_argument("--root", default="/Users/mb/Movies/MONTAZ")
    args = parser.parse_args(argv)
    root = Path(args.root).resolve()
    source = Path(args.source)
    if not source.is_absolute():
        source = root / source
    try:
        report = run(source.resolve(), root)
    except Exception as e:
        print(f"ошибка: {e}", file=sys.stderr)
        return 2
    print(json.dumps({"final": report["final"], "subtitles": report["subtitles"],
                      "duration_s": report["final_duration_s"], "gates": report["gates"]},
                     ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
