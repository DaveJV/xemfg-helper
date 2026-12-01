"""Write LaunchOptions into Steam's localconfig.vdf. Only while Steam is closed (it rewrites the file on exit)."""
from __future__ import annotations

import shutil
from pathlib import Path

from .. import vdf
from ..fsutil import atomic_write_bytes
from ..state import now

APP_PATH = ("UserLocalConfigStore", "Software", "Valve", "Steam", "apps")


class SteamRunning(RuntimeError):
    pass


class SteamWriteError(RuntimeError):
    pass


def account_id(localconfig: Path) -> str:
    """The numeric Steam account from ``userdata/<id>/config/localconfig.vdf``."""
    try:
        return localconfig.parent.parent.name
    except IndexError:  # pragma: no cover - defensive
        return ""


def _account_from_steamid64(steamid: str) -> str:
    try:
        value = int(steamid)
    except ValueError:
        return ""
    account = value - 76561197960265728
    return str(account) if account > 0 else ""


def current_account(steam_root: Path) -> str:
    """The numeric userdata account Steam marks ``MostRecent`` in ``config/loginusers.vdf``.

    Returns ``""`` when the file is missing, unreadable or does not identify exactly one
    current account; callers must then treat the choice as ambiguous instead of guessing.
    """
    path = steam_root / "config/loginusers.vdf"
    try:
        data = vdf.loads(path.read_text(errors="replace"))
    except (OSError, vdf.VdfError):
        return ""
    users = vdf.get_ci(data, "users") or {}
    hits = []
    for steamid, user in users.items():
        if not isinstance(user, dict):
            continue
        recent = user.get("MostRecent")
        if str(recent).strip().lower() in ("1", "true"):
            account = _account_from_steamid64(str(steamid))
            if account:
                hits.append(account)
    return hits[0] if len(hits) == 1 else ""


def has_app(localconfig: Path, appid: str) -> bool:
    try:
        d = vdf.loads(localconfig.read_text(errors="replace"))
    except (OSError, vdf.VdfError):
        return False
    return vdf.get_ci(d, *APP_PATH, appid) is not None


def parse_launch_options(text: str, appid: str) -> str:
    """One app's LaunchOptions read from a single localconfig.vdf snapshot."""
    d = vdf.loads(text)
    app = vdf.get_ci(d, *APP_PATH, appid)
    if not isinstance(app, dict):
        return ""
    value = vdf.get_ci(app, "LaunchOptions")
    return "" if value is None else str(value)


def read_launch_options(localconfig: Path, appid: str) -> str:
    return parse_launch_options(localconfig.read_text(errors="replace"), appid)


def edit_launch_options(text: str, appid: str, value: str) -> str:
    """Byte-preserving edit of one app's LaunchOptions in localconfig.vdf."""
    try:
        return vdf.edit_value(text, (*APP_PATH, appid), "LaunchOptions", value)
    except vdf.VdfError as e:
        raise SteamWriteError(f"cannot edit LaunchOptions for {appid} without rewriting localconfig.vdf: {e}") from None


def write_launch_options(localconfig: Path, appid: str, value: str, backups_dir: Path) -> None:
    # Decode with surrogateescape so every unrelated byte (including a non-UTF-8 byte in a
    # comment) round-trips exactly. "replace" would rewrite those bytes as U+FFFD.
    text = localconfig.read_bytes().decode("utf-8", errors="surrogateescape")
    new = edit_launch_options(text, appid, value)
    if new == text:
        return
    # parse the result before touching the real file
    try:
        vdf.loads(new)
    except vdf.VdfError as e:
        raise SteamWriteError(f"edited localconfig.vdf is not valid: {e}") from None
    backups_dir.mkdir(parents=True, exist_ok=True)
    backup = backups_dir / f"localconfig.vdf.{now().replace(':', '')}"
    n = 1
    while backup.exists():
        backup = backups_dir / f"localconfig.vdf.{now().replace(':', '')}.{n}"
        n += 1
    shutil.copy2(localconfig, backup)
    atomic_write_bytes(localconfig, new.encode("utf-8", errors="surrogateescape"))
