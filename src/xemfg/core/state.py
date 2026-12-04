"""Per-game state: <exe dir>/.xemfg/state.json. The source of truth for rollback and uninstall.

Loading is forward compatible: keys a newer xemfg added (top level or inside `files`, `ini` and
`launch`) are ignored instead of failing, so a state file shared between versions or operating
systems still loads. Required fields stay required. Ignored keys are not written back: a newer
version must treat their absence as "written by an older xemfg".
"""
from __future__ import annotations

import datetime as dt
import json
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import ClassVar

from .fsutil import atomic_write_bytes, read_json, write_json
from .host import ensure_native_game_writes
from .plan import FileSnapshot, PlanError, StagedWrite

STATE_DIR = ".xemfg"


def now() -> str:
    return dt.datetime.now().isoformat(timespec="seconds")


def _known(cls, data, where: str) -> dict:
    """The keys of `data` that `cls` declares. Missing required fields still fail in `cls(**...)`."""
    if not isinstance(data, dict):
        raise TypeError(f"state.json: {where} must be an object, not {type(data).__name__}")
    names = {f.name for f in fields(cls)}
    return {k: v for k, v in data.items() if k in names}


@dataclass
class ManagedFile:
    # added: did not exist before xemfg; replaced: original saved at `backup`;
    # kept: was already there with the right content and is left alone on uninstall
    action: str
    sha256: str  # what xemfg installed (or found, for kept)
    backup: str | None = None  # path relative to the exe dir
    original_sha256: str | None = None
    component: str = ""  # optiscaler | nightly | plugin | fsr4 | fsr4-stock | ini


@dataclass
class IniState:
    path: str = "OptiScaler.ini"
    created: bool = False
    backup: str | None = None
    generated_sha256: ClassVar[str | None] = None  # full content owned since generation; absent in legacy/adopted state
    keys: dict[str, dict[str, str]] = field(default_factory=dict)  # xemfg-owned keys and their values
    original: dict[str, dict[str, str | None]] = field(default_factory=dict)  # values before xemfg
    spoof_ownership: list[dict] = field(default_factory=list)  # scoped spoof keys: section, key, original, last_write


@dataclass
class LaunchState:
    target: str | None = None  # steam | faugus | None
    dll: str = ""
    env: dict[str, str] = field(default_factory=dict)
    had_override: bool = False  # the dll was already overridden before xemfg
    original: str | None = None
    written: str | None = None
    queued: bool = False  # legacy schema: a write still waiting for Steam to close
    account: str = ""  # Steam userdata account the preview was pinned to
    entry_path: str = ""  # Faugus entry path the preview was pinned to
    entry_prefix: str = ""  # Faugus entry prefix the preview was pinned to
    variant: str = ""  # native | flatpak


@dataclass
class GameState:
    game_key: str
    title: str
    set: str
    options: dict
    files: dict[str, ManagedFile] = field(default_factory=dict)
    ini: IniState = field(default_factory=IniState)
    launch: LaunchState = field(default_factory=LaunchState)
    backend: str = "xemfg"
    installed_at: str = field(default_factory=now)
    updated_at: str = field(default_factory=now)
    history: list[dict] = field(default_factory=list)  # [{set, at, action, components}]
    adopted: bool = False
    schema: int = 1  # 1: one "set" for everything; 2: per-component versions (see `components`)
    # schema 2: component -> {"version", "pinned"}; "fsr4" also has kind (official | cyboman | nightly | kept),
    # variant, family and sha256 of the DLL in OptiScaler's slot
    components: dict[str, dict] = field(default_factory=dict)
    gpu: dict = field(default_factory=dict)  # the GPU the FSR4 choice was made for

    @staticmethod
    def path(exe_dir: Path) -> Path:
        return exe_dir / STATE_DIR / "state.json"

    @classmethod
    def load(cls, exe_dir: Path, *, snapshot: FileSnapshot | None = None) -> "GameState | None":
        """Load state. With `snapshot`, derive it from those bytes instead of re-reading disk."""
        path = cls.path(exe_dir)
        if snapshot is None:
            d = read_json(path, None)
        else:
            if Path(snapshot.path) != path:
                raise PlanError(f"snapshot is for {snapshot.path}, not {path}")
            d = json.loads(snapshot.content) if snapshot.present else None
        if not d:
            return None
        d = _known(cls, d, "the top level")
        files = d.get("files", {})
        if not isinstance(files, dict):
            raise TypeError(f"state.json: files must be an object, not {type(files).__name__}")
        d["files"] = {k: ManagedFile(**_known(ManagedFile, v, f"files[{k!r}]")) for k, v in files.items()}
        raw_ini = d.get("ini", {})
        _known(IniState, raw_ini, "ini")
        generated_sha256 = raw_ini.get("generated_sha256")
        d["ini"] = IniState(**_known(IniState, d.get("ini", {}), "ini"))
        d["ini"].generated_sha256 = generated_sha256
        d["launch"] = LaunchState(**_known(LaunchState, d.get("launch", {}), "launch"))
        return cls(**d)

    def save(self, exe_dir: Path) -> None:
        """Write the state. The first write in schema 2 keeps the schema 1 file as state.v1.json."""
        path = self.path(exe_dir)
        ensure_native_game_writes(path)
        if self.components:
            self.schema = 2
            old = read_json(path, None)
            bk = path.with_name("state.v1.json")
            if old and old.get("schema", 1) < 2 and not bk.exists():
                atomic_write_bytes(bk, path.read_bytes())  # byte-for-byte copy
        write_json(path, self.to_dict())

    def staged_save(self, exe_dir: Path, *, snapshot: FileSnapshot | None = None) -> StagedWrite:
        """Serialize exactly like save() without writing or mutating this instance.

        Stage the result on a Plan to journal the state file and its schema 1 backup together
        with the plan's other writes. Pass the `FileSnapshot` used to load this state so the
        migration backup is the captured bytes and a stale file is rejected. `publish` applies
        save()'s only in-memory change (claiming schema 2) after the whole plan commits.
        """
        path = self.path(exe_dir)
        if snapshot is not None and Path(snapshot.path) != path:
            raise PlanError(f"snapshot is for {snapshot.path}, not {path}")
        schema = 2 if self.components else self.schema
        backup_path = backup_data = None
        if self.components:
            if snapshot is None:
                old = read_json(path, None)
            elif snapshot.present:
                old = json.loads(snapshot.content)
            else:
                old = None
            bk = path.with_name("state.v1.json")
            if old and old.get("schema", 1) < 2 and not bk.exists():
                backup_path = bk
                backup_data = snapshot.content if snapshot is not None else path.read_bytes()

        def publish() -> None:
            self.schema = schema

        data = self.to_dict()
        data["schema"] = schema
        payload = (json.dumps(data, indent=2, ensure_ascii=False) + "\n").encode()  # same as write_json
        return StagedWrite(path, payload, backup_path, backup_data, note="state", publish=publish)

    def pinned(self, component: str) -> bool:
        return bool(self.components.get(component, {}).get("pinned"))

    def to_dict(self) -> dict:
        data = asdict(self)
        if self.ini.generated_sha256 is not None:
            data["ini"]["generated_sha256"] = self.ini.generated_sha256
        return data

    @property
    def previous_sets(self) -> list[str]:
        out = []
        for h in self.history:
            if h.get("set") and h["set"] != self.set and h["set"] not in out:
                out.append(h["set"])
        return out
