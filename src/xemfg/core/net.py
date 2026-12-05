"""HTTP access. Everything network-bound goes through a Fetcher so tests can fake it."""
from __future__ import annotations

import time
from pathlib import Path
from typing import Callable, Protocol

Progress = Callable[[int, int | None], None]


class FetchError(RuntimeError):
    pass


class Fetcher(Protocol):
    def get_text(self, url: str, accept: str | None = None) -> str: ...
    def get_json(self, url: str): ...
    def final_url(self, url: str) -> str: ...
    def download(self, url: str, dest: Path, progress: Progress | None = None) -> None: ...


class HttpFetcher:
    """httpx-based fetcher with retries. Uses `gh auth token` when available (higher API limits)."""

    def __init__(self, retries: int = 3, timeout: float = 60.0):
        import httpx

        self.retries = retries
        self._stop = None
        headers = {"User-Agent": "xemfg"}
        # Constructing a cache for a dry-run must not invoke external credential tools.
        self._api_headers = headers
        self._auth_loaded = False
        self.client = httpx.Client(follow_redirects=True, timeout=timeout, headers=headers)

    def set_stop(self, stop) -> None:
        """A cooperative stop callable (the worker checkpoint) for a background read."""
        self._stop = stop

    def _check_stop(self) -> None:
        if self._stop is not None and self._stop():
            raise FetchError("cancelled")

    def _pause(self, seconds: float) -> None:
        if self._stop is None:
            time.sleep(seconds)
            return
        deadline = time.monotonic() + seconds
        while True:
            self._check_stop()
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return
            time.sleep(min(0.1, remaining))

    def _get(self, url: str, **kw):
        import httpx

        last = None
        for attempt in range(self.retries):
            try:
                self._check_stop()
                headers = kw.pop("headers", {})
                if url.startswith("https://api.github.com/"):
                    # Only a real GitHub API request may consult `gh`; an explicit
                    # Authorization header means the caller already supplied one.
                    if not self._auth_loaded and "Authorization" not in headers:
                        token = _gh_token()
                        if token:
                            self._api_headers = dict(self._api_headers, Authorization=f"Bearer {token}")
                        self._auth_loaded = True
                    headers = {**self._api_headers, **headers}
                r = self.client.get(url, headers=headers, **kw)
                if r.status_code == 404:
                    raise FetchError(f"404 Not Found: {url}")
                if r.status_code in (403, 429) and url.startswith("https://api.github.com/"):
                    raise FetchError(f"{r.status_code} from GitHub API (rate limited?): {url}")
                r.raise_for_status()
                return r
            except FetchError:
                raise
            except httpx.HTTPError as e:
                last = e
                self._pause(1 + attempt)
        raise FetchError(f"{url}: {last}")

    def get_text(self, url: str, accept: str | None = None) -> str:
        return self._get(url, headers={"Accept": accept} if accept else {}).text

    def get_json(self, url: str):
        return self._get(url, headers={"Accept": "application/vnd.github+json"}).json()

    def final_url(self, url: str) -> str:
        return str(self._get(url).url)

    def download(self, url: str, dest: Path, progress: Progress | None = None) -> None:
        import httpx

        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_name(dest.name + ".part")
        last = None
        for attempt in range(self.retries):
            try:
                self._check_stop()
                with self.client.stream("GET", url) as r:
                    if r.status_code == 404:
                        raise FetchError(f"404 Not Found: {url}")
                    r.raise_for_status()
                    total = int(r.headers.get("content-length") or 0) or None
                    done = 0
                    with open(tmp, "wb") as f:
                        for chunk in r.iter_bytes(1 << 20):
                            f.write(chunk)
                            done += len(chunk)
                            if progress:
                                progress(done, total)
                tmp.replace(dest)
                return
            except FetchError:
                tmp.unlink(missing_ok=True)
                raise
            except httpx.HTTPError as e:
                last = e
                tmp.unlink(missing_ok=True)
                self._pause(1 + attempt)
        raise FetchError(f"download failed {url}: {last}")


def _gh_token() -> str | None:
    import shutil
    import subprocess

    if not shutil.which("gh"):
        return None
    try:
        out = subprocess.run(["gh", "auth", "token"], stdin=subprocess.DEVNULL, capture_output=True,
                             text=True, timeout=5,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return out.stdout.strip() or None
    except (OSError, subprocess.SubprocessError):
        return None
