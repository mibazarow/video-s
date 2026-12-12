import argparse
import json
import re
import sys
import time
from pathlib import Path

from video_s.gates_post import (gate10_band, gate11_ssim, gate12_band, gate13_subtitles,
                                gate14_outputs, gate7_timeline, gate8_edges, gate9_duration,
                                sha256_file)
from video_s.noise_plan import expand_cuts, marker_cuts
from video_s.resolve_api import LIB_PATH, MODULE_DIR
from video_s.silence_plan import cuts_to_frames, merge_cuts, plan_pauses
from video_s.state import JobState
from video_s.tools.noise import detect_coughs
from video_s.tools.probe import probe_source
from video_s.tools.silence import detect_silences
from video_s.tools.tonkode import tonkode_h264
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


def _connect():
    sys.path.insert(0, MODULE_DIR)
    import os
    os.environ["RESOLVE_SCRIPT_LIB"] = LIB_PATH
    os.environ["RESOLVE_SCRIPT_API"] = MODULE_DIR
    import DaVinciResolveScript
    resolve = DaVinciResolveScript.scriptapp("Resolve")
    if resolve is None:
        raise RuntimeError("Resolve not running or external scripting disabled")
    pm = resolve.GetProjectManager()
    project = pm.GetCurrentProject() if pm else None
    if project is None:
        raise RuntimeError("no open Resolve project")
    for _ in range(20):
        media_pool = project.GetMediaPool()
        if media_pool is not None:
            return resolve, pm, project, media_pool
        time.sleep(0.5)
    raise RuntimeError("media pool not ready")


def cut_in_resolve(source, cuts, timeline_name="video-final", offset=3):
    _, pm, project, media_pool = _connect()
    source = Path(source).resolve()
    item = next((c for c in media_pool.GetCurrentFolder().GetClipList()
                 if c.GetName() == source.name), None)
    if item is None:
        imported = media_pool.ImportMedia([str(source)])
        if not imported:
            raise RuntimeError(f"could not import {source}")
        item = imported[0]
    source_end = int(item.GetClipProperty("Frames"))
    kept = build_kept_ranges(cuts, source_end, offset)

    for i in range(1, project.GetTimelineCount() + 1):
        existing = project.GetTimelineByIndex(i)
        if existing.GetName() == timeline_name:
            media_pool.DeleteTimelines([existing])
            break

    timeline = media_pool.CreateEmptyTimeline(timeline_name)
    if timeline is None:
        raise RuntimeError(f"could not create timeline {timeline_name}")
    timeline.SetStartTimecode("00:00:00:00")
    record = timeline.GetStartFrame()
    for a, b in kept:
        placed = media_pool.AppendToTimeline([{
            "mediaPoolItem": item,
            "startFrame": a,
            "endFrame": b,
            "recordFrame": record,
        }])
        if not placed:
            raise RuntimeError(f"could not append source range {a}-{b}")
        record += b - a

    expected = sum(b - a for a, b in kept)
    actual = timeline.GetEndFrame() - timeline.GetStartFrame()
    if actual != expected:
        raise RuntimeError(f"timeline duration {actual} != expected {expected}")
    if not timeline.GetItemListInTrack("video", 1) or not timeline.GetItemListInTrack("audio", 1):
        raise RuntimeError("timeline has no video/audio items")
    project.SetCurrentTimeline(timeline)
    pm.SaveProject()
    items = [(int(it.GetStart()), int(it.GetEnd()))
             for it in timeline.GetItemListInTrack("video", 1)]
    return {
        "timeline": timeline_name,
        "source_end_frame": source_end,
        "cuts": cuts,
        "kept": kept,
        "items": items,
        "expected_frames": expected,
        "offset": offset,
        "duration_frames": actual,
        "fps": float(project.GetSetting("timelineFrameRate")),
        "duration_s": actual / float(project.GetSetting("timelineFrameRate")),
        "removed_frames": source_end - actual,
    }


def render_h265(out_dir, width=3840, height=2160, custom_name="video-h265", timeout_s=1800):
    resolve, _, project, _ = _connect()
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    resolve.OpenPage("deliver")
    if not project.SetCurrentRenderMode(1):
        raise RuntimeError("could not switch render mode to Single clip")
    if not project.SetCurrentRenderFormatAndCodec("MP4", "H265"):
        raise RuntimeError("could not set MP4/H265")
    fmt = project.GetCurrentRenderFormatAndCodec()
    if fmt.get("format") != "mp4" or fmt.get("codec") != "H265":
        raise RuntimeError(f"unexpected render format {fmt}")
    if not project.SetRenderSettings({
        "SelectAllFrames": True,
        "TargetDir": str(out_dir),
        "CustomName": custom_name,
        "ExportVideo": True,
        "ExportAudio": True,
        "FormatWidth": width,
        "FormatHeight": height,
    }):
        raise RuntimeError("could not set render settings")
    project.DeleteAllRenderJobs()
    job = project.AddRenderJob()
    if not job:
        raise RuntimeError("could not add render job")
    if not project.StartRendering():
        raise RuntimeError("could not start rendering")
    deadline = time.time() + timeout_s
    next_report = time.time()
    while time.time() < deadline:
        status = project.GetRenderJobStatus(job)
        state = status.get("JobStatus") if isinstance(status, dict) else None
        if state == "Complete":
            break
        if state == "Failed":
            raise RuntimeError(f"render failed: {status}")
        if not project.IsRenderingInProgress():
            raise RuntimeError(f"rendering stopped: {status}")
        if time.time() >= next_report:
            pct = status.get("CompletionPercentage") if isinstance(status, dict) else None
            print(f"render: {pct}%", flush=True)
            next_report = time.time() + 20
        time.sleep(2)
    else:
        raise RuntimeError(f"render timed out after {timeout_s} s")
    path = out_dir / f"{custom_name}.mp4"
    if not path.exists():
        raise RuntimeError(f"render finished but {path} is missing")
    return {"path": str(path), "bytes": path.stat().st_size}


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
    plan_cuts = parse_plan_frames(plan)
    print("postprod: plan cuts", len(plan_cuts), flush=True)
    facts = probe_source(source, work)
    duration_s = float(facts["duration_s"])
    fps = float(facts["fps"])
    pauses = {"count": 0, "total_s": 0.0, "silence_count": 0, "silence_total_s": 0.0}
    coughs = {"count": 0, "total_s": 0.0, "candidates": 0, "cuts": []}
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
                  "candidates": len(noise["candidates"]), "cuts": cough_cuts}
        print(f"postprod: cough cuts {len(cough_cuts)} / {sum(b-a for a,b in cough_cuts):.1f}s "
              f"(candidates {len(noise['candidates'])})", flush=True)
    source_sha = sha256_file(source)
    cut = cut_in_resolve(source, cuts, offset=offset)
    gates = {
        "7": gate7_timeline(cut["items"], cut["duration_frames"]),
        "8": gate8_edges(plan_cuts, cut["source_end_frame"], fps),
        "9": gate9_duration(cut["expected_frames"], cut["duration_frames"]),
    }
    print(f"postprod: cut timeline {cut['duration_s']:.1f}s, {cut['removed_frames']} frames removed", flush=True)
    print("postprod: gates 7-9 done", flush=True)
    h265 = render_h265(out)
    print(f"postprod: H.265 {h265['path']}", flush=True)
    final = tonkode_h264(h265["path"], out / "video-final.mp4", log_path=work / "logs" / "tonkode.log")
    print(f"postprod: H.264 {final['path']}", flush=True)
    from video_s.tools.band_scan import scan as band_scan
    from video_s.tools.ssim import ssim_sample
    print("postprod: gates 10-12 (band/ssim)...", flush=True)
    gates["10"] = gate10_band(band_scan(h265["path"]))
    gates["11"] = gate11_ssim(ssim_sample(h265["path"], final["path"], cut["duration_s"]))
    gates["12"] = gate12_band(band_scan(final["path"]))
    print("postprod: gates 10-12 done", flush=True)
    subs = make_subtitles(final["path"], work / "subtitles", terms_path=root / "terms.txt")
    gates["13"] = gate13_subtitles(subs["path"])
    gates["14"] = gate14_outputs(final["path"], subs["path"], source, source_sha)
    report = {"source": str(source), "cut": cut, "pauses": pauses, "coughs": coughs,
              "h265": h265, "final": final, "subtitles": subs, "gates": gates}
    (work / "postprod.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    (out / "report.md").write_text(_report_md(report), encoding="utf-8")
    failed = [k for k, g in gates.items() if not g.get("ok")]
    if failed:
        raise RuntimeError("postprod gates failed: " + ", ".join(failed))
    return report


def _report_md(report):
    cut = report["cut"]
    lines = [
        "# Постпродакшн",
        "",
        f"- source: {report['source']}",
        f"- timeline: {cut['timeline']}",
        f"- cuts: {len(cut['cuts'])}",
        f"- offset: {cut['offset']} frames inward",
        f"- duration: {cut['duration_s']:.3f} s ({cut['duration_frames']} frames @ {cut['fps']:g} fps)",
        f"- removed: {cut['removed_frames'] / cut['fps']:.3f} s",
        f"- pauses: {report['pauses']['count']} cuts, {report['pauses']['total_s']:.3f} s;"
        f" silencedetect {report['pauses']['silence_count']} pauses / {report['pauses']['silence_total_s']:.1f} s;"
        f" keep {report['pauses']['keep_default']}/{report['pauses']['keep_logical']} s",
        f"- coughs: {report['coughs']['count']} cuts, {report['coughs']['total_s']:.3f} s;"
        f" candidates {report['coughs']['candidates']}",
        f"- h265: {report['h265']['path']} ({report['h265']['bytes']} bytes)",
        f"- final: {report['final']['path']} ({report['final']['bytes']} bytes)",
        f"- subtitles: {report['subtitles']['path']} ({report['subtitles']['bytes']} bytes,"
        f" {report['subtitles']['segments']} segments)",
        f"- gates: " + ", ".join(f"{k}='ok'" if v.get("ok") else f"{k}=FAIL({v.get('reason')})" for k, v in report["gates"].items()),
        "",
    ]
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description="VIDEO-S postproduction: cut, render, H.264, subtitles")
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
