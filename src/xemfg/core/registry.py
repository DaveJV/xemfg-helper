"""Global registry of every install xemfg made: ~/.local/share/xemfg/registry.json.

Entries are only dropped by `xemfg prune`; uninstall marks them removed.
"""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path

from .fsutil import atomic_write_bytes, read_json, write_json
from .plan import FileSnapshot, PlanError, StagedWrite
from .state import now


@dataclass
class Entry:
    key: str
    title: str
    source: str
    exe: str
    exe_dir: str
    exe_sha256: str | None
    set: str
    options: dict
    files: dict[str, str]  # rel path -> sha256 installed
    appid: str | None = None
    gameid: str | None = None
    runner: str | None = None
    launch_target: str | None = None
    status: str = "installed"  # installed | removed
    previous_sets: list[str] = field(default_factory=list)
    installed_at: str = field(default_factory=now)
    updated_at: str = field(default_factory=now)
    removed_at: str | None = None
    adopted: bool = False
    components: dict[str, dict] = field(default_factory=dict)  # as in the game's state.json (schema 2)

    @property
    def exe_dir_path(self) -> Path:
        return Path(self.exe_dir)


@dataclass
class Registry:
    path: Path
    entries: dict[str, Entry] = field(default_factory=dict)
    steam_queue: dict[str, dict] = field(default_factory=dict)  # appid -> {options, key, title, queued_at}

    @classmethod
    def load(cls, path: Path, *, snapshot: FileSnapshot | None = None) -> "Registry":
        """Load the registry. With `snapshot`, derive it from those bytes instead of disk."""
        path = Path(path)
        if snapshot is None:
            d = read_json(path, {})
        else:
            if Path(snapshot.path) != path:
                raise PlanError(f"snapshot is for {snapshot.path}, not {path}")
            d = json.loads(snapshot.content) if snapshot.present else {}
        entries = {k: Entry(**v) for k, v in d.get("installs", {}).items()}
        return cls(path, entries, d.get("steam_queue", {}))

    def save(self) -> None:
        """Write the registry. The first schema 2 write keeps the schema 1 file as registry.v1.json."""
        old = read_json(self.path, None)
        bk = self.path.with_name("registry.v1.json")
        if old and old.get("schema", 1) < 2 and not bk.exists():
            atomic_write_bytes(bk, self.path.read_bytes())  # byte-for-byte copy
        write_json(self.path, {"schema": 2, "installs": {k: asdict(v) for k, v in self.entries.items()},
                               "steam_queue": self.steam_queue})

    def staged_save(self, *, snapshot: FileSnapshot | None = None) -> StagedWrite:
        """Serialize exactly like save() without writing; stage it on a Plan to journal it.

        Pass the `FileSnapshot` used to load this registry so the migration backup is the
        captured bytes and a stale file is rejected.
        """
        if snapshot is not None and Path(snapshot.path) != self.path:
            raise PlanError(f"snapshot is for {snapshot.path}, not {self.path}")
        if snapshot is None:
            old = read_json(self.path, None)
        elif snapshot.present:
            old = json.loads(snapshot.content)
        else:
            old = None
        bk = self.path.with_name("registry.v1.json")
        backup_path = backup_data = None
        if old and old.get("schema", 1) < 2 and not bk.exists():
            backup_path = bk
            backup_data = snapshot.content if snapshot is not None else self.path.read_bytes()
        payload = {"schema": 2, "installs": {k: asdict(v) for k, v in self.entries.items()},
                   "steam_queue": self.steam_queue}
        data = (json.dumps(payload, indent=2, ensure_ascii=False) + "\n").encode()  # same as write_json
        return StagedWrite(self.path, data, backup_path, backup_data, note="registry")

    def active(self) -> list[Entry]:
        return [e for e in self.entries.values() if e.status == "installed"]

    def get(self, key: str) -> Entry | None:
        return self.entries.get(key)

    def sets_in_use(self) -> set[str]:
        out = set()
        for e in self.active():
            out.add(e.set)
            out.update(e.previous_sets[-1:])  # the set rollback would return to
        return out
