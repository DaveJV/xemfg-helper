"""The only GUI module that reads xemfg.core. Everything here runs on the worker thread.

Read-only: it formats observed compatibility evidence, probes the render GPU, lists FSR4 choices from
manifest metadata (no downloads) and turns a path into a `Game`. It never applies, installs or launches.

Shared core contracts:

* `xemfg.core.presenters` (`api_label`, `exe_label`, `evidence_lines`): used directly.
* `xemfg.core.choices.fsr4_choices_available`: used as an extra gate.
* `Context.library(refresh=True, snapshot=False)`, `Context.compat(game)`, `Context.gpu_selection()`,
  `Context.manifest`, `Context.config.roots`, `discovery.roots.game_from_path`, `ops.apply.target_versions`,
  `fsr4choice.list_options`. A host that cannot detect GPUs just yields "unknown" and no FSR4;
  several adapters are listed for an explicit Settings choice, never guessed.
"""
from __future__ import annotations

from dataclasses import replace
from pathlib import Path

from . import assessment
from .contracts import ChoiceOption

from ..core.presenters import api_label, evidence_lines, exe_label
SHARED_PRESENTERS = True

INPUT_LABELS = {
    "FSRFG": "Game's FSR frame generation",
    "FSRFG30": "Game's FSR 3.0 frame generation",
    "DLSSG": "Game's DLSS frame generation (manual)",
    "Upscaler": "Upscaler input (OptiFG)",
}
_INPUT_FROM_EVIDENCE = {"fsrfg": "FSRFG", "fsr30fg": "FSRFG30", "dlssg": "DLSSG"}
DMFG_TARGETS = (171, 144, 120)  # 171 is xemfg's --dmfg-target default


def game_compatibility(ctx, game, report, *, manual_xemfg: bool = False,
                       selected_input: str | None = None):
    """Typed, readable facts from the report; the raw scan lines are kept for the details dialog."""
    from ..core.mods import KIND_LABELS

    state = getattr(ctx, "state", None)
    managed = bool(state(game.exe.parent)) if callable(state) and game.exe else False
    default_proxy = str(getattr(getattr(ctx, "config", None), "default_proxy", "dxgi.dll") or "dxgi.dll")
    return assessment.compatibility(game, report, evidence_lines(game, report), managed=managed,
                                    manual_xemfg=manual_xemfg, selected_input=selected_input,
                                    default_proxy=default_proxy, mod_labels=KIND_LABELS)


class _FirstSnapshot:
    """One process list per scan, taken on first use."""

    def __init__(self, source):
        self.source, self.taken = source, None

    def snapshot(self):
        if self.taken is None:
            self.taken = self.source.snapshot()
        return self.taken


def readiness_probe(ctx):
    """The Windows gate's own read-only process, launcher and loader review, for display; None elsewhere.

    The loader is judged from the executable alone (nothing is downloaded) and nothing is authorized:
    the gate repeats every check on apply.
    """
    from ..core.context import Context

    if not isinstance(ctx, Context) or ctx.host.name != "windows":
        return None
    from ..core.ops.apply import loader_candidates
    from ..core.windows.beta import WindowsProductionAdapter
    from ..core.windows.deploy import NativeTestDeployment

    class ScanReview(WindowsProductionAdapter):
        shared = None

        def _source(self):
            if self.shared is None:
                self.shared = _FirstSnapshot(super()._source())
            return self.shared

        def review(self, game):
            found = self.assess(game, loader_candidates(self.ctx, game) if game.exe else ())
            if any(p.allows_deployment or p.advisory for p in found.readiness.proxies):
                # apply offers the free names; static loader-import evidence is diagnostic only
                found = replace(found, blockers=tuple(b for b in found.blockers if not b.startswith("proxy ")))
            return found

    fixture = ctx.host.deployment if isinstance(ctx.host.deployment, NativeTestDeployment) else None
    return ScanReview(ctx, fixture_scope=fixture).review


def setup_status(game, compatibility, write_enabled: bool, probe):
    """Whether this game's setup can be previewed now, with the backend's own blockers when known."""
    live, technical = (), ()
    if not write_enabled:
        mode = "locked"
    elif probe is None:
        mode = "apply"
    else:
        mode = "live"
        try:
            review = probe(game)
            live = assessment.live_issues(review, str(getattr(game.source, "value", game.source)))
            process = review.readiness.process
            technical = (*(f"Safety check: {b}" for b in review.blockers),
                         *(f"Loader check: {d}" for d in review.diagnostics),
                         *((f"Process check: {process.reason}",) if process is not None else ()))
        except Exception as exc:  # uncertain evidence is never shown as clear
            live = (assessment.failed_check(str(exc)),)
            technical = (f"Safety check failed: {type(exc).__name__}: {exc}",)
    return assessment.readiness(game, compatibility, mode=mode, live=live, technical=technical)


def input_options(report, ready: bool) -> tuple[ChoiceOption, ...]:
    """FG input choices; only inputs this folder showed evidence for are enabled. Reference only."""
    if not ready:
        return ()
    found = {_INPUT_FROM_EVIDENCE[i] for i in report.inputs if i in _INPUT_FROM_EVIDENCE}
    if report.fg_input:
        found.add(report.fg_input)
    upscaler_seen = report.fg_input == "Upscaler" or bool({"dlss", "xess", "fsr31"} & set(report.inputs))
    out = []
    for token, label in INPUT_LABELS.items():
        recommended = token == report.fg_input
        enabled = token in found or token == "Upscaler"  # the upscaler input can always be chosen
        if token == "Upscaler":
            status = ("Upscaler files found in this game." if upscaler_seen
                      else "No upscaler files were detected in this game.")
        else:
            status = "Found in this game's files." if enabled else "Not detected in this game."
        out.append(ChoiceOption(token, label + (" (recommended)" if recommended else ""),
                                f"{status}\nSetting: [FrameGen] FGInput={token}",
                                enabled=enabled, default=recommended))
    return tuple(out)


def frame_generation_options(default_target: int | str = DMFG_TARGETS[0]) -> tuple[ChoiceOption, ...]:
    targets = tuple(dict.fromkeys((*( (default_target,) if isinstance(default_target, int) else ()), *DMFG_TARGETS)))
    auto = ChoiceOption("dmfg:auto", "Automatic target (selected display)",
                        "Uses the display and VRR settings shown under Advanced.", default=default_target == "auto")
    return (auto,) + tuple(ChoiceOption(
        f"dmfg:{fps}", f"Dynamic MFG, {fps} FPS target" + (" (default)" if i == 0 else ""),
        f"Dynamic MFG aims for {fps} FPS.\nSetting: [XeFG] DynamicMFG=true, FramerateTargetDMFG={fps}",
        default=i == 0 and default_target != "auto") for i, fps in enumerate(targets))


def with_live_target(options: tuple[ChoiceOption, ...], value: str | None) -> tuple[ChoiceOption, ...]:
    """Keep a live manual [XeFG] target selectable instead of silently showing a preset default."""
    try:
        fps = int(str(value).split(":", 1)[1])
    except (IndexError, TypeError, ValueError):
        return options
    if not 1 <= fps <= 1000 or any(o.value == value for o in options):
        return options
    return options + (ChoiceOption(
        str(value), f"Dynamic MFG, {fps} FPS target (current)",
        f"Currently set in OptiScaler.ini.\nSetting: [XeFG] FramerateTargetDMFG={fps}"),)


def probe_gpu(ctx):
    """(RenderGpu, error). Never raises: an undetectable GPU is shown as unknown, never guessed."""
    from .contracts import RenderGpu

    if not hasattr(ctx, "gpu_selection"):
        return RenderGpu("Not probed", "unknown", False), None
    try:
        sel = ctx.gpu_selection()
    except Exception as exc:  # unsupported host, bad override, unreadable sysfs
        return RenderGpu("GPU not detected", "unknown", False), f"GPU detection unavailable: {exc}"
    diagnostics = getattr(getattr(ctx, "host", None), "gpu_diagnostics", None)
    diagnostic_error = (f"GPU enumeration incomplete: {diagnostics.error or 'partial results'}"
                        if diagnostics is not None and not diagnostics.complete else None)
    gpu = getattr(sel, "gpu", None)
    if gpu is None:
        return RenderGpu(f"No render GPU selected ({getattr(sel, 'reason', 'unknown')})", "unknown", False,
                         needs_selection=bool(getattr(sel, "needs_choice", False))), diagnostic_error
    vendor = gpu.vendor if gpu.vendor in ("AMD", "NVIDIA", "Intel") else "unknown"
    eligible = bool(gpu.amd and gpu.profile.model is not None)
    return RenderGpu(str(gpu.profile.label), vendor, eligible), diagnostic_error


def fsr4_options(ctx, gpu) -> tuple[tuple[ChoiceOption, ...], str | None]:
    """The backend's real FSR4 choices for an eligible AMD render GPU, from manifest metadata only."""
    if gpu.vendor != "AMD" or not gpu.fsr4_eligible:
        return (), None
    try:
        from ..core.choices import fsr4_choices_available
        if not fsr4_choices_available(ctx, for_install=True):
            return (), None
        from ..core import fsr4, fsr4choice
        from ..core.ops import apply

        profile = ctx.gpu_selection().gpu.profile
        manifest = ctx.manifest
        xset = manifest.compose(apply.target_versions(ctx, None, apply.Request(mode="install")))
        listed = fsr4choice.list_options(profile, fsr4.catalog(manifest), xset.families, xset.cyboman_tag)
    except Exception as exc:
        return (), f"FSR4 choices unavailable: {type(exc).__name__}: {exc}"
    out = []
    for o in listed.options:
        label = " ".join(p for p in (o.label.capitalize(), f"({o.version})" if o.version else "") if p)
        tip = "\n".join(p for p in (o.tradeoff, o.gpu, f"Warning: {o.warning}" if o.warning else "",
                                    f"Choice: {o.choice}") if p)
        out.append(ChoiceOption(str(o.choice), label, tip, default=o.default))
    return tuple(out), None


def game_from_path(path: str):
    """A game folder or .exe given by the user; None when it is neither. Reads directories only."""
    from ..core.discovery.roots import game_from_path as core_game_from_path

    return core_game_from_path(Path(path))


def display_target(config, available=None):
    from ..core.display import resolve
    return resolve(config, available)


def default_target(ctx) -> int | str:
    cfg = getattr(ctx, "config", None)
    if getattr(cfg, "dmfg_mode", "manual") == "auto":
        return "auto"
    return getattr(cfg, "dmfg_target", DMFG_TARGETS[0]) or DMFG_TARGETS[0]


def local_art(ctx, game, kind):
    from ..core.artwork import steam_art
    if not game.appid:
        return ""
    for root in getattr(getattr(ctx, "locations", None), "steam_roots", ()):
        path = steam_art(root, game.appid, kind)
        if path is not None:
            return str(path)
    return ""

# ------------------------------------------------------------------ local Steam artwork

_ART_NAMES = {"capsule": "library_600x900", "header": "header"}
_ART_EXTENSIONS = (".jpg", ".png", ".jpeg", ".webp")
_ART_MAX_ENTRIES = 128
_ART_MAX_BYTES = 32 * 1024 * 1024


def _local_steam_art(root, appid: str, kind: str):
    """Bounded local-only lookup, used until the shared `xemfg.core.artwork` module is present.

    It mirrors that module's contract: fixed cache names, no recursion, at most 128 hash folders,
    no image bytes, no network. The caller still falls back to the drawn placeholder on any miss.
    """
    import os

    name = _ART_NAMES.get(kind)
    if not name or not isinstance(appid, str) or not appid or len(appid) > 20:
        return None
    if not appid.isascii() or not appid.isdigit():
        return None
    try:
        cache = (Path(root) / "appcache" / "librarycache").resolve()

        def probe(directory: Path, stem: str):
            for extension in _ART_EXTENSIONS:
                candidate = (directory / (stem + extension)).resolve()
                if not candidate.is_relative_to(cache):
                    continue
                if candidate.is_file() and 0 < candidate.stat().st_size <= _ART_MAX_BYTES:
                    return candidate
            return None

        found = probe(cache, f"{appid}_{name}")
        if found:
            return found
        folder = (cache / appid).resolve()
        if not folder.is_relative_to(cache) or not folder.is_dir():
            return None
        found = probe(folder, name)
        if found:
            return found
        from itertools import islice

        with os.scandir(folder) as entries:
            children = sorted((Path(e.path) for e in islice(entries, _ART_MAX_ENTRIES)
                               if e.is_dir(follow_symlinks=False)), key=lambda p: p.name)
        for child in children:
            found = probe(child, name)
            if found:
                return found
    except (OSError, ValueError, RuntimeError):
        return None
    return None


def _steam_art(root, appid: str, kind: str):
    """The shared artwork lookup when importable, else the bounded local equivalent."""
    try:
        from ..core.artwork import steam_art
    except ImportError:
        return _local_steam_art(root, appid, kind)
    try:
        return steam_art(Path(root), appid, kind)
    except Exception:
        return None


def local_artwork(game, steam_root) -> tuple[str | None, str | None]:
    """(portrait, header) local Steam cache paths for a Steam game; (None, None) for anything else.

    Artwork is optional and local only. A missing file, an unknown source or an absent artwork module
    all leave the game with None paths, and the views draw their own placeholder.
    """
    try:
        if getattr(getattr(game, "source", None), "value", "") != "steam":
            return None, None
        appid = getattr(game, "appid", None)
        if not steam_root or not appid:
            return None, None
        portrait = _steam_art(steam_root, str(appid), "capsule")
        header = _steam_art(steam_root, str(appid), "header")
        return (str(portrait) if portrait else None, str(header) if header else None)
    except Exception:  # artwork must never break a scan
        return None, None


# ------------------------------------------------------------------ settings and local status

def _proxy_names() -> tuple[str, ...]:
    try:
        from ..core.platform import PROXY_NAMES
        return tuple(PROXY_NAMES)
    except Exception:
        return ("dxgi.dll", "winmm.dll", "version.dll", "dbghelp.dll", "d3d12.dll", "wininet.dll", "winhttp.dll")


def _gpu_settings(ctx) -> tuple[tuple[str, str], ...]:
    """Every detected render adapter, keeping integrated and discrete entries distinct."""
    try:
        return tuple((str(g.describe()), str(g.slot)) for g in ctx.gpus())
    except Exception:
        return ()


def _fsr4_settings(ctx):
    """Use the same manifest DLL labels and values as the game picker."""
    return fsr4_options(ctx, probe_gpu(ctx)[0])[0]


def _recorded_fsr4(ctx, state, value):
    from ..core import fsr4choice
    try:
        choice = fsr4choice.parse(value)
        if choice.kind == "cyboman":
            target = ctx.manifest.compose(ctx.manifest.versions_of(state.set))
            family = target.families[state.options.get("gpu_family", ctx.config.gpu_family)]
            return "cyboman:" + fsr4choice.variant_dir(family, choice.arg)
        return str(choice)
    except Exception:
        return value


def settings_snapshot(ctx):
    """The existing machine-wide options, or None when this context has no configuration."""
    from .contracts import SettingsSnapshot
    from ..core import display as display_mod

    config = getattr(ctx, "config", None)
    if config is None:
        return None
    paths = getattr(ctx, "paths", None)
    try:
        target = int(getattr(config, "dmfg_target", DMFG_TARGETS[0]) or DMFG_TARGETS[0])
    except (TypeError, ValueError):
        target = DMFG_TARGETS[0]  # a hand-edited config must not break the scan
    gpu_options = _gpu_settings(ctx)
    selected_gpu = str(getattr(config, "gpu", "") or "")
    if selected_gpu and selected_gpu not in {slot for _, slot in gpu_options}:
        selected_gpu = ""  # stale slot: the scan already recovered a visible default
    return SettingsSnapshot(
        dmfg_target=target,
        dmfg_mode=getattr(config, "dmfg_mode", "manual"),
        target_display=getattr(config, "target_display", ""),
        target_vrr=getattr(config, "target_vrr", "auto"),
        displays=display_mod.displays(),
        target_summary=display_mod.resolve(config)[1],
        default_proxy=str(getattr(config, "default_proxy", "dxgi.dll") or "dxgi.dll"),
        fsr4=str(getattr(config, "fsr4", "official") or "official"),
        gpu=selected_gpu,
        gpu_options=gpu_options,
        roots=tuple(str(r) for r in getattr(config, "roots", ())),
        proxy_options=_proxy_names(),
        fsr4_options=_fsr4_settings(ctx),
        config_path=str(getattr(paths, "config_file", "")) if paths is not None else "",
        data_path=str(getattr(paths, "data_dir", "")) if paths is not None else "",
        cache_path=str(getattr(paths, "cache_dir", "")) if paths is not None else "",
    )


def validate_settings(change, ctx=None) -> dict:
    """Normalize the supported machine-wide defaults; raise ValueError on anything else."""
    values = {}
    target = getattr(change, "dmfg_target", None)
    if target is not None:
        try:
            target = int(target)
        except (TypeError, ValueError):
            raise ValueError("Dynamic MFG target must be a whole number of FPS") from None
        if not 1 <= target <= 1000:
            raise ValueError("Dynamic MFG target must be between 1 and 1000 FPS")
        values["dmfg_target"] = target
    proxy = getattr(change, "default_proxy", None)
    if proxy is not None:
        proxy = str(proxy).lower()
        if proxy not in _proxy_names():
            raise ValueError(f"Default loader must be one of {', '.join(_proxy_names())}")
        values["default_proxy"] = proxy
    fsr4 = getattr(change, "fsr4", None)
    if fsr4 is not None:
        from ..core.fsr4choice import parse
        try:
            parse(str(fsr4))
        except Exception as exc:
            raise ValueError(str(exc)) from None
        values["fsr4"] = str(fsr4)
    gpu = getattr(change, "gpu", None)
    if gpu is not None:
        gpu = str(gpu).strip()
        if gpu:
            try:
                slots = {str(g.slot) for g in ctx.gpus()} if ctx is not None else None
            except Exception:
                slots = None
            if slots is not None and gpu not in slots:
                raise ValueError("Choose one of the detected render GPUs, or leave it unselected")
        values["gpu"] = gpu
    for key, allowed in (("dmfg_mode", ("auto", "manual")), ("target_vrr", ("auto", "on", "off"))):
        value = getattr(change, key, None)
        if value is not None:
            if value not in allowed:
                raise ValueError(f"Invalid {key}")
            values[key] = value
    display = getattr(change, "target_display", None)
    if display is not None:
        values["target_display"] = str(display)
    if not values:
        raise ValueError("No supported setting was given")
    return values


COMPONENT_LABELS = {
    "mfgu": "MFG Unlocker (XeMFG component)",
    "optiscaler": "dashdogy OptiScaler (component)",
    "nightly": "OptiScaler nightly (component)",
    "cyboman": "cyboman FSR4 (component)",
    "fsr4": "FSR4 DLL (component)",
}
_COMPONENT_ORDER = ("mfgu", "optiscaler", "nightly", "cyboman")


def _component_release(ctx, component: str, latest) -> tuple[str, str, str]:
    """(installed, available, status) for one manifest-level component."""
    current = ctx.manifest.current_set
    if component == "cyboman":
        have = current.cyboman_tag
        avail = latest.cyboman_tag if latest is not None else ""
    else:
        have = current.files[component].tag
        avail = latest.files[component].tag if latest is not None else ""
    if not avail:
        return have, "unknown", "info"
    return have, avail, "current" if have == avail else "update"


def live_status(ctx, app_version: str):
    """Live upstream discovery for the Updates page, plus each managed install's comparison.

    Read-only: it resolves releases in memory and never saves the manifest or changes a
    game. ``available`` is true only when upstream was actually read.
    """
    from .contracts import LocalStatus, UpdateItem

    details = [f"XeMFG Helper (application): {app_version}"]
    try:
        from ..core.ops.check import check

        result = check(ctx)
    except Exception as exc:  # an unreadable check is reported, never shown as current
        details.append(f"Upstream check failed: {type(exc).__name__}: {exc}")
        return LocalStatus(False, "Upstream component releases could not be read. Nothing was changed.",
                           tuple(details), app_version=app_version,
                           error=f"{type(exc).__name__}: {exc}", live=False)

    latest = result.latest
    upstream = []
    for component in _COMPONENT_ORDER:
        try:
            have, avail, status = _component_release(ctx, component, latest)
        except Exception as exc:
            details.append(f"{COMPONENT_LABELS[component]}: could not compare ({exc})")
            continue
        upstream.append(UpdateItem(component, COMPONENT_LABELS[component], have, avail, status,
                                   version=avail if status == "update" else ""))
        if status == "update":
            details.append(f"{COMPONENT_LABELS[component]}: known {have}; available {avail}")
        elif avail != "unknown":
            details.append(f"{COMPONENT_LABELS[component]}: {have} (current upstream release)")

    games = []
    conflicted = 0
    for game in result.games:
        if game.openfg:
            # A managed game can gain a separate OpenFG setup later.  Keep its ownership record
            # and Restore, but do not offer a component update this folder would refuse.
            conflicted += 1
            details.append(f"{game.title}: OpenFG setup detected ({', '.join(game.openfg)}); "
                           "component updates are not offered while it is present.")
            continue
        for row in game.rows:
            if row.component not in _COMPONENT_ORDER:
                continue
            if row.status == "current" and row.installed == row.newest:
                continue
            games.append(UpdateItem(
                row.component, COMPONENT_LABELS.get(row.component, row.component), row.installed,
                row.newest, row.status, version=row.newest if row.status == "update" else "",
                game_key=game.key, game_title=game.title))
    details.append("MFG Unlocker is a separate XeMFG component; its version is not the XeMFG Helper "
                   "application version.")
    if result.latest is None:
        details.append(f"Comparing with the local manifest because upstream could not be read: {result.error}")
    else:
        details.append(f"Upstream pairing: MFG Unlocker {result.latest.mfgu_version}, "
                       f"OptiScaler {result.latest.optiscaler.tag}, nightly {result.latest.nightly.tag}")

    actionable = sum(1 for item in games if item.status == "update")
    upstream_updates = sum(1 for item in upstream if item.status == "update")
    updates = actionable or upstream_updates
    if result.latest is None:
        summary = "Upstream component releases could not be read. Showing the local manifest only."
    elif not result.games:
        summary = ("Upstream checked. No managed game is recorded yet." if not updates else
                   f"Upstream checked. {updates} component update{'s' if updates != 1 else ''} available.")
    elif conflicted == len(result.games):
        summary = ("Upstream checked. No component update is offered for a managed game while "
                   "OpenFG is present.")
    elif not updates:
        summary = "Upstream checked. Installed components match the latest releases."
    else:
        summary = f"Upstream checked. {updates} component update{'s' if updates != 1 else ''} available."
    return LocalStatus(result.latest is not None, summary, tuple(details), app_version=app_version,
                       upstream=tuple(upstream), games=tuple(games), error=result.error or "",
                       live=result.latest is not None)


def local_status(ctx, app_version: str):
    """Real local metadata for the Updates page; explicit unavailable state when it cannot be read."""
    from .contracts import LocalStatus

    details = [f"XeMFG Helper (application): {app_version}"]
    try:
        paths = getattr(ctx, "paths", None)
        config_file = getattr(paths, "config_file", None) if paths is not None else None
        if config_file is not None:
            details.append(f"Configuration: {config_file} ({'saved' if Path(config_file).exists() else 'not created yet'})")
        manifest = getattr(ctx, "manifest", None)
        if manifest is None:
            raise RuntimeError("this context has no local manifest")
        source = getattr(manifest, "source", None)
        if source is None and paths is not None:
            source = getattr(paths, "manifest_file", "")
            source = f"{source} (bundled data when absent)"
        details.append(f"Local manifest: {source or 'bundled data'}")
        current = getattr(manifest, "current", "")
        details.append(f"Current component set: {current or 'unknown'}")
        newest = manifest.newest() if hasattr(manifest, "newest") else {}
        for kind, name in (("optiscaler", "OptiScaler (dashdogy)"), ("nightly", "OptiScaler nightly"),
                           ("mfgu", "MFG Unlocker"), ("cyboman", "cyboman FSR4")):
            version = newest.get(kind) if isinstance(newest, dict) else None
            if version:
                details.append(f"Newest known {name}: {version}")
    except Exception as exc:
        return LocalStatus(False, "Local update metadata is unavailable in this build.",
                           (*details, f"{type(exc).__name__}: {exc}"))
    return LocalStatus(
        True,
        "Local metadata only. Select Refresh to check component releases upstream.",
        tuple(details),
        app_version=app_version,
    )


def _inspect_manual(ctx, game, report):
    """The existing read-only manual-setup inspection; imported lazily and never raised to the GUI."""
    if game.exe is None or not getattr(report, "optiscaler_proxy", None):
        return None
    try:
        from ..core.ops.health import inspect_unmanaged
        return inspect_unmanaged(ctx, game)
    except Exception:
        return None


def _live_manual_values(exe_dir: Path, u):
    """The supported values a recognized manual setup actually has in OptiScaler.ini."""
    from ..core import fginput
    from ..core import ini as ini_mod
    from .contracts import ConfigSelection

    try:
        i = ini_mod.Ini(ini_mod.read_text(exe_dir / "OptiScaler.ini"))
    except (OSError, ValueError, UnicodeError):
        return None
    live_fg = i.get("FrameGen", "FGInput")
    fg_input = fginput.normalize_input(live_fg) if live_fg is not None else None
    from ..core.ops.adopt import live_target
    value = live_target(i.get("XeFG", "FramerateTargetDMFG"))
    target = f"dmfg:{value}" if value is not None else None
    fsr4 = None
    if u.fsr4_variant:
        directory = u.fsr4_variant[2]
        fsr4 = ("exact-l" if directory.endswith("l-exact") else
                "lossy-l" if directory.endswith("l-lossy") else
                directory if directory in ("exact", "lossy") else None)
    return ConfigSelection(target, fg_input, fsr4)


def auto_import(ctx, game):
    """Automatic import of a verified existing setup (core.ops.autoimport); never raises.

    Only a real native Windows context with game writes available takes part. Anything that is
    not a clean, verified, metadata-only registration is reported and left exactly as it was.
    """
    from ..core.context import Context
    from .operations import write_available

    if not isinstance(ctx, Context) or game.exe is None or ctx.host.name != "windows":
        return None
    from ..core.ops import autoimport
    try:
        if not write_available(ctx):
            found = autoimport.assess(ctx, game)
            if found.status == autoimport.ELIGIBLE:
                return autoimport.AutoImport(autoimport.DEFERRED, "game writes are locked on this system",
                                             found.inherited)
            return found
        return autoimport.run(ctx, game)
    except Exception as exc:  # noqa: BLE001 - a failed import never hides the game or claims management
        return autoimport.AutoImport(autoimport.DEFERRED, f"import check failed ({type(exc).__name__}: {exc})")


REPAIR_LEVELS = ("missing", "broken", "drifted")


def repair_evidence(ctx, game) -> tuple[str, ...]:
    """What the core health check says no longer matches the install record; empty when it matches.

    Read only. A check that cannot run reports nothing, never a repair claim: the state stays
    Installed and the Status Report shows the full health findings.
    """
    try:
        from ..core.ops.health import check_entry

        entry = ctx.registry.entries.get(game.key)
        if entry is None or getattr(entry, "status", "installed") != "installed":
            return ()
        health = check_entry(ctx, entry)
        return tuple(f.message for f in health.findings if f.level in REPAIR_LEVELS)
    except Exception:  # noqa: BLE001 - uncertain health is not a repair claim
        return ()


SOURCE_LABELS = {"steam": "Steam", "epic": "Epic Games", "gog": "GOG Galaxy", "ubisoft": "Ubisoft Connect",
                 "battlenet": "Battle.net", "ea": "EA app", "faugus": "Faugus Launcher",
                 "faugus-prefix": "Faugus Launcher", "root": "Added by you", "path": "Added by you"}


def source_label(game) -> str:
    return SOURCE_LABELS.get(str(getattr(getattr(game, "source", None), "value", "") or ""), "")


def write_state(ctx) -> tuple[bool, str]:
    """(writes available at all, the one-phrase reason when not)."""
    from .operations import write_available

    if write_available(ctx):
        return True, ""
    return False, "Game changes are locked on this computer right now"


def update_rows_of(ctx, state) -> tuple[tuple[str, str, str], ...]:
    """(label, installed, newest) for every component whose newest known release differs; no network."""
    if state is None or not state.components:
        return ()
    try:
        from ..core.ops.components import rows
        checked, _unverified = rows(ctx, state)
    except Exception:  # noqa: BLE001
        return ()
    names = {"mfgu": "MFG Unlocker", "optiscaler": "OptiScaler", "nightly": "OptiScaler nightly",
             "cyboman": "Cyboman FSR4"}
    return tuple((names[r.component], r.installed, r.newest) for r in checked
                 if r.status == "update" and r.component in names)


def _update_state(ctx, state) -> str:
    """Local installed-vs-known component comparison for managed games; no network request."""
    if state is None or not state.components:
        return "unknown"
    try:
        from ..core.ops.components import rows
        checked, unverified = rows(ctx, state)
    except Exception:  # an unreadable mix is shown as unknown, never as up to date
        return "unknown"
    if unverified:
        return "unknown"
    checked = [row for row in checked if row.status != "info"]
    if any(row.installed in ("", "?") or row.newest in ("", "?", "-") for row in checked):
        return "unknown"  # an unestablished version is not an update claim
    statuses = [row.status for row in checked]
    if any(status == "update" for status in statuses):
        return "available"
    if statuses and all(status in ("current", "pinned") for status in statuses):
        return "current"
    return "unknown"


def game_fsr4_options(ctx, game, options):
    """Offer the retained slot explicitly because Apply cannot replace a kept DLL."""
    from ..core.context import Context

    if not options or game.exe is None or not isinstance(ctx, Context):
        return options
    from ..core.backends.xemfg import UPSCALER_DLL

    state = ctx.state(game.exe.parent)
    slot = state.files.get(UPSCALER_DLL) if state else None
    if slot is not None and slot.action == "kept":
        return (ChoiceOption("keep", "Keep existing DLL", default=True),)
    return options


def game_configuration(ctx, game, report, dmfg, inputs, fsr4, auto=None):
    """Observed managed status and a supported initial selection; no writes."""
    from ..core.context import Context
    from .contracts import ConfigSelection, OptiScalerStatus
    from .operations import write_available

    if not isinstance(ctx, Context):
        return None, OptiScalerStatus(False, "Management status not checked", str(report.optiscaler_proxy or "")), False
    state = ctx.state(game.exe.parent) if game.exe else None
    manual = report.optiscaler_proxy
    openfg = tuple(getattr(report, "openfg", ()))
    unmanaged = _inspect_manual(ctx, game, report) if not state and manual else None
    known = unmanaged if unmanaged is not None and unmanaged.matches_set else None
    adoptable = False
    auto_status = getattr(auto, "status", "")
    deferred = False
    if state:
        imported = auto_status == "imported"
        if openfg:
            # A managed game can still gain a separate OpenFG setup later.  Show that conflict
            # instead of the stale managed label, while keeping the recorded install so Restore
            # stays available (it removes only XeMFG's own files).
            status = OptiScalerStatus(
                True, "OpenFG setup detected; the XeMFG setup can still be restored",
                "OpenFG files: " + ", ".join(openfg) +
                "\nXeMFG Helper will not change this game folder while OpenFG is present."
                "\nRemove or rename OpenFG, then select Scan Again.",
                openfg=True, update=_update_state(ctx, state), repair=repair_evidence(ctx, game))
        else:
            status = OptiScalerStatus(
                True, "Managed by XeMFG Helper" + ("; existing setup imported" if state.adopted else ""),
                "Imported automatically during this scan; no game files were changed." if imported else "",
                import_status="imported" if imported else "", update=_update_state(ctx, state),
                repair=repair_evidence(ctx, game), update_rows=update_rows_of(ctx, state))
    elif openfg:
        status = OptiScalerStatus(False, "OpenFG setup detected; XeMFG Helper will not replace it",
                                  "OpenFG files: " + ", ".join(openfg) +
                                  "\nRemove or rename OpenFG, then select Scan Again.",
                                  openfg=True)
    elif known is not None:
        adoptable = (game.exe.parent / "OptiScaler.ini").is_file()
        set_id = known.matches_set or ""
        detail = [f"OptiScaler {known.optiscaler_version or 'unknown version'} as {known.proxy}"]
        try:
            xs = ctx.manifest.get(set_id)
            detail.append(f"MFG Unlocker {xs.mfgu_version}")
        except Exception:
            pass
        if known.fsr4_variant:
            detail.append(f"FSR4 {known.fsr4_variant[2]}")
        if auto_status == "deferred":
            # Shown read-only until the next safe scan retries; never a false managed state.
            deferred = True
            status = OptiScalerStatus(False, f"Existing XeMFG setup recognized (set {set_id}); import deferred",
                                      "\n".join((*detail, f"Waiting: {auto.reason}",
                                                  "It is imported on the next scan once this clears.")),
                                      manual_xemfg=True, set_id=set_id, import_status="deferred")
        elif adoptable:
            if auto_status == "unsupported" and auto.reason:
                detail.append(f"Not imported automatically: {auto.reason}")
            status = OptiScalerStatus(False, f"Manual XeMFG setup recognized (set {set_id}); not managed yet",
                                      "\n".join(detail), manual_xemfg=True, adoptable=True, set_id=set_id,
                                      import_status="unsupported" if auto_status == "unsupported" else "")
        else:
            status = OptiScalerStatus(False, f"Manual XeMFG files recognized (set {set_id}); "
                                             "OptiScaler.ini is missing", "\n".join(detail),
                                      manual_xemfg=True, set_id=set_id)
    elif manual:
        notes = "; ".join(unmanaged.notes) if unmanaged is not None else ""
        status = OptiScalerStatus(False, f"OptiScaler installed manually as {manual}; "
                                         "not recognized as a XeMFG setup", notes, foreign=str(manual))
    else:
        status = OptiScalerStatus(False, "Not installed")
    if ctx.host.name == "windows" and not write_available(ctx):
        from ..core.windows.beta import WindowsProductionAdapter
        try:
            review = WindowsProductionAdapter(ctx).assess(game, (ctx.config.default_proxy,))
            status = replace(status, detail="\n".join((*review.blockers, *review.diagnostics, review.estimate)))
        except Exception as exc:
            status = replace(status, detail=f"Windows readiness unknown: {exc}; writes locked.")
    if not game.exe or not report.tier.value in ("native-fg", "upscaler"):
        return None, status, False
    def choose(options, recorded=None):
        enabled = [o for o in options if o.enabled]
        return next((o.value for o in enabled if o.value == recorded),
                    next((o.value for o in enabled if o.default), enabled[0].value if enabled else None))
    opts = state.options if state else {}
    if known is not None:
        live = _live_manual_values(game.exe.parent, known)
        def pick(live_value, options, recorded):
            return live_value if live_value is not None and any(o.value == live_value for o in options) \
                else choose(options, recorded)
        candidates = ()
        if known.fsr4_variant:
            candidates = (f"cyboman:{known.fsr4_variant[2]}",)
        live_fsr4 = next((c for c in (*candidates, live.fsr4 if live is not None else None)
                          if c is not None and any(o.value == c for o in fsr4)), None)
        selection = ConfigSelection(
            live.frame_generation if live is not None and live.frame_generation else
            choose(dmfg, None),
            pick(live.fg_input if live is not None else None, inputs, None),
            pick(live_fsr4, fsr4, None))
    else:
        recorded = opts.get("dmfg_target")
        # A recorded whole-number target outside the presets (for example an inherited 169) is
        # shown as it is; the scan adds it as a selectable "current" option.
        exact = (f"dmfg:{recorded}" if dmfg and isinstance(recorded, int) and not isinstance(recorded, bool)
                 and 1 <= recorded <= 1000 else None)
        selection = ConfigSelection(exact or choose(dmfg, f"dmfg:{recorded}"),
                                    choose(inputs, opts.get("fg_input")), choose(fsr4, _recorded_fsr4(ctx, state, opts.get("fsr4"))))
    from ..core import ini as ini_mod
    spoof = "false"
    if state or known is not None:
        try:
            spoof = ini_mod.Ini(ini_mod.read_text(game.exe.parent / "OptiScaler.ini")).get("Spoofing", "Dxgi")
        except (OSError, ValueError, UnicodeError):
            spoof = None
    if state and opts.get("dmfg_mode") == "auto":
        selection = replace(selection, frame_generation="dmfg:auto")
    selection = replace(selection, gpu_spoof=spoof)
    return selection, status, write_available(ctx) and not deferred
