# Licence texts

These are static texts for components that do not ship a licence file inside
their wheel, or that need a notice beyond their Python metadata. The build also
copies licence files found in the wheels that are actually frozen into the
payload; see `../collect-notices.py`.

| file | applies to | source |
| --- | --- | --- |
| `LGPL-3.0.txt` | Qt/PySide6/shiboken (LGPL option) | https://www.gnu.org/licenses/lgpl-3.0.txt |
| `GPL-3.0.txt` | Qt/PySide6/shiboken alternative option | https://www.gnu.org/licenses/gpl-3.0.txt |
| `GPL-2.0.txt` | Qt/PySide6 alternative, PyInstaller bootloader | https://www.gnu.org/licenses/gpl-2.0.txt |
| `PyInstaller-BOOTLOADER-EXCEPTION.txt` | PyInstaller bootloader | https://github.com/pyinstaller/pyinstaller/blob/v6.22.3/COPYING.txt |
| `Inno-Setup-LICENSE.txt` | Inno Setup (build tool; Setup.exe embeds its engine) | installed `license.txt`, matching https://jrsoftware.org/files/is/license.txt |
| `VC-RUNTIME-NOTICE.txt` | Microsoft VC++ runtime shipped with CPython | written for this project, links only |
| `Qt-SOURCE-OFFER.txt` | Qt source and relinking information | written for this project |
| `mappings.toml` | distributions without licence files | maintained here |

The GPL/LGPL texts were downloaded on 2026-12-01. The Inno Setup text was copied
from the locally installed Inno Setup 6 compiler; the build also copies the
`license.txt` next to the `ISCC.exe` it actually uses, so the shipped text always
matches the compiler. A person must review `THIRD_PARTY_NOTICES.txt` and the
Qt attribution file before any public release.

This directory is data for the build. It is not a legal opinion, and it does not
replace a release review of the dependency set.
