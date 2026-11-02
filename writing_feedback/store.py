"""Single-writer, immutable evidence and atomic current prescription."""
from contextlib import contextmanager
from datetime import datetime, timezone
import fcntl
import json
import os
from pathlib import Path

from .adapters import digest
from .schemas import Document, Prescription


def data(value):
    if hasattr(value, "model_dump"):
        return value.model_dump(mode="json")
    if isinstance(value, list):
        return [data(x) for x in value]
    if isinstance(value, dict):
        return {k:data(v) for k,v in value.items()}
    return value


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def read_text(path):
    return Path(path).read_bytes().decode("utf-8")


class Store:
    def __init__(self, path):
        self.path = Path(path)

    @contextmanager
    def lock(self):
        self.path.mkdir(parents=True, exist_ok=True)
        with (self.path / ".writer.lock").open("a") as handle:
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise ValueError("다른 writer가 이 실행을 갱신하고 있습니다") from None
            try:
                yield
            finally:
                fcntl.flock(handle, fcntl.LOCK_UN)

    def write(self, name, value, *, replace=False):
        path = self.path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        text = json.dumps(data(value), ensure_ascii=False, indent=2, allow_nan=False) + "\n"
        if replace:
            temporary = path.with_suffix(path.suffix + ".tmp")
            with temporary.open("w", encoding="utf-8", newline="") as out:
                out.write(text)
                out.flush()
                os.fsync(out.fileno())
            temporary.replace(path)
        else:
            with path.open("x", encoding="utf-8", newline="") as out:
                out.write(text)

    def event(self, kind, **payload):
        # Reuse the existing UTF-8/NaN-safe append-only record writer.
        from writing_feedback._compat.artifacts import append_jsonl
        append_jsonl(self.path / "events.jsonl", {"time": datetime.now(timezone.utc).isoformat(),
                                                "kind": kind, **data(payload)})

    def save(self, state):
        state.state_version += 1
        self.write("prescription.json", state, replace=True)

    def load(self):
        return Prescription.model_validate(read_json(self.path / "prescription.json"))

    def snapshot(self, text, version):
        name = f"documents/v{version:03}.txt"
        path = self.path / name
        path.parent.mkdir(exist_ok=True)
        with path.open("xb") as out:
            out.write(text.encode("utf-8"))
        return Document(version=version, content_hash=digest(text), snapshot_path=name)

    def text(self, state):
        text = read_text(self.path / state.current_document.snapshot_path)
        if digest(text) != state.current_document.content_hash:
            raise ValueError("불변 문서 해시가 변경되었습니다")
        return text

    def checkpoint(self, phase, state_version=None, **extra):
        self.write("checkpoint.json", {"phase":phase, "state_version":state_version, **extra}, replace=True)
