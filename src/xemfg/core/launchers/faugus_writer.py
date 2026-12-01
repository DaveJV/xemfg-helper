"""Read and byte-preservingly write launch_arguments in Faugus's games.json."""
from __future__ import annotations

import json
import re
import shutil
from pathlib import Path

from ..fsutil import atomic_write_bytes
from ..state import now


class FaugusWriteError(RuntimeError):
    pass


def _iter_processes():
    proc = Path("/proc")
    for p in proc.iterdir() if proc.is_dir() else []:
        if not p.name.isdigit():
            continue
        try:
            yield p
        except OSError:
            continue


def _module_invocation(args: list[str]) -> str | None:
    for i, arg in enumerate(args[:-1]):
        if arg == "-m":
            return args[i + 1]
    return None


def faugus_process_kind(args: list[str]) -> str | None:
    """Classify a process argv as tray | ui | runner | backup | shortcut | None.

    Only exact module invocations and the installed wrapper count. A runner, shortcut or
    backup daemon is never a UI process and must never be closed by xemfg.
    """
    module = _module_invocation(args)
    if module == "faugus.tray_only":
        return "tray"
    if module == "faugus.launcher":
        return "ui"
    if module == "faugus.runner":
        return "runner"
    if module == "faugus.backup_daemon":
        return "backup"
    if module == "faugus.shortcut":
        return "shortcut"
    if args:
        name = Path(args[0]).name
        if name in ("faugus-launcher", "faugus-launcher.py", "faugus_launcher.py"):
            if args[1:2] and args[1] in ("--game", "--run"):
                return "runner"
            if args[1:2] and args[1] == "--daemon":
                return "backup"
            if args[1:2] and args[1] == "--shortcut":
                return "shortcut"
            return "tray"
        if name == "faugus.launcher":
            return "ui"
    return None


def faugus_running() -> bool:
    """True when the Faugus tray or its GTK UI is running (runners are not the UI)."""
    for p in _iter_processes():
        try:
            args = [a.decode(errors="ignore") for a in (p / "cmdline").read_bytes().split(b"\0") if a]
        except OSError:
            continue
        if faugus_process_kind(args) in ("tray", "ui"):
            return True
    return False


def _unique_object(pairs: list[tuple[str, object]]) -> dict:
    """Reject duplicate decoded keys rather than trusting last-key-wins JSON."""
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise FaugusWriteError(f"games.json has a duplicate field: {key!r}")
        obj[key] = value
    return obj


def _load_games(text: str) -> list:
    try:
        data = json.loads(text, object_pairs_hook=_unique_object)
    except json.JSONDecodeError as e:
        raise FaugusWriteError(f"games.json is not valid JSON: {e}") from None
    if not isinstance(data, list):
        raise FaugusWriteError("games.json is not a list")
    return data


def parse_entry_identity(text: str, gameid: str) -> dict | None:
    """The one entry whose gameid matches, read from a single config snapshot.

    Raises when the same gameid appears more than once instead of guessing which
    entry an edit would target.
    """
    data = _load_games(text)
    hits = [e for e in data if isinstance(e, dict) and e.get("gameid") == gameid]
    if len(hits) > 1:
        raise FaugusWriteError(f"Faugus entry '{gameid}' appears more than once")
    return hits[0] if hits else None


def entry_identity(games_json: Path, gameid: str) -> dict | None:
    return parse_entry_identity(games_json.read_text(), gameid)


def parse_launch_args(text: str, gameid: str) -> str | None:
    entry = parse_entry_identity(text, gameid)
    return None if entry is None else (entry.get("launch_arguments") or "")


def read_launch_args(games_json: Path, gameid: str) -> str | None:
    return parse_launch_args(games_json.read_text(), gameid)



def _string_spans(text: str):
    """Yield (start, end, decoded) for JSON string tokens, ignoring braces in strings."""
    i, n = 0, len(text)
    decoder = json.JSONDecoder()
    while i < n:
        if text[i] == '"':
            try:
                value, end = decoder.raw_decode(text, i)
            except json.JSONDecodeError:
                return
            yield i, end, value
            i = end
        else:
            i += 1


def _object_containing(text: str, pos: int) -> tuple[int, int]:
    """(open brace, close brace) of the innermost object containing `pos`."""
    chars = list(text)
    in_string = False
    escape = False
    stack: list[int] = []
    for i, c in enumerate(chars[:pos]):
        if in_string:
            if escape:
                escape = False
            elif c == "\\":
                escape = True
            elif c == '"':
                in_string = False
            continue
        if c == '"':
            in_string = True
        elif c == "{":
            stack.append(i)
        elif c == "}":
            if stack:
                stack.pop()
    if not stack:
        raise FaugusWriteError("cannot locate the game's JSON object")
    start = stack[-1]
    depth, in_string, escape = 0, False, False
    for i in range(start, len(text)):
        c = text[i]
        if in_string:
            if escape:
                escape = False
            elif c == "\\":
                escape = True
            elif c == '"':
                in_string = False
            continue
        if c == '"':
            in_string = True
        elif c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                return start, i
    raise FaugusWriteError("unterminated game object")


def _game_value_span(text: str, gameid: str) -> tuple[int, int, int]:
    """(key start, value start, value end) for the object whose gameid equals `gameid`."""
    hits = []
    decoder = json.JSONDecoder()
    for m in re.finditer(r'"gameid"\s*:\s*', text):
        try:
            value, end = decoder.raw_decode(text, m.end())
        except json.JSONDecodeError:
            continue
        if value == gameid:
            hits.append((m.start(), m.end(), end))
    if not hits:
        raise FaugusWriteError(f"Faugus entry '{gameid}' not found")
    if len(hits) > 1:
        raise FaugusWriteError(f"Faugus entry '{gameid}' appears more than once")
    return hits[0]


def edit_launch_args(text: str, gameid: str, value: str) -> str:
    """Edit only the matching entry's launch_arguments, preserving all other bytes."""
    before = _load_games(text)
    key_start, _, _ = _game_value_span(text, gameid)
    obj_start, obj_end = _object_containing(text, key_start)
    obj = text[obj_start:obj_end + 1]
    rel_hits = list(re.finditer(r'"launch_arguments"\s*:\s*', obj))
    decoder = json.JSONDecoder()
    if len(rel_hits) > 1:
        raise FaugusWriteError(f"Faugus entry '{gameid}' has more than one launch_arguments")
    if rel_hits:
        m = rel_hits[0]
        try:
            _, vend = decoder.raw_decode(obj, m.end())
        except json.JSONDecodeError:
            raise FaugusWriteError(f"Faugus entry '{gameid}' has unreadable launch_arguments") from None
        new_obj = obj[:m.end()] + json.dumps(value) + obj[vend:]
    elif "\n" not in obj:
        # Compact JSON has no line to insert on; keep the rest of the object byte-identical.
        close = obj_end - obj_start
        content = obj[:close]
        stripped = content.rstrip(" \t")
        trailing = content[len(stripped):]
        members = bool(stripped[1:].strip())
        comma = "," if members else ""
        new_obj = stripped + comma + f'"launch_arguments": {json.dumps(value)}' + trailing + obj[close:]
    else:
        close = obj_end - obj_start
        prefix = obj[:close]
        line_start = prefix.rfind("\n", 0, close) + 1
        close_indent = prefix[line_start:]
        field_indent = close_indent + "    "
        head = prefix.rstrip()
        tail = prefix[len(head):]
        comma = "," if head and not head.endswith(("{", ",")) else ""
        new_obj = (head + comma + "\n" + field_indent
                   + f'"launch_arguments": {json.dumps(value)}' + tail + obj[close:])
    new_text = text[:obj_start] + new_obj + text[obj_end + 1:]

    after = _load_games(new_text)
    if len(after) != len(before):
        raise FaugusWriteError("editing one Faugus entry changed the entry count")
    for old, new in zip(before, after):
        if old.get("gameid") == gameid:
            old = {k: v for k, v in old.items() if k != "launch_arguments"}
            new = {k: v for k, v in new.items() if k != "launch_arguments"}
        if old != new:
            raise FaugusWriteError("editing launch_arguments would change another Faugus field")
    return new_text


def write_launch_args(games_json: Path, gameid: str, text: str, backups_dir: Path) -> None:
    raw = games_json.read_text()
    new = edit_launch_args(raw, gameid, text)
    if new == raw:
        return
    backups_dir.mkdir(parents=True, exist_ok=True)
    backup = backups_dir / f"games.json.{now().replace(':', '')}"
    n = 1
    while backup.exists():
        backup = backups_dir / f"games.json.{now().replace(':', '')}.{n}"
        n += 1
    shutil.copy2(games_json, backup)
    atomic_write_bytes(games_json, new.encode("utf-8", errors="surrogateescape"))
