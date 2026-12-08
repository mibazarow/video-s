import json
import os
from datetime import datetime, timezone
from pathlib import Path


def _utcnow():
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


class Journal:
    def __init__(self, work_dir):
        self.work_dir = Path(work_dir)
        self.path = self.work_dir / "journal.jsonl"

    def append(self, kind, **fields):
        self.work_dir.mkdir(parents=True, exist_ok=True)
        seq = self._next_seq()
        record = {"seq": seq, "ts": _utcnow(), "kind": kind, **fields}
        with open(self.path, "a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")
            f.flush()
            os.fsync(f.fileno())
        return record

    def read_all(self):
        if not self.path.exists():
            return []
        records = []
        with open(self.path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line:
                    records.append(json.loads(line))
        return records

    def _next_seq(self):
        if not self.path.exists():
            return 1
        with open(self.path, "r", encoding="utf-8") as f:
            return sum(1 for line in f if line.strip()) + 1
