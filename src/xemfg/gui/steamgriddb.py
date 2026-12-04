"""Optional SteamGridDB artwork: explicit, authenticated, bounded and local-first.

Official API v2 documentation (checked 2026-12-01): https://www.steamgriddb.com/api/v2
The documented base URL is ``https://www.steamgriddb.com/api/v2`` and authentication is the
``Authorization: Bearer <key>`` header. Keys are generated at
https://www.steamgriddb.com/profile/preferences; the service terms are at
https://www.steamgriddb.com/terms.

Rules kept by this module:

* Network is used only from an explicit user action (validate, search, choose one image, or the
  opted-in "fetch missing" action). Scanning the library never opens a socket.
* API requests carry the key only to ``www.steamgriddb.com`` over HTTPS. Redirects are refused, so
  the key cannot follow a redirect. Image downloads go to SteamGridDB's CDN without any
  Authorization header.
* Timeouts, response sizes, image sizes and the local cache are bounded. Image bytes and URLs are
  validated before use. 401, 403, 404, 429 and server failures have explicit, key-free messages.
* The key is never written to the cache or state file, never logged, and never included in an
  exception message. On Windows it is stored in Credential Manager; when that is unavailable the
  UI says the key is session-only instead of writing plaintext.
* SteamGridDB exposes no reliable "official publisher artwork" flag for grids, so results are
  labelled as SteamGridDB artwork, never as official. Local Steam cache art always wins unless the
  user explicitly replaces it.
"""
from __future__ import annotations

import ctypes
import hashlib
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

from .contracts import SgdbArtwork, SgdbGame, SgdbStatus

API_BASE = "https://www.steamgriddb.com/api/v2"
API_HOST = "www.steamgriddb.com"
KEY_PAGE = "https://www.steamgriddb.com/profile/preferences"
TERMS_PAGE = "https://www.steamgriddb.com/terms"
CDN_HOSTS = frozenset({"cdn2.steamgriddb.com", "cdn.steamgriddb.com"})

TIMEOUT_SECONDS = 8.0
MAX_JSON_BYTES = 512 * 1024
MAX_IMAGE_BYTES = 8 * 1024 * 1024
MAX_IMAGE_PIXELS = 20_000_000
MAX_IMAGE_EDGE = 8192
MAX_CACHE_FILES = 256
MAX_CACHE_BYTES = 128 * 1024 * 1024
MAX_STATE_BYTES = 512 * 1024
MAX_SEARCH_RESULTS = 20
MAX_CANDIDATES = 20
MAX_FETCH_GAMES = 12
IMAGE_MIMES = {"image/png": ".png", "image/jpeg": ".jpg", "image/webp": ".webp"}
ART_KINDS = ("portrait", "header")
CREDENTIAL_TARGET = "XeMFG.Helper/SteamGridDB"
_MIME_QUERY = "image/png,image/jpeg,image/webp"
_DIMENSIONS = {"portrait": "600x900", "header": "460x215"}


class SgdbError(Exception):
    """A failure safe to show: never contains the API key."""

    def __init__(self, kind: str, message: str, status: int | None = None) -> None:
        super().__init__(message)
        self.kind = kind
        self.status = status


@dataclass(frozen=True)
class SgdbResult:
    ok: bool
    message: str
    status: SgdbStatus | None = None
    games: tuple[SgdbGame, ...] = ()
    artwork: tuple[SgdbArtwork, ...] = ()
    game_key: str = ""
    kind: str = ""
    changed: bool = False
    transient: bool = False  # a retryable network/server failure, not a rejected key


@dataclass(frozen=True)
class SgdbGameRef:
    """One library game offered to the explicit fetch action. No paths leave the machine."""

    key: str
    title: str
    steam_appid: str = ""
    has_portrait: bool = False
    has_header: bool = False


# ---------------------------------------------------------------- credential storage


class MemoryCredentialStore:
    """Session-only key. Clearly labelled; nothing is written to disk."""

    label = "Session only: not saved to disk"

    def __init__(self) -> None:
        self._secret: str | None = None

    def get(self) -> str | None:
        return self._secret

    def set(self, secret: str) -> bool:
        self._secret = secret
        return True

    def delete(self) -> None:
        self._secret = None

    def has(self) -> bool:
        return bool(self._secret)


class _CredentialW(ctypes.Structure):
    pass


if sys.platform == "win32":  # pragma: no cover - exercised only on Windows
    class _FileTime(ctypes.Structure):
        _fields_ = [("dwLowDateTime", ctypes.c_uint32), ("dwHighDateTime", ctypes.c_uint32)]

    _CredentialW._fields_ = [
        ("Flags", ctypes.c_uint32),
        ("Type", ctypes.c_uint32),
        ("TargetName", ctypes.c_wchar_p),
        ("Comment", ctypes.c_wchar_p),
        ("LastWritten", _FileTime),
        ("CredentialBlobSize", ctypes.c_uint32),
        ("CredentialBlob", ctypes.c_void_p),
        ("Persist", ctypes.c_uint32),
        ("AttributeCount", ctypes.c_uint32),
        ("Attributes", ctypes.c_void_p),
        ("TargetAlias", ctypes.c_wchar_p),
        ("UserName", ctypes.c_wchar_p),
    ]


class WindowsCredentialStore:
    """Credential Manager entry via advapi32, with no third-party dependency."""

    label = "Windows Credential Manager"
    CRED_TYPE_GENERIC = 1
    CRED_PERSIST_LOCAL_MACHINE = 2

    def __init__(self, target: str = CREDENTIAL_TARGET) -> None:
        if sys.platform != "win32":
            raise OSError("Windows Credential Manager is unavailable")
        self.target = target

    @staticmethod
    def _api():
        import ctypes.wintypes as wintypes

        advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
        advapi32.CredReadW.argtypes = [ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_uint32,
                                       ctypes.POINTER(ctypes.POINTER(_CredentialW))]
        advapi32.CredReadW.restype = wintypes.BOOL
        advapi32.CredWriteW.argtypes = [ctypes.POINTER(_CredentialW), ctypes.c_uint32]
        advapi32.CredWriteW.restype = wintypes.BOOL
        advapi32.CredDeleteW.argtypes = [ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_uint32]
        advapi32.CredDeleteW.restype = wintypes.BOOL
        advapi32.CredFree.argtypes = [ctypes.c_void_p]
        advapi32.CredFree.restype = None
        return advapi32

    def get(self) -> str | None:
        advapi32 = self._api()
        pointer = ctypes.POINTER(_CredentialW)()
        if not advapi32.CredReadW(self.target, self.CRED_TYPE_GENERIC, 0, ctypes.byref(pointer)):
            return None
        try:
            credential = pointer.contents
            size = int(credential.CredentialBlobSize)
            if not size or not credential.CredentialBlob:
                return None
            raw = ctypes.string_at(credential.CredentialBlob, size)
            try:
                return raw.decode("utf-16-le")
            finally:
                raw = b""
        finally:
            advapi32.CredFree(pointer)

    def set(self, secret: str) -> bool:
        payload = secret.encode("utf-16-le")
        blob = (ctypes.c_ubyte * len(payload)).from_buffer_copy(payload)
        credential = _CredentialW()
        credential.Type = self.CRED_TYPE_GENERIC
        credential.TargetName = self.target
        credential.Comment = "SteamGridDB API key for XeMFG Helper"
        credential.CredentialBlobSize = len(payload)
        credential.CredentialBlob = ctypes.cast(blob, ctypes.c_void_p)
        credential.Persist = self.CRED_PERSIST_LOCAL_MACHINE
        credential.UserName = "SteamGridDB"
        ok = bool(self._api().CredWriteW(ctypes.byref(credential), 0))
        payload = b""
        return ok

    def delete(self) -> None:
        try:
            self._api().CredDeleteW(self.target, self.CRED_TYPE_GENERIC, 0)
        except (OSError, AttributeError):
            pass

    def has(self) -> bool:
        return self.get() is not None


class SafeCredentialStore:
    """Prefer Credential Manager; fall back to a visibly session-only key, never a plaintext file."""

    def __init__(self, preferred=None) -> None:
        self._store = preferred
        disabled = os.environ.get("XEMFG_DISABLE_OS_CREDENTIALS") == "1"
        if self._store is None and sys.platform == "win32" and not disabled:
            try:
                self._store = WindowsCredentialStore()
            except (OSError, AttributeError):
                self._store = None
        self._memory = MemoryCredentialStore()
        self._fell_back = self._store is None

    @property
    def label(self) -> str:
        return self._store.label if self._store is not None and not self._fell_back else self._memory.label

    @property
    def persistent(self) -> bool:
        return self._store is not None and not self._fell_back

    def get(self) -> str | None:
        if self._fell_back:
            return self._memory.get()
        try:
            return self._store.get()
        except (OSError, AttributeError):
            self._fell_back = True
            return self._memory.get()

    def set(self, secret: str) -> bool:
        if not self._fell_back:
            try:
                if self._store.set(secret):
                    return True
            except (OSError, AttributeError):
                pass
            self._fell_back = True
        return self._memory.set(secret)

    def delete(self) -> None:
        if self._store is not None:
            try:
                self._store.delete()
            except (OSError, AttributeError):
                pass
        self._memory.delete()

    def has(self) -> bool:
        return bool(self.get())


# ---------------------------------------------------------------- state and cache


def _atomic_write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    temporary.write_bytes(data)
    os.replace(temporary, path)


class StateStore:
    """Non-secret preferences: opt-in, manual matches and chosen/cached artwork URLs.

    The API key is deliberately absent from this schema. A malformed or oversized file is ignored.
    """

    VERSION = 1

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.opt_in = False
        self.matches: dict[str, dict] = {}
        self.choices: dict[str, dict[str, dict]] = {}
        self.auto: dict[str, dict[str, dict]] = {}
        self._load()

    def _load(self) -> None:
        try:
            if not self.path.is_file() or self.path.stat().st_size > MAX_STATE_BYTES:
                return
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError, UnicodeError):
            return
        if not isinstance(data, dict) or data.get("version") != self.VERSION:
            return
        self.opt_in = data.get("opt_in") is True
        self.matches = self._mapping(data.get("matches"), self._match)
        self.choices = self._mapping(data.get("choices"), self._art_map)
        self.auto = self._mapping(data.get("auto"), self._art_map)

    @staticmethod
    def _mapping(value, validator) -> dict:
        if not isinstance(value, dict):
            return {}
        result = {}
        for key, item in list(value.items())[:500]:
            if isinstance(key, str) and 0 < len(key) <= 300:
                checked = validator(item)
                if checked is not None:
                    result[key] = checked
        return result

    @staticmethod
    def _match(item):
        if not isinstance(item, dict):
            return None
        game_id = item.get("id")
        name = item.get("name")
        if type(game_id) is not int or game_id <= 0 or not isinstance(name, str) or len(name) > 200:
            return None
        return {"id": game_id, "name": name}

    @staticmethod
    def _art_map(item):
        if not isinstance(item, dict):
            return None
        result = {}
        for kind in ART_KINDS:
            art = item.get(kind)
            if not isinstance(art, dict):
                continue
            url = art.get("url")
            art_id = art.get("id")
            if isinstance(url, str) and len(url) <= 2048 and (art_id is None or type(art_id) is int):
                result[kind] = {"url": url, "id": art_id}
        return result or None

    def save(self) -> None:
        data = {
            "version": self.VERSION,
            "opt_in": self.opt_in,
            "matches": self.matches,
            "choices": self.choices,
            "auto": self.auto,
        }
        encoded = json.dumps(data, ensure_ascii=True, separators=(",", ":")).encode("ascii")
        if len(encoded) > MAX_STATE_BYTES:
            raise SgdbError("state", "The local SteamGridDB state is too large to save.")
        _atomic_write(self.path, encoded)

    def match(self, game_key: str):
        entry = self.matches.get(game_key)
        return (entry["id"], entry["name"]) if entry else (None, "")

    def set_match(self, game_key: str, game_id: int, name: str) -> None:
        previous = self.matches.get(game_key)
        self.matches[game_key] = {"id": int(game_id), "name": str(name)[:200]}
        if previous is None or previous.get("id") != int(game_id):
            self.choices.pop(game_key, None)
            self.auto.pop(game_key, None)
        self.save()

    def clear_key(self, game_key: str) -> None:
        self.matches.pop(game_key, None)
        self.choices.pop(game_key, None)
        self.auto.pop(game_key, None)
        self.save()


class ArtworkCache:
    """Content-addressed image cache with count and byte limits. Holds no credential."""

    def __init__(self, root: Path, *, max_files: int = MAX_CACHE_FILES,
                 max_bytes: int = MAX_CACHE_BYTES) -> None:
        self.root = Path(root)
        self.max_files = max_files
        self.max_bytes = max_bytes

    def path_for(self, url: str) -> Path | None:
        if not url:
            return None
        try:
            for path in self._files():
                if path.name.startswith(hashlib.sha256(url.encode("utf-8")).hexdigest()):
                    if 0 < path.stat().st_size <= MAX_IMAGE_BYTES:
                        return path
        except OSError:
            return None
        return None

    def put(self, url: str, data: bytes, extension: str) -> Path:
        digest = hashlib.sha256(url.encode("utf-8")).hexdigest()
        path = self.root / f"{digest}{extension}"
        _atomic_write(path, data)
        self.prune(keep=path)
        return path

    def _files(self) -> list[Path]:
        try:
            return [p for p in self.root.iterdir() if p.is_file() and p.suffix in (".png", ".jpg", ".webp")]
        except OSError:
            return []

    def count(self) -> int:
        return len(self._files())

    def prune(self, keep: Path | None = None) -> None:
        files = []
        for path in self._files():
            try:
                stat = path.stat()
            except OSError:
                continue
            files.append((stat.st_mtime_ns, stat.st_size, path))
        files.sort()
        total = sum(size for _, size, _ in files)
        removable = [entry for entry in files if entry[2] != keep]
        kept = len(files)
        while removable and (kept > self.max_files or total > self.max_bytes):
            _, size, path = removable.pop(0)
            try:
                path.unlink()
            except OSError:
                continue
            kept -= 1
            total -= size


# ---------------------------------------------------------------- HTTP


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise SgdbError("redirect", "SteamGridDB returned a redirect; it was refused.", code)


def _opener() -> urllib.request.OpenerDirector:
    # No proxies and no redirects: the key only ever reaches the documented API host directly.
    return urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())


def _read_limited(response, limit: int) -> bytes:
    chunks = []
    total = 0
    while True:
        chunk = response.read(min(65536, limit - total + 1))
        if not chunk:
            break
        chunks.append(chunk)
        total += len(chunk)
        if total > limit:
            raise SgdbError("too_large", "SteamGridDB returned more data than this app accepts.")
    return b"".join(chunks)


def _api_url(path: str, query: dict | None = None) -> str:
    if not path.startswith("/") or "//" in path or ":" in path.split("/", 2)[1]:
        raise SgdbError("invalid", "Refusing an invalid SteamGridDB API path.")
    url = API_BASE + path
    if query:
        url += "?" + urllib.parse.urlencode(query, doseq=True)
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme != "https" or parsed.hostname != API_HOST or parsed.port not in (None, 443):
        raise SgdbError("invalid", "Refusing a request outside the documented SteamGridDB API.")
    return url


def _validate_key_format(key: str) -> str:
    key = str(key or "").strip()
    if not key:
        raise SgdbError("no_key", "Enter a SteamGridDB API key first.")
    if len(key) > 256 or any(not c.isprintable() or c.isspace() for c in key):
        raise SgdbError("invalid_key", "That does not look like a SteamGridDB API key.")
    try:
        key.encode("ascii")
    except UnicodeEncodeError:
        raise SgdbError("invalid_key", "SteamGridDB API keys use ASCII characters only.") from None
    return key


def validate_image_url(url: str) -> str:
    """Only SteamGridDB's HTTPS CDN is accepted; userinfo, ports and fragments are refused."""
    try:
        parsed = urllib.parse.urlsplit(str(url or ""))
    except ValueError:
        raise SgdbError("invalid_url", "The artwork URL is not valid.") from None
    if (parsed.scheme != "https" or parsed.hostname not in CDN_HOSTS or parsed.port not in (None, 443)
            or parsed.username or parsed.password):
        raise SgdbError("invalid_url", "The artwork URL is not on SteamGridDB's image CDN.")
    return urllib.parse.urlunsplit(("https", parsed.hostname, parsed.path, parsed.query, ""))


def _image_size(data: bytes) -> tuple[int, int] | None:
    if data.startswith(b"\x89PNG\r\n\x1a\n") and len(data) >= 24 and data[12:16] == b"IHDR":
        return int.from_bytes(data[16:20], "big"), int.from_bytes(data[20:24], "big")
    if data.startswith(b"\xff\xd8"):
        i = 2
        while i + 9 < len(data):
            if data[i] != 0xFF:
                i += 1
                continue
            marker = data[i + 1]
            if marker in (0xD8, 0xD9):
                i += 2
                continue
            length = int.from_bytes(data[i + 2:i + 4], "big")
            if length < 2:
                return None
            if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
                if i + 9 <= len(data):
                    return int.from_bytes(data[i + 7:i + 9], "big"), int.from_bytes(data[i + 5:i + 7], "big")
                return None
            i += 2 + length
        return None
    if data.startswith(b"RIFF") and data[8:12] == b"WEBP" and len(data) >= 30:
        chunk = data[12:16]
        if chunk == b"VP8 " and data[23:26] == b"\x9d\x01\x2a":
            return (int.from_bytes(data[26:28], "little") & 0x3FFF,
                    int.from_bytes(data[28:30], "little") & 0x3FFF)
        if chunk == b"VP8L" and data[20:21] == b"\x2f":
            bits = int.from_bytes(data[21:25], "little")
            return (bits & 0x3FFF) + 1, ((bits >> 14) & 0x3FFF) + 1
        if chunk == b"VP8X":
            return (int.from_bytes(data[24:27], "little") + 1,
                    int.from_bytes(data[27:30], "little") + 1)
    return None


def validate_image(data: bytes, content_type: str = "") -> str:
    """Return the safe extension or raise. Dimensions, magic bytes, MIME and size are checked."""
    if not data or len(data) < 64:
        raise SgdbError("bad_image", "SteamGridDB returned an empty or truncated image.")
    if len(data) > MAX_IMAGE_BYTES:
        raise SgdbError("too_large", "The artwork image is larger than this app accepts.")
    declared = (content_type or "").split(";", 1)[0].strip().lower()
    if declared and declared not in IMAGE_MIMES:
        raise SgdbError("bad_image", "SteamGridDB returned a file that is not a supported image.")
    size = _image_size(data)
    if size is None:
        raise SgdbError("bad_image", "SteamGridDB returned an image this app cannot verify.")
    width, height = size
    if (width < 16 or height < 16 or width > MAX_IMAGE_EDGE or height > MAX_IMAGE_EDGE
            or width * height > MAX_IMAGE_PIXELS):
        raise SgdbError("bad_image", "The artwork image dimensions are outside the accepted range.")
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if data.startswith(b"\xff\xd8"):
        return ".jpg"
    if data.startswith(b"RIFF") and data[8:12] == b"WEBP":
        return ".webp"
    raise SgdbError("bad_image", "SteamGridDB returned an unsupported image format.")


def _status_error(status: int) -> SgdbError:
    if status == 401:
        return SgdbError("auth", "SteamGridDB rejected the API key (401). Check the key and try again.", 401)
    if status == 403:
        return SgdbError("forbidden", "SteamGridDB does not allow this key to use that endpoint (403).", 403)
    if status == 404:
        return SgdbError("not_found", "SteamGridDB has no game or artwork for that request (404).", 404)
    if status == 429:
        return SgdbError("rate_limit", "SteamGridDB's rate limit was reached (429). Try again later.", 429)
    if 500 <= status <= 599:
        return SgdbError("server", f"SteamGridDB is unavailable right now ({status}).", status)
    return SgdbError("http", f"SteamGridDB refused the request ({status}).", status)


class SteamGridDBClient:
    """The documented API surface used here. All calls are explicit and bounded."""

    def __init__(self, opener=None, timeout: float = TIMEOUT_SECONDS) -> None:
        self._opener = opener or _opener()
        self._timeout = timeout

    def _json(self, path: str, key: str, query: dict | None = None) -> dict:
        key = _validate_key_format(key)
        request = urllib.request.Request(
            _api_url(path, query),
            headers={"Authorization": f"Bearer {key}", "Accept": "application/json",
                     "User-Agent": "XeMFG-Helper"})
        try:
            with self._opener.open(request, timeout=self._timeout) as response:
                status = getattr(response, "status", 200)
                if status != 200:
                    raise _status_error(status)
                raw = _read_limited(response, MAX_JSON_BYTES)
        except SgdbError:
            raise
        except urllib.error.HTTPError as exc:
            raise _status_error(int(exc.code)) from None
        except urllib.error.URLError as exc:
            reason = getattr(exc, "reason", None)
            if isinstance(reason, TimeoutError) or "timed out" in str(reason).lower():
                raise SgdbError("timeout", "SteamGridDB did not answer in time.") from None
            raise SgdbError("network", "Cannot reach SteamGridDB. Local artwork still works.") from None
        except (TimeoutError, OSError, ValueError):
            raise SgdbError("network", "Cannot reach SteamGridDB. Local artwork still works.") from None
        try:
            data = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeError):
            raise SgdbError("bad_response", "SteamGridDB returned a response this app cannot read.") from None
        if not isinstance(data, dict):
            raise SgdbError("bad_response", "SteamGridDB returned a response this app cannot read.")
        if data.get("success") is not True:
            errors = data.get("errors")
            detail = ", ".join(str(e) for e in errors[:3]) if isinstance(errors, list) else ""
            raise SgdbError("api", "SteamGridDB rejected the request." + (f" {detail}" if detail else ""))
        return data

    def validate_key(self, key: str) -> str:
        """A documented game lookup; 200 means the bearer token is accepted."""
        try:
            self._json("/games/id/1", key)
        except SgdbError as exc:
            if exc.status == 404:  # the test record is absent but the key was accepted
                return "The key is valid."
            raise
        return "The key is valid."

    def search(self, key: str, term: str) -> tuple[SgdbGame, ...]:
        term = str(term or "").strip()
        if not term:
            raise SgdbError("no_term", "Type a game name to search.")
        if len(term) > 80:
            raise SgdbError("no_term", "That search text is too long.")
        data = self._json("/search/autocomplete/" + urllib.parse.quote(term, safe=""), key)
        rows = data.get("data") if isinstance(data.get("data"), list) else []
        games = []
        seen = set()
        for row in rows[:MAX_SEARCH_RESULTS]:
            if not isinstance(row, dict):
                continue
            game_id = row.get("id")
            name = row.get("name")
            if type(game_id) is not int or game_id <= 0 or not isinstance(name, str) or not name.strip():
                continue
            if game_id in seen:
                continue
            seen.add(game_id)
            games.append(SgdbGame(game_id, name.strip()[:200], row.get("verified") is True))
        return tuple(games)

    def game_by_steam_appid(self, key: str, appid: str) -> tuple[int, str] | None:
        appid = str(appid or "").strip()
        if not appid.isdigit() or len(appid) > 20:
            return None
        try:
            data = self._json("/games/steam/" + urllib.parse.quote(appid, safe=""), key)
        except SgdbError as exc:
            if exc.status == 404:
                return None
            raise
        game = data.get("data")
        if not isinstance(game, dict):
            return None
        game_id, name = game.get("id"), game.get("name")
        if type(game_id) is not int or game_id <= 0 or not isinstance(name, str) or not name.strip():
            return None
        return game_id, name.strip()[:200]

    def candidates(self, key: str, game_id: int, kind: str) -> tuple[SgdbArtwork, ...]:
        if kind not in ART_KINDS or type(game_id) is not int or game_id <= 0:
            raise SgdbError("invalid", "That artwork request is not valid.")
        query = {"dimensions": _DIMENSIONS[kind], "types": "static", "mimes": _MIME_QUERY,
                 "nsfw": "false", "humor": "false", "epilepsy": "false", "limit": MAX_CANDIDATES}
        data = self._json(f"/grids/game/{game_id}", key, query)
        rows = data.get("data") if isinstance(data.get("data"), list) else []
        found = []
        seen = set()
        for row in rows[:MAX_CANDIDATES]:
            if not isinstance(row, dict):
                continue
            url = row.get("url")
            art_id = row.get("id")
            tags = row.get("tags")
            styles = row.get("style")
            if tags and any(str(t).lower() in ("nsfw", "humor", "epilepsy") for t in tags):
                continue
            if style_is_unlisted(styles):
                continue
            if type(art_id) is not int or art_id <= 0 or not isinstance(url, str):
                continue
            try:
                safe = validate_image_url(url)
            except SgdbError:
                continue
            if safe in seen:
                continue
            seen.add(safe)
            try:
                score = float(row.get("score") or 0)
            except (TypeError, ValueError):
                score = 0.0
            thumb = row.get("thumb") if isinstance(row.get("thumb"), str) else ""
            try:
                thumb = validate_image_url(thumb) if thumb else ""
            except SgdbError:
                thumb = ""
            found.append(SgdbArtwork(art_id, kind, safe, thumb, score,
                                     str(styles) if isinstance(styles, str) else ""))
        return tuple(found)

    def download(self, url: str) -> tuple[bytes, str]:
        """Fetch one image without credentials or redirects; return bytes and a safe extension."""
        safe = validate_image_url(url)
        request = urllib.request.Request(safe, headers={"Accept": "image/png,image/jpeg,image/webp",
                                                        "User-Agent": "XeMFG-Helper"})
        try:
            with self._opener.open(request, timeout=self._timeout) as response:
                status = getattr(response, "status", 200)
                if status != 200:
                    raise _status_error(status)
                declared = response.headers.get("Content-Type", "")
                length = response.headers.get("Content-Length")
                if length and length.isdigit() and int(length) > MAX_IMAGE_BYTES:
                    raise SgdbError("too_large", "The artwork image is larger than this app accepts.")
                data = _read_limited(response, MAX_IMAGE_BYTES)
        except SgdbError:
            raise
        except urllib.error.HTTPError as exc:
            raise _status_error(int(exc.code)) from None
        except (urllib.error.URLError, TimeoutError, OSError):
            raise SgdbError("network", "Cannot download that artwork. Local artwork still works.") from None
        return data, validate_image(data, declared)


def style_is_unlisted(style) -> bool:
    """The API exposes no reliable official-art flag for grids; unknown styles are not trusted."""
    return style not in (None, "", "alternate", "blurred", "white_logo", "material", "no_logo")


# ---------------------------------------------------------------- service


class SteamGridDBService:
    """State, cache and explicit actions used by the worker-owned bridge."""

    def __init__(self, state_path: Path, cache_root: Path, client=None,
                 credentials=None) -> None:
        self.state = StateStore(Path(state_path))
        self.cache = ArtworkCache(Path(cache_root))
        self.client = client or SteamGridDBClient()
        self.credentials = credentials or SafeCredentialStore()

    # ---------------------------------------------------------------- local status

    def status(self) -> SgdbStatus:
        try:
            key_present = bool(self.credentials.get())
        except Exception:  # a broken OS store must not break the games page
            key_present = False
        return SgdbStatus(
            configured=key_present,
            key_present=key_present,
            storage=self.credentials.label,
            opt_in=self.state.opt_in,
            matched=len(self.state.matches),
            cached=self.cache.count(),
            summary=("SteamGridDB key present. " if key_present else "No SteamGridDB key. ") + self.credentials.label,
        )

    def _key(self) -> str:
        key = self.credentials.get()
        if not key:
            raise SgdbError("no_key", "Add and save a SteamGridDB API key in Settings first.")
        return key

    def _result(self, message: str, **kwargs) -> SgdbResult:
        return SgdbResult(True, message, status=self.status(), **kwargs)

    def _failure(self, exc: Exception) -> SgdbResult:
        message = str(exc) if isinstance(exc, SgdbError) else "SteamGridDB is unavailable right now."
        transient = isinstance(exc, SgdbError) and exc.kind in (
            "network", "timeout", "server", "rate_limit", "redirect", "bad_response")
        return SgdbResult(False, message, status=self.status(), transient=transient)

    # ---------------------------------------------------------------- credentials

    def save_key(self, key: str) -> SgdbResult:
        try:
            clean = _validate_key_format(key)
            stored = self.credentials.set(clean)
        except SgdbError as exc:
            return self._failure(exc)
        except Exception:
            stored = False
        label = self.credentials.label
        if stored:
            return self._result(f"Key saved. {label}. Use Validate key to check it with SteamGridDB.")
        return self._result("Key kept for this session only (secure storage was unavailable).", )

    def accept_key(self, key: str) -> SgdbResult:
        """Validate a newly entered key, then store it only when SteamGridDB accepts it.

        A working saved credential is never replaced by an unverified key: every failure path
        leaves the existing credential untouched. Network/server failures are marked transient so
        the UI can offer Retry instead of calling the key invalid.
        """
        try:
            clean = _validate_key_format(key)
        except SgdbError as exc:
            return self._failure(exc)
        try:
            message = self.client.validate_key(clean)
        except SgdbError as exc:
            return self._failure(exc)
        except Exception:
            return SgdbResult(False, "SteamGridDB is unavailable right now.", status=self.status(),
                              transient=True)
        try:
            stored = self.credentials.set(clean)
        except Exception:
            stored = False
        label = self.credentials.label
        if stored:
            return self._result(f"Valid. {message} Saved to {label}.", changed=True)
        return self._result("Valid, but secure storage was unavailable; kept for this session only.",
                            changed=True)

    def validate_key(self, key: str | None = None) -> SgdbResult:
        try:
            clean = _validate_key_format(key) if key else self._key()
            message = self.client.validate_key(clean)
        except SgdbError as exc:
            return self._failure(exc)
        except Exception:
            return SgdbResult(False, "SteamGridDB is unavailable right now.", status=self.status())
        if key:
            return self._result(message + " Use Save key to store it for later.")
        return self._result(message + " The saved key is valid.")

    def clear_key(self) -> SgdbResult:
        try:
            self.credentials.delete()
        except Exception:
            return SgdbResult(False, "The saved SteamGridDB key could not be removed.",
                              status=self.status())
        return self._result("The saved SteamGridDB key was removed from this computer.")

    def set_opt_in(self, enabled: bool) -> SgdbResult:
        previous = self.state.opt_in
        self.state.opt_in = bool(enabled)
        try:
            self.state.save()
        except (OSError, SgdbError) as exc:
            self.state.opt_in = previous  # an unpersisted consent is not consent
            return self._failure(exc)
        return self._result("Missing-art fetching is enabled; it still runs only when you press the button."
                            if enabled else "Missing-art fetching is disabled. Local Steam art is unchanged.")

    # ---------------------------------------------------------------- match and artwork

    def search(self, term: str) -> SgdbResult:
        try:
            games = self.client.search(self._key(), term)
        except SgdbError as exc:
            return self._failure(exc)
        except Exception:
            return SgdbResult(False, "SteamGridDB is unavailable right now.", status=self.status())
        if not games:
            return self._result("No SteamGridDB game matched that name. Try another search.")
        return self._result(f"{len(games)} SteamGridDB game(s) found. Choose the matching game.", games=games)

    def match(self, game_key: str, game_id: int, name: str) -> SgdbResult:
        try:
            game_key = str(game_key or "")
            if not game_key or type(game_id) is not int or game_id <= 0 or not str(name or "").strip():
                raise SgdbError("invalid", "Choose a SteamGridDB game to match.")
            self.state.set_match(game_key, game_id, name)
        except (OSError, SgdbError) as exc:
            return self._failure(exc)
        return self._result(f"Matched to SteamGridDB: {name}. Artwork is still fetched only on request.",
                            game_key=game_key, changed=True)

    def candidates(self, game_key: str, kind: str) -> SgdbResult:
        try:
            game_id, name = self.state.match(str(game_key or ""))
            if game_id is None:
                raise SgdbError("no_match", "Match this game to a SteamGridDB game first.")
            artwork = self.client.candidates(self._key(), game_id, kind)
        except SgdbError as exc:
            return self._failure(exc)
        except Exception:
            return SgdbResult(False, "SteamGridDB is unavailable right now.", status=self.status())
        if not artwork:
            return self._result(f"No {kind} artwork was listed for {name}.", game_key=game_key, kind=kind)
        return self._result(f"{len(artwork)} {kind} image(s) found for {name}.", artwork=artwork,
                            game_key=game_key, kind=kind)

    def choose_art(self, game_key: str, kind: str, url: str, art_id: int | None = None) -> SgdbResult:
        """Explicit replacement: download one chosen image to the local cache and remember it."""
        try:
            game_key = str(game_key or "")
            if not game_key or kind not in ART_KINDS:
                raise SgdbError("invalid", "Choose a game and an artwork kind first.")
            safe = validate_image_url(url)
            data, extension = self.client.download(safe)
            self.cache.put(safe, data, extension)
            entry = self.state.choices.setdefault(game_key, {})
            entry[kind] = {"url": safe, "id": art_id if type(art_id) is int else None}
            self.state.save()
        except (OSError, SgdbError) as exc:
            return self._failure(exc)
        return self._result(f"Saved the {kind} artwork locally. This replaces the local image for that kind.",
                            game_key=game_key, kind=kind, changed=True)

    def fetch_missing(self, games: Iterable[SgdbGameRef]) -> SgdbResult:
        """Opt-in batch: only missing kinds, at most MAX_FETCH_GAMES games, stops on rate limiting."""
        if not self.state.opt_in:
            return SgdbResult(False, "Enable missing-art fetching in Settings first.", status=self.status())
        try:
            key = self._key()
        except SgdbError as exc:
            return self._failure(exc)
        changed = False
        fetched = skipped = failed = 0
        for ref in list(games)[:MAX_FETCH_GAMES]:
            chosen = self.state.choices.get(ref.key, {})
            auto = self.state.auto.get(ref.key, {})
            missing = []
            for kind, has_local in (("portrait", ref.has_portrait), ("header", ref.has_header)):
                already = bool(chosen.get(kind)) or (
                    auto.get(kind) is not None and self.cache.path_for(auto[kind]["url"]) is not None)
                if not has_local and not already:
                    missing.append(kind)
            if not missing:
                skipped += 1
                continue
            try:
                game_id, _name = self.state.match(ref.key)
                if game_id is None and ref.steam_appid:
                    found = self.client.game_by_steam_appid(key, ref.steam_appid)
                    if found:
                        game_id, name = found
                        self.state.set_match(ref.key, game_id, name)
                if game_id is None:
                    skipped += 1
                    continue
                for kind in missing:
                    rows = self.client.candidates(key, game_id, kind)
                    if not rows:
                        continue
                    chosen = rows[0]
                    data, extension = self.client.download(chosen.url)
                    self.cache.put(chosen.url, data, extension)
                    self.state.auto.setdefault(ref.key, {})[kind] = {"url": chosen.url, "id": chosen.id}
                    self.state.save()
                    changed = True
                    fetched += 1
            except SgdbError as exc:
                if exc.kind in ("rate_limit", "auth", "network", "timeout"):
                    failed += 1
                    message = f"Stopped after {fetched} image(s): {exc}"
                    return SgdbResult(False, message, status=self.status(), changed=changed)
                failed += 1
            except OSError:
                failed += 1
        if not fetched:
            return self._result("No missing artwork was fetched. SteamGridDB matches may still be needed.",
                                changed=False)
        return self._result(f"Fetched {fetched} missing image(s); {skipped} game(s) had local art or no match; "
                            f"{failed} failed.", changed=changed)

    # ---------------------------------------------------------------- local-first resolution

    def resolve_art(self, game_key: str, local_portrait: str | None,
                    local_header: str | None) -> tuple[str | None, str | None]:
        """Manual replacement first, then local Steam art, then art fetched for a missing kind.

        This method never opens a socket; it only returns cached files that still exist.
        """
        chosen = self.state.choices.get(str(game_key), {})
        auto = self.state.auto.get(str(game_key), {})
        result = []
        for kind, local in (("portrait", local_portrait), ("header", local_header)):
            picked = chosen.get(kind) or auto.get(kind)
            if chosen.get(kind) and picked:
                path = self.cache.path_for(picked["url"])
                if path is not None:
                    result.append(str(path))
                    continue
            if local:
                result.append(str(local))
                continue
            path = self.cache.path_for(auto[kind]["url"]) if auto.get(kind) else None
            result.append(str(path) if path is not None else None)
        return result[0], result[1]


__all__ = [
    "API_BASE", "API_HOST", "KEY_PAGE", "TERMS_PAGE", "CDN_HOSTS", "MAX_IMAGE_BYTES",
    "MAX_CACHE_FILES", "MAX_CACHE_BYTES", "SgdbError", "SgdbResult", "SgdbGameRef",
    "SgdbGame", "SgdbArtwork", "SgdbStatus", "MemoryCredentialStore", "WindowsCredentialStore",
    "SafeCredentialStore", "StateStore", "ArtworkCache", "SteamGridDBClient", "SteamGridDBService",
    "validate_image", "validate_image_url",
]
