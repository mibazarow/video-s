import argparse
import os
import sys
from pathlib import Path

from video_s.llm import LLMClient, default_model, DEFAULT_BASE, qwen4_config
from video_s.pipeline import Pipeline, PipelineError, PipelineAborted

DEFAULT_ROOT = "/Users/mb/Movies/MONTAZ"


def _stdin_answers(prompt):
    for attempt in range(2):
        try:
            answer = input(f"{prompt} ").strip().lower()
        except EOFError:
            raise PipelineAborted("no input")
        if answer in ("да", "д", "yes", "y"):
            return "да"
        if answer in ("нет", "н", "no", "n"):
            return "нет"
        print("ответьте «да» или «нет»", file=sys.stderr)
    raise PipelineAborted("unclear answer")


def main(argv=None):
    parser = argparse.ArgumentParser(description="VIDEO-S terminal pipeline")
    parser.add_argument("source", help="path to source mp4 (absolute or relative to root)")
    parser.add_argument("--root", default=DEFAULT_ROOT, help="task root directory")
    args = parser.parse_args(argv)

    root = Path(args.root).resolve()
    source = Path(args.source)
    if not source.is_absolute():
        source = root / source
    source = source.resolve()

    if not source.is_file():
        print(f"исходник не найден: {source}", file=sys.stderr)
        return 2
    if not source.is_relative_to(root):
        print(f"исходник вне корня задачи: {source}", file=sys.stderr)
        return 2

    work_dir = root / "work" / source.stem
    state_path = work_dir / "state.json"
    if state_path.exists():
        import json
        try:
            state = json.loads(state_path.read_text(encoding="utf-8"))
            print(f"продолжаю с этапа {state.get('stage', '?')}")
        except Exception:
            print("продолжаю с этапа ?")

    base = os.environ.get("VIDEO_S_LLM_BASE", DEFAULT_BASE)
    config = qwen4_config(base, model=default_model(base))
    client = LLMClient(config)
    print(f"модель: {config.model}; vision: {'вкл' if config.vision else 'выкл'}")
    pipeline = Pipeline(root, source, work_dir, answers=_stdin_answers, llm=client)
    try:
        result = pipeline.run()
    except PipelineError as e:
        print(f"ошибка: {e}", file=sys.stderr)
        return 2
    except PipelineAborted as e:
        print(f"прервано: {e}", file=sys.stderr)
        return 2

    if result.get("already_approved"):
        print(f"уже утверждено: {result['stage']}")
        print(f"план: {result['plan']}")
        print(f"sha256: {result['plan_sha256']}")
        return 0

    print(f"этап: {result['stage']}")
    print(f"план: {result['plan']}")
    print(f"sha256: {result['plan_sha256']}")
    print(f"вырезок: {result['cuts']}")
    print(f"удалено: {result['removed_s']:.1f} с")
    print(f"сегментов: {result['segments']}")
    print(f"fps: {result['fps']}")
    print(f"длительность: {result['duration_s']:.1f} с")
    return 0


if __name__ == "__main__":
    sys.exit(main())
