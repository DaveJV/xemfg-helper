# XeMFG Helper AppImage packaging

This directory builds the x86_64 AppImage for XeMFG Helper. The application is
a terminal UI/CLI, not a GUI; the desktop entry therefore uses `Terminal=true`.

## Build

From the repository root:

```sh
bash packaging/appimage/build.sh
```

The build downloads the pinned tools below, verifies each SHA-256 before using
it, derives the version from `[project].version` with the bundled interpreter's
`tomllib`, and writes exactly:

```text
dist/release/xemfg-helper-<version>-x86_64.AppImage
dist/release/SHA256SUMS
```

`SHA256SUMS` has one entry and uses the AppImage basename. The internal wheel is
built in a scratch environment and is not published. Move an existing
`dist/release` aside before rebuilding. The build refuses to replace it.

The build needs network access for the pinned downloads and the hashed PyPI
runtime wheels. It does not need root, FUSE, a host Python, or a host `uv`; the
pinned uv binary is extracted from its verified archive and used for all Python
package operations. `appimagetool` is also run from its own extracted AppImage,
so building works without FUSE.

## Pinned inputs

| input | version | SHA-256 |
| --- | --- | --- |
| python-build-standalone CPython | 3.12.16, build 20261124 | `7e1adaea26c959d13aa1120be1ae62a1ea1bb52adcb382679fffe9217e22adff` |
| uv | 0.13.10 | `bf65ac1a0af10f92c522d91ac096c7c0a39657647b155577e7836c2cbbb4526c` |
| appimagetool | 1.9.1 | `ed4ce84f0d9caff66f50bcca6ff6f35aae54ce8135408b3fa33abfc3cb384eb0` |
| AppImage type 2 runtime | 20251108 | `2fca8b443c92510f1483a883f60061ad09b46b978b2631c807cd873a47ec260d` |

The runtime is passed explicitly with `--runtime-file`. The bundled runtime
source files are verified against [their SHA-256 manifest](runtime-source/SHA256SUMS).
The Hatchling build backend is separately pinned in `requirements-build.txt`. Runtime
requirements come from `uv.lock` via `uv export --locked --no-dev
--no-emit-project`.

## Payload

The AppDir contains a relocatable CPython prefix under `usr/python`, the locked
runtime wheels for CPython 3.12 and `x86_64-manylinux_2_28`, the internal
`xemfg-helper` wheel, `xemfg/data/manifest.toml`, certifi's CA bundle, and the
license files. Console scripts with absolute staging shebangs, pip, bytecode,
caches, test dependencies, game mods and upstream DLLs are not included.

`AppRun` resolves its own directory, uses the bundled interpreter in isolated
mode, and preserves the caller's arguments, working-directory independence,
`PATH`, and exit status:

```sh
exec "$appdir/usr/python/bin/python3" -I -B -m xemfg.cli "$@"
```

It does not export `LD_LIBRARY_PATH`. Both the normal FUSE mount path and
`--appimage-extract-and-run` use the same pinned runtime.

## Smoke test

```sh
bash packaging/appimage/smoke-test.sh \
  "$PWD/dist/release/xemfg-helper-<version>-x86_64.AppImage"
```

The test verifies the name, x86_64 ELF architecture, and the single adjacent
checksum before executing or extracting anything. It then checks:

- explicit extraction, `AppRun`, desktop metadata, icon and license files;
- the extracted runtime source inventory and SHA-256 hashes against the release
  checkout;
- the bundled Python version, prefix, installed metadata and package data;
- native runtime imports, including RapidFuzz's compiled extension;
- `--help`, `manifest show`, and an empty `config list-roots` through
  `--appimage-extract-and-run` from an unrelated directory, with hostile
  `PYTHON*` settings, no host Python on `PATH`, and isolated HOME/XDG state;
- a real 100x30 PTY run of the no-argument TUI, waiting for the rendered
  Library/Games markers, sending `q`, and requiring a clean exit;
- normal FUSE execution when `/dev/fuse` and `fusermount` are available, with
  skips limited to missing prerequisites or explicit device or permission errors.

Game archives are handled by the host's `bsdtar`, or by an executable named
`7z`. This release does not bundle a redistributable archive extractor, so the
AppImage is not fully self-contained for archive extraction. The AppImage also
does not bundle game mods or upstream DLLs; those are downloaded by the
application at the user's request.

## Reproducibility

`SOURCE_DATE_EPOCH=1704067200`, `TZ=UTC`, `LC_ALL=C`, `LANG=C`, fixed file
timestamps and `mksquashfs -no-xattrs -no-exports` are used. The build compares
two independent staging paths and requires their AppImage SHA-256 values to be
identical. That byte-identical result is claimed only for this tool set, these
pinned inputs, and the checks in the build script; it is not a claim about
arbitrary mksquashfs or appimagetool versions.

## CI

`.github/workflows/appimage.yml` runs on version tags and manual dispatch with
`contents: read`. It builds and smoke-tests the AppImage, repeats the smoke test
in the two pinned older-glibc containers without network, privileges, or FUSE.
After the checks pass, CI uploads the AppImage and `SHA256SUMS` as a workflow
artifact. Release publication is a separate operation.

## Licenses

The project is MIT-licensed. The AppImage retains the CPython license and the
dependency notices from the [matching python-build-standalone release][pbs].
Its full archive supplies `PYTHON.json`, which describes the libraries linked
into CPython and its extension modules. The AppImage omits the unused `_dbm`
extension, which links Berkeley DB. It also retains the bundled wheels' notices
and lists them in `usr/share/licenses/xemfg-helper/index.tsv`.

The [pinned type 2 runtime][runtime] statically links patched libfuse 3.15.0
under LGPL 2.1. Run the AppImage with `--appimage-extract` to read
`squashfs-root/usr/share/xemfg-helper/runtime-source/` without starting XeMFG
Helper. That directory contains the license, source archives, upstream patch,
build scripts and [runtime relinking and reconstruction instructions](runtime-source/README.md).

[pbs]: https://github.com/astral-sh/python-build-standalone/releases/tag/20261124
[runtime]: https://github.com/AppImage/type2-runtime/releases/tag/20251108
