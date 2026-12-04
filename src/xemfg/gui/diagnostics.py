"""Persistent diagnostics for the windowed GUI."""
import logging
import re
import sys
from contextlib import contextmanager
from logging.handlers import RotatingFileHandler
from pathlib import Path

from ..core.platform import linux_paths, windows_paths


log = logging.getLogger("xemfg.gui")
log.addHandler(logging.NullHandler())

# Logs get attached to bug reports: strip credentials, signed download URLs and the account name.
_SECRETS = (
    (re.compile(r"(?i)\b(bearer\s+)[^\s'\",]+"), r"\1[redacted]"),
    (re.compile(r"\b(?:gh[opusr]_|github_pat_)\w+"), "[redacted]"),
    (re.compile(r"(https?://)[^\s/'\"@]+@"), r"\1[redacted]@"),
    (re.compile(r"(https?://[^\s'\"?#]+)\?[^\s'\"]+"), r"\1?[redacted]"),
    (re.compile(r"(?i)((?:api[_-]?key|token|password|secret)[\"']?\s*[=:]\s*[\"']?)[^\s'\",;&]+"),
     r"\1[redacted]"),
)


def redact(text: str) -> str:
    for pattern, replacement in _SECRETS:
        text = pattern.sub(replacement, text)
    home = str(Path.home())
    if len(Path(home).parts) > 1:  # never rewrite a bare drive or filesystem root
        # the plain, forward-slash and repr() spellings, as whole path components only
        for form in {home, home.replace("\\", "/"), home.replace("\\", "\\\\")}:
            text = re.sub(re.escape(form) + r"(?![\w.-])", "~", text,
                          flags=re.IGNORECASE if sys.platform == "win32" else 0)
    return text


class _Redacting(logging.Formatter):
    def format(self, record):
        return redact(super().format(record))  # the message and any traceback


def log_path():
    paths = windows_paths() if sys.platform == "win32" else linux_paths()
    return paths.data_dir / "logs" / "gui.log"


@contextmanager
def session_log():
    path = log_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    handler = RotatingFileHandler(path, maxBytes=1024 * 1024, backupCount=3,
                                  encoding="utf-8", errors="backslashreplace")
    handler.setFormatter(_Redacting("%(asctime)s %(levelname)s [%(process)d] %(message)s"))
    previous_level = log.level
    log.setLevel(logging.INFO)
    log.addHandler(handler)
    try:
        yield path
    finally:
        log.removeHandler(handler)
        handler.close()
        log.setLevel(previous_level)
