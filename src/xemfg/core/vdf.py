"""Minimal Valve KeyValues (text VDF) reader/writer.

Keeps key order and case. Lookups through `get_ci` are case-insensitive,
as Steam itself treats keys. The dumper writes Steam's own tab layout.
"""
from __future__ import annotations

from typing import Any

VDict = dict[str, Any]


class VdfError(ValueError):
    pass


def _tokens(text: str):
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        if c in " \t\r\n":
            i += 1
        elif c == "/" and text.startswith("//", i):
            j = text.find("\n", i)
            i = n if j < 0 else j + 1
        elif c in "{}":
            yield c
            i += 1
        elif c == '"':
            j = i + 1
            buf = []
            while j < n and text[j] != '"':
                if text[j] == "\\" and j + 1 < n:
                    nxt = text[j + 1]
                    buf.append({"n": "\n", "t": "\t", "\\": "\\", '"': '"'}.get(nxt, "\\" + nxt))
                    j += 2
                    continue
                buf.append(text[j])
                j += 1
            if j >= n:
                raise VdfError("unterminated string")
            yield ("s", "".join(buf))
            i = j + 1
        elif c == "[":  # conditional like [$WIN32]; skip
            j = text.find("]", i)
            i = n if j < 0 else j + 1
        else:
            j = i
            while j < n and text[j] not in ' \t\r\n{}"':
                j += 1
            yield ("s", text[i:j])
            i = j


def loads(text: str) -> VDict:
    stack: list[VDict] = [{}]
    key: str | None = None
    for tok in _tokens(text):
        if tok == "{":
            if key is None:
                raise VdfError("block without key")
            new: VDict = {}
            stack[-1][key] = new
            stack.append(new)
            key = None
        elif tok == "}":
            if len(stack) == 1:
                raise VdfError("unbalanced }")
            stack.pop()
        else:
            s = tok[1]
            if key is None:
                key = s
            else:
                stack[-1][key] = s
                key = None
    if len(stack) != 1:
        raise VdfError("unbalanced {")
    return stack[0]


def _esc(s: str) -> str:
    return s.replace("\\", "\\\\").replace('"', '\\"')


def dumps(d: VDict, level: int = 0) -> str:
    out = []
    ind = "\t" * level
    for k, v in d.items():
        if isinstance(v, dict):
            out.append(f'{ind}"{_esc(k)}"\n{ind}{{\n{dumps(v, level + 1)}{ind}}}\n')
        else:
            out.append(f'{ind}"{_esc(k)}"\t\t"{_esc(str(v))}"\n')
    return "".join(out)


def get_ci(d: Any, *path: str) -> Any:
    """Case-insensitive nested lookup; None if any step is missing."""
    cur = d
    for p in path:
        if not isinstance(cur, dict):
            return None
        hit = None
        for k in cur:
            if k.lower() == p.lower():
                hit = k
                break
        if hit is None:
            return None
        cur = cur[hit]
    return cur


def ensure_ci(d: VDict, *path: str) -> VDict:
    """Walk/create nested dicts with case-insensitive matching of existing keys."""
    cur = d
    for p in path:
        hit = next((k for k in cur if k.lower() == p.lower()), None)
        if hit is None:
            cur[p] = {}
            hit = p
        if not isinstance(cur[hit], dict):
            cur[hit] = {}
        cur = cur[hit]
    return cur


def _scan(text: str):
    """Yield ('str'|'{'|'}', value, start, end) with exact source spans.

    Unlike `_tokens`, this keeps offsets so a single value can be replaced without
    reserializing the whole file. Conditional keys like ``[$WIN32]`` are skipped.
    """
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        if c in " \t\r\n":
            i += 1
        elif c == "/" and text.startswith("//", i):
            j = text.find("\n", i)
            i = n if j < 0 else j + 1
        elif c in "{}":
            yield c, c, i, i + 1
            i += 1
        elif c == '"':
            start = i
            j = i + 1
            buf = []
            while j < n and text[j] != '"':
                if text[j] == "\\" and j + 1 < n:
                    nxt = text[j + 1]
                    buf.append({"n": "\n", "t": "\t", "\\": "\\", '"': '"'}.get(nxt, "\\" + nxt))
                    j += 2
                    continue
                buf.append(text[j])
                j += 1
            if j >= n:
                raise VdfError("unterminated string")
            yield "str", "".join(buf), start, j + 1
            i = j + 1
        elif c == "[":  # conditional like [$WIN32]; skip
            j = text.find("]", i)
            i = n if j < 0 else j + 1
        else:
            j = i
            while j < n and text[j] not in ' \t\r\n{}"':
                j += 1
            yield "str", text[i:j], i, j
            i = j


def _esc_value(s: str) -> str:
    return s.replace("\\", "\\\\").replace('"', '\\"')


def edit_value(text: str, path: tuple[str, ...], key: str, value: str) -> str:
    """Replace one key's value inside a nested block without rewriting the file.

    `path` is the case-insensitive chain of block keys leading to the block that owns
    `key` (for example ``("UserLocalConfigStore", "Software", "Valve", "Steam", "apps", appid)``).
    An empty `value` removes the key/value pair. Raises `VdfError` when the target block
    or key cannot be identified unambiguously instead of guessing.
    """
    def matches(actual: tuple[str, ...]) -> bool:
        return len(actual) == len(path) and all(a.lower() == b.lower() for a, b in zip(actual, path))

    root = {"path": (), "key": None, "key_start": 0}
    frames: list[dict] = [root]
    targets: list[dict] = []
    blocks: list[dict] = []
    hits: list[tuple[int, int, int]] = []
    for kind, val, start, end in _scan(text):
        if kind == "str":
            frame = frames[-1]
            if frame["key"] is None:
                frame["key"] = val
                frame["key_start"] = start
            else:
                if matches(frame["path"]) and frame["key"].lower() == key.lower():
                    hits.append((start, end, frame["key_start"]))
                frame["key"] = None
        elif kind == "{":
            frame = frames[-1]
            if frame["key"] is None:
                raise VdfError("block without key")
            frames.append({"path": frame["path"] + (frame["key"],), "key": None,
                           "key_start": 0, "open": start})
            frame["key"] = None
        else:  # }
            if len(frames) == 1:
                raise VdfError("unbalanced }")
            frame = frames.pop()
            frame["close"] = (start, end)
            if matches(frame["path"]):
                targets.append(frame)
            blocks.append(frame)
    if len(frames) != 1:
        raise VdfError("unbalanced {")
    if len(targets) > 1:
        raise VdfError(f"block {'/'.join(path)} appears more than once")
    if len(hits) > 1:
        raise VdfError(f"{key!r} appears more than once in {'/'.join(path)}")

    quoted = f'"{_esc_value(value)}"'
    if targets:
        target = targets[0]
        span = hits[0] if hits else None
        if span is not None:
            vstart, vend, kstart = span
            if value:
                return text[:vstart] + quoted + text[vend:]
            line_start = text.rfind("\n", 0, kstart) + 1
            line_end = text.find("\n", vend)
            line_end = len(text) if line_end < 0 else line_end + 1
            tail = text[vend:line_end].rstrip("\r\n")
            if tail.strip() and not tail.lstrip().startswith("//"):
                raise VdfError(f"{key!r} shares a line with another value; refusing to remove it")
            return text[:line_start] + text[line_end:]
        if not value:
            return text
        close_start = target["close"][0]
        line_start = text.rfind("\n", 0, close_start) + 1
        indent = text[line_start:close_start]
        if indent.strip():
            indent = "\t" * (indent.count("\t") + 1)
        else:
            indent += "\t"
        insertion = f'{indent}"{key}"\t\t{quoted}\n'
        return text[:line_start] + insertion + text[line_start:]

    if not value:
        raise VdfError(f"block {'/'.join(path)} not found")
    # Create the missing trailing block(s) inside the deepest existing ancestor.
    def is_prefix(actual: tuple[str, ...]) -> bool:
        return len(actual) < len(path) and all(a.lower() == b.lower() for a, b in zip(actual, path))

    anc = next((f for f in sorted((b for b in blocks if is_prefix(b["path"])),
                                 key=lambda f: len(f["path"]), reverse=True)), None)
    if anc is None:
        raise VdfError(f"block {'/'.join(path)} and its parent block were not found")
    close_start = anc["close"][0]
    line_start = text.rfind("\n", 0, close_start) + 1
    base_indent = text[line_start:close_start]
    base_indent = base_indent + "\t" if not base_indent.strip() else "\t" * (base_indent.count("\t") + 1)
    remaining = path[len(anc["path"]):]
    indent = base_indent
    body = f'{base_indent}{"\t" * len(remaining)}"{key}"\t\t{quoted}\n'
    for i in range(len(remaining)):
        ind = base_indent + "\t" * i
        body = f'{ind}"{remaining[i]}"\n{ind}{{\n{body}{ind}}}\n'
    return text[:line_start] + body + text[line_start:]
