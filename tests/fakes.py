"""Builders for a fake machine: Steam libraries, Faugus config + prefixes, game folders, mods."""
from __future__ import annotations

import json
import os
import struct
from pathlib import Path

import pytest

from xemfg.core import vdf
from xemfg.core.launchers.control import ProcessInfo
from xemfg.core.platform import LauncherLocations, Paths


def make_pe(machine: int = 0x8664, strings: tuple[bytes, ...] = (b"d3d12.dll",), size: int = 0) -> bytes:
    head = bytearray(0x40)
    head[:2] = b"MZ"
    struct.pack_into("<I", head, 0x3C, 0x40)
    body = b"PE\0\0" + struct.pack("<H", machine) + b"\0" * 18
    data = bytes(head) + body + b"\0".join(strings)
    return data + b"\0" * max(0, size - len(data))


OPTI_DLL = b"MZ fake OptiScaler v10.0.0-dev (7f382da9) (20261123_005226) ReShade SpecialK64.dll"
OPTI_DLL_NIGHTLY = b"MZ fake OptiScaler v10.0.0-dev (ab1f3d49) (20261122_121824)"
RESHADE_DLL = b"MZ fake ReShade by crosire"
ASI_LOADER_DLL = b"MZ fake Ultimate-ASI-Loader IsUltimateASILoader"
SPECIALK_DLL = b"MZ fake SpecialK Kaldaien"
MS_DLL = b"MZ fake " + "Microsoft Corporation".encode("utf-16-le")

TIER_FILES = {
    "native": {"amd_fidelityfx_dx12.dll": b"ffx", "nvngx_dlss.dll": b"dlss"},
    "native30": {"ffx_fsr3_x64.dll": b"ffx3", "ffx_frameinterpolation_x64.dll": b"fi"},
    "upscaler": {"nvngx_dlss.dll": b"dlss", "libxess.dll": b"xess"},
    "dlssg": {"sl.interposer.dll": b"sl", "sl.dlss_g.dll": b"slg"},
    "nothing": {},
}


def fake_gpu(card: int, slot: str, vendor: int, device: int, gc: tuple[int, int, int] | None = None,
             boot_vga: bool = True, driver: str = "amdgpu"):
    """The Gpu record `gpu.detect()` builds from a fake sysfs for these values.

    Used where a real sysfs tree cannot exist: PCI slot directories contain ':', which Win32
    reserves for drive letters, so tests inject the records instead of parsing files.
    """
    from xemfg.core.gpu import CHIPS, Gpu

    g = Gpu(f"card{card}", slot, vendor, device, driver, boot_vga)
    if g.vendor_id == 0x1002 and gc is not None:
        g.gc = tuple(gc)
        hit = CHIPS.get(g.gc)
        if hit:
            g.chip, g.examples, g.detected = hit
    return g


class World:
    def __init__(self, tmp: Path):
        self.tmp = tmp
        self.home = tmp / "home"
        self.gpu_specs: list[dict] = []
        self.steam_root = self.home / ".local/share/Steam"
        self.faugus_data = self.home / ".local/share/faugus-launcher"
        self.faugus_config = self.home / ".config/faugus-launcher"
        self.faugus_prefixes = self.home / "Faugus"
        self.paths = Paths(self.home / ".config/xemfg", self.home / ".local/share/xemfg", self.home / ".cache/xemfg")
        self.libraries: list[Path] = [self.steam_root]
        self.steam_apps: dict[str, dict] = {}
        self.launch_opts: dict[str, str] = {}
        self.compat: dict[str, str] = {"0": "proton_experimental"}
        self.faugus_entries: list[dict] = []
        self.sysfs = tmp / "sys"
        (self.sysfs / "class/drm").mkdir(parents=True)
        self.steam_root.joinpath("steamapps").mkdir(parents=True)
        self.write_steam()
        self.write_faugus()

    # ---- GPUs (sysfs)
    def add_gpu(self, card: int, slot: str, vendor: int, device: int, gc: tuple[int, int, int] | None = None,
                boot_vga: bool = True, driver: str = "amdgpu") -> None:
        self.gpu_specs.append({"card": card, "slot": slot, "vendor": vendor, "device": device, "gc": gc,
                               "boot_vga": boot_vga, "driver": driver})
        if os.name != "posix":
            # '<sys>/devices/pci0000:00/0000:03:00.0' is not a legal Win32 path; detect_gpus() serves
            # the recorded specs instead of a tree, so the rest of the suite still sees the GPU.
            return
        dev = self.sysfs / "devices/pci0000:00" / slot
        dev.mkdir(parents=True)
        (dev / "vendor").write_text(f"{vendor:#06x}\n")
        (dev / "device").write_text(f"{device:#06x}\n")
        (dev / "boot_vga").write_text("1\n" if boot_vga else "0\n")
        drv = self.sysfs / "bus/pci/drivers" / driver
        drv.mkdir(parents=True, exist_ok=True)
        (dev / "driver").symlink_to(drv)
        if gc:
            ip = dev / "ip_discovery/die/0/GC/0"
            ip.mkdir(parents=True)
            for n, v in zip(("major", "minor", "revision"), gc):
                (ip / n).write_text(f"{v}\n")
        card_dir = self.sysfs / f"class/drm/card{card}"
        card_dir.mkdir()
        (card_dir / "device").symlink_to(dev)
        # connector nodes look like cards but are not
        (self.sysfs / f"class/drm/card{card}-DP-1").mkdir()

    def detect_gpus(self):
        """The world's GPUs: `gpu.detect()` parses the fake sysfs on POSIX, elsewhere the specs."""
        from xemfg.core.gpu import detect

        if os.name == "posix":
            return detect(self.sysfs)
        out, seen = [], set()
        for spec in sorted(self.gpu_specs, key=lambda s: s["card"]):
            if spec["slot"] in seen:
                continue
            seen.add(spec["slot"])
            out.append(fake_gpu(**spec))
        return out

    # ---- locations
    def locations(self) -> LauncherLocations:
        return LauncherLocations([self.steam_root], [self.faugus_data], [self.faugus_config])

    # ---- Steam
    def add_library(self, path: Path) -> Path:
        (path / "steamapps").mkdir(parents=True, exist_ok=True)
        self.libraries.append(path)
        self.write_steam(localconfig=False)
        return path

    def steam_game(self, appid: str, name: str, files: dict[str, bytes], exe: str = "Game.exe",
                   library: Path | None = None, launch_options: str | None = None, runner: str | None = None,
                   exe_bytes: bytes | None = None) -> Path:
        lib = library or self.steam_root
        installdir = name.replace(":", "")
        root = lib / "steamapps/common" / installdir
        self._files(root, {exe: exe_bytes if exe_bytes is not None else make_pe(size=4096), **files})
        acf = {"AppState": {"appid": appid, "name": name, "StateFlags": "4", "installdir": installdir}}
        (lib / "steamapps" / f"appmanifest_{appid}.acf").write_text(vdf.dumps(acf))
        (lib / "steamapps/compatdata" / appid / "pfx/drive_c").mkdir(parents=True, exist_ok=True)
        if launch_options is not None:
            self.launch_opts[appid] = launch_options
        if runner:
            self.compat[appid] = runner
        self.write_steam()
        return root

    def write_steam(self, localconfig: bool = True):
        folders = {str(i): {"path": str(p), "apps": {}} for i, p in enumerate(self.libraries)}
        (self.steam_root / "steamapps/libraryfolders.vdf").write_text(vdf.dumps({"libraryfolders": folders}))
        cfg = {"InstallConfigStore": {"Software": {"Valve": {"Steam": {
            "CompatToolMapping": {k: {"name": v, "config": "", "priority": "250"} for k, v in self.compat.items()}}}}}}
        (self.steam_root / "config").mkdir(parents=True, exist_ok=True)
        (self.steam_root / "config/config.vdf").write_text(vdf.dumps(cfg))
        if not localconfig:
            return
        lc = self.localconfig_path
        lc.parent.mkdir(parents=True, exist_ok=True)
        apps = {a: {"LastPlayed": "1", "LaunchOptions": o} for a, o in self.launch_opts.items()}
        apps.setdefault("10", {"LastPlayed": "1"})
        lc.write_text(vdf.dumps({"UserLocalConfigStore": {"Software": {"Valve": {"Steam": {"apps": apps}}}}}))

    @property
    def localconfig_path(self) -> Path:
        return self.steam_root / "userdata/12345/config/localconfig.vdf"

    def steam_launch_options(self, appid: str) -> str | None:
        d = vdf.loads(self.localconfig_path.read_text())
        return (vdf.get_ci(d, "UserLocalConfigStore", "Software", "Valve", "Steam", "apps", appid) or {}).get("LaunchOptions")

    # ---- Faugus
    def faugus_game(self, gameid: str, title: str, folder: Path, files: dict[str, bytes], exe: str = "Game.exe",
                    launch_arguments: str = "", runner: str = "Default", exe_bytes: bytes | None = None) -> Path:
        self._files(folder, {exe: exe_bytes if exe_bytes is not None else make_pe(size=4096), **files})
        prefix = self.faugus_prefixes / gameid
        (prefix / "drive_c/windows/system32").mkdir(parents=True, exist_ok=True)
        self.faugus_entries.append({
            "gameid": gameid, "title": title, "path": str(folder / exe), "prefix": str(prefix),
            "runner": runner, "launch_arguments": launch_arguments, "game_arguments": "",
            "mangohud": "", "playtime": 0,
        })
        self.write_faugus()
        return folder

    def write_faugus(self):
        self.faugus_data.mkdir(parents=True, exist_ok=True)
        self.faugus_config.mkdir(parents=True, exist_ok=True)
        (self.faugus_data / "games.json").write_text(json.dumps(self.faugus_entries, indent=4))
        (self.faugus_config / "config.json").write_text(json.dumps(
            {"default-prefix": str(self.faugus_prefixes), "default-runner": "proton-cachyos"}, indent=4))

    def faugus_entry(self, gameid: str) -> dict:
        data = json.loads((self.faugus_data / "games.json").read_text())
        return next(e for e in data if e["gameid"] == gameid)

    # ---- helpers
    @staticmethod
    def _files(root: Path, files: dict[str, bytes]):
        for rel, data in files.items():
            p = root / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(data)


class FakeFetcher:
    """Serves canned responses; anything unknown raises FetchError (like a 403/404)."""

    def __init__(self, routes: dict | None = None):
        self.routes = dict(routes or {})
        self.calls: list[str] = []

    def _get(self, url):
        from xemfg.core.net import FetchError

        self.calls.append(url)
        if url not in self.routes:
            raise FetchError(f"403/404 (fake): {url}")
        return self.routes[url]

    def get_text(self, url, accept=None):
        v = self._get(url)
        return v.decode() if isinstance(v, bytes) else v

    def get_json(self, url):
        return self._get(url)

    def final_url(self, url):
        v = self._get(url)
        return v

    def download(self, url, dest, progress=None):
        v = self._get(url)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(v if isinstance(v, bytes) else v.encode())
        if progress:
            progress(len(v), len(v))


class FakeClock:
    """Monotonic clock whose `sleep` advances time, so bounded waits finish instantly."""

    def __init__(self):
        self.t = 1000.0

    def monotonic(self):
        return self.t

    def sleep(self, seconds):
        self.t += seconds


class FakeCommands:
    """Command runner that records exact argv and simulates a launcher exiting/reopening."""

    def __init__(self, processes=None, *, close_works=True):
        self.processes = processes
        self.close_works = close_works
        self.calls: list[list[str]] = []
        self.spawns: list[list[str]] = []
        self.available_names = {"/usr/bin/steam", "/usr/bin/faugus-launcher", "gdbus"}

    def available(self, name):
        return name in self.available_names

    def run(self, argv, timeout=None):
        from xemfg.core.launchers.control import CommandResult

        argv = list(argv)
        self.calls.append(argv)
        if not self.close_works and ("-shutdown" in argv or "Quit" in argv):
            return CommandResult(tuple(argv), 0, "", "")
        if self.processes is not None and (argv[1:2] == ["introspect"] or "org.freedesktop.DBus" in argv):
            reply = self._dbus_reply(argv)
            if reply is not None:
                return reply
        if self.processes is not None:
            if argv[:2] == ["/usr/bin/steam", "-shutdown"]:
                self.processes.remove_launcher("steam")
            elif "io.github.Faugus.Tray.Quit" in argv:
                self.processes.remove_launcher("faugus")
            elif "org.gtk.Actions.Activate" in argv:
                self.processes.remove_launcher("faugus")
            elif argv == ["/usr/bin/steam"]:
                self.processes.add_steam()
            elif argv[0:1] == ["/usr/bin/faugus-launcher"]:
                self.processes.add_faugus(tray_only="--hide" in argv)
        return CommandResult(tuple(argv), 0, "", "")

    def spawn(self, argv):
        """Start a long-lived launcher and leave it running; mirrors the real non-killing spawn."""
        from xemfg.core.launchers.control import CommandResult

        argv = list(argv)
        self.calls.append(argv)
        self.spawns.append(argv)
        if self.processes is not None:
            if argv == ["/usr/bin/steam"]:
                self.processes.add_steam()
            elif argv[0:1] == ["/usr/bin/faugus-launcher"]:
                self.processes.add_faugus(tray_only="--hide" in argv)
        return CommandResult(tuple(argv), 0, "", "")

    def _dbus_reply(self, argv):
        """A minimal session bus: unique owners, process IDs, introspection and actions."""
        from xemfg.core.launchers.control import CommandResult, faugus_process_kind
        from xemfg.core.launchers.session import APP_DEST, TRAY_DEST

        procs = self.processes.procs if self.processes is not None else []
        method = argv[argv.index("--method") + 1] if "--method" in argv else ""
        if method == "org.freedesktop.DBus.GetNameOwner":
            name = argv[-1]
            wanted = "tray" if name == TRAY_DEST else "ui" if name == APP_DEST else None
            hit = next((p for p in procs if faugus_process_kind(list(p.argv)) == wanted), None)
            if hit is None:
                return CommandResult(tuple(argv), 1, "", f"no owner for {name}")
            return CommandResult(tuple(argv), 0, f"(':1.{hit.pid}',)\n", "")
        if method == "org.freedesktop.DBus.GetConnectionUnixProcessID":
            unique = argv[-1]
            pid = int(unique.rsplit(".", 1)[1]) if "." in unique else 0
            return CommandResult(tuple(argv), 0, f"(uint32 {pid},)\n", "")
        if method and method.startswith("org.freedesktop.DBus.Introspect"):
            return CommandResult(tuple(argv), 1, "", "not a real introspect call")
        if argv[1:2] == ["introspect"]:
            unique = argv[argv.index("--dest") + 1] if "--dest" in argv else ""
            pid = int(unique.rsplit(".", 1)[1]) if "." in unique else 0
            kind = next((faugus_process_kind(list(p.argv)) for p in procs if p.pid == pid), None)
            if kind is None:
                return CommandResult(tuple(argv), 1, "", "no such bus name")
            body = ("org.freedesktop.DBus.Introspectable" if kind else "")
            if kind == "tray":
                body += "\ninterface io.github.Faugus.Tray {\n  Quit();\n}"
            else:
                body += "\ninterface org.gtk.Actions {\n  Activate(s, av, a{sv});\n}"
            return CommandResult(tuple(argv), 0, body + "\n", "")
        if method == "org.gtk.Actions.Describe":
            return CommandResult(tuple(argv), 0, "(true, @av [], @a{sv} {})\n", "")
        return None

    def opened(self):
        return [c for c in self.calls if c in (["/usr/bin/steam"], ["/usr/bin/faugus-launcher"],
                                               ["/usr/bin/faugus-launcher", "--hide"])]


class FakeProcessTable:
    """In-memory /proc replacement. Tests add only the processes they mean."""

    def __init__(self, tmp: Path | None = None):
        self.uid = 1234
        self.session = 42
        self._next = 5000
        self.procs = []
        self.tmp = tmp

    def list(self):
        return list(self.procs)

    def current_uid(self):
        return self.uid

    def session_id(self):
        return self.session

    def add(self, argv, *, uid=None, session=None, exe=None, cwd=None, flatpak=False):
        self._next += 1
        self.procs.append(ProcessInfo(self._next, self.uid if uid is None else uid, 1,
                                      tuple(str(a) for a in argv), "", self.session if session is None else session,
                                      str(exe) if exe else None, str(cwd) if cwd else None, flatpak))
        return self.procs[-1]

    def add_steam(self, *, flatpak=False, exe=None):
        p = self.add(["/usr/bin/steam"], exe=exe or ("/usr/bin/steam" if not flatpak else
                                                     "/home/u/.var/app/com.valvesoftware.Steam/steam"),
                     flatpak=flatpak)
        return p

    def add_faugus(self, *, tray_only=False, flatpak=False, exe=None):
        base = "/usr/bin/python3"
        exe = exe or ("/usr/bin/python3" if not flatpak else
                      "/home/u/.var/app/io.github.Faugus.faugus-launcher/python3")
        tray = self.add([base, "-m", "faugus.tray_only"], exe=exe, flatpak=flatpak)
        ui = None if tray_only else self.add([base, "-m", "faugus.launcher", "--ui-child"], exe=exe,
                                             flatpak=flatpak)
        return tray, ui

    def add_runner(self, exe=None, cwd=None):
        return self.add(["/usr/bin/python3", "-m", "faugus.runner", "--game", "g"], exe=exe, cwd=cwd)

    def remove_launcher(self, launcher):
        if launcher == "steam":
            self.procs = [p for p in self.procs if not any(Path(a).name in ("steam", "steam.sh", "steamwebhelper")
                                                           for a in p.argv[:2])]
        else:
            from xemfg.core.launchers.faugus_writer import faugus_process_kind

            self.procs = [p for p in self.procs
                          if faugus_process_kind(list(p.argv)) not in ("tray", "ui")]

    def remove(self, proc):
        self.procs = [p for p in self.procs if p.pid != proc.pid]


def symlink_or_skip(link: Path, target: Path, *, target_is_directory: bool = False) -> None:
    """Create a symlink, or skip the test when Windows forbids it.

    An unelevated Windows process without Developer Mode lacks SeCreateSymbolicLinkPrivilege and
    gets WinError 1314. Everything else is a real test failure, so it is re-raised.
    """
    try:
        link.symlink_to(target, target_is_directory=target_is_directory)
    except OSError as e:
        if getattr(e, "winerror", None) == 1314:
            pytest.skip("creating symlinks needs Developer Mode or SeCreateSymbolicLinkPrivilege on Windows")
        raise


def fake_runtime(tmp: Path | None = None):
    """Processes, commands and clock for a Context that must never touch the live session."""
    procs = FakeProcessTable(tmp)
    return {"processes": procs, "commands": FakeCommands(procs), "clock": FakeClock()}
