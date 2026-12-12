import json
from pathlib import Path

from video_s import planner

PROMPTS = Path(__file__).resolve().parents[1] / "prompts"
YES = {"да", "д", "yes", "y"}
NO = {"нет", "н", "no", "n"}


def _clip(text, limit=240):
    text = " ".join(str(text).split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _read_json(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except Exception:
        return None


def build_context(work, question, brief=""):
    work = Path(work)
    context = {"question": str(question)}
    if brief:
        context["brief"] = str(brief)[:1200]
    state = _read_json(work / "state.json")
    if isinstance(state, dict) and state.get("stage"):
        context["stage"] = state["stage"]
    transcript = _read_json(work / "transcript" / "source.json")
    if isinstance(transcript, dict):
        segments = transcript.get("segments") or []
        if segments:
            context["transcript"] = {
                "segments": len(segments),
                "first": _clip(segments[0].get("text")),
                "last": _clip(segments[-1].get("text")),
                "end_s": segments[-1].get("end"),
            }
    storyboard = _read_json(work / "storyboard" / "storyboard.json")
    if isinstance(storyboard, dict) and isinstance(storyboard.get("blocks"), list):
        blocks = []
        for b in storyboard["blocks"][:12]:
            blocks.append(
                f"[{b.get('from_seg')}-{b.get('to_seg')}] {b.get('verdict')}: "
                f"{_clip(b.get('reason'), 120)} | {_clip(b.get('quote_first'), 80)} … "
                f"{_clip(b.get('quote_last'), 80)}"
            )
        context["storyboard"] = blocks
    plan_md = work / "plan" / "plan.md"
    if plan_md.exists():
        lines = [line.strip() for line in plan_md.read_text(encoding="utf-8").splitlines()
                 if "frames=" in line]
        if lines:
            context["plan"] = lines[:12]
    return context


def _answer_text(text):
    low = text.strip().lower().strip(" .!?")
    if low in YES:
        return "да"
    if low in NO:
        return "нет"
    return text.strip()


def _fallback(message):
    low = str(message).strip().lower().strip(" .!?")
    if low in YES:
        return "answer", "да"
    if low in NO:
        return "answer", "нет"
    return "reply", "Не понял. Напиши «да», «нет» или что поправить."


def decide(message, question, context, llm):
    system = (PROMPTS / "dialog.md").read_text(encoding="utf-8").strip()
    user = ("Контекст:\n" + json.dumps(context, ensure_ascii=False, indent=2)
            + "\n\nСообщение человека:\n" + str(message))
    try:
        response = llm.chat(
            [{"role": "system", "content": system}, {"role": "user", "content": user}],
            temperature=0.15, max_tokens=600,
        )
        data = planner.extract_json(response.content)
    except Exception:
        return _fallback(message)
    action = data.get("action")
    text = str(data.get("text") or "").strip()
    if action == "answer" and text:
        return "answer", _answer_text(text)
    if action == "reply" and text:
        return "reply", text
    return _fallback(message)
