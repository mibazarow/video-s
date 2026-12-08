import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path

STATES = [
    "NEW",
    "PROBE_READY",
    "TRANSCRIBED",
    "TRANSCRIPT_REVIEW",
    "TRANSCRIPT_APPROVED",
    "STORYBOARD",
    "STORYBOARD_APPROVED",
    "PLAN_DRAFT",
    "PLAN_APPROVED",
]

TRANSITIONS = {
    "NEW": {"PROBE_READY"},
    "PROBE_READY": {"TRANSCRIBED"},
    "TRANSCRIBED": {"TRANSCRIPT_REVIEW"},
    "TRANSCRIPT_REVIEW": {"TRANSCRIPT_APPROVED"},
    "TRANSCRIPT_APPROVED": {"STORYBOARD"},
    "STORYBOARD": {"STORYBOARD_APPROVED"},
    "STORYBOARD_APPROVED": {"PLAN_DRAFT"},
    "PLAN_DRAFT": {"PLAN_APPROVED", "STORYBOARD"},
    "PLAN_APPROVED": {"STORYBOARD"},
}


class StateTransitionError(Exception):
    pass


def _utcnow():
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def hash_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


class JobState:
    def __init__(self, name, source_path, mode="montage", stage="NEW",
                 gates=None, artifacts=None, approvals=None,
                 created_at=None, updated_at=None, compact_count=0):
        self.name = name
        self.source_path = source_path
        self.mode = mode
        self.stage = stage
        self.gates = gates if gates is not None else {}
        self.artifacts = artifacts if artifacts is not None else {}
        self.approvals = approvals if approvals is not None else {}
        self.created_at = created_at or _utcnow()
        self.updated_at = updated_at or self.created_at
        self.compact_count = compact_count

    @classmethod
    def load(cls, work_dir):
        path = Path(work_dir) / "state.json"
        if not path.exists():
            raise FileNotFoundError(f"state.json not found: {path}")
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return cls(
            name=data["name"],
            source_path=data["source_path"],
            mode=data.get("mode", "montage"),
            stage=data["stage"],
            gates=data.get("gates", {}),
            artifacts=data.get("artifacts", {}),
            approvals=data.get("approvals", {}),
            created_at=data.get("created_at"),
            updated_at=data.get("updated_at"),
            compact_count=data.get("compact_count", 0),
        )

    def save(self, work_dir=None):
        if work_dir is None:
            raise ValueError("work_dir required for save()")
        work_dir = Path(work_dir)
        work_dir.mkdir(parents=True, exist_ok=True)
        self.updated_at = _utcnow()
        data = {
            "name": self.name,
            "source_path": self.source_path,
            "mode": self.mode,
            "stage": self.stage,
            "gates": self.gates,
            "artifacts": self.artifacts,
            "approvals": self.approvals,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "compact_count": self.compact_count,
        }
        tmp = work_dir / ".state.json.tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, work_dir / "state.json")

    def transition(self, to, reason, journal=None):
        if to not in STATES:
            raise StateTransitionError(f"unknown stage: {to}")
        if to not in TRANSITIONS.get(self.stage, set()):
            raise StateTransitionError(f"illegal transition: {self.stage} -> {to}")
        from_stage = self.stage
        self.stage = to
        self.updated_at = _utcnow()
        if journal is not None:
            journal.append("transition", from_stage=from_stage, to_stage=to, reason=reason)
        return self.stage

    def record_gate(self, result, journal=None):
        self.gates[str(result.id)] = {
            "ok": result.ok,
            "reason": result.reason,
            "data": result.data,
            "ts": _utcnow(),
        }
        self.updated_at = _utcnow()
        if journal is not None:
            journal.append("gate", gate_id=result.id, ok=result.ok, reason=result.reason)
        return self.gates[str(result.id)]

    def approve(self, name, path, journal=None):
        path = Path(path)
        if not path.exists():
            raise FileNotFoundError(f"approval artifact not found: {path}")
        sha = hash_file(path)
        self.approvals[name] = {"path": str(path), "sha256": sha, "ts": _utcnow()}
        self.updated_at = _utcnow()
        if journal is not None:
            journal.append("approval", name=name, sha256=sha, path=str(path))
        return self.approvals[name]

    def verify_approval(self, name, path):
        approval = self.approvals.get(name)
        if approval is None:
            return False
        path = Path(path)
        if not path.exists():
            return False
        return approval["sha256"] == hash_file(path)

    def invalidate_plan(self, reason, journal=None):
        had_approval = "plan" in self.approvals
        self.approvals.pop("plan", None)
        if self.stage == "STORYBOARD":
            self.updated_at = _utcnow()
            if journal is not None:
                journal.append("plan_invalidated", reason=reason, had_approval=had_approval)
            return self.stage
        self.transition("STORYBOARD", reason, journal)
        if journal is not None:
            journal.append("plan_invalidated", reason=reason, had_approval=had_approval)
        return self.stage

    def set_source(self, path):
        self.source_path = str(path)
        self.name = Path(path).stem
        self.updated_at = _utcnow()
        return self.name

    def transcript_changed(self, rev_path, journal=None):
        rev_path = Path(rev_path)
        if not rev_path.exists():
            raise FileNotFoundError(f"transcript revision not found: {rev_path}")
        sha = hash_file(rev_path)
        self.artifacts["transcript"] = {"path": str(rev_path), "sha256": sha}
        self.updated_at = _utcnow()
        if journal is not None:
            journal.append("transcript_changed", path=str(rev_path), sha256=sha)
        if "plan" in self.approvals:
            self.invalidate_plan("transcript changed", journal)
        return self.artifacts["transcript"]

    @classmethod
    def init_new(cls, source_path, work_dir):
        source_path = Path(source_path)
        state = cls(name=source_path.stem, source_path=str(source_path))
        state.save(work_dir)
        return state
