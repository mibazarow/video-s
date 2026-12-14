import argparse
import json
import os
import shutil
import sys
from pathlib import Path

from video_s import postprod
from video_s.gates import gate4_transcript_sane, gate5_storyboard_shown, gate6_plan_approved
from video_s.journal import Journal
from video_s.llm import LLMClient, qwen4_config
from video_s.pipeline import Pipeline
from video_s.state import JobState

ORDER = ["NEW", "PROBE_READY", "TRANSCRIBED", "TRANSCRIPT_REVIEW", "TRANSCRIPT_APPROVED",
         "STORYBOARD", "STORYBOARD_APPROVED", "PLAN_DRAFT", "PLAN_APPROVED"]
PROJECT_ROOT = Path(__file__).resolve().parents[1]


class AgentError(Exception):
    pass


class ReviewNeeded(Exception):
    pass


def ask_stop(prompt):
    raise ReviewNeeded(prompt)


def stage_at_least(state, stage):
    return ORDER.index(state.stage) >= ORDER.index(stage)


def next_for(stage):
    return {
        "NEW": "prepare",
        "PROBE_READY": "prepare",
        "TRANSCRIBED": "prepare",
        "TRANSCRIPT_REVIEW": "approve-transcript",
        "TRANSCRIPT_APPROVED": "storyboard",
        "STORYBOARD": "approve-storyboard",
        "STORYBOARD_APPROVED": "plan",
        "PLAN_DRAFT": "approve-plan",
        "PLAN_APPROVED": "render",
    }.get(stage)


def set_model_env():
    for name, filename in (("VIDEO_S_WHISPER_MODEL", "ggml-large-v3.bin"),
                           ("VIDEO_S_VAD_MODEL", "ggml-silero-v5.1.2.bin")):
        if os.environ.get(name):
            continue
        for path in (PROJECT_ROOT / "models" / filename,
                     Path.home() / "Library/Application Support/VIDEO-S/models" / filename):
            if path.exists():
                os.environ[name] = str(path)
                break


def locate(root_arg, source_arg):
    root = Path(root_arg).expanduser().resolve()
    if not root.is_dir():
        raise AgentError(f"нет папки: {root}")
    if source_arg:
        source = Path(source_arg).expanduser()
        if not source.is_absolute():
            source = root / source
    else:
        videos = sorted(p for p in root.iterdir() if p.is_file() and p.suffix.lower() == ".mp4")
        if len(videos) != 1:
            raise AgentError(f"в корне должен быть ровно один mp4, найдено {len(videos)}")
        source = videos[0]
    source = source.resolve()
    if not source.is_file():
        raise AgentError(f"нет исходника: {source}")
    return root, source, root / "work" / source.stem


def load_state(work):
    if not (Path(work) / "state.json").exists():
        raise AgentError("нет state.json — сначала выполни prepare")
    return JobState.load(work)


def emit(payload):
    print("SUMMARY " + json.dumps(payload, ensure_ascii=False))


def make_pipeline(root, source, work, brief="", answers=ask_stop, vision=True,
                  llm_base=None, llm_model=None):
    try:
        cfg = qwen4_config(llm_base, llm_model, vision=vision, prefer_loaded=True)
        client = LLMClient(cfg)
        client.list_models(timeout=5)
    except Exception as e:
        base = (llm_base or os.environ.get("VIDEO_S_LLM_BASE")
                or "http://192.168.1.122:8080/v1")
        raise AgentError(f"Qwen4 недоступен на {base}: {e}")
    return Pipeline(root, source, work, llm=client, answers=answers, brief=brief), client


def transcript_summary(work):
    work = Path(work)
    data = json.loads((work / "transcript" / "source.json").read_text(encoding="utf-8"))
    segments = data.get("segments") or []
    probe = json.loads((work / "probe.json").read_text(encoding="utf-8"))
    preview = [s.get("text", "") for s in segments[:3]] + [s.get("text", "") for s in segments[-3:]]
    return {
        "duration_s": probe.get("duration_s"),
        "fps": probe.get("fps"),
        "width": probe.get("width"),
        "height": probe.get("height"),
        "segments": len(segments),
        "preview": preview,
        "srt": str(work / "transcript" / "source.srt"),
        "json": str(work / "transcript" / "source.json"),
    }


def storyboard_summary(work):
    work = Path(work)
    data = json.loads((work / "storyboard" / "storyboard.json").read_text(encoding="utf-8"))
    blocks = data.get("blocks") or []
    counts = {v: sum(1 for b in blocks if b.get("verdict") == v) for v in ("keep", "cut", "ask")}
    return {
        "blocks": len(blocks),
        "keep": counts["keep"],
        "cut": counts["cut"],
        "ask": counts["ask"],
        "fallback_blocks": data.get("fallback_blocks", 0),
        "forced_edge_blocks": data.get("forced_edge_blocks", 0),
        "chapters": len((data.get("content_map") or {}).get("chapters") or []),
        "md": str(work / "storyboard" / "storyboard.md"),
        "json": str(work / "storyboard" / "storyboard.json"),
    }


def plan_summary(work):
    path = Path(work) / "plan" / "plan.md"
    text = path.read_text(encoding="utf-8")
    lines = [line.strip() for line in text.splitlines() if "frames=" in line]
    return {"cuts": len(lines), "lines": lines, "md": str(path)}


def cmd_prepare(args):
    root, source, work = locate(args.root, args.source)
    set_model_env()
    work.mkdir(parents=True, exist_ok=True)
    pipeline = Pipeline(
        root, source, work,
        storyboard_fn=lambda *a: {},
        plan_fn=lambda *a: {},
        answers=ask_stop,
    )
    state_path = work / "state.json"
    if state_path.exists():
        state = JobState.load(work)
    else:
        state = JobState.init_new(source, work)
        pipeline.journal.append("job_started", source=str(source), work_dir=str(work), brief="")
    pipeline._step_probe(state)
    pipeline._step_transcribe(state)
    state = JobState.load(work)
    payload = {"stage": state.stage, "source": str(source),
               **transcript_summary(work), "next": next_for(state.stage)}
    emit(payload)


def cmd_approve_transcript(args):
    root, source, work = locate(args.root, args.source)
    state = load_state(work)
    if stage_at_least(state, "TRANSCRIPT_APPROVED"):
        emit({"stage": state.stage, "already": True, "next": "storyboard"})
        return
    if state.stage != "TRANSCRIPT_REVIEW":
        raise AgentError(f"ожидался TRANSCRIPT_REVIEW, сейчас {state.stage}; сначала prepare")
    srt = work / "transcript" / "source.srt"
    gate = gate4_transcript_sane(srt)
    journal = Journal(work)
    state.record_gate(gate, journal)
    state.save(work)
    if not gate.ok:
        raise AgentError(f"gate4: {gate.reason}")
    state.approve("transcript", srt, journal)
    state.transition("TRANSCRIPT_APPROVED", "approved by operator", journal)
    state.save(work)
    emit({"stage": state.stage, "next": "storyboard",
          "note": "раскадровка использует transcript/source.json; правь его для текстовых правок"})


def reset_storyboard(work, state):
    shutil.rmtree(Path(work) / "storyboard", ignore_errors=True)
    shutil.rmtree(Path(work) / "plan", ignore_errors=True)
    state.approvals.pop("storyboard", None)
    state.approvals.pop("plan", None)
    state.gates.pop("5", None)
    state.gates.pop("6", None)
    from_stage = state.stage
    state.stage = "TRANSCRIPT_APPROVED"
    state.save(work)
    Journal(work).append("reset", from_stage=from_stage, to_stage=state.stage,
                         reason="storyboard regenerated by operator")


def cmd_storyboard(args):
    root, source, work = locate(args.root, args.source)
    state = load_state(work)
    if not stage_at_least(state, "TRANSCRIPT_APPROVED"):
        raise AgentError("транскрипт ещё не утверждён; сначала approve-transcript")
    if args.force:
        reset_storyboard(work, state)
        state = JobState.load(work)
    pipeline, client = make_pipeline(root, source, work, brief=args.brief,
                                     answers=ask_stop, vision=not args.no_vision,
                                     llm_base=args.llm_base, llm_model=args.llm_model)
    try:
        pipeline._step_storyboard(state)
    except ReviewNeeded:
        pass
    state = JobState.load(work)
    md = work / "storyboard" / "storyboard.md"
    if md.exists() and state.stage != "STORYBOARD":
        print(md.read_text(encoding="utf-8"))
    payload = {"stage": state.stage, "qwen": {"base": client.config.base_url,
                                              "model": client.config.model},
               **storyboard_summary(work), "next": next_for(state.stage)}
    if state.stage == "STORYBOARD":
        payload["review"] = "storyboard"
    emit(payload)


def cmd_approve_storyboard(args):
    root, source, work = locate(args.root, args.source)
    state = load_state(work)
    if stage_at_least(state, "STORYBOARD_APPROVED"):
        emit({"stage": state.stage, "already": True, "next": "plan"})
        return
    if state.stage != "STORYBOARD":
        raise AgentError(f"ожидался STORYBOARD, сейчас {state.stage}")
    md = work / "storyboard" / "storyboard.md"
    journal = Journal(work)
    state.approve("storyboard", md, journal)
    gate = gate5_storyboard_shown(md, state.approvals["storyboard"]["sha256"])
    state.record_gate(gate, journal)
    state.save(work)
    if not gate.ok:
        raise AgentError(f"gate5: {gate.reason}")
    state.transition("STORYBOARD_APPROVED", "approved by operator", journal)
    state.save(work)
    emit({"stage": state.stage, "next": "plan"})


def reset_plan(work, state):
    shutil.rmtree(Path(work) / "plan", ignore_errors=True)
    state.approvals.pop("plan", None)
    state.gates.pop("6", None)
    if state.stage in ("PLAN_DRAFT", "PLAN_APPROVED"):
        state.stage = "STORYBOARD_APPROVED"
    state.save(work)
    Journal(work).append("reset", from_stage=state.stage, to_stage=state.stage,
                         reason="plan regenerated by operator")


def cmd_plan(args):
    root, source, work = locate(args.root, args.source)
    state = load_state(work)
    if not stage_at_least(state, "STORYBOARD_APPROVED"):
        raise AgentError("раскадровка ещё не утверждена; сначала approve-storyboard")
    if args.force:
        reset_plan(work, state)
        state = JobState.load(work)
    pipeline = Pipeline(root, source, work, storyboard_fn=lambda *a: {}, answers=ask_stop)
    try:
        pipeline._step_plan(state)
    except ReviewNeeded:
        pass
    state = JobState.load(work)
    md = work / "plan" / "plan.md"
    if md.exists():
        print(md.read_text(encoding="utf-8"))
    payload = {"stage": state.stage, **plan_summary(work), "next": next_for(state.stage)}
    if state.stage == "PLAN_DRAFT":
        payload["review"] = "plan"
    emit(payload)


def cmd_approve_plan(args):
    root, source, work = locate(args.root, args.source)
    state = load_state(work)
    if state.stage == "PLAN_APPROVED":
        emit({"stage": state.stage, "already": True, "next": "render"})
        return
    if state.stage != "PLAN_DRAFT":
        raise AgentError(f"ожидался PLAN_DRAFT, сейчас {state.stage}")
    md = work / "plan" / "plan.md"
    journal = Journal(work)
    state.approve("plan", md, journal)
    gate = gate6_plan_approved(md, state.approvals["plan"]["sha256"])
    state.record_gate(gate, journal)
    state.save(work)
    if not gate.ok:
        raise AgentError(f"gate6: {gate.reason}")
    state.transition("PLAN_APPROVED", "approved by operator", journal)
    state.save(work)
    emit({"stage": state.stage, "next": "render"})


def cmd_render(args):
    root, source, work = locate(args.root, args.source)
    state = load_state(work)
    if state.stage != "PLAN_APPROVED":
        raise AgentError(f"ожидался PLAN_APPROVED, сейчас {state.stage}")
    set_model_env()
    report = postprod.run(
        source, root,
        offset=args.offset,
        remove_silence=not args.no_silence,
        remove_coughs=not args.no_coughs,
        keep_default=args.keep_default,
        keep_logical=args.keep_logical,
    )
    emit({"stage": "DONE", "final": report.get("final"), "subtitles": report.get("subtitles"),
          "pauses": report.get("pauses"), "coughs": report.get("coughs"),
          "gates": report.get("gates")})


def cmd_status(args):
    root, source, work = locate(args.root, args.source)
    payload = {"source": str(source), "work": str(work)}
    if not (work / "state.json").exists():
        payload["stage"] = None
        payload["next"] = "prepare"
        emit(payload)
        return
    state = JobState.load(work)
    payload.update({"stage": state.stage, "gates": {k: v.get("ok") for k, v in state.gates.items()},
                    "approvals": sorted(state.approvals), "next": next_for(state.stage)})
    if (work / "transcript" / "source.json").exists():
        payload["transcript"] = transcript_summary(work)
    if (work / "storyboard" / "storyboard.json").exists():
        payload["storyboard"] = storyboard_summary(work)
    if (work / "plan" / "plan.md").exists():
        payload["plan"] = plan_summary(work)
    out = root / "OUT"
    payload["out"] = sorted(p.name for p in out.iterdir()) if out.exists() else []
    emit(payload)


def build_parser():
    parser = argparse.ArgumentParser(description="VIDEO-S: пошаговый монтаж для агента")
    parser.add_argument("command", choices=["status", "prepare", "approve-transcript", "storyboard",
                                            "approve-storyboard", "plan", "approve-plan", "render"])
    parser.add_argument("--root", default=".")
    parser.add_argument("--source")
    parser.add_argument("--brief", default="")
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--no-vision", action="store_true")
    parser.add_argument("--llm-base")
    parser.add_argument("--llm-model")
    parser.add_argument("--offset", type=int, default=3)
    parser.add_argument("--no-silence", action="store_true")
    parser.add_argument("--no-coughs", action="store_true")
    parser.add_argument("--keep-default", type=float, default=0.3)
    parser.add_argument("--keep-logical", type=float, default=0.7)
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    commands = {
        "status": cmd_status,
        "prepare": cmd_prepare,
        "approve-transcript": cmd_approve_transcript,
        "storyboard": cmd_storyboard,
        "approve-storyboard": cmd_approve_storyboard,
        "plan": cmd_plan,
        "approve-plan": cmd_approve_plan,
        "render": cmd_render,
    }
    try:
        commands[args.command](args)
    except AgentError as e:
        print(f"ОШИБКА: {e}", file=sys.stderr)
        return 2
    except Exception as e:
        print(f"ОШИБКА: {type(e).__name__}: {e}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
