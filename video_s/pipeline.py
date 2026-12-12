import json
import shutil
from pathlib import Path

from video_s import planner
from video_s.context import ContextProfile
from video_s.gates import (
    gate1_one_source,
    gate4_transcript_sane,
    gate5_storyboard_shown,
    gate6_plan_approved,
)
from video_s.journal import Journal
from video_s.state import JobState
from video_s.tools.probe import probe_source
from video_s.tools.transcribe import transcribe
from video_s.vision import VisionSensor


class PipelineError(Exception):
    pass


class PipelineAborted(Exception):
    pass


def _is_yes(answer):
    return str(answer).strip().lower() in ("да", "д", "yes", "y")


def _recover_degraded(state, work_dir, journal):
    if state.stage not in ("STORYBOARD", "STORYBOARD_APPROVED", "PLAN_DRAFT"):
        return
    storyboard_json = Path(work_dir) / "storyboard" / "storyboard.json"
    try:
        data = json.loads(storyboard_json.read_text(encoding="utf-8"))
    except Exception:
        return
    blocks = data.get("blocks") or []
    fallback = int(data.get("fallback_blocks") or 0)
    judgments = sum(1 for b in blocks if b.get("verdict") in ("cut", "ask"))
    if not blocks or fallback <= 0 or (fallback < len(blocks) and judgments > 0):
        return
    shutil.rmtree(Path(work_dir) / "storyboard", ignore_errors=True)
    shutil.rmtree(Path(work_dir) / "plan", ignore_errors=True)
    state.approvals.pop("storyboard", None)
    state.gates.pop("5", None)
    state.gates.pop("6", None)
    from_stage = state.stage
    state.stage = "TRANSCRIPT_APPROVED"
    state.save(work_dir)
    journal.append("reset", from_stage=from_stage, to_stage=state.stage,
                   reason="degraded storyboard")


class Pipeline:
    def __init__(self, root, source, work_dir,
                 transcribe_fn=transcribe, storyboard_fn=None, plan_fn=None,
                 llm=None, profile=None, answers=None, vision_sensor=None, brief=""):
        self.root = Path(root)
        self.source = Path(source)
        self.work_dir = Path(work_dir)
        self.transcribe_fn = transcribe_fn
        self.llm = llm
        self.profile = profile or ContextProfile()
        self.answers = answers
        self.brief = str(brief).strip()[:4000]
        self.vision_sensor = vision_sensor
        if self.vision_sensor is None and llm is not None and getattr(llm.config, "vision", False):
            self.vision_sensor = VisionSensor(self.source, self.work_dir, llm)
        if storyboard_fn is None:
            if llm is None:
                raise PipelineError("LLM client required for storyboard")

            def storyboard_fn(segments, duration_s, fps):
                map_data = planner.content_map(segments, llm, brief=self.brief)
                return planner.storyboard(
                    segments, llm, duration_s, fps, source=self.source.name,
                    vision_sensor=self.vision_sensor,
                    map_data=map_data, resolve_ambiguities=True, brief=self.brief,
                )
        if plan_fn is None:
            plan_fn = lambda storyboard, segments, duration_s, fps: planner.plan_from_storyboard(
                storyboard, segments, duration_s, fps
            )
        self.storyboard_fn = storyboard_fn
        self.plan_fn = plan_fn
        self.journal = Journal(self.work_dir)

    def _recover_degraded(self, state):
        _recover_degraded(state, self.work_dir, self.journal)

    def run(self):
        state_path = self.work_dir / "state.json"
        if state_path.exists():
            state = JobState.load(self.work_dir)
            if state.stage == "PLAN_APPROVED":
                plan_md = self.work_dir / "plan" / "plan.md"
                if not plan_md.exists():
                    raise PipelineError("plan changed after approval")
                gate6 = state.gates.get("6", {})
                if not gate6.get("ok"):
                    raise PipelineError("gate6 not recorded ok")
                if not state.verify_approval("plan", plan_md):
                    raise PipelineError("plan changed after approval")
                plan_sha = (state.approvals.get("plan") or {}).get("sha256")
                return {
                    "already_approved": True,
                    "stage": state.stage,
                    "plan": str(plan_md),
                    "plan_sha256": plan_sha,
                }
            if state.source_path != str(self.source):
                raise PipelineError(f"state belongs to different source: {state.source_path}")
            self._recover_degraded(state)
        else:
            state = JobState.init_new(self.source, self.work_dir)
            self.journal.append("job_started", source=str(self.source), work_dir=str(self.work_dir), brief=self.brief)

        self._step_probe(state)
        self._step_transcribe(state)
        self._step_transcript_review(state)
        self._step_storyboard(state)
        self._step_plan(state)

        plan_md = self.work_dir / "plan" / "plan.md"
        if state.stage != "PLAN_APPROVED":
            raise PipelineError(f"stage is {state.stage}, not PLAN_APPROVED")
        gate6 = state.gates.get("6", {})
        if not gate6.get("ok"):
            raise PipelineError("gate6 not recorded ok")
        if not plan_md.exists():
            raise PipelineError("plan.md missing")
        if not state.verify_approval("plan", plan_md):
            raise PipelineError("plan approval does not match plan.md")
        plan_sha = (state.approvals.get("plan") or {}).get("sha256")
        plan_summary = self._parse_plan_md(plan_md)
        self.journal.append("job_approved", stage=state.stage, plan_sha256=plan_sha)
        state.save(self.work_dir)
        return {
            "stage": "PLAN_APPROVED",
            "plan": str(plan_md),
            "plan_sha256": plan_sha,
            "cuts": plan_summary["cuts"],
            "removed_s": plan_summary["removed_s"],
            "segments": self._segments_count(),
            "fps": self._fps(),
            "duration_s": self._duration(),
        }

    def _step_probe(self, state):
        print("stage:probe Проба исходника…", flush=True)
        probe_json = self.work_dir / "probe.json"
        if state.stage != "NEW" and probe_json.exists():
            return
        gate1 = gate1_one_source(self.root)
        state.record_gate(gate1, self.journal)
        state.save(self.work_dir)
        if not gate1.ok:
            raise PipelineError(f"gate1 failed: {gate1.reason}")
        facts = probe_source(self.source, self.work_dir)
        self.journal.append("tool", tool="probe", duration_s=facts.get("duration_s"), fps=facts.get("fps"))
        probe_json.write_text(json.dumps(facts, ensure_ascii=False, indent=2), encoding="utf-8")
        fps = facts.get("fps")
        duration = facts.get("duration_s")
        if fps is None or duration is None or fps <= 0 or duration <= 0:
            raise PipelineError("probe returned no usable fps/duration")
        print(f"stage:probe Проба: {facts.get('width')}×{facts.get('height')}, "
              f"{fps:g} fps, {duration:.1f} с", flush=True)
        if state.stage == "NEW":
            state.transition("PROBE_READY", "probe ok", self.journal)
            state.save(self.work_dir)

    def _step_transcribe(self, state):
        source_json = self.work_dir / "transcript" / "source.json"
        if source_json.exists():
            print("stage:transcribe Транскрипт: уже готов, проверяю…", flush=True)
            srt = self.work_dir / "transcript" / "source.srt"
            gate4 = gate4_transcript_sane(srt)
            state.record_gate(gate4, self.journal)
            state.save(self.work_dir)
            if not gate4.ok:
                raise PipelineError(f"gate4 failed: {gate4.reason}")
            print(f"stage:transcribe Транскрипт: {gate4.data.get('segments')} сегментов", flush=True)
            if state.stage == "PROBE_READY":
                state.transition("TRANSCRIBED", "transcribe done", self.journal)
                state.transition("TRANSCRIPT_REVIEW", "transcript ready", self.journal)
                state.save(self.work_dir)
            return
        print("stage:transcribe Транскрипт: whisper слушает запись, это самый долгий этап…", flush=True)
        facts = self.transcribe_fn(self.source, self.work_dir, terms_path=self.root / "terms.txt")
        self.journal.append("tool", tool="transcribe", segments=len(facts.get("segments", [])))
        srt = self.work_dir / "transcript" / "source.srt"
        gate4 = gate4_transcript_sane(srt)
        state.record_gate(gate4, self.journal)
        state.save(self.work_dir)
        if not gate4.ok:
            raise PipelineError(f"gate4 failed: {gate4.reason}")
        print(f"stage:transcribe Транскрипт: {gate4.data.get('segments')} сегментов", flush=True)
        if state.stage == "PROBE_READY":
            state.transition("TRANSCRIBED", "transcribe done", self.journal)
            state.transition("TRANSCRIPT_REVIEW", "transcript ready", self.journal)
            state.save(self.work_dir)

    def _step_transcript_review(self, state):
        if state.stage != "TRANSCRIPT_REVIEW":
            return
        srt = self.work_dir / "transcript" / "source.srt"
        if state.verify_approval("transcript", srt):
            state.transition("TRANSCRIPT_APPROVED", "transcript approved", self.journal)
            state.save(self.work_dir)
            return
        prompt = "Транскрипт готов: это расшифровка речи, по ней я строю блоки. Оставить как есть? [да/нет]"
        answer = self.answers(prompt)
        self.journal.append("human_answer", prompt=prompt, answer=answer)
        if not _is_yes(answer):
            state.save(self.work_dir)
            raise PipelineAborted(f"транскрипт не принят: {str(answer)[:300]}")
        state.approve("transcript", srt, self.journal)
        state.transition("TRANSCRIPT_APPROVED", "transcript approved", self.journal)
        state.save(self.work_dir)

    def _step_storyboard(self, state):
        if state.approvals.get("transcript"):
            srt = self.work_dir / "transcript" / "source.srt"
            if not state.verify_approval("transcript", srt):
                raise PipelineError("transcript changed after approval")
        storyboard_json = self.work_dir / "storyboard" / "storyboard.json"
        storyboard_md = self.work_dir / "storyboard" / "storyboard.md"
        if not storyboard_json.exists():
            print("stage:storyboard Раскадровка: Qwen ищет повторы, дубли и оффтоп…", flush=True)
            segments = self._load_segments()
            duration_s = self._duration()
            fps = self._fps()
            storyboard = self.storyboard_fn(segments, duration_s, fps)
            vision = storyboard.get("vision") if isinstance(storyboard, dict) else None
            if isinstance(vision, dict):
                self.journal.append(
                    "tool", tool="vision",
                    enabled=vision.get("enabled"),
                    frames=vision.get("frames"),
                    silent=vision.get("silent"),
                    errors=vision.get("errors", []),
                )
            storyboard_json.parent.mkdir(parents=True, exist_ok=True)
            storyboard_json.write_text(json.dumps(storyboard, ensure_ascii=False, indent=2), encoding="utf-8")
            planner.write_storyboard_md(storyboard, storyboard_md)
            if state.stage == "TRANSCRIPT_APPROVED":
                state.transition("STORYBOARD", "storyboard ready", self.journal)
                state.save(self.work_dir)
        if state.stage != "STORYBOARD":
            return
        print("stage:storyboard Раскадровка: карта содержания и решения по блокам", flush=True)
        print(storyboard_md.read_text(encoding="utf-8"))
        if state.verify_approval("storyboard", storyboard_md):
            gate5 = gate5_storyboard_shown(storyboard_md, state.approvals["storyboard"]["sha256"])
            state.record_gate(gate5, self.journal)
            state.save(self.work_dir)
            if not gate5.ok:
                raise PipelineError(f"gate5 failed: {gate5.reason}")
            state.transition("STORYBOARD_APPROVED", "storyboard approved", self.journal)
            state.save(self.work_dir)
            return
        prompt = "Раскадровка готова: блоки keep/cut/ask с цитатами. Всё верно? [да/нет]"
        answer = self.answers(prompt)
        self.journal.append("human_answer", prompt=prompt, answer=answer)
        if not _is_yes(answer):
            state.save(self.work_dir)
            raise PipelineAborted(f"раскадровка не принята: {str(answer)[:300]}")
        state.approve("storyboard", storyboard_md, self.journal)
        gate5 = gate5_storyboard_shown(storyboard_md, state.approvals["storyboard"]["sha256"])
        state.record_gate(gate5, self.journal)
        state.save(self.work_dir)
        if not gate5.ok:
            raise PipelineError(f"gate5 failed: {gate5.reason}")
        state.transition("STORYBOARD_APPROVED", "storyboard approved", self.journal)
        state.save(self.work_dir)

    def _step_plan(self, state):
        storyboard_md = self.work_dir / "storyboard" / "storyboard.md"
        if state.approvals.get("storyboard"):
            if not state.verify_approval("storyboard", storyboard_md):
                raise PipelineError("storyboard changed after approval")
        plan_md = self.work_dir / "plan" / "plan.md"
        if not plan_md.exists():
            print("stage:plan План: Qwen собирает вырезки из раскадровки…", flush=True)
            segments = self._load_segments()
            duration_s = self._duration()
            fps = self._fps()
            storyboard_json = self.work_dir / "storyboard" / "storyboard.json"
            storyboard = json.loads(storyboard_json.read_text(encoding="utf-8"))
            plan = self.plan_fn(storyboard, segments, duration_s, fps)
            planner.write_plan_md(plan, self.source.name, duration_s, fps, plan_md)
            if state.stage == "STORYBOARD_APPROVED":
                state.transition("PLAN_DRAFT", "plan ready", self.journal)
                state.save(self.work_dir)
        if state.stage != "PLAN_DRAFT":
            return
        plan_summary = self._parse_plan_md(plan_md)
        print(f"stage:plan План: {plan_summary['cuts']} вырезок, удалено {plan_summary['removed_s']:.1f} с", flush=True)
        print(self._plan_summary(plan_md, plan_summary))
        if state.verify_approval("plan", plan_md):
            gate6 = gate6_plan_approved(plan_md, state.approvals["plan"]["sha256"])
            state.record_gate(gate6, self.journal)
            state.save(self.work_dir)
            if not gate6.ok:
                raise PipelineError(f"gate6 failed: {gate6.reason}")
            state.transition("PLAN_APPROVED", "plan approved", self.journal)
            state.save(self.work_dir)
            return
        prompt = (f"План готов: {plan_summary['cuts']} вырезок, удалено "
                  f"{plan_summary['removed_s']:.1f} с. Резать? [да/нет]")
        answer = self.answers(prompt)
        self.journal.append("human_answer", prompt=prompt, answer=answer)
        if not _is_yes(answer):
            state.save(self.work_dir)
            raise PipelineAborted(f"план не принят: {str(answer)[:300]}")
        state.approve("plan", plan_md, self.journal)
        gate6 = gate6_plan_approved(plan_md, state.approvals["plan"]["sha256"])
        state.record_gate(gate6, self.journal)
        state.save(self.work_dir)
        if not gate6.ok:
            raise PipelineError(f"gate6 failed: {gate6.reason}")
        state.transition("PLAN_APPROVED", "plan approved", self.journal)
        state.save(self.work_dir)

    def _load_segments(self):
        source_json = self.work_dir / "transcript" / "source.json"
        data = json.loads(source_json.read_text(encoding="utf-8"))
        return data.get("segments", [])

    def _fps(self):
        probe_json = self.work_dir / "probe.json"
        if probe_json.exists():
            facts = json.loads(probe_json.read_text(encoding="utf-8"))
            return facts.get("fps")
        return None

    def _duration(self):
        probe_json = self.work_dir / "probe.json"
        if probe_json.exists():
            facts = json.loads(probe_json.read_text(encoding="utf-8"))
            return facts.get("duration_s")
        return None

    def _segments_count(self):
        return len(self._load_segments())

    def _parse_plan_md(self, plan_md):
        text = plan_md.read_text(encoding="utf-8")
        cuts = 0
        removed_s = 0.0
        for line in text.splitlines():
            if line.startswith("- cuts:"):
                cuts = int(line.split(":", 1)[1].strip())
            elif line.startswith("- removed:"):
                removed_s = float(line.split(":", 1)[1].strip().rstrip("s"))
        return {"cuts": cuts, "removed_s": removed_s}

    def _plan_summary(self, plan_md, plan_summary):
        text = plan_md.read_text(encoding="utf-8")
        lines = [
            f"План: {plan_summary['cuts']} вырезок, удалено {plan_summary['removed_s']:.1f} с",
        ]
        for line in text.splitlines():
            if "quote_first=" in line and "quote_last=" in line:
                lines.append(f"  {line.strip()}")
        return "\n".join(lines)
