import json
from dataclasses import dataclass
from pathlib import Path

MAX_CHECKPOINT_BYTES = 2048


@dataclass
class ContextProfile:
    window_tokens: int = 262144
    warn_ratio: float = 0.60
    compact_ratio: float = 0.80
    emergency_ratio: float = 0.95


class UsageTracker:
    def __init__(self):
        self.prompt_tokens = 0
        self.completion_tokens = 0

    def add(self, prompt_tokens, completion_tokens):
        self.prompt_tokens += prompt_tokens
        self.completion_tokens += completion_tokens

    @property
    def total(self):
        return self.prompt_tokens + self.completion_tokens

    def ratio(self, profile):
        if profile.window_tokens <= 0:
            return 0.0
        return self.total / profile.window_tokens

    def level(self, profile):
        r = self.ratio(profile)
        if r >= profile.emergency_ratio:
            return "emergency"
        if r >= profile.compact_ratio:
            return "compact"
        if r >= profile.warn_ratio:
            return "warn"
        return "ok"


def _stage_from_journal(records):
    for r in reversed(records):
        if r.get("kind") == "transition":
            return r.get("to_stage")
    return None


def _gates_from_journal(records):
    gates = {}
    for r in records:
        if r.get("kind") == "gate":
            gates[str(r.get("gate_id"))] = bool(r.get("ok"))
    return gates


def _gates_from_state(state):
    return {str(k): bool(v.get("ok")) for k, v in state.gates.items()}


def _plan_sha_from_journal(records):
    for r in reversed(records):
        if r.get("kind") == "approval" and r.get("name") == "plan":
            return r.get("sha256")
    return None


def _transcript_sha_from_journal(records):
    for r in reversed(records):
        if r.get("kind") == "transcript_changed":
            return r.get("sha256")
    return None


def _user_instructions(records):
    out = []
    for r in records:
        if r.get("kind") in ("user", "instruction", "user_instruction"):
            text = r.get("text") or r.get("instruction") or r.get("reason") or ""
            if text:
                out.append(str(text))
    return out


def _gates_str(gates):
    def key(item):
        try:
            return int(item[0])
        except (TypeError, ValueError):
            return 0
    return ",".join(f"{k}={'ok' if v else 'fail'}" for k, v in sorted(gates.items(), key=key))


def _build_checkpoint_from_parts(stage, plan_sha, gates, transcript_sha, state, open_question, next_step, instructions):
    lines = [
        f"stage: {stage}",
        f"plan_sha256: {plan_sha or 'none'}",
        f"gates: {_gates_str(gates)}",
        f"transcript_sha256: {transcript_sha or 'none'}",
    ]
    human = [f"# Задача: {state.name} — {state.mode}"]
    if instructions:
        human.append("## Указания пользователя (дословно)")
        human.extend(f"- {i}" for i in instructions)
    if open_question:
        human.append("## Открыто")
        human.append(f"- {open_question}")
    if next_step:
        human.append("## Следующий шаг")
        human.append(f"- {next_step}")
    human.append("## Одобрено")
    human.append(f"- {len(state.approvals)} артефактов")
    out = list(lines)
    for line in human:
        candidate = "\n".join(out + [line])
        if len(candidate.encode("utf-8")) > MAX_CHECKPOINT_BYTES:
            break
        out.append(line)
    return "\n".join(out)


def build_checkpoint(journal_records, state, open_question, next_step):
    stage = _stage_from_journal(journal_records) or state.stage
    gates = _gates_from_journal(journal_records) or _gates_from_state(state)
    plan_sha = _plan_sha_from_journal(journal_records) or (state.approvals.get("plan") or {}).get("sha256")
    transcript_sha = _transcript_sha_from_journal(journal_records) or (state.artifacts.get("transcript") or {}).get("sha256")
    instructions = _user_instructions(journal_records)
    return _build_checkpoint_from_parts(stage, plan_sha, gates, transcript_sha, state, open_question, next_step, instructions)


def _build_checkpoint_from_state(state, open_question, next_step):
    stage = state.stage
    gates = _gates_from_state(state)
    plan_sha = (state.approvals.get("plan") or {}).get("sha256")
    transcript_sha = (state.artifacts.get("transcript") or {}).get("sha256")
    return _build_checkpoint_from_parts(stage, plan_sha, gates, transcript_sha, state, open_question, next_step, [])


def write_checkpoint(work_dir, text, state):
    if len(text.encode("utf-8")) > MAX_CHECKPOINT_BYTES:
        raise ValueError("checkpoint exceeds 2048 bytes")
    work_dir = Path(work_dir)
    ctx = work_dir / "context"
    ctx.mkdir(parents=True, exist_ok=True)
    n = state.compact_count + 1
    path = ctx / f"compact-{n}.md"
    path.write_text(text, encoding="utf-8")
    state.compact_count = n
    state.save(work_dir)
    return path


def _parse_line(text, key):
    prefix = f"{key}: "
    for line in text.splitlines():
        if line.startswith(prefix):
            return line[len(prefix):].strip()
    return None


def _parse_gates(s):
    gates = {}
    if not s:
        return gates
    for part in s.split(","):
        part = part.strip()
        if "=" not in part:
            continue
        k, v = part.split("=", 1)
        gates[k.strip()] = v.strip()
    return gates


def verify_checkpoint(text, state):
    mismatches = []
    stage = _parse_line(text, "stage")
    if stage != state.stage:
        mismatches.append(f"stage: checkpoint={stage!r} state={state.stage!r}")
    plan_sha = _parse_line(text, "plan_sha256")
    expected_plan = (state.approvals.get("plan") or {}).get("sha256") or "none"
    if plan_sha != expected_plan:
        mismatches.append(f"plan_sha256: checkpoint={plan_sha!r} state={expected_plan!r}")
    gates_str = _parse_line(text, "gates")
    checkpoint_gates = _parse_gates(gates_str)
    expected_gates = {str(k): "ok" if v.get("ok") else "fail" for k, v in state.gates.items()}
    if checkpoint_gates != expected_gates:
        mismatches.append(f"gates: checkpoint={checkpoint_gates} state={expected_gates}")
    transcript_sha = _parse_line(text, "transcript_sha256")
    expected_transcript = (state.artifacts.get("transcript") or {}).get("sha256") or "none"
    if transcript_sha != expected_transcript:
        mismatches.append(f"transcript_sha256: checkpoint={transcript_sha!r} state={expected_transcript!r}")
    return (len(mismatches) == 0, mismatches)


def rebuild_messages(system_prompt, checkpoint, last_turns):
    return [
        {"role": "system", "content": system_prompt},
        {"role": "system", "content": checkpoint},
        *last_turns[-4:],
    ]


def _load_system_prompt():
    path = Path(__file__).resolve().parent.parent / "prompts" / "system.md"
    return path.read_text(encoding="utf-8")


def compact_if_needed(work_dir, state, journal, profile, usage, turns, open_question, next_step, at_tool_boundary):
    level = usage.level(profile)
    if level in ("ok", "warn"):
        return {"compacted": False, "level": level}
    if level == "emergency" and not at_tool_boundary:
        return {"compacted": False, "level": "emergency", "deferred": True}
    records = journal.read_all()
    text = build_checkpoint(records, state, open_question, next_step)
    ok, mismatches_before = verify_checkpoint(text, state)
    if not ok:
        text = _build_checkpoint_from_state(state, open_question, next_step)
        ok, mismatches_after = verify_checkpoint(text, state)
    else:
        mismatches_after = []
    path = write_checkpoint(work_dir, text, state)
    system_prompt = _load_system_prompt()
    messages = rebuild_messages(system_prompt, text, turns)
    return {
        "compacted": True,
        "checkpoint": str(path),
        "bytes": len(text.encode("utf-8")),
        "stage": state.stage,
        "plan_sha256": (state.approvals.get("plan") or {}).get("sha256"),
        "mismatches_before": mismatches_before,
        "mismatches_after": mismatches_after,
        "turn_count": len(messages) - 2,
        "messages": messages,
    }
