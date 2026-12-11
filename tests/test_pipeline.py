import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from video_s.gates import gate5_storyboard_shown, gate6_plan_approved, hash_file
from video_s.pipeline import Pipeline, PipelineError, PipelineAborted
from video_s.state import JobState

ROOT = Path(__file__).resolve().parent.parent
FIXTURES = ROOT / "tests" / "fixtures"
FFMPEG = "/opt/homebrew/bin/ffmpeg"


def make_dummy_mp4(path, duration=1, size="1280x720"):
    subprocess.run(
        [FFMPEG, "-nostdin", "-y", "-f", "lavfi", "-i", f"color=c=red:s={size}:d={duration}:r=30",
         "-c:v", "libx264", "-pix_fmt", "yuv420p", str(path)],
        capture_output=True, text=True, timeout=60, check=True,
    )


def fake_transcribe(source, work_dir, terms_path=None):
    work_dir = Path(work_dir)
    transcript = work_dir / "transcript"
    transcript.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(FIXTURES / "sample_transcript.json", transcript / "source.json")
    shutil.copyfile(FIXTURES / "sample_transcript.srt", transcript / "source.srt")
    data = json.loads((transcript / "source.json").read_text(encoding="utf-8"))
    return {"segments": data["segments"], "total_duration_s": 178.0, "srt_paths": {"final": str(transcript / "source.srt")}}


def fake_resolve(source, fps):
    return True, "fake project fps=30"


def fake_storyboard(segments, duration_s, fps):
    blocks = []
    first = segments[0]
    last = segments[17]
    blocks.append({
        "from_seg": first["id"], "to_seg": last["id"], "verdict": "keep",
        "quote_first": first["text"], "quote_last": last["text"],
        "reason": "приветствие и введение",
        "start": first["start"], "end": last["end"],
    })
    first = segments[18]
    last = segments[23]
    blocks.append({
        "from_seg": first["id"], "to_seg": last["id"], "verdict": "cut",
        "quote_first": first["text"], "quote_last": last["text"],
        "reason": "оффтоп",
        "start": first["start"], "end": last["end"],
    })
    first = segments[24]
    last = segments[39]
    blocks.append({
        "from_seg": first["id"], "to_seg": last["id"], "verdict": "keep",
        "quote_first": first["text"], "quote_last": last["text"],
        "reason": "возвращение к теме и прощание",
        "start": first["start"], "end": last["end"],
    })
    return {"source": "sample_transcript.mp4", "duration_s": duration_s, "blocks": blocks, "forced_edge_blocks": 0}


def fake_plan(storyboard, segments, duration_s, fps):
    fps = float(fps)
    # cut 1: tangent (segments 19-24, 60-88.5s)
    from_s = 60.0
    to_s = 88.5
    from_frame = round(from_s * fps)
    to_frame = round(to_s * fps)
    first_seg = next(s for s in segments if s["end"] > from_s and s["start"] < to_s)
    last_seg = next(s for s in reversed(segments) if s["end"] > from_s and s["start"] < to_s)
    # cut 2: a pause-ish region (segments 25-27, 100-113s)
    from_s2 = 100.0
    to_s2 = 113.0
    from_frame2 = round(from_s2 * fps)
    to_frame2 = round(to_s2 * fps)
    first_seg2 = next(s for s in segments if s["end"] > from_s2 and s["start"] < to_s2)
    last_seg2 = next(s for s in reversed(segments) if s["end"] > from_s2 and s["start"] < to_s2)
    cuts = [
        {"from_frame": from_frame, "to_frame": to_frame,
         "quote_first": first_seg["text"], "quote_last": last_seg["text"],
         "reason": "оффтоп"},
        {"from_frame": from_frame2, "to_frame": to_frame2,
         "quote_first": first_seg2["text"], "quote_last": last_seg2["text"],
         "reason": "пауза"},
    ]
    removed_s = sum((c["to_frame"] - c["from_frame"]) / fps for c in cuts)
    return {"cuts": cuts, "cut_count": len(cuts), "removed_s": removed_s}


def make_pipeline(root, source, work_dir, answers, transcribe_counter=None):
    def transcribe_fn(source, work_dir, terms_path=None):
        if transcribe_counter is not None:
            transcribe_counter["count"] += 1
        return fake_transcribe(source, work_dir, terms_path=terms_path)

    return Pipeline(
        root, source, work_dir,
        resolve_probe=fake_resolve,
        transcribe_fn=transcribe_fn,
        storyboard_fn=fake_storyboard,
        plan_fn=fake_plan,
        answers=answers,
    )


def scripted_answers(answers):
    it = iter(answers)
    def _answers(prompt):
        return next(it)
    return _answers


class TestPipeline(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.root = Path(self.td.name)
        self.source = self.root / "sample.mp4"
        make_dummy_mp4(self.source)
        self.work_dir = self.root / "work" / "sample"

    def tearDown(self):
        self.td.cleanup()

    def test_success(self):
        answers = scripted_answers(["да", "да", "да"])
        pipeline = make_pipeline(self.root, self.source, self.work_dir, answers)
        result = pipeline.run()
        self.assertEqual(result["stage"], "PLAN_APPROVED")
        plan_md = Path(result["plan"])
        self.assertTrue(plan_md.exists())
        state = JobState.load(self.work_dir)
        self.assertEqual(state.stage, "PLAN_APPROVED")
        self.assertIn("transcript", state.approvals)
        self.assertIn("storyboard", state.approvals)
        self.assertIn("plan", state.approvals)
        gate6 = gate6_plan_approved(plan_md, state.approvals["plan"]["sha256"])
        self.assertTrue(gate6.ok)
        journal = list((self.work_dir / "journal.jsonl").read_text(encoding="utf-8").splitlines())
        kinds = [json.loads(l)["kind"] for l in journal]
        self.assertIn("gate", kinds)
        self.assertIn("transition", kinds)
        self.assertIn("approval", kinds)
        self.assertIn("job_started", kinds)
        self.assertIn("job_approved", kinds)
        # no files outside work/ except the dummy mp4
        for p in self.root.iterdir():
            if p.name == "sample.mp4":
                continue
            self.assertEqual(p.name, "work", f"unexpected file in root: {p}")

    def test_abort_at_plan(self):
        answers = scripted_answers(["да", "да", "нет"])
        pipeline = make_pipeline(self.root, self.source, self.work_dir, answers)
        with self.assertRaises(PipelineAborted):
            pipeline.run()
        state = JobState.load(self.work_dir)
        self.assertEqual(state.stage, "PLAN_DRAFT")
        self.assertNotIn("plan", state.approvals)

    def test_two_mp4_gate1_fail(self):
        (self.root / "second.mp4").write_bytes(b"x")
        counter = {"count": 0}
        answers = scripted_answers(["да", "да", "да"])
        pipeline = make_pipeline(self.root, self.source, self.work_dir, answers, transcribe_counter=counter)
        with self.assertRaises(PipelineError):
            pipeline.run()
        self.assertEqual(counter["count"], 0)

    def test_transcript_change_after_approval(self):
        answers = scripted_answers(["да", "да", "да"])
        pipeline = make_pipeline(self.root, self.source, self.work_dir, answers)
        pipeline.run()
        state = JobState.load(self.work_dir)
        self.assertEqual(state.stage, "PLAN_APPROVED")
        self.assertIn("plan", state.approvals)
        srt = self.work_dir / "transcript" / "source.srt"
        state.transcript_changed(srt)
        self.assertEqual(state.stage, "STORYBOARD")
        self.assertNotIn("plan", state.approvals)

    def test_resume_already_approved(self):
        answers = scripted_answers(["да", "да", "да"])
        pipeline = make_pipeline(self.root, self.source, self.work_dir, answers)
        pipeline.run()

        def raising_answers(prompt):
            raise AssertionError("answers must not be called on resume")

        pipeline2 = make_pipeline(self.root, self.source, self.work_dir, raising_answers)
        result = pipeline2.run()
        self.assertTrue(result.get("already_approved"))
        self.assertEqual(result["stage"], "PLAN_APPROVED")

    def test_storyboard_hash_mismatch_before_plan(self):
        answers = scripted_answers(["да", "да", "да"])
        pipeline = make_pipeline(self.root, self.source, self.work_dir, answers)
        pipeline.run()
        state = JobState.load(self.work_dir)
        storyboard_md = self.work_dir / "storyboard" / "storyboard.md"
        old_hash = state.approvals["storyboard"]["sha256"]
        storyboard_md.write_text("tampered", encoding="utf-8")
        gate5 = gate5_storyboard_shown(storyboard_md, old_hash)
        self.assertFalse(gate5.ok)

    def test_gate3_fails_when_fps_not_reported(self):
        def fake_resolve_no_fps(source, fps):
            return True, "ok without fps"

        counter = {"count": 0}

        def transcribe_fn(source, work_dir, terms_path=None):
            counter["count"] += 1
            return fake_transcribe(source, work_dir, terms_path=terms_path)

        pipeline = Pipeline(
            self.root, self.source, self.work_dir,
            resolve_probe=fake_resolve_no_fps,
            transcribe_fn=transcribe_fn,
            storyboard_fn=fake_storyboard,
            plan_fn=fake_plan,
            answers=scripted_answers(["да", "да", "да"]),
        )
        with self.assertRaises(PipelineError) as ctx:
            pipeline.run()
        self.assertIn("project fps not reported", str(ctx.exception))
        state = JobState.load(self.work_dir)
        self.assertEqual(state.stage, "NEW")
        self.assertEqual(counter["count"], 0)
        self.assertFalse(state.gates.get("3", {}).get("ok"))

    def test_plan_tamper_after_approval(self):
        answers = scripted_answers(["да", "да", "да"])
        pipeline = make_pipeline(self.root, self.source, self.work_dir, answers)
        result = pipeline.run()
        self.assertEqual(result["stage"], "PLAN_APPROVED")
        state = JobState.load(self.work_dir)
        self.assertEqual(state.stage, "PLAN_APPROVED")
        plan_md = self.work_dir / "plan" / "plan.md"
        with open(plan_md, "ab") as f:
            f.write(b"x")

        def raising_answers(prompt):
            raise AssertionError("answers must not be called on tampered resume")

        pipeline2 = make_pipeline(self.root, self.source, self.work_dir, raising_answers)
        with self.assertRaises(PipelineError) as ctx:
            pipeline2.run()
        self.assertIn("plan changed after approval", str(ctx.exception))
        state = JobState.load(self.work_dir)
        self.assertEqual(state.stage, "PLAN_APPROVED")

    def test_storyboard_tamper_before_plan(self):
        def raising_plan(storyboard, segments, duration_s, fps):
            raise RuntimeError("stop before plan")

        pipeline = Pipeline(
            self.root, self.source, self.work_dir,
            resolve_probe=fake_resolve,
            transcribe_fn=fake_transcribe,
            storyboard_fn=fake_storyboard,
            plan_fn=raising_plan,
            answers=scripted_answers(["да", "да"]),
        )
        with self.assertRaises(RuntimeError):
            pipeline.run()
        state = JobState.load(self.work_dir)
        self.assertEqual(state.stage, "STORYBOARD_APPROVED")
        self.assertIn("storyboard", state.approvals)
        self.assertNotIn("plan", state.approvals)
        storyboard_md = self.work_dir / "storyboard" / "storyboard.md"
        storyboard_md.write_text("tampered", encoding="utf-8")

        def raising_answers(prompt):
            raise AssertionError("answers must not be called on tampered resume")

        pipeline2 = make_pipeline(self.root, self.source, self.work_dir, raising_answers)
        with self.assertRaises(PipelineError) as ctx:
            pipeline2.run()
        self.assertIn("storyboard changed after approval", str(ctx.exception))
        state = JobState.load(self.work_dir)
        self.assertNotIn("plan", state.approvals)

    def test_transcript_tamper_before_storyboard(self):
        def raising_storyboard(segments, duration_s, fps):
            raise RuntimeError("stop before storyboard")

        pipeline = Pipeline(
            self.root, self.source, self.work_dir,
            resolve_probe=fake_resolve,
            transcribe_fn=fake_transcribe,
            storyboard_fn=raising_storyboard,
            plan_fn=fake_plan,
            answers=scripted_answers(["да"]),
        )
        with self.assertRaises(RuntimeError):
            pipeline.run()
        state = JobState.load(self.work_dir)
        self.assertEqual(state.stage, "TRANSCRIPT_APPROVED")
        self.assertIn("transcript", state.approvals)
        srt = self.work_dir / "transcript" / "source.srt"
        lines = []
        for i in range(12):
            start = i * 4
            end = start + 3
            lines.append(str(i + 1))
            lines.append(f"00:00:{start:02d},000 --> 00:00:{end:02d},000")
            lines.append(f"tampered segment {i}")
            lines.append("")
        srt.write_text("\n".join(lines), encoding="utf-8")

        def raising_answers(prompt):
            raise AssertionError("answers must not be called on tampered resume")

        pipeline2 = make_pipeline(self.root, self.source, self.work_dir, raising_answers)
        with self.assertRaises(PipelineError) as ctx:
            pipeline2.run()
        self.assertIn("transcript changed after approval", str(ctx.exception))
        state = JobState.load(self.work_dir)
        self.assertNotIn("storyboard", state.approvals)

    def test_default_plan_fn_from_storyboard(self):
        make_dummy_mp4(self.source, duration=120, size="320x180")
        pipeline = Pipeline(
            self.root, self.source, self.work_dir,
            resolve_probe=fake_resolve,
            transcribe_fn=fake_transcribe,
            storyboard_fn=fake_storyboard,
            answers=scripted_answers(["да", "да", "да"]),
        )
        result = pipeline.run()
        self.assertEqual(result["stage"], "PLAN_APPROVED")
        self.assertGreaterEqual(result["cuts"], 1)
        state = JobState.load(self.work_dir)
        plan_md = Path(result["plan"])
        gate6 = gate6_plan_approved(plan_md, state.approvals["plan"]["sha256"])
        self.assertTrue(gate6.ok)

    def test_skip_path_gate4_fails(self):
        transcript = self.work_dir / "transcript"
        transcript.mkdir(parents=True)
        (transcript / "source.json").write_text(json.dumps({
            "source": str(self.source), "language": "ru", "vad": "skipped(no-model)",
            "model": "ggml-large-v3", "segment_filter": "drop_empty",
            "segments": [{"id": 1, "start": 0.0, "end": 3.0, "text": "segment 1"}],
        }), encoding="utf-8")
        (transcript / "source.srt").write_text(
            "1\n00:00:00,000 --> 00:00:03,000\n\n", encoding="utf-8"
        )
        state = JobState(name=self.source.stem, source_path=str(self.source), stage="PROBE_READY")
        state.save(self.work_dir)
        counter = {"count": 0}

        def transcribe_fn(source, work_dir, terms_path=None):
            counter["count"] += 1
            return fake_transcribe(source, work_dir, terms_path=terms_path)

        pipeline = Pipeline(
            self.root, self.source, self.work_dir,
            resolve_probe=fake_resolve,
            transcribe_fn=transcribe_fn,
            storyboard_fn=fake_storyboard,
            plan_fn=fake_plan,
            answers=scripted_answers(["да", "да", "да"]),
        )
        with self.assertRaises(PipelineError) as ctx:
            pipeline.run()
        self.assertIn("gate4 failed", str(ctx.exception))
        self.assertEqual(counter["count"], 0)

    def test_default_storyboard_requires_llm(self):
        with self.assertRaises(PipelineError) as ctx:
            Pipeline(self.root, self.source, self.work_dir, answers=scripted_answers(["да"]))
        self.assertIn("LLM client required", str(ctx.exception))

    def test_no_auto_approve_flag(self):
        from video_s.cli import main
        with self.assertRaises(SystemExit):
            main([str(self.source), "--yes"])

    def test_vision_on_off_plan_identical(self):
        outcomes = []
        for vision in (False, True):
            with tempfile.TemporaryDirectory() as td:
                root = Path(td)
                source = root / "sample.mp4"
                make_dummy_mp4(source, duration=120, size="320x180")
                work = root / "work" / "sample"

                def sb(segments, duration_s, fps, vision=vision):
                    board = fake_storyboard(segments, duration_s, fps)
                    if vision:
                        board["blocks"][1]["visual"] = [
                            {"seg": 19, "t": 60.0, "kind": "screen", "quality": "ok", "note": "слайд"}
                        ]
                    board["vision"] = {
                        "enabled": vision,
                        "frames": 1 if vision else 0,
                        "silent": False,
                        "errors": [],
                    }
                    return board

                pipeline = Pipeline(
                    root, source, work,
                    resolve_probe=fake_resolve,
                    transcribe_fn=fake_transcribe,
                    storyboard_fn=sb,
                    answers=scripted_answers(["да", "да", "да"]),
                )
                result = pipeline.run()
                outcomes.append((Path(result["plan"]).read_bytes(), result["plan_sha256"]))
        self.assertEqual(outcomes[0][0], outcomes[1][0])
        self.assertEqual(outcomes[0][1], outcomes[1][1])


if __name__ == "__main__":
    unittest.main()
