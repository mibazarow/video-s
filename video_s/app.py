import argparse
import json
import os
import sys
import time
from pathlib import Path

from video_s import postprod
from video_s.config import Config
from video_s.llm import LLMClient, qwen4_config
from video_s.pipeline import Pipeline


def _stdin_answers(prompt):
    while True:
        answer = input(prompt + " ")
        if answer.strip().lower() in ("да", "д", "yes", "y"):
            return "да"
        if answer.strip().lower() in ("нет", "н", "no", "n"):
            return "нет"
        print("Ответь «да» или «нет».")


def run(source, config, answers=None, brief="", llm=None):
    root = Path(config.root).expanduser().resolve()
    source = Path(source).expanduser()
    if not source.is_absolute():
        source = root / source
    source = source.resolve()
    if not source.is_file():
        raise FileNotFoundError(f"нет исходника: {source}")
    brief = str(brief).strip()[:4000]
    work = root / "work" / source.stem
    old_brief = ""
    if (work / "brief.txt").exists():
        old_brief = (work / "brief.txt").read_text(encoding="utf-8")
    if brief != old_brief and (work / "state.json").exists():
        archive = work.parent / f".{source.stem}-prev-{int(time.time())}"
        work.rename(archive)
    work.mkdir(parents=True, exist_ok=True)
    if brief:
        (work / "brief.txt").write_text(brief, encoding="utf-8")
    os.environ["VIDEO_S_WHISPER_MODEL"] = str(config.model)
    client = llm or LLMClient(qwen4_config(config.llm_base, config.llm_model, vision=config.vision))
    pipeline = Pipeline(root, source, work, llm=client, answers=answers or _stdin_answers,
                        brief=brief)
    plan = pipeline.run()
    final = postprod.run(
        source, root,
        offset=config.offset,
        remove_silence=config.remove_silence,
        remove_coughs=config.remove_coughs,
        keep_default=config.keep_default,
        keep_logical=config.keep_logical,
    )
    return {"plan": plan, "postprod": final}


def main(argv=None):
    parser = argparse.ArgumentParser(description="VIDEO-S: один файл → финал + SRT")
    parser.add_argument("source")
    parser.add_argument("--root")
    parser.add_argument("--config")
    parser.add_argument("--no-silence", action="store_true")
    parser.add_argument("--keep-default", type=float)
    parser.add_argument("--keep-logical", type=float)
    parser.add_argument("--brief", default="")
    args = parser.parse_args(argv)
    config = Config.load(args.config)
    if args.root:
        config.root = Path(args.root).expanduser()
    if args.no_silence:
        config.remove_silence = False
    if args.keep_default is not None:
        config.keep_default = args.keep_default
    if args.keep_logical is not None:
        config.keep_logical = args.keep_logical
    try:
        result = run(args.source, config, answers=_stdin_answers, brief=args.brief)
    except Exception as e:
        print(f"ошибка: {e}", file=sys.stderr)
        return 2
    print(json.dumps(result["postprod"], ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
