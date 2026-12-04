"""Windows locations used by the non-Steam discovery modules.

The values are injected so tests can build a fixture machine without touching
the real user profile.  On a real Windows machine ``default()`` reads the same
environment variables the launchers themselves use.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class WindowsEnv:
    program_data: Path
    local_app_data: Path
    app_data: Path
    user_profile: Path
    system_drive: Path
    system_root: Path
    program_files: tuple[Path, ...] = ()

    @classmethod
    def default(cls) -> WindowsEnv:
        if os.name == "nt":
            home = Path(os.environ.get("USERPROFILE") or Path.home())
            program_data = Path(os.environ.get("PROGRAMDATA") or r"C:\ProgramData")
            local_app_data = Path(os.environ.get("LOCALAPPDATA") or home / "AppData/Local")
            app_data = Path(os.environ.get("APPDATA") or home / "AppData/Roaming")
            system_drive = Path(os.environ.get("SystemDrive", "C:") + "\\")
            system_root = Path(os.environ.get("SystemRoot") or r"C:\Windows")
            program_files = tuple(
                Path(value)
                for value in (
                    os.environ.get("ProgramFiles"),
                    os.environ.get("ProgramFiles(x86)"),
                )
                if value
            )
            return cls(program_data, local_app_data, app_data, home, system_drive, system_root, program_files)

        home = Path.home()
        return cls(
            program_data=home / ".local/share",
            local_app_data=home / ".local/share",
            app_data=home / ".config",
            user_profile=home,
            system_drive=Path("/"),
            system_root=Path("/"),
            program_files=(),
        )
